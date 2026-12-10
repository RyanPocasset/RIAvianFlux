"""An offline stand-in for the eBird API 2.0 endpoints the pipeline uses, answering in eBird's own JSON shapes
with synthetic hotspots, checklists and species (no real eBird data). Used by tests/test_pipeline.py."""
from __future__ import annotations

import datetime as dt
import json
import math
import pathlib
import re

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
COUNTIES = ["US-RI-001", "US-RI-003", "US-RI-005", "US-RI-007", "US-RI-009"]


class FakeEbird:
    def __init__(self, start: dt.date, end: dt.date, n_hotspots=70, seed=3):
        rng = np.random.default_rng(seed)
        grid = json.loads((ROOT / "static" / "grid.json").read_text())
        dens = np.asarray(grid["dens"], float) / 100
        idx = rng.choice(len(dens), n_hotspots, replace=False)
        x = grid["x0"] + (np.asarray(grid["col"])[idx] + 0.5) * grid["cell"]
        y = grid["y1"] - (np.asarray(grid["row"])[idx] + 0.5) * grid["cell"]
        lon = np.degrees(x / 6378137.0)
        lat = np.degrees(2 * np.arctan(np.exp(y / 6378137.0)) - math.pi / 2)
        self.hotspots = []
        for i in range(n_hotspots):
            self.hotspots.append({"locId": f"L{100000 + i}", "locName": f"Test Hotspot {i}", "countryCode": "US",
                                  "subnational1Code": "US-RI", "subnational2Code": COUNTIES[i % 5],
                                  "lat": round(float(lat[i]), 6), "lng": round(float(lon[i]), 6),
                                  "latestObsDt": "2026-12-06 08:00", "numSpeciesAllTime": 120,
                                  "numChecklistsAllTime": int(rng.integers(5, 800)) if i % 9 else 7})
        self.H = dens[idx]
        K = self.H.shape[1]
        # species: 45, each tied to 1-2 classes; detection 0.2-0.8
        self.taxa = []
        S = 45
        self.theta = np.zeros((K, S))
        for s in range(S):
            pref = rng.choice(K, int(rng.integers(1, 3)), replace=False)
            self.theta[:, s] = rng.uniform(0, 0.08, K)
            self.theta[pref, s] = rng.uniform(0.4, 0.9, len(pref))
            self.taxa.append({"sciName": f"Avis fictus {s}", "comName": f"Test Bird {s}", "speciesCode": f"tbird{s}",
                              "category": "species", "taxonOrder": 1000.0 + s, "familyComName": "Test Birds"})
        self.taxa.append({"sciName": "Avis fictus 0 sub", "comName": "Test Bird 0 (Eastern)", "speciesCode": "tbird0e",
                          "category": "issf", "taxonOrder": 1000.5, "reportAs": "tbird0"})
        self.taxa.append({"sciName": "Avis sp.", "comName": "bird sp.", "speciesCode": "bird1", "category": "spuh",
                          "taxonOrder": 9999.0})
        self.q = rng.uniform(0.2, 0.8, S)
        self.lists, self.by_day = {}, {}
        n_sub = 1000000
        day = start
        while day <= end:
            wk = day.isocalendar()[1]
            wr = np.random.default_rng(seed * 1000 + wk)              # site use fixed within a week
            lam = -np.log1p(-self.theta)
            if wk % 2 == 0:                                             # every other week some species shift
                lam[:, :5] *= 0.05
            psi = -np.expm1(-(self.H @ lam))
            z = wr.random(psi.shape) < psi
            rows = []
            for i, h in enumerate(self.hotspots):
                for _ in range(int(rng.poisson(0.6 if i % 3 else 1.8))):
                    n_sub += 1
                    proto = rng.choice(["P21", "P22", "P20"], p=[0.4, 0.5, 0.1])
                    hrs = float(np.clip(rng.lognormal(0, 0.6), 0.1, 7))
                    e = np.clip(hrs, 0.25, 4) ** 0.5
                    p = 1 - (1 - self.q) ** e
                    det = (rng.random(S) < p) & z[i]
                    obs = [{"speciesCode": ("tbird0e" if s == 0 and rng.random() < 0.3 else f"tbird{s}"),
                            "howManyAtleast": int(rng.integers(1, 9)), "howManyAtmost": 9, "present": False,
                            "obsId": f"OBS{n_sub}{s}", "howManyStr": "1"} for s in np.flatnonzero(det)]
                    if rng.random() < 0.05:
                        obs.append({"speciesCode": "bird1", "howManyAtleast": 1, "present": False})
                    rec = {"projId": "EBIRD", "subId": f"S{n_sub}", "protocolId": str(proto), "locId": h["locId"],
                           "durationHrs": round(hrs, 3), "allObsReported": proto != "P20",
                           "obsDt": f"{day.isoformat()} 0{int(rng.integers(6, 9))}:{int(rng.integers(10, 59))}",
                           "obsTimeValid": True, "numObservers": int(rng.integers(1, 4)),
                           "userDisplayName": "Test Observer", "numSpecies": len(obs), "obs": obs}
                    if proto == "P22":
                        rec["effortDistanceKm"] = round(float(rng.uniform(0.2, 7)), 2)
                    self.lists[rec["subId"]] = rec
                    rows.append((h, rec))
                    if rng.random() < 0.06:                              # a shared copy of a group checklist
                        n_sub += 1
                        twin = dict(rec, subId=f"S{n_sub}", groupId=f"G{n_sub}")
                        rec["groupId"] = twin["groupId"]
                        self.lists[twin["subId"]] = twin
                        rows.append((h, twin))
            self.by_day[day] = rows
            day += dt.timedelta(days=1)
        self.calls = 0

    def transport(self, path, params):
        self.calls += 1
        hdr = {"ratelimit": '"policy";r=400,"burst";r=20'}
        if path == "/ref/taxonomy/ebird":
            return 200, self.taxa, hdr
        if path == "/ref/hotspot/US-RI":
            return 200, self.hotspots, hdr
        m = re.match(r"/product/lists/(US-RI-\d+)/(\d+)/(\d+)/(\d+)$", path)
        if m:
            day = dt.date(int(m.group(2)), int(m.group(3)), int(m.group(4)))
            out = []
            for h, rec in self.by_day.get(day, []):
                if h["subnational2Code"] != m.group(1):
                    continue
                loc = {"locId": h["locId"], "name": h["locName"], "latitude": h["lat"], "longitude": h["lng"],
                       "isHotspot": True, "locName": h["locName"], "lat": h["lat"], "lng": h["lng"],
                       "subnational2Code": h["subnational2Code"]}
                out.append({"locId": h["locId"], "subId": rec["subId"], "userDisplayName": "Test Observer",
                            "numSpecies": rec["numSpecies"], "obsDt": day.strftime("%d %b %Y"),
                            "obsTime": rec["obsDt"][-5:], "isoObsDate": rec["obsDt"], "subID": rec["subId"], "loc": loc})
            return 200, out[:200], hdr
        m = re.match(r"/product/checklist/view/(S\d+)$", path)
        if m:
            rec = self.lists.get(m.group(1))
            return (200, rec, hdr) if rec else (400, {"errors": []}, hdr)
        m = re.match(r"/data/obs/US-RI/historic/(\d+)/(\d+)/(\d+)$", path)
        if m:
            day = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            seen = {}
            for h, rec in self.by_day.get(day, []):
                for o in rec["obs"]:
                    seen.setdefault(o["speciesCode"], {"speciesCode": o["speciesCode"], "locId": h["locId"],
                                                       "locName": h["locName"], "locationPrivate": False,
                                                       "obsDt": rec["obsDt"], "howMany": 1})
            return 200, list(seen.values()), hdr
        return 404, None, hdr
