"""Fit the habitat-density occupancy model for each target week and write data/weeks/<week>.json.

Per week: robust hotspot sites (activity gateway; in habitat strata short of their share of Rhode Island also
eBird personal locations and single-visit sites), their AGIKS habitat densities within 500 m, up to 4 eligible
visits each, species detections summed per site; the occupancy fit with a site bootstrap; statewide prediction
on the ~1 km grid (proportion of area occupied, PAO); week-over-week flux (change in class occupancy and PAO),
community turnover per habitat class, and statewide arrivals and departures from eBird's daily species lists.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import warnings

import numpy as np

import habitat
import model
import strata as st
from common import (BOOT_REPS, CACHE, DATA, MAX_FETCH_PER_SITE, MAX_VISITS, MODEL_UNITS, SEED, SITE_RADIUS_M,
                    STATIC, log, model_units, prev_week, read_json, rnd, target_weeks, today_local, week_bounds,
                    week_days, week_is_final, write_json)
from fetch import EB, candidates_for_week, eligible, load_feed, load_species, load_visits, pool_counts
from guilds import load_guilds

MIN_SITES = 15            # fewer usable sites than this and the week is reported as too thin to model
MIN_COVERAGE = 0.5        # share of a site's 500 m buffer the habitat layer must cover
RARE_THETA = 0.05         # a class occupancy under this counts as absent for gains and losses
CI = (5, 95)              # 90% intervals for levels (occupancy, PAO, detection)
CHANGE_CI = (1, 99)       # 98% intervals for week-to-week changes; a change is credible when this excludes zero
MIN_CLASS_CHANGE = 0.10   # ...and, for a habitat's occupancy, when it moved at least 10 percentage points
# (chosen by simulation, tests/validate_model.py: false flags about 5% for PAO and 2% for habitats, against 14% and
# 12% for 90% intervals, with the same real arrivals, departures and habitat shifts caught)
GUILD_CHANGE_CI = (0.5, 99.5)  # a guild's change in summed area used is credible when this 99% interval excludes zero
# (simulation: 1.7% of unchanged guilds flagged, 3.9% at 98%; guilds gaining or losing 1-2 species flagged 15%, 19%)
MODEL_VERSION = "occ-mix-4"      # 2: habitat-stratified sample, area weights, shared detection prior;
                                 # 3: detection fitted to every site equally, weights for use only;
                                 # 4: personal locations and single-visit sites in strata short of their area
UNITS, UNIT_M = model_units()          # habitat units the model is fitted on, (K, U) class -> unit


# ------------------------------------------------------------------------------------------ taxonomy
def load_taxonomy():
    tax = (read_json(EB / "taxonomy.json") or {}).get("taxa", [])
    info, roll = {}, {}
    for t in tax:
        if t.get("category") == "species":
            info[t["speciesCode"]] = t
    for t in tax:
        code, cat = t["speciesCode"], t.get("category")
        if cat == "species":
            roll[code] = code
        elif cat in ("issf", "form", "intergrade") and t.get("reportAs") in info:
            roll[code] = t["reportAs"]
    return info, roll


# ------------------------------------------------------------------------------------------ data assembly
def week_sites(week, hotspots, roll, strata=None):
    """Usable sites: [(site, [visit records])] with enough eligible visits (groups once, at most 4): MIN_VISITS,
    or one in a stratum short of its area share. Also returns the candidates (personal sites and their places)."""
    cands = candidates_for_week(week, hotspots, strata)
    fetched = load_visits(week)["fetched"]
    sites, done = [], 0
    for loc, seq in cands.items():
        recs, groups, tried = [], set(), 0
        for sub in seq:
            if sub not in fetched:
                break
            tried += 1
            r = fetched[sub]
            if not eligible(r):
                continue
            g = r.get("grp")
            if g and g in groups:
                continue
            if g:
                groups.add(g)
            recs.append(r)
            if len(recs) >= MAX_VISITS:
                break
        if len(recs) >= MAX_VISITS or tried >= min(MAX_FETCH_PER_SITE, len(seq)):
            done += 1
        if len(recs) >= cands.min_visits[loc]:
            sites.append((loc, recs))
    return sites, len(cands), done, cands


def feed_stats(week):
    n_lists, sat = 0, []
    for day in week_days(week):
        f = load_feed(day)
        for county, v in f.items():
            n_lists += len(v.get("rows", []))
            if v.get("saturated"):
                sat.append(f"{day.isoformat()} {county}")
    return n_lists, sat


def statewide_species(week, roll):
    """Species reported anywhere in RI during the week (eBird daily lists): {code: (first date, place)}."""
    out, days_present, have = {}, {}, 0
    for day in week_days(week):
        s = load_species(day)
        if not s:
            continue
        have += 1
        for code, (place, loc) in s.get("taxa", {}).items():
            sp = roll.get(code)
            if not sp:
                continue
            days_present[sp] = days_present.get(sp, 0) + 1
            if sp not in out:
                out[sp] = (day.isoformat(), place)
    return out, days_present, have


# ------------------------------------------------------------------------------------------ statistics
def pct(a, axis=0):
    lo, hi = np.percentile(a, CI, axis=axis)
    return lo, hi


def bray_curtis(a, b):
    num = np.abs(a - b).sum(-1)
    den = (a + b).sum(-1)
    return np.where(den > 0, num / np.maximum(den, 1e-12), 0.0)


FIT_DIR = CACHE / "fits"


def week_universe(sites, info):
    codes = {c for _, recs in sites for r in recs for c in r["sp"]}
    return sorted(codes, key=lambda c: info[c].get("taxonOrder", 1e9))


def fit_key(week, sites, codes, grid_sig):
    """Changes when anything the week's fit depends on changes: visits, species, settings, habitat layer."""
    blob = json.dumps({"model": MODEL_VERSION, "units": MODEL_UNITS, "prior": model.PRIOR_SITES, "boot": BOOT_REPS,
                       "design": [st.WEIGHT_CAP, st.MIN_PER_STRATUM, st.RELAXED_ALL_TIME, model.MIN_REPEAT_SITES,
                                  list(model.KAPPA_RANGE), [round(float(a), 6) for a in st.area_shares()]],
                       "radius": SITE_RADIUS_M, "grid": grid_sig, "week": week, "codes": codes,
                       "sites": [[loc, [[r["sub"], r["hrs"], sorted(r["sp"])] for r in recs]] for loc, recs in sites]},
                      sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:20]


