"""Simulation check of the occupancy model and of the site design, on real Rhode Island habitat mixes.

Sites are grid cells placed like real hotspots: 70 per week in the mix of habitat strata the 8 published weeks
had (40% salt water, 23% developed, 18% upland forest ...), leaning coastal within each stratum. The stratified
design adds 12 recruited sites in the strata short of their area share, spread evenly within them. Species:
  - 100 ordinary species using 1-3 AGIKS classes heavily (detection on a 1 h visit 0.15-0.8). Their use near salt
    water differs from inland by a species factor (lognormal, sd 0.5), so habitat alone does not explain use and
    where the sites sit matters, as with real birds. Between two weeks 10 arrive, 10 leave, 10 take up a new class.
  - 10 secretive species: resident all week, detection 0.04-0.10 on a 1 h visit.
  - 10 one-off transients: at a used site the bird is there on one day of the week, and a visit that day finds it
    60% of the time, so the same site rarely detects it twice (eBird's Bald Eagles and ravens).
Designs fit the same data: current (the 70 sites, unweighted, no detection prior); stratified (82 sites, weights to
habitat area on every part of the model, within-stratum bootstrap); stratified with the shared detection prior and
weighted detection; hotspots only, stratified with the prior and detection fitted to every site equally (weights for
use only); and the shipped design, which adds 36 personal-location sites in the strata still short, placed with no
coastal lean and mostly visited once (1-4 visits, my pick of their spread). Reports area used (PAO) accuracy and 90% interval coverage by species group, forest species
apart; false change flags (98% interval) for species that did not change; arrivals, departures and habitat shifts
caught; habitat-level coverage; and, for the shipped design, guild change flags at 99%. Each design takes 5-20
minutes per dataset on two cores.

    python tests/validate_model.py [datasets]
    VALIDATE_DESIGNS=current,shipped python tests/validate_model.py    # a subset (same simulated data and seeds)
"""
import json
import os
import pathlib
import sys
import time

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import model  # noqa: E402
import strata as st  # noqa: E402

# share of sites by dominant habitat stratum, mean of the 8 published weeks (2026-W42 to W49), in strata.KEYS order:
# upland forest, wet forest, shrubland, grass and fields, developed, fresh marsh and water, salt marsh and shore,
# salt water
REAL_MIX = np.array([0.177, 0.018, 0.037, 0.078, 0.231, 0.040, 0.020, 0.399])
N_BASE, N_RECRUIT = 70, 12
N_PERSONAL = 36                                           # personal-location sites in strata still short (my pick)
PERSONAL_VISITS = ([1, 2, 3, 4], [0.55, 0.25, 0.12, 0.08])  # their visits in a week (my pick)
FOREST = ("upland_decid", "conifer_mixed", "dry_outwash", "wetmesic_decid", "swamp_decid", "awc_swamp")
# name: (stratified sample with weights, shared detection prior, detection weighted too, personal-location sites)
ALL_DESIGNS = {"current": (False, False, False, False), "stratified": (True, False, True, False),
               "prior, weighted detection": (True, True, True, False), "hotspots only": (True, True, False, False),
               "shipped": (True, True, False, True)}
DESIGNS = tuple(k for k in ALL_DESIGNS if k in os.environ.get("VALIDATE_DESIGNS", ",".join(ALL_DESIGNS)).split(","))
REPS = int(os.environ.get("VALIDATE_REPS", 200))       # bootstrap replicates (fewer only for a quick smoke test)


