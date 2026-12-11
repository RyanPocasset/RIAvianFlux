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

# Real Rhode Island species names, families and banding codes, so the guild picker and the species search have
# something real to resolve against. Their habitat use and every count are synthetic: each species uses its listed
# AGIKS classes heavily and the rest lightly.
SPECIES = [
    ("Canada Goose", "Branta canadensis", "cangoo", "Anatidae", "CANG", ["water_fresh", "grass_field"]),
    ("Mallard", "Anas platyrhynchos", "mallar3", "Anatidae", "MALL", ["water_fresh", "emergent_marsh"]),
    ("American Black Duck", "Anas rubripes", "amebla", "Anatidae", "ABDU", ["salt_marsh", "water_salt"]),
    ("Bufflehead", "Bucephala albeola", "buffle", "Anatidae", "BUFF", ["water_salt"]),
    ("Hooded Merganser", "Lophodytes cucullatus", "hoomer", "Anatidae", "HOME", ["water_fresh", "swamp_decid"]),
    ("Common Loon", "Gavia immer", "comloo", "Gaviidae", "COLO", ["water_salt"]),
    ("Pied-billed Grebe", "Podilymbus podiceps", "pibgre", "Podicipedidae", "PBGR", ["water_fresh", "emergent_marsh"]),
    ("Double-crested Cormorant", "Nannopterum auritum", "doccor", "Phalacrocoracidae", "DCCO", ["water_salt"]),
    ("Herring Gull", "Larus argentatus", "hergul", "Laridae", "HERG", ["water_salt", "shore"]),
    ("Great Black-backed Gull", "Larus marinus", "gbbgul", "Laridae", "GBBG", ["water_salt", "shore"]),
    ("Ring-billed Gull", "Larus delawarensis", "ribgul", "Laridae", "RBGU", ["developed", "shore"]),
    ("Sanderling", "Calidris alba", "sander", "Scolopacidae", "SAND", ["shore"]),
    ("Dunlin", "Calidris alpina", "dunlin", "Scolopacidae", "DUNL", ["shore", "salt_marsh"]),
    ("American Oystercatcher", "Haematopus palliatus", "ameoys", "Haematopodidae", "AMOY", ["shore"]),
    ("Saltmarsh Willet", "Tringa semipalmata", "willet1", "Scolopacidae", "WILL", ["salt_marsh"]),
    ("Killdeer", "Charadrius vociferus", "killde", "Charadriidae", "KILL", ["grass_field", "developed_open"]),
    ("Great Blue Heron", "Ardea herodias", "grbher3", "Ardeidae", "GBHE", ["emergent_marsh", "salt_marsh"]),
    ("Great Egret", "Ardea alba", "greegr", "Ardeidae", "GREG", ["salt_marsh"]),
    ("Clapper Rail", "Rallus crepitans", "clarai11", "Rallidae", "CLRA", ["salt_marsh"]),
    ("Virginia Rail", "Rallus limicola", "virrai", "Rallidae", "VIRA", ["emergent_marsh"]),
    ("Red-tailed Hawk", "Buteo jamaicensis", "rethaw", "Accipitridae", "RTHA", ["grass_field", "developed_open"]),
    ("Bald Eagle", "Haliaeetus leucocephalus", "baleag", "Accipitridae", "BAEA", ["water_fresh"]),
    ("Northern Harrier", "Circus hudsonius", "norhar2", "Accipitridae", "NOHA", ["salt_marsh", "grass_field"]),
    ("Great Horned Owl", "Bubo virginianus", "grhowl", "Strigidae", "GHOW", ["upland_decid", "conifer_mixed"]),
    ("Wild Turkey", "Meleagris gallopavo", "wiltur", "Phasianidae", "WITU", ["upland_decid", "grass_field"]),
    ("Downy Woodpecker", "Dryobates pubescens", "dowwoo", "Picidae", "DOWO", ["upland_decid", "wetmesic_decid"]),
    ("Red-bellied Woodpecker", "Melanerpes carolinus", "rebwoo", "Picidae", "RBWO", ["upland_decid"]),
    ("Northern Flicker", "Colaptes auratus", "norfli", "Picidae", "NOFL", ["developed_open", "coastal_shrub"]),
    ("Eastern Phoebe", "Sayornis phoebe", "easpho", "Tyrannidae", "EAPH", ["wetmesic_decid"]),
    ("Tree Swallow", "Tachycineta bicolor", "treswa", "Hirundinidae", "TRES", ["emergent_marsh", "water_fresh"]),
    ("Blue Jay", "Cyanocitta cristata", "blujay", "Corvidae", "BLJA", ["upland_decid", "conifer_mixed"]),
    ("Black-capped Chickadee", "Poecile atricapillus", "bkcchi", "Paridae", "BCCH", ["upland_decid", "conifer_mixed"]),
    ("Carolina Wren", "Thryothorus ludovicianus", "carwre", "Troglodytidae", "CARW", ["coastal_shrub", "developed_open"]),
    ("Golden-crowned Kinglet", "Regulus satrapa", "gockin", "Regulidae", "GCKI", ["conifer_mixed", "awc_swamp"]),
    ("Hermit Thrush", "Catharus guttatus", "herthr", "Turdidae", "HETH", ["wetmesic_decid", "upland_shrub"]),
    ("Northern Mockingbird", "Mimus polyglottos", "normoc", "Mimidae", "NOMO", ["developed_open", "coastal_shrub"]),
    ("Yellow-rumped Warbler", "Setophaga coronata", "yerwar", "Parulidae", "YRWA", ["coastal_shrub"]),
    ("Pine Warbler", "Setophaga pinus", "pinwar", "Parulidae", "PIWA", ["dry_outwash"]),
    ("Saltmarsh Sparrow", "Ammospiza caudacuta", "sstspa", "Passerellidae", "SALS", ["salt_marsh"]),
    ("Savannah Sparrow", "Passerculus sandwichensis", "savspa", "Passerellidae", "SAVS", ["grass_field", "shore"]),
    ("Song Sparrow", "Melospiza melodia", "sonspa", "Passerellidae", "SOSP", ["upland_shrub", "shrub_swamp"]),
    ("Dark-eyed Junco", "Junco hyemalis", "daejun", "Passerellidae", "DEJU", ["upland_decid", "upland_shrub"]),
    ("Red-winged Blackbird", "Agelaius phoeniceus", "rewbla", "Icteridae", "RWBL", ["emergent_marsh"]),
    ("Northern Cardinal", "Cardinalis cardinalis", "norcar", "Cardinalidae", "NOCA", ["upland_shrub", "developed_open"]),
    ("American Goldfinch", "Spinus tristis", "amegfi", "Fringillidae", "AMGO", ["grass_field", "upland_shrub"]),
]
ISSF = ("Saltmarsh Willet (Atlantic)", "Tringa semipalmata semipalmata", "wilwil1", "willet1")  # rolls up
SPUH = ("duck sp.", "Anatinae sp.", "duck")                                            # dropped