def fit_week(week, sites, places, info, grid_G, grid_area, grid_sig, personal=frozenset()):
    """Fit one week (or load its cached fit). places: {site: {"lat", "lng"}} for hotspots and personal sites.
    Returns plain arrays over the week's own species, or None."""
    locs = [loc for loc, _ in sites]
    lat = [places[loc]["lat"] for loc in locs]
    lng = [places[loc]["lng"] for loc in locs]
    H, cov = habitat.densities_lonlat(lng, lat, SITE_RADIUS_M)
    keep = cov >= MIN_COVERAGE
    sites = [s for s, k in zip(sites, keep) if k]
    is_personal = np.array([loc in personal for loc, _ in sites], bool)       # never published, site by site
    one_visit = np.array([len(recs) == 1 for _, recs in sites], bool)
    stratum = st.dominant(H[keep])                                             # habitat stratum of each site
    H = H[keep] @ UNIT_M                                                       # densities per habitat unit
    if len(sites) < MIN_SITES:
        return None
    codes = week_universe(sites, info)
    key = fit_key(week, sites, codes, grid_sig)
    path = FIT_DIR / f"{week}.npz"
    if path.exists():
        z = np.load(path, allow_pickle=False)
        if str(z["key"]) == key:
            f = {k: z[k] for k in z.files}
            f["codes"], f["locs"] = [str(c) for c in f["codes"]], [str(c) for c in f["locs"]]
            f["gamma"] = float(f["gamma"])
            f["sites"] = sites
            log(f"{week}: cached fit")
            return f
    col = {c: j for j, c in enumerate(codes)}
    site_of, hours, rows = [], [], []
    for i, (loc, recs) in enumerate(sites):
        for r in recs:
            y = np.zeros(len(codes), np.uint8)
            for code in r["sp"]:
                y[col[code]] = 1
            site_of.append(i)
            hours.append(r["hrs"])
            rows.append(y)
    d = model.Data(H, site_of, hours, np.array(rows))
    weights = st.site_weights(stratum)              # each stratum counts by its share of Rhode Island's area
    gamma = model.profile_gamma(d)                  # detection (gamma, q) from every site equally: see model.py
    point = model.fit_full(d, gamma, m=weights)
    boot = model.bootstrap(d, point, reps=BOOT_REPS, seed=int(hashlib.sha1(f"{SEED}{week}".encode()).hexdigest()[:8], 16),
                           strata=stratum, weights=weights)
    A = grid_area / grid_area.sum()
    pao = A @ model.predict_psi(grid_G, point["Lam"])                            # statewide proportion of area
    pao_b = np.stack([A @ model.predict_psi(grid_G, boot["lam"][b].astype(float)) for b in range(len(boot["lam"]))])
    # support: how close each grid cell's habitat mix is to the nearest sampled site (L1 distance, 0..2)
    support = np.abs(grid_G[:, None, :] - H[None, :, :]).sum(-1).min(1)
    f = {"key": np.array(key), "codes": np.array(codes), "locs": np.array([s[0] for s in sites]),
         "H": H, "site": d.site, "hours": d.hours, "D": d.D.astype(np.int16), "Lam": point["Lam"], "r": point["r"],
         "q": point["q"], "gamma": np.array(gamma), "lam_bar": point["lam_bar"], "boot_lam": boot["lam"],
         "boot_q": boot["q"], "pao": pao, "pao_b": pao_b.astype(np.float32), "support": support.astype(np.float32),
         "stratum": stratum, "weights": weights, "personal": is_personal, "one_visit": one_visit,
         "qprior": np.array(point["qprior"] if point["qprior"] else [np.nan, np.nan])}
    FIT_DIR.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **f)
    f["codes"], f["locs"], f["gamma"], f["sites"] = codes, [s[0] for s in sites], float(gamma), sites
    return f


