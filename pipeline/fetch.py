"""Fetch what the weekly occupancy model needs, within the run's eBird request budget.

Work goes newest week first:
  1. Rhode Island's hotspot list with all-time checklist counts (1 request), and the eBird taxonomy when stale
  2. for each target week: the five counties' checklist feeds for its 7 days (35 requests) and Rhode Island's
     daily species lists (7 requests); days are read again until 10 days after the fact, for late submissions
  3. for each target week: up to MAX_VISITS eligible checklists at each robust hotspot, in a random order spread
     across days. Hotspots fall in AGIKS habitat strata (strata.py). Strata short of their share of Rhode
     Island's area also take hotspots with fewer all-time checklists and eBird personal locations, and there a
     site with a single eligible checklist that week counts. The fetch works on the stratum furthest below its
     share first, topping up its site with the fewest eligible visits, so a budget cut leaves a sample balanced
     across strata and across sites
Everything lands in .cache/ebird (kept between runs by the Actions cache and never committed). Personal
locations are people's own places, often their homes: their names, coordinates and habitat never leave the
pipeline. They are fitted with the rest and counted per stratum, and nothing else about them is published.
"""
from __future__ import annotations

import datetime as dt
import heapq
import random
import sys
from collections import defaultdict

from common import (CACHE, COUNTIES, MAX_FETCH_PER_SITE, MAX_HOURS, MAX_KM, MAX_OBSERVERS, MAX_VISITS,
                    MIN_ALLTIME_CHECKLISTS, MIN_HOURS, MIN_VISITS, MIN_VISITS_SHORT, PERSONAL_PREFIX, PROTOCOLS, SEED,
                    SITE_RADIUS_M, log, prev_week, read_json, target_weeks, today_local, week_days, write_json)
import strata as st
from ebird import BudgetExhausted, Client

EB = CACHE / "ebird"
FINAL_LAG_DAYS = 10          # a day's feed is final once read this many days after the fact
REREAD_EVERY_DAYS = 3


# ------------------------------------------------------------------------------------------ records
def compact_checklist(c: dict) -> dict:
    """Keep effort and species only: no observer names, comments, media or observation ids."""
    sp = {}
    for o in c.get("obs") or []:
        code = o.get("speciesCode")
        if not code:
            continue
        n = o.get("howManyAtleast")
        n = int(n) if isinstance(n, (int, float)) else -1      # -1 = present, no count ("X")
        sp[code] = max(sp.get(code, -1), n)
    return {"sub": c.get("subId"), "loc": c.get("locId"), "dt": c.get("obsDt"), "proto": c.get("protocolId"),
            "hrs": c.get("durationHrs"), "km": c.get("effortDistanceKm") or 0.0, "obsv": c.get("numObservers"),
            "all": bool(c.get("allObsReported")), "grp": c.get("groupId"), "sp": sp}


def eligible(rec: dict | None) -> bool:
    """A complete stationary or traveling checklist of 5 min to 6 h, at most 5 km and 10 observers."""
    if not rec or not rec.get("all") or rec.get("proto") not in PROTOCOLS:
        return False
    hrs = rec.get("hrs")
    if hrs is None or not (MIN_HOURS <= hrs <= MAX_HOURS):
        return False
    if (rec.get("km") or 0) > MAX_KM:
        return False
    obsv = rec.get("obsv")
    return obsv is None or obsv <= MAX_OBSERVERS


def feed_rows(raw: list) -> list:
    rows = []
    for r in raw or []:
        loc = r.get("loc") or {}
        rows.append([r.get("subId") or r.get("subID"), r.get("locId") or loc.get("locId"),
                     r.get("isoObsDate") or "", r.get("numSpecies"), bool(loc.get("isHotspot")),
                     loc.get("latitude", loc.get("lat")), loc.get("longitude", loc.get("lng")),
                     loc.get("locName") or loc.get("name")])
    return rows


# ------------------------------------------------------------------------------------------ cache io
def load_feed(day: dt.date) -> dict:
    return read_json(EB / "feeds" / f"{day.isoformat()}.json", {}) or {}


def load_species(day: dt.date) -> dict:
    return read_json(EB / "species" / f"{day.isoformat()}.json", {}) or {}


def load_visits(week: str) -> dict:
    return read_json(EB / "visits" / f"{week}.json", {"fetched": {}}) or {"fetched": {}}


def needs_read(day: dt.date, pulled: str | None, today: dt.date) -> bool:
    if not pulled:
        return True
    p = dt.date.fromisoformat(pulled)
    return (p - day).days < FINAL_LAG_DAYS and (today - p).days >= REREAD_EVERY_DAYS


