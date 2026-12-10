"""Fetch what the weekly occupancy model needs, within the run's eBird request budget.

Work goes newest week first:
  1. Rhode Island's hotspot list with all-time checklist counts (1 request), and the eBird taxonomy when stale
  2. for each target week: the five counties' checklist feeds for its 7 days (35 requests) and Rhode Island's
     daily species lists (7 requests); days are read again until 10 days after the fact, for late submissions
  3. for each target week: up to MAX_VISITS eligible checklists at each robust hotspot, in a random order spread
     across days, always topping up the site with the fewest eligible visits first, so a budget cut leaves a
     balanced random sample
Everything lands in .cache/ebird (kept between runs by the Actions cache and never committed).
"""
from __future__ import annotations

import datetime as dt
import heapq
import random
import sys
from collections import defaultdict

from common import (CACHE, COUNTIES, MAX_FETCH_PER_SITE, MAX_HOURS, MAX_KM, MAX_OBSERVERS, MAX_VISITS,
                    MIN_ALLTIME_CHECKLISTS, MIN_HOURS, MIN_VISITS, PROTOCOLS, SEED, log, prev_week, read_json,
                    target_weeks, today_local, week_days, write_json)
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


def candidates_for_week(week: str, hotspots: dict) -> dict:
    """Robust hotspots with at least MIN_VISITS candidate checklists in the week, each with its checklists in
    a seeded random order that alternates between days. Shared copies of a group checklist (same hotspot,
    start time and species count) count once."""
    by_site, seen = defaultdict(list), set()
    for day in week_days(week):
        f = load_feed(day)
        for county in COUNTIES:
            for sub, loc, iso, nsp, hot, *_ in (f.get(county) or {}).get("rows", []):
                h = hotspots.get(loc)
                if not hot or not h or (h.get("all_time") or 0) < MIN_ALLTIME_CHECKLISTS:
                    continue
                if nsp is not None and nsp < 2:
                    continue
                key = (loc, iso, nsp)
                if key in seen:
                    continue
                seen.add(key)
                by_site[loc].append((day.isoformat(), sub))
    out = {}
    for loc, rows in by_site.items():
        if len(rows) < MIN_VISITS:
            continue
        rng = random.Random(f"{SEED}|{week}|{loc}")
        days = defaultdict(list)
        for d, sub in sorted(rows):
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
        out[loc] = seq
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


def fetch_visits(cl: Client, week: str, hotspots: dict) -> dict:
    cands = candidates_for_week(week, hotspots)
    state = load_visits(week)
    fetched = state["fetched"]
    heap = []
    rng = random.Random(f"{SEED}|{week}|order")
    for loc, seq in cands.items():
        n_ok, tried = count_site(seq, fetched)
        heapq.heappush(heap, (n_ok, rng.random(), loc))
    new = 0
    try:
        while heap:
            n_ok, r, loc = heapq.heappop(heap)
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
            heapq.heappush(heap, (count_site(seq, fetched)[0], r, loc))
    finally:
        write_json(EB / "visits" / f"{week}.json", state)
    done = 0
    for loc, seq in cands.items():
        n_ok, tried = count_site(seq, fetched)
        done += n_ok >= MAX_VISITS or tried >= min(MAX_FETCH_PER_SITE, len(seq))
    return {"candidate_sites": len(cands), "sites_done": done, "new_requests": new}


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
        # the week before the window too, so the oldest week has a previous week to measure change from
        for week in weeks + [prev_week(weeks[-1])]:
            fetch_days(cl, week, today)
            summary["weeks"][week] = fetch_visits(cl, week, hotspots)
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