def aligned(f, universe):
    """A week's fit laid out over the window's species list; species it never saw get zeros (an undetected
    species' fitted use is zero, and so is every bootstrap replicate's)."""
    if f is None:
        return None
    S, K = len(universe), f["H"].shape[1]
    B = f["boot_lam"].shape[0]
    pos = {c: j for j, c in enumerate(f["codes"])}
    idx = np.array([pos.get(c, -1) for c in universe])
    have = idx >= 0
    def take(a, axis_shape, fill=0.0):
        out = np.full(axis_shape, fill, float)
        out[..., have] = a[..., idx[have]]
        return out
    lam = take(f["Lam"], (K, S))
    blam = take(f["boot_lam"].astype(float), (B, K, S))
    return {"universe": universe, "have": have, "H": f["H"], "site": f["site"], "hours": f["hours"],
            "D": take(f["D"].astype(float), (f["H"].shape[0], S)), "Lam": lam, "theta": -np.expm1(-lam),
            "theta_b": -np.expm1(-blam), "r": take(f["r"], (S,), np.nan), "q": take(f["q"], (S,), np.nan),
            "q_b": take(f["boot_q"].astype(float), (B, S), np.nan), "gamma": f["gamma"],
            "pao": take(f["pao"], (S,)), "pao_b": take(f["pao_b"].astype(float), (B, S)),
            "support": f["support"], "sites": f["sites"], "n": f["H"].shape[0], "V": len(f["site"]),
            "stratum": f["stratum"], "weights": f["weights"], "qprior": f["qprior"],
            "personal": f["personal"].astype(bool), "one_visit": f["one_visit"].astype(bool)}


def guild_doc(guilds, universe, fit, prev):
    """Per guild: its members (indices into the week's species), the expected number of its species using a site,
    statewide (summed area used) and on an all-habitat-k site (summed habitat occupancy), with site-bootstrap
    intervals, and the change from last week. The bootstrap resamples whole sites for every species at once, so
    the sums' intervals carry the species' covariation."""
    pos = {c: j for j, c in enumerate(universe)}
    out = []
    for g in guilds:
        J = np.array(sorted(pos[c] for c in g["members"] if c in pos), dtype=int)
        e = {"key": g["key"], "members": J.tolist()}
        if len(J):
            R, Rb = fit["pao"][J].sum(), fit["pao_b"][:, J].sum(1)
            lo, hi = np.percentile(Rb, CI)
            e["richness"] = [rnd(R, 3), rnd(lo, 3), rnd(hi, 3)]
            rk, rkb = fit["theta"][:, J].sum(1), fit["theta_b"][:, :, J].sum(2)          # (K,), (B, K)
            klo, khi = np.percentile(rkb, CI, axis=0)
            e["by_class"] = [[rnd(a, 2), rnd(b, 2), rnd(c, 2)] for a, b, c in zip(rk, klo, khi)]
            if prev is not None:
                n = min(len(Rb), prev["pao_b"].shape[0])
                d = R - prev["pao"][J].sum()
                dlo, dhi = np.percentile(Rb[:n] - prev["pao_b"][:n, J].sum(1), GUILD_CHANGE_CI)
                e["d_richness"] = [rnd(d, 3), rnd(dlo, 3), rnd(dhi, 3), int(((dlo > 0) or (dhi < 0)) * np.sign(d))]
                e["prev_by_class"] = [rnd(v, 2) for v in prev["theta"][:, J].sum(1)]
        out.append(e)
    return out