def week_checklists(week: str, hotspots: dict, min_all_time: int) -> dict:
    """{locId: [(day, subId)]} for hotspots with at least min_all_time all-time checklists: the week's candidate
    checklists (at least 2 species). Shared copies of a group checklist (same hotspot, start time and species
    count) count once."""
    by_site, seen = defaultdict(list), set()
    for day in week_days(week):
        f = load_feed(day)
        for county in COUNTIES:
            for sub, loc, iso, nsp, hot, *_ in (f.get(county) or {}).get("rows", []):
                h = hotspots.get(loc)
                if not hot or not h or (h.get("all_time") or 0) < min_all_time:
                    continue
                if nsp is not None and nsp < 2:
                    continue
                key = (loc, iso, nsp)
                if key in seen:
                    continue
                seen.add(key)
                by_site[loc].append((day.isoformat(), sub))
    return by_site


def _metres(lat1, lng1, lat2, lng2):
    """Ground distance in metres (equirectangular; fine across Rhode Island)."""
    import math
    dy = (lat2 - lat1) * 110_540.0
    dx = (lng2 - lng1) * 111_320.0 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(dx, dy)


def personal_sites(week: str, hotspots: dict) -> dict:
    """eBird personal locations with candidate checklists in the week, as sites: {site id: {"lat", "lng",
    "rows": [(day, subId)]}}. A pin within SITE_RADIUS_M of a hotspot that could be a site is left out (its circle
    is that hotspot's); pins within SITE_RADIUS_M of a busier pin join it, so one yard or trail logged under
    several pins is one site. Shared copies of a group checklist count once, as at hotspots."""
    pins, seen = {}, set()
    for day in week_days(week):
        f = load_feed(day)
        for county in COUNTIES:
            for sub, loc, iso, nsp, hot, lat, lng, *_ in (f.get(county) or {}).get("rows", []):
                if hot or loc in hotspots or lat is None or lng is None:
                    continue
                if nsp is not None and nsp < 2:
                    continue
                key = (loc, iso, nsp)
                if key in seen:
                    continue
                seen.add(key)
                pins.setdefault(loc, {"lat": float(lat), "lng": float(lng), "rows": []})["rows"].append(
                    (day.isoformat(), sub))
    near_hot = [(h["lat"], h["lng"]) for h in hotspots.values()
                if h.get("lat") is not None and h.get("lng") is not None and (h.get("all_time") or 0) >= st.RELAXED_ALL_TIME]
    sites, anchors = {}, []
    for loc in sorted(pins, key=lambda x: (-len(pins[x]["rows"]), x)):
        p = pins[loc]
        if any(abs(p["lat"] - a) < 0.006 and _metres(p["lat"], p["lng"], a, b) < SITE_RADIUS_M for a, b in near_hot):
            continue
        home = next((sid for sid, a, b in anchors if abs(p["lat"] - a) < 0.006
                     and _metres(p["lat"], p["lng"], a, b) < SITE_RADIUS_M), None)
        if home:
            sites[home]["rows"] += p["rows"]
        else:
            sid = PERSONAL_PREFIX + loc
            sites[sid] = {"lat": p["lat"], "lng": p["lng"], "rows": list(p["rows"])}
            anchors.append((sid, p["lat"], p["lng"]))
    return sites


def pool_counts(week: str, hotspots: dict, strata: dict) -> dict:
    """Per stratum, counts only: hotspots with MIN_VISITS candidate checklists in the week at each all-time
    gateway (20, 10, 5), hotspots with exactly one ("one_list", 5+ all-time), and personal-location sites with at
    least one ("personal")."""
    out = {}
    for gate in (MIN_ALLTIME_CHECKLISTS, 10, st.RELAXED_ALL_TIME):
        n = [0] * st.NS
        for loc, rows in week_checklists(week, hotspots, gate).items():
            u = strata.get(loc)
            if u is not None and len(rows) >= MIN_VISITS:
                n[u] += 1
        out[str(gate)] = n
    one = [0] * st.NS
    for loc, rows in week_checklists(week, hotspots, st.RELAXED_ALL_TIME).items():
        u = strata.get(loc)
        if u is not None and len(rows) == 1:
            one[u] += 1
    out["one_list"] = one
    pers = personal_sites(week, hotspots)
    pstr = st.hotspot_strata(pers)
    n = [0] * st.NS
    for sid in pers:
        if pstr.get(sid) is not None:
            n[pstr[sid]] += 1
    out["personal"] = n
    return out