def main(n_sets=3):
    grid = json.loads((ROOT / "static" / "grid.json").read_text())
    classes = grid["classes"]
    G = np.asarray(grid["dens"], float) / 100.0
    G /= np.maximum(G.sum(1, keepdims=True), 1e-9)
    A = np.asarray(grid["area_km2"]) / np.sum(grid["area_km2"])
    K = G.shape[1]
    salt = G[:, [classes.index(k) for k in ("water_salt", "salt_marsh", "shore")]].sum(1)
    coast = salt >= 0.10
    dom = st.dominant(G, classes)
    forest_k = [classes.index(k) for k in FOREST]
    targets = st.targets(N_BASE)

    out = {dz: {} for dz in DESIGNS}

    def add(dz, key, vals):
        out[dz].setdefault(key, []).extend(np.atleast_1d(vals).tolist())

    for rep in range(n_sets):
        rng = np.random.default_rng(200 + rep)
        # ---- sites: hotspot-like base sample, then recruits in short strata
        n_u = np.floor(REAL_MIX * N_BASE).astype(int)
        n_u[np.argmax(REAL_MIX)] += N_BASE - n_u.sum()
        base = []
        for u in range(st.NS):
            cells = np.flatnonzero(dom == u)
            p = 1 + 8 * salt[cells]
            base += list(rng.choice(cells, min(n_u[u], len(cells)), replace=False, p=p / p.sum()))
        counts = np.bincount(dom[base], minlength=st.NS)
        short = sorted(st.short_of_target(counts, N_BASE))
        deficit = np.array([max(0.0, targets[u] - counts[u]) for u in short])
        alloc = np.floor(N_RECRUIT * deficit / deficit.sum()).astype(int)
        alloc[np.argmax(deficit)] += N_RECRUIT - alloc.sum()
        recruits = []
        for u, n in zip(short, alloc):
            cells = np.setdiff1d(np.flatnonzero(dom == u), base)
            recruits += list(rng.choice(cells, min(n, len(cells)), replace=False))
        cells = np.array(base + recruits)
        H, coastal, n_all = G[cells], coast[cells], len(cells)
        strat_all = dom[cells]
        # personal-location sites in the strata still short (own random stream, so the rest of a dataset is the
        # same with or without them)
        prng = np.random.default_rng(900 + rep)
        counts2 = np.bincount(strat_all, minlength=st.NS)
        short2 = sorted(st.short_of_target(counts2, n_all))
        t2 = st.targets(n_all)
        deficit2 = np.array([max(0.0, t2[u] - counts2[u]) for u in short2])
        alloc2 = np.floor(N_PERSONAL * deficit2 / deficit2.sum()).astype(int)
        alloc2[np.argmax(deficit2)] += N_PERSONAL - alloc2.sum()
        pcells = []
        for u, k in zip(short2, alloc2):
            pool_u = np.setdiff1d(np.flatnonzero(dom == u), cells)
            pcells += list(prng.choice(pool_u, min(k, len(pool_u)), replace=False))
        pcells = np.array(pcells, int)
        Hp, coastal_p, n_p = G[pcells], coast[pcells], len(pcells)
        H_full, strat_full = np.vstack([H, Hp]), np.r_[strat_all, dom[pcells]]

        # ---- species
        S_reg, S_sec, S_tr = 100, 10, 10
        S = S_reg + S_sec + S_tr
        th = np.zeros((K, S))
        for s in range(S):
            pref = rng.choice(K, rng.integers(1, 4 if s < S_reg else 3), replace=False)
            th[:, s] = rng.uniform(0, 0.08, K)
            th[pref, s] = rng.uniform(0.3, 0.9, len(pref)) if s < S_reg else rng.uniform(0.3, 0.7, len(pref))
        lamA = -np.log1p(-th)
        cmult = np.exp(rng.normal(0, 0.5, S))                    # use near salt water relative to inland
        q = np.r_[rng.uniform(0.15, 0.8, S_reg), rng.uniform(0.04, 0.10, S_sec), np.full(S_tr, np.nan)]
        reg = np.arange(S_reg)
        sec = np.arange(S_reg, S_reg + S_sec)
        tra = np.arange(S_reg + S_sec, S)
        is_forest = np.array([th[forest_k, s].max() >= 0.3 for s in range(S)])
        lamB = lamA.copy()
        grp = rng.permutation(reg)
        arr, dep, shift, same_reg = grp[:10], grp[10:20], grp[20:30], grp[30:]
        lamA[:, arr] = 1e-6
        lamB[:, dep] = 1e-6
        shift_to = {}
        for s in shift:
            k = rng.integers(0, K)
            lamB[k, s] = -np.log1p(-0.85)
            shift_to[s] = k

        def eta(Hx, cx, lam):
            e = Hx @ lam
            return np.where(cx[:, None], e * cmult[None, :], e)

        def true_pao(lam):
            return A @ (-np.expm1(-eta(G, coast, lam)))

        def true_theta(lam):        # class occupancy, near-salt and inland use averaged by the class's area
            wk = (A[:, None] * G)
            cbar = (wk[:, :, None] * np.where(coast[:, None, None], cmult[None, None, :], 1.0)).sum(0) / wk.sum(0)[:, None]
            return -np.expm1(-lam * cbar)

        def simulate(lam, seed):
            r = np.random.default_rng(seed)
            z = r.random((n_all, S)) < -np.expm1(-eta(H, coastal, lam))
            J = r.choice([2, 3, 4], n_all, p=[0.3, 0.3, 0.4])
            site = np.repeat(np.arange(n_all), J)
            hrs = np.clip(r.lognormal(0, 0.7, len(site)), 0.25, 4)
            day = np.concatenate([r.choice(7, j, replace=False) for j in J])
            p = 1 - (1 - np.nan_to_num(q)[None]) ** (hrs[:, None] ** 0.5)
            Y = (r.random(p.shape) < p) & z[site]
            bird_day = r.integers(0, 7, (n_all, len(tra)))
            Y[:, tra] = (r.random((len(site), len(tra))) < 0.6) & (day[:, None] == bird_day[site]) & z[site][:, tra]
            rp = np.random.default_rng(seed + 50_000)                 # the personal sites, after the rest
            zp = rp.random((n_p, S)) < -np.expm1(-eta(Hp, coastal_p, lam))
            Jp = rp.choice(PERSONAL_VISITS[0], n_p, p=PERSONAL_VISITS[1])
            sp = np.repeat(np.arange(n_p), Jp)
            hp = np.clip(rp.lognormal(0, 0.7, len(sp)), 0.25, 4)
            dp = np.concatenate([rp.choice(7, j, replace=False) for j in Jp])
            pp = 1 - (1 - np.nan_to_num(q)[None]) ** (hp[:, None] ** 0.5)
            Yp = (rp.random(pp.shape) < pp) & zp[sp]
            bdp = rp.integers(0, 7, (n_p, len(tra)))
            Yp[:, tra] = (rp.random((len(sp), len(tra))) < 0.6) & (dp[:, None] == bdp[sp]) & zp[sp][:, tra]
            return np.r_[site, n_all + sp], np.r_[hrs, hp], np.vstack([Y, Yp]).astype(np.uint8)

        sims = [simulate(lam, 11 * rep + i) for i, lam in enumerate((lamA, lamB))]
        truth = {"A": (true_pao(lamA), true_theta(lamA)), "B": (true_pao(lamB), true_theta(lamB))}

        def pao_of(L):
            return A @ (-np.expm1(-(G @ L)))

        for dz in DESIGNS:
            t = time.time()
            stratified, prior, wdet, personal = ALL_DESIGNS[dz]
            n = n_all + n_p if personal else (n_all if stratified else N_BASE)
            strata = strat_full[:n] if stratified else None
            weights = st.site_weights(strat_full[:n]) if stratified else None
            fits = []
            for i, (site, hrs, Y) in enumerate(sims):
                keep = site < n
                d = model.Data(H_full[:n], site[keep], hrs[keep], Y[keep])
                gamma = model.profile_gamma(d, m=weights if wdet else None)
                P = model.fit_full(d, gamma, m=weights, detection_prior=prior, weighted_detection=wdet)
                B = model.bootstrap(d, P, reps=REPS, seed=1000 * rep + i, strata=strata, weights=weights)
                fits.append((P, B, np.stack([pao_of(x.astype(float)) for x in B["lam"]])))
            (PA, BA, pa), (PB, BB, pb) = fits
            for P, pbx, wk in ((PA, pa, "A"), (PB, pb, "B")):
                tru, est = truth[wk][0], pao_of(P["Lam"])
                lo, hi = np.percentile(pbx, [5, 95], 0)
                cov = (lo <= tru) & (tru <= hi)
                ok = tru > 0.01
                for name, grp_idx in (("reg", reg), ("sec", sec), ("tra", tra)):
                    g = grp_idx[ok[grp_idx]]
                    add(dz, f"err_{name}", est[g] - tru[g])
                    add(dz, f"cov_{name}", cov[g])
                g = reg[ok[reg] & is_forest[reg]]
                add(dz, "err_forest", est[g] - tru[g])
                add(dz, "cov_forest", cov[g])
            dl, dh = np.percentile(pb - pa, [1, 99], 0)
            flag = (dl > 0) | (dh < 0)
            add(dz, "fp_reg", flag[same_reg])
            add(dz, "fp_sec", flag[sec])
            add(dz, "fp_tra", flag[tra])
            add(dz, "arr_hit", (dl > 0)[arr])
            add(dz, "dep_hit", (dh < 0)[dep])
            tl, thh = np.percentile(BB["theta"] - BA["theta"], [1, 99], 0)
            dth = -np.expm1(-PB["Lam"]) + np.expm1(-PA["Lam"])
            cflag = ((tl > 0) | (thh < 0)) & (np.abs(dth) >= 0.10)
            sup = H_full[:n].sum(0) >= 5
            add(dz, "cls_fp", cflag[sup][:, same_reg].ravel())
            for s in shift:
                k = shift_to[s]
                if sup[k] and (-np.expm1(-lamB[k, s]) + np.expm1(-lamA[k, s])) > 0.15:
                    add(dz, "shift_hit", bool(cflag[k, s] and dth[k, s] > 0))
            lo, hi = np.percentile(BA["theta"], [5, 95], 0)
            tt = truth["A"][1]
            add(dz, "lvl_cov", ((lo <= tt) & (tt <= hi))[sup][:, reg].ravel())
            if dz == "shipped":
                gr = np.random.default_rng(500 + rep)
                dg = pb - pa
                for _ in range(60):
                    J = gr.choice(same_reg, gr.integers(3, 16), replace=False)
                    lo, hi = np.percentile(dg[:, J].sum(1), (0.5, 99.5))
                    add(dz, "g_fp99", bool(lo > 0 or hi < 0))
            qp = PA.get("qprior")
            print(f"dataset {rep + 1}, {dz}: {n} sites, {time.time() - t:.0f} s"
                  + (f", detection prior mean {qp[0]:.2f} strength {qp[1]:.1f}" if qp else ""), flush=True)

    def m(dz, k):
        v = out[dz].get(k, [])
        return float(np.mean(v)) if len(v) else float("nan")

    def rmse(dz, k):
        return float(np.sqrt(np.mean(np.square(out[dz][k]))))

    print(f"\n{'':38s}" + "".join(f"{dz[:26]:>27s}" for dz in DESIGNS))
    rows = [("area used, ordinary: bias", lambda dz: f"{m(dz, 'err_reg'):+.4f}"),
            ("area used, ordinary: RMSE", lambda dz: f"{rmse(dz, 'err_reg'):.4f}"),
            ("area used, ordinary: 90% coverage", lambda dz: f"{m(dz, 'cov_reg'):.2f}"),
            ("area used, forest species: bias", lambda dz: f"{m(dz, 'err_forest'):+.4f}"),
            ("area used, forest species: RMSE", lambda dz: f"{rmse(dz, 'err_forest'):.4f}"),
            ("area used, forest species: coverage", lambda dz: f"{m(dz, 'cov_forest'):.2f}"),
            ("area used, secretive: bias", lambda dz: f"{m(dz, 'err_sec'):+.4f}"),
            ("area used, secretive: coverage", lambda dz: f"{m(dz, 'cov_sec'):.2f}"),
            ("area used, one-off transients: bias", lambda dz: f"{m(dz, 'err_tra'):+.4f}"),
            ("area used, one-off transients: RMSE", lambda dz: f"{rmse(dz, 'err_tra'):.4f}"),
            ("area used, transients: coverage", lambda dz: f"{m(dz, 'cov_tra'):.2f}"),
            ("false change flags, ordinary", lambda dz: f"{m(dz, 'fp_reg'):.3f}"),
            ("false change flags, secretive", lambda dz: f"{m(dz, 'fp_sec'):.3f}"),
            ("false change flags, transients", lambda dz: f"{m(dz, 'fp_tra'):.3f}"),
            ("arrivals caught", lambda dz: f"{m(dz, 'arr_hit'):.2f}"),
            ("departures caught", lambda dz: f"{m(dz, 'dep_hit'):.2f}"),
            ("habitat false flags (5+ sites)", lambda dz: f"{m(dz, 'cls_fp'):.3f}"),
            ("habitat shifts caught", lambda dz: f"{m(dz, 'shift_hit'):.2f}"),
            ("habitat-level 90% coverage", lambda dz: f"{m(dz, 'lvl_cov'):.2f}")]
    for label, f in rows:
        print(f"{label:38s}" + "".join(f"{f(dz):>27s}" for dz in DESIGNS))
    if "shipped" in DESIGNS:
        print(f"guild change flags for unchanged guilds at 99% (shipped): {m('shipped', 'g_fp99'):.3f}")
    keep = os.environ.get("VALIDATE_OUT")              # optional: every unit's value, for follow-up questions
    if keep:
        try:
            np.savez_compressed(keep, **{f"{dz}__{k}": np.asarray(v, float) for dz in DESIGNS for k, v in out[dz].items()})
        except OSError as e:
            print(f"could not save {keep}: {e}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 3)