def departure_risk(prev, cur, j):
    """P(no detection at any of this week's sites) if the species were still using sites as last week."""
    if prev is None or cur is None or not np.isfinite(prev["r"][j]):
        return None
    psi = -np.expm1(-(cur["H"] @ prev["Lam"][:, j]))
    E = np.bincount(cur["site"], weights=cur["hours"] ** prev["gamma"], minlength=cur["n"])
    pstar = -np.expm1(E * prev["r"][j])
    return float(np.exp(np.log1p(-np.clip(psi * pstar, 0, 1 - 1e-12)).sum()))


def build():
    today = today_local()
    weeks = sorted(target_weeks(today))                 # oldest first
    info, roll = load_taxonomy()
    if not info:
        log("No eBird data cached yet (no taxonomy); keeping data/ as it is.")
        if not (DATA / "index.json").exists():
            write_json(DATA / "index.json", {"built": None, "weeks": [], "model": MODEL_VERSION}, compact=False)
        return
    hotspots = (read_json(EB / "hotspots.json") or {}).get("hotspots", {})
    strata = st.hotspot_strata(hotspots)
    guilds = load_guilds(info)
    grid = read_json(STATIC / "grid.json")
    G = np.asarray(grid["dens"], float) / 100.0
    G = G / np.maximum(G.sum(1, keepdims=True), 1e-9)
    G = G @ UNIT_M
    area = np.asarray(grid["area_km2"], float)
    grid_sig = hashlib.sha1((STATIC / "grid.json").read_bytes()).hexdigest()[:12]

    week_data, fits = {}, {}
    for w in [prev_week(weeks[0])] + weeks:
        if not (EB / "visits" / f"{w}.json").exists():
            continue
        sites, n_cand, n_done, cands = week_sites(w, hotspots, roll, strata)
        for _, recs in sites:                          # species level: subspecies groups and forms roll up
            for r in recs:
                r["sp"] = {roll[c]: n for c, n in r["sp"].items() if c in roll}
        week_data[w] = (sites, n_cand, n_done)
        places = {**hotspots, **{sid: {"lat": a, "lng": b} for sid, (a, b) in cands.coords.items()}}
        fits[w] = fit_week(w, sites, places, info, G, area, grid_sig, cands.personal) if sites else None
        n_pers = sum(loc in cands.personal for loc, _ in sites)
        log(f"{w}: {len(sites)} usable sites ({n_pers} personal locations) of {n_cand} candidates" +
            (f", gamma {fits[w]['gamma']}" if fits[w] else " (not modelled)"))
    universe = sorted({c for f in fits.values() if f for c in f["codes"]}, key=lambda c: info[c].get("taxonOrder", 1e9))
    al = {w: aligned(f, universe) for w, f in fits.items()}
    log(f"species across the window: {len(universe)}")

    index = read_json(DATA / "index.json", {"weeks": []}) or {"weeks": []}
    known = {e["week"]: e for e in index["weeks"]}
    # when new checklists last came in from eBird (a rebuild without fetching keeps the earlier time)
    last = read_json(EB / "last_fetch.json") or {}
    fetched = (last.get("finished") or last.get("run")) if last.get("new_checklists") else index.get("fetched")
    for w in weeks:
        if w not in week_data:
            continue                                     # nothing cached: keep whatever is committed
        doc = week_doc(w, week_data[w], al.get(w), al.get(prev_week(w)), universe, info, roll, hotspots, today, guilds)
        write_json(DATA / "weeks" / f"{w}.json", doc)
        known[w] = {k: doc[k] for k in ("week", "start", "end", "status")} | {
            "sites": doc["effort"]["sites"], "visits": doc["effort"]["visits"],
            "coverage": doc["effort"]["coverage"], "species": len(doc["species"]["codes"]) if doc.get("species") else 0}
    index = {"built": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"), "fetched": fetched,
             "weeks": sorted(known.values(), key=lambda e: e["week"], reverse=True),
             "model": MODEL_VERSION}
    write_json(DATA / "index.json", index, compact=False)
    write_trends(index)
    # the hotspot pool: per week and habitat stratum, hotspots with enough checklists at each all-time gateway,
    # and the sites the model used (counts only)
    pool = {"strata": st.KEYS, "area_share": [round(float(a), 4) for a in st.area_shares()],
            "gateways": "hotspots with 2+ checklists that week, by all-time checklists (20, 10, 5); one_list: "
                        "hotspots (5+ all-time) with one; personal: eBird personal-location sites with 1+",
            "weeks": {}}
    for w in weeks:
        if w in week_data:
            pool["weeks"][w] = pool_counts(w, hotspots, strata)
            used, used_p, used_1 = [0] * st.NS, [0] * st.NS, [0] * st.NS
            if fits.get(w):
                for u, pf, one in zip(fits[w]["stratum"], fits[w]["personal"], fits[w]["one_visit"]):
                    used[int(u)] += 1
                    used_p[int(u)] += int(pf)
                    used_1[int(u)] += int(one)
            pool["weeks"][w].update(used=used, used_personal=used_p, used_one_visit=used_1)
    write_json(DATA / "pool.json", pool, compact=False)