class Candidates(dict):
    """{site id: its candidate checklists in a seeded order that alternates between days}, with per site its
    stratum (or None), the eligible visits it needs to be used (min_visits), whether it is a personal location,
    and the place of personal sites (coords; hotspots have theirs in hotspots.json)."""
    def __init__(self):
        super().__init__()
        self.stratum, self.min_visits, self.personal, self.coords, self.short = {}, {}, set(), {}, set()


def _ordered(week: str, site: str, site_rows) -> list:
    rng = random.Random(f"{SEED}|{week}|{site}")
    days = defaultdict(list)
    for d, sub in sorted(site_rows):
        days[d].append(sub)
    order = list(days)
    rng.shuffle(order)
    for d in order:
        rng.shuffle(days[d])
    seq = []
    while any(days[d] for d in order):
        for d in order:
            if days[d]:
                seq.append(days[d].pop())
    return seq


def candidates_for_week(week: str, hotspots: dict, strata: dict | None = None) -> Candidates:
    """Robust hotspots with at least MIN_VISITS candidate checklists in the week. Robust means
    MIN_ALLTIME_CHECKLISTS all-time checklists. In a stratum short of its share of Rhode Island's area among
    those, also hotspots with RELAXED_ALL_TIME all-time checklists and eBird personal-location sites, and there a
    site needs only MIN_VISITS_SHORT (one) candidate checklist and eligible visit."""
    out = Candidates()
    rows = {loc: r for loc, r in week_checklists(week, hotspots, MIN_ALLTIME_CHECKLISTS).items() if len(r) >= MIN_VISITS}
    if strata is not None:
        counts = [0] * st.NS
        for loc in rows:
            if strata.get(loc) is not None:
                counts[strata[loc]] += 1
        out.short = short = st.short_of_target(counts, len(rows))
        for loc, r in week_checklists(week, hotspots, st.RELAXED_ALL_TIME).items():
            if loc not in rows and len(r) >= MIN_VISITS_SHORT and strata.get(loc) in short:
                rows[loc] = r
        pers = personal_sites(week, hotspots)
        pstr = st.hotspot_strata(pers)
        for sid, p in pers.items():
            if pstr.get(sid) in short and len(p["rows"]) >= MIN_VISITS_SHORT:
                rows[sid] = p["rows"]
                out.personal.add(sid)
                out.coords[sid] = (p["lat"], p["lng"])
        strata = {**strata, **{sid: pstr[sid] for sid in out.personal}}
    for loc, site_rows in rows.items():
        out[loc] = _ordered(week, loc, site_rows)
        u = strata.get(loc) if strata is not None else None
        out.stratum[loc] = u
        out.min_visits[loc] = MIN_VISITS_SHORT if (u is not None and u in out.short) else MIN_VISITS
    return out


def count_site(seq, fetched, upto=None):
    """Eligible visits among the fetched checklists of seq (a group counted once), and how many were tried."""
    groups, n_ok, tried = set(), 0, 0
    for sub in seq[:upto]:
        if sub not in fetched:
            break
        tried += 1
        rec = fetched[sub]
        if eligible(rec):
            g = rec.get("grp")
            if g and g in groups:
                continue
            if g:
                groups.add(g)
            n_ok += 1
            if n_ok >= MAX_VISITS:
                break
    return n_ok, tried


# ------------------------------------------------------------------------------------------ steps
TAXON_FIELDS = ("speciesCode", "comName", "sciName", "category", "taxonOrder", "familyComName", "familySciName",
                "order", "bandingCodes", "reportAs")


def fetch_reference(cl: Client):
    tax = read_json(EB / "taxonomy.json")
    stale = (not tax or (dt.date.today() - dt.date.fromisoformat(tax["fetched"])).days > 60
             or tax.get("fields") != list(TAXON_FIELDS))           # fields added since it was saved
    if stale:
        raw = cl.taxonomy()
        if raw:
            write_json(EB / "taxonomy.json", {"fetched": dt.date.today().isoformat(), "fields": list(TAXON_FIELDS),
                                              "taxa": [{k: t.get(k) for k in TAXON_FIELDS if t.get(k) is not None}
                                                       for t in raw]})
    raw = cl.hotspots("US-RI")
    if raw:
        hs = {}
        for h in raw:
            hs[h["locId"]] = {"name": h.get("locName"), "lat": h.get("lat"), "lng": h.get("lng"),
                              "county": h.get("subnational2Code"), "all_time": h.get("numChecklistsAllTime") or 0,
                              "species_all_time": h.get("numSpeciesAllTime")}
        write_json(EB / "hotspots.json", {"fetched": dt.date.today().isoformat(), "hotspots": hs})


