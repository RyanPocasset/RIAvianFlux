"""Habitat strata for a balanced sample.

Each site belongs to the AGIKS habitat stratum (common.STRATA) with the most area in its 500 m circle. Each
stratum's target share of a week's sites is its share of Rhode Island's area: the share of the prediction grid
whose 500 m circles are mostly that stratum. Strata below target recruit hotspots with fewer all-time checklists,
eBird personal locations, and sites with a single eligible checklist that week; the fetch fills the stratum
furthest below target first, and the model weights each week's sites so every stratum counts in proportion to its
area (post-stratification), whatever the sample's mix.
"""
from __future__ import annotations

import numpy as np

from common import CLASS_KEYS, SITE_RADIUS_M, STATIC, STRATA, read_json

KEYS = [s["key"] for s in STRATA]
NS = len(STRATA)
MIN_PER_STRATUM = 3       # every stratum's target is at least this many sites
RELAXED_ALL_TIME = 5      # all-time checklists that qualify a hotspot in a stratum below target (else 20)
WEIGHT_CAP = 4.0          # no site weighs more than 4x the mean (my pick): bounds the variance weights add
MIN_COVER = 0.5           # share of a hotspot's 500 m circle the habitat layer must cover to be placed in a stratum


def class_to_stratum(classes) -> np.ndarray:
    """(len(classes), NS) 0/1 matrix mapping AGIKS classes to strata."""
    classes = list(classes)
    M = np.zeros((len(classes), NS))
    for u, s in enumerate(STRATA):
        for m in s["members"]:
            if m in classes:
                M[classes.index(m), u] = 1.0
    return M


def dominant(H, classes=CLASS_KEYS) -> np.ndarray:
    """Dominant stratum index for each row of class densities H (n, len(classes))."""
    return (np.asarray(H, float) @ class_to_stratum(classes)).argmax(1)


_SHARES = None


def area_shares() -> np.ndarray:
    """Share of the prediction grid's area whose 500 m circle is mostly each stratum (sums to 1)."""
    global _SHARES
    if _SHARES is None:
        g = read_json(STATIC / "grid.json")
        dom = dominant(g["dens"], g["classes"])
        A = np.asarray(g["area_km2"], float)
        _SHARES = np.array([A[dom == u].sum() for u in range(NS)]) / A.sum()
    return _SHARES


def hotspot_strata(hotspots: dict) -> dict:
    """{locId: stratum index, or None where the habitat layer covers under half the 500 m circle}. Takes any
    {id: {"lat", "lng"}} (hotspots or personal-location sites)."""
    import habitat
    locs = [loc for loc, h in hotspots.items() if h.get("lat") is not None and h.get("lng") is not None]
    if not locs:
        return {}
    H, cov = habitat.densities_lonlat([hotspots[x]["lng"] for x in locs], [hotspots[x]["lat"] for x in locs],
                                      SITE_RADIUS_M)
    dom = dominant(H)
    return {loc: (int(u) if c >= MIN_COVER else None) for loc, u, c in zip(locs, dom, cov)}


def targets(n_total: int) -> np.ndarray:
    """Sites each stratum should have out of n_total: its area share, and at least MIN_PER_STRATUM."""
    return np.maximum(MIN_PER_STRATUM, area_shares() * n_total)


def short_of_target(counts, n_total: int) -> set:
    """Strata with fewer sites than their target."""
    t = targets(n_total)
    return {u for u in range(NS) if counts[u] < t[u]}


def site_weights(strata_idx) -> np.ndarray:
    """Post-stratification weights, mean 1: a site's stratum area share over that stratum's share of the sites.
    Area shares are renormalised over the strata that have sites; weights are capped at WEIGHT_CAP times the mean."""
    s = np.asarray(strata_idx, int)
    n = len(s)
    if n == 0:
        return np.zeros(0)
    shares = area_shares()
    present = np.unique(s)
    a = shares[present] / shares[present].sum()
    w = np.zeros(n)
    for u, au in zip(present, a):
        k = s == u
        w[k] = au / (k.sum() / n)
    for _ in range(50):                       # cap, rescale to mean 1, repeat until nothing exceeds the cap
        w = w / w.mean()
        if w.max() <= WEIGHT_CAP + 1e-9:
            break
        w = np.minimum(w, WEIGHT_CAP)
    return w


def balance(strata_idx, weights, personal=None, single=None) -> list:
    """Per stratum: area share, sites (of them personal-location sites and sites with one visit) and the weight
    its sites carry (for the page's sample-balance table). Counts only."""
    s = np.asarray(strata_idx, int)
    w = np.asarray(weights, float)
    pers = np.zeros(len(s), bool) if personal is None else np.asarray(personal, bool)
    one = np.zeros(len(s), bool) if single is None else np.asarray(single, bool)
    sh = area_shares()
    out = []
    for u, st in enumerate(STRATA):
        k = s == u
        out.append({"key": st["key"], "label": st["short"], "color": st["color"], "area": round(float(sh[u]), 4),
                    "sites": int(k.sum()), "personal": int((k & pers).sum()), "one_visit": int((k & one).sum()),
                    "weight": round(float(w[k].mean()), 2) if k.any() else None})
    return out