class FakeEbird:
    def __init__(self, start: dt.date, end: dt.date, n_hotspots=70, seed=3, n_personal=45):
        rng = np.random.default_rng(seed)
        grid = json.loads((ROOT / "static" / "grid.json").read_text())
        dens = np.asarray(grid["dens"], float) / 100
        # hotspots lean coastal, as real ones do: a cell's chance rises with the salt water, marsh and shore in
        # its 500 m circle, so the stratified sampling and the area weights have something to correct
        salt = dens[:, [grid["classes"].index(k) for k in ("water_salt", "salt_marsh", "shore")]].sum(1)
        pr = (1 + 12 * salt) / (1 + 12 * salt).sum()
        idx = rng.choice(len(dens), n_hotspots, replace=False, p=pr)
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
        # eBird personal locations, mostly in wooded country: three within 200 m of a hotspot (left to it), and
        # pins 3 and 4 145 m apart (one yard under two pins: one site). Names stand in for private places.
        forest = dens[:, [grid["classes"].index(k) for k in ("upland_decid", "conifer_mixed", "dry_outwash",
                                                             "wetmesic_decid", "swamp_decid")]].sum(1)
        pidx = rng.choice(len(dens), n_personal, replace=False, p=(0.05 + forest) / (0.05 + forest).sum())
        px = grid["x0"] + (np.asarray(grid["col"])[pidx] + 0.5) * grid["cell"]
        py = grid["y1"] - (np.asarray(grid["row"])[pidx] + 0.5) * grid["cell"]
        plon = np.degrees(px / 6378137.0)
        plat = np.degrees(2 * np.arctan(np.exp(py / 6378137.0)) - math.pi / 2)
        pdens = dens[pidx].copy()
        for i in range(3):
            plat[i], plon[i], pdens[i] = self.hotspots[i]["lat"] + 0.0018, self.hotspots[i]["lng"], dens[idx[i]]
        plat[4], plon[4], pdens[4] = plat[3] + 0.0013, plon[3], pdens[3]
        self.personal = [{"locId": f"L{900000 + i}", "locName": f"Private Yard {i}", "personal": True,
                          "subnational2Code": COUNTIES[i % 5], "lat": round(float(plat[i]), 6),
                          "lng": round(float(plon[i]), 6)} for i in range(n_personal)]
        self.H = np.vstack([dens[idx], pdens])
        K = self.H.shape[1]
        keys = [c["key"] for c in json.loads((ROOT / "static" / "habitat_classes.json").read_text())["classes"]]
        self.taxa = []
        S = len(SPECIES)
        self.codes = [sp[2] for sp in SPECIES]
        self.theta = np.zeros((K, S))
        for s, (com, sci, code, fam, band, pref) in enumerate(SPECIES):
            ks = [keys.index(k) for k in pref]
            self.theta[:, s] = rng.uniform(0, 0.08, K)
            self.theta[ks, s] = rng.uniform(0.4, 0.9, len(ks))
            self.taxa.append({"sciName": sci, "comName": com, "speciesCode": code, "category": "species",
                              "taxonOrder": 1000.0 + s, "familySciName": fam, "familyComName": fam,
                              "order": "Testiformes", "bandingCodes": [band]})
        self.issf_of = self.codes.index(ISSF[3])
        self.taxa.append({"sciName": ISSF[1], "comName": ISSF[0], "speciesCode": ISSF[2], "category": "issf",
                          "taxonOrder": 1000.0 + self.issf_of + 0.5, "reportAs": ISSF[3], "bandingCodes": []})
        self.taxa.append({"sciName": SPUH[1], "comName": SPUH[0], "speciesCode": SPUH[2], "category": "spuh",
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
            for i, h in enumerate(self.hotspots + self.personal):
                rate = 0.3 if h.get("personal") else (0.6 if i % 3 else 1.8)
                for _ in range(int(rng.poisson(rate))):
                    n_sub += 1
                    proto = rng.choice(["P21", "P22", "P20"], p=[0.4, 0.5, 0.1])
                    hrs = float(np.clip(rng.lognormal(0, 0.6), 0.1, 7))
                    e = np.clip(hrs, 0.25, 4) ** 0.5
                    p = 1 - (1 - self.q) ** e
                    det = (rng.random(S) < p) & z[i]
                    obs = [{"speciesCode": (ISSF[2] if s == self.issf_of and rng.random() < 0.3 else self.codes[s]),
                            "howManyAtleast": int(rng.integers(1, 9)), "howManyAtmost": 9, "present": False,
                            "obsId": f"OBS{n_sub}{s}", "howManyStr": "1"} for s in np.flatnonzero(det)]
                    if rng.random() < 0.05:
                        obs.append({"speciesCode": SPUH[2], "howManyAtleast": 1, "present": False})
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
                       "isHotspot": not h.get("personal"), "locName": h["locName"], "lat": h["lat"], "lng": h["lng"],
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
                                                       "locName": h["locName"], "locationPrivate": bool(h.get("personal")),
                                                       "obsDt": rec["obsDt"], "howMany": 1})
            return 200, list(seen.values()), hdr
        return 404, None, hdr