def write_trends(index):
    """Per-species PAO, per-class richness and per-guild species per site across every committed week, for the
    trend charts."""
    weeks = sorted(e["week"] for e in index["weeks"])
    docs = {w: read_json(DATA / "weeks" / f"{w}.json") for w in weeks}
    species, classes, guilds, names = {}, {}, {}, {}
    for i, w in enumerate(weeks):
        doc = docs[w]
        if not doc:
            continue
        names.update(doc.get("names") or {})
        S = doc.get("species")
        if not S:
            continue
        for j, code in enumerate(S["codes"]):
            t = species.setdefault(code, {"pao": [None] * len(weeks), "naive": [None] * len(weeks)})
            t["pao"][i] = S["pao"][j]
            t["naive"][i] = S["naive"][j]
        for c in doc.get("classes") or []:
            classes.setdefault(c["key"], [None] * len(weeks))[i] = c["richness"][0]
        for g in doc.get("guilds") or []:
            if "richness" in g:
                guilds.setdefault(g["key"], [None] * len(weeks))[i] = g["richness"]
    write_json(DATA / "trends.json", {"weeks": weeks, "species": species, "classes": classes, "guilds": guilds,
                                      "names": {c: names[c] for c in species if c in names}})


def week_doc(w, wd, fit, prev, universe, info, roll, hotspots, today, guilds=()):
    sites, n_cand, n_done = wd
    start, end = week_bounds(w)
    n_lists, sat = feed_stats(w)
    state, days_present, have_days = statewide_species(w, roll)
    coverage = (n_done / n_cand) if n_cand else 0.0
    final = week_is_final(w, today) and coverage >= 0.999 and have_days == 7
    doc = {"week": w, "start": start.isoformat(), "end": end.isoformat(),
           "status": "final" if final else "provisional",
           "built": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
           "effort": {"candidate_sites": n_cand, "sites_done": n_done, "coverage": rnd(coverage, 3),
                      "sites": 0, "visits": 0, "lists_in_feeds": n_lists, "saturated": sat,
                      "statewide_days": have_days}}
    # statewide reports and arrivals (first report in RI in 3 weeks or more)
    prior = [statewide_species(prev_week(w, i), roll) for i in (1, 2, 3)]
    prior_complete = all(p[2] == 7 for p in prior)
    seen_before = set().union(*[set(p[0]) for p in prior])
    arrivals = []
    if prior[0][2] == 7:                       # without last week's full lists, "new" means nothing
        arrivals = [{"code": c, "first": state[c][0], "where": state[c][1]} for c in state if c not in seen_before]
    doc["statewide"] = {"species": len(state), "arrivals_checked": prior_complete, "days": days_present}
    doc["arrivals"] = sorted(arrivals, key=lambda a: (a["first"], info.get(a["code"], {}).get("taxonOrder", 1e9)))
    # [English name, scientific name, 4-letter banding code if eBird gives one] for the page's species search
    names = {c: [info[c].get("comName"), info[c].get("sciName"), (info[c].get("bandingCodes") or [None])[0]]
             for c in set(universe) | set(state) | seen_before if c in info}

    if fit is None:
        doc["model"] = None
        doc["note"] = f"Fewer than {MIN_SITES} sites had enough eligible visits fetched; not modelled."
        doc["names"] = names
        return doc

    theta, theta_b = fit["theta"], fit["theta_b"]                   # (K, S), (B, K, S)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)              # species a week never saw have no q
        th_lo, th_hi = pct(theta_b)
        pao_lo, pao_hi = pct(fit["pao_b"])
        q_lo, q_hi = pct(fit["q_b"])
    detected = fit["D"] > 0
    naive = detected.mean(0)
    det_sites = detected.sum(0)
    rich = theta.sum(1)                                              # expected species using an all-class-k site
    rich_b = theta_b.sum(2)                                          # (B, K)
    pers, one = fit["personal"], fit["one_visit"]
    doc["effort"].update({"sites": fit["n"], "visits": fit["V"], "hotspot_sites": int((~pers).sum()),
                          "personal_sites": int(pers.sum()), "one_visit_sites": int(one.sum())})
    doc["units"] = UNITS
    doc["model"] = {"version": MODEL_VERSION, "units": MODEL_UNITS, "gamma": fit["gamma"], "prior_sites": model.PRIOR_SITES,
                    "boot": int(theta_b.shape[0]), "radius_m": SITE_RADIUS_M, "max_visits": MAX_VISITS,
                    "change_interval": 0.98, "min_class_change": MIN_CLASS_CHANGE,
                    "guild_change_interval": round((GUILD_CHANGE_CI[1] - GUILD_CHANGE_CI[0]) / 100, 3),
                    "design": "habitat-stratified, area-weighted use, unweighted detection",
                    "weight_cap": st.WEIGHT_CAP}
    qp = np.asarray(fit["qprior"], float)
    if np.isfinite(qp).all():          # the shared detection prior: mean 1 h detection and strength in visits
        doc["model"]["detection_prior"] = {"mean": round(float(qp[0]), 3), "visits": round(float(qp[1]), 1)}
    doc["strata"] = st.balance(fit["stratum"], fit["weights"], pers, one)

    # flux against the previous week (paired independent bootstraps)
    has_prev = prev is not None
    if has_prev:
        th_prev, pb = prev["theta"], prev["theta_b"][: len(theta_b)]
        dth = theta - th_prev
        dth_b = theta_b - pb
        dlo, dhi = np.percentile(dth_b, CHANGE_CI, axis=0)
        dpao = fit["pao"] - prev["pao"]
        dpao_b = fit["pao_b"] - prev["pao_b"][: len(fit["pao_b"])]
        dpao_lo, dpao_hi = np.percentile(dpao_b, CHANGE_CI, axis=0)
        # credible changes, among species seen in either week
        seen = (fit["D"].sum(0) > 0) | (prev["D"].sum(0) > 0)
        pao_flag = (((dpao_lo > 0) | (dpao_hi < 0)) & seen) * np.sign(dpao)
        th_flag = (((dlo > 0) | (dhi < 0)) & (np.abs(dth) >= MIN_CLASS_CHANGE) & seen) * np.sign(dth)
        bc = bray_curtis(theta, th_prev)                                                         # (K,)
        bc_b = bray_curtis(theta_b, pb)                                                          # (B, K)
        floor = np.median(np.concatenate([bray_curtis(theta_b[:-1], theta_b[1:]), bray_curtis(pb[:-1], pb[1:])]), 0)
        drich_b = rich_b - pb.sum(2)
    classes = []
    for k, key in enumerate([u["key"] for u in UNITS]):
        c = {"key": key, "site_eq": rnd(fit["H"][:, k].sum(), 2),
             "richness": [rnd(rich[k], 2), rnd(np.percentile(rich_b[:, k], CI[0]), 2),
                          rnd(np.percentile(rich_b[:, k], CI[1]), 2)]}
        if has_prev:
            up = th_flag[k] > 0
            down = th_flag[k] < 0
            c.update({
                "d_richness": [rnd(rich[k] - th_prev[k].sum(), 2), rnd(np.percentile(drich_b[:, k], CHANGE_CI[0]), 2),
                               rnd(np.percentile(drich_b[:, k], CHANGE_CI[1]), 2)],
                "bc": [rnd(bc[k], 3), rnd(np.percentile(bc_b[:, k], CI[0]), 3), rnd(np.percentile(bc_b[:, k], CI[1]), 3)],
                "bc_floor": rnd(floor[k], 3),
                "up": [universe[j] for j in np.flatnonzero(up)],
                "down": [universe[j] for j in np.flatnonzero(down)],
                "gained": [universe[j] for j in np.flatnonzero(up & (th_prev[k] < RARE_THETA))],
                "lost": [universe[j] for j in np.flatnonzero(down & (theta[k] < RARE_THETA))],
            })
        classes.append(c)
    doc["classes"] = classes

    def mat(a, nd=3):
        return [[rnd(v, nd) for v in row] for row in np.asarray(a).T]     # rows = species

    S = {"codes": universe,
         "pao": [[rnd(a, 4), rnd(b, 4), rnd(c, 4)] for a, b, c in zip(fit["pao"], pao_lo, pao_hi)],
         "naive": [rnd(v, 3) for v in naive], "det_sites": det_sites.astype(int).tolist(),
         "q": [[rnd(a, 3), rnd(b, 3), rnd(c, 3)] for a, b, c in zip(fit["q"], q_lo, q_hi)],
         "theta": mat(theta), "theta_lo": mat(th_lo), "theta_hi": mat(th_hi)}
    if has_prev:
        S["d_pao"] = [[rnd(a, 4), rnd(b, 4), rnd(c, 4), int(f)] for a, b, c, f in zip(dpao, dpao_lo, dpao_hi, pao_flag)]
        S["d_theta"], S["d_lo"], S["d_hi"] = mat(dth), mat(dlo), mat(dhi)
        S["d_flag"] = np.asarray(th_flag, int).T.tolist()             # rows = species: +1 / -1 credible, 0 not
    doc["species"] = S
    doc["guilds"] = guild_doc(guilds, universe, fit, prev)

    # departures: at sites last week, not reported anywhere in RI this week
    departures = []
    if has_prev:
        prev_det = (prev["D"] > 0).sum(0)
        for j, code in enumerate(universe):
            if prev_det[j] > 0 and det_sites[j] == 0 and code not in state:
                p_miss = departure_risk(prev, fit, j)
                departures.append({"code": code, "sites_last_week": int(prev_det[j]),
                                   "p_miss": rnd(p_miss, 4), "credible": bool(p_miss is not None and p_miss < 0.05)})
    doc["departures"] = sorted(departures, key=lambda x: (x["p_miss"] if x["p_miss"] is not None else 1))

    # hotspot sites and their summed detections ("summed numbers") for the map. Personal-location sites are
    # people's own places: no name, place or habitat of theirs is written, only their totals per species
    pub = np.flatnonzero(~pers)
    at = {int(i): k for k, i in enumerate(pub)}
    doc["sites"] = []
    for i in pub:
        loc, recs = fit["sites"][i]
        h = fit["H"][i]
        hs = hotspots.get(loc, {})
        doc["sites"].append([loc, hs.get("name"), rnd(hs.get("lat"), 5), rnd(hs.get("lng"), 5), len(recs),
                             int(np.argmax(h)), [int(round(v * 100)) for v in h]])
    det, det_p = {}, {}
    for j, code in enumerate(universe):
        idx = np.flatnonzero(fit["D"][:, j] > 0)
        hot = [[at[int(i)], int(fit["D"][i, j])] for i in idx if int(i) in at]
        if hot:
            det[code] = hot
        ip = [i for i in idx if pers[i]]
        if ip:
            det_p[code] = [len(ip), int(fit["D"][ip, j].sum())]     # personal sites with it, detections there
    doc["detections"] = det
    doc["detections_personal"] = det_p
    doc["support"] = [int(round(v * 100)) for v in fit["support"]]
    doc["names"] = names
    return doc


if __name__ == "__main__":
    build()