def fetch_days(cl: Client, week: str, today: dt.date, feeds: bool = True):
    for day in week_days(week):
        if day >= today:
            continue
        f = load_feed(day)
        changed = False
        for county in (COUNTIES if feeds else ()):
            cur = f.get(county) or {}
            if needs_read(day, cur.get("pulled"), today):
                raw = cl.feed(county, day)
                if raw is None:
                    continue
                f[county] = {"pulled": today.isoformat(), "rows": feed_rows(raw), "saturated": len(raw) >= 200}
                changed = True
        if changed:
            write_json(EB / "feeds" / f"{day.isoformat()}.json", f)
        s = load_species(day)
        if needs_read(day, s.get("pulled"), today):
            raw = cl.species_on("US-RI", day)
            if raw is not None:
                taxa = {}
                for o in raw:
                    if o.get("speciesCode"):
                        taxa[o["speciesCode"]] = [None if o.get("locationPrivate") else o.get("locName"),
                                                  None if o.get("locationPrivate") else o.get("locId")]
                write_json(EB / "species" / f"{day.isoformat()}.json", {"pulled": today.isoformat(), "taxa": taxa})


def fetch_visits(cl: Client, week: str, hotspots: dict, strata: dict | None = None) -> dict:
    cands = candidates_for_week(week, hotspots, strata)
    state = load_visits(week)
    fetched = state["fetched"]
    rng = random.Random(f"{SEED}|{week}|order")
    stratum = {loc: (cands.stratum[loc] if cands.stratum.get(loc) is not None else st.NS) for loc in cands}  # NS: unplaced
    target = list(st.targets(len(cands))) + [float("inf")]
    heaps, members = defaultdict(list), defaultdict(list)
    for loc, seq in cands.items():
        heapq.heappush(heaps[stratum[loc]], (count_site(seq, fetched)[0], rng.random(), loc))
        members[stratum[loc]].append(loc)

    def fill(u):        # the stratum's usable sites so far, against its target
        return sum(count_site(cands[x], fetched)[0] >= cands.min_visits[x] for x in members[u]) / target[u]

    new = 0
    try:
        while True:
            live = [u for u, h in heaps.items() if h]
            if not live:
                break
            u = min(live, key=lambda v: (fill(v), v))           # the stratum furthest below its target first
            n_ok, r, loc = heapq.heappop(heaps[u])               # its site with the fewest eligible visits
            seq = cands[loc]
            n_ok, tried = count_site(seq, fetched)
            if n_ok >= MAX_VISITS or tried >= min(MAX_FETCH_PER_SITE, len(seq)):
                continue
            sub = seq[tried]
            raw = cl.checklist(sub)
            fetched[sub] = compact_checklist(raw) if raw else None
            new += 1
            if new % 25 == 0:
                write_json(EB / "visits" / f"{week}.json", state)
            heapq.heappush(heaps[u], (count_site(seq, fetched)[0], r, loc))
    finally:
        write_json(EB / "visits" / f"{week}.json", state)
    done = 0
    for loc, seq in cands.items():
        n_ok, tried = count_site(seq, fetched)
        done += n_ok >= MAX_VISITS or tried >= min(MAX_FETCH_PER_SITE, len(seq))
    return {"candidate_sites": len(cands), "personal_candidates": len(cands.personal), "sites_done": done,
            "new_requests": new}


def main():
    today = today_local()
    weeks = target_weeks(today)
    cl = Client()
    if not cl.key:
        sys.exit("EBIRD_API_KEY is not set")
    summary = {"run": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"), "weeks": {}}
    try:
        fetch_reference(cl)
        hotspots = (read_json(EB / "hotspots.json") or {}).get("hotspots", {})
        strata = st.hotspot_strata(hotspots)
        # the week before the window too, so the oldest week has a previous week to measure change from
        for week in weeks + [prev_week(weeks[-1])]:
            fetch_days(cl, week, today)
            summary["weeks"][week] = fetch_visits(cl, week, hotspots, strata)
            log(f"{week}: {summary['weeks'][week]} ({cl.calls} requests so far)")
        # daily species lists for three more weeks back, so arrivals in the oldest week can be checked
        for i in (2, 3, 4):
            fetch_days(cl, prev_week(weeks[-1], i), today, feeds=False)
    except BudgetExhausted as e:
        log(f"stopping: {e}")
        summary["stopped"] = str(e)
    summary["requests"] = cl.calls
    summary["new_checklists"] = sum(w.get("new_requests", 0) for w in summary["weeks"].values())
    # ask for a follow-on run only when this one stopped at its budget while still making progress
    summary["more"] = bool(summary.get("stopped")) and summary["new_checklists"] >= 20
    summary["finished"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes")
    write_json(EB / "last_fetch.json", summary, compact=False)
    log(f"done: {cl.calls} requests")


if __name__ == "__main__":
    main()
