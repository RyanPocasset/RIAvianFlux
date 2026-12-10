"""AGIKS habitat densities around points, from the 30 m class-fraction stack in static/habitat30.npz.

The stack holds, for every 30 m cell of the C-CAP grid (EPSG:5070), the share of each AGIKS class among the
cell's classified pixels (x250) and the share of the cell that is classified at all (x250). A point's habitat
density for class k is the class-k area within the radius divided by the classified area within it.
"""
from __future__ import annotations

import json
import math

import numpy as np

from common import CLASS_KEYS, GRID_CELL_MERC, GRID_LAND_BUFFER_M, GRID_MIN_COVERAGE, K, SITE_RADIUS_M, STATIC

_STACK = None


def load_stack(path=None):
    """Returns dict(frac=(K,H,W) uint8, valid=(H,W) uint8, land=(H,W) uint8, x0, y0, res, crs)."""
    global _STACK
    if _STACK is not None and path is None:
        return _STACK
    z = np.load(path or STATIC / "habitat30.npz")
    meta = json.loads(str(z["meta"]))
    if meta["classes"] != CLASS_KEYS:
        raise SystemExit("static/habitat30.npz was built with a different class list; rebuild the habitat layer")
    st = dict(frac=z["frac"], valid=z["valid"], land=z["land"], **meta)
    if path is None:
        _STACK = st
    return st


_TF = {}


def transformer(src, dst):
    from pyproj import Transformer
    key = (src, dst)
    if key not in _TF:
        _TF[key] = Transformer.from_crs(src, dst, always_xy=True)
    return _TF[key]


def lonlat_to_stack(lon, lat, st):
    x, y = transformer("EPSG:4326", st["crs"]).transform(np.asarray(lon, float), np.asarray(lat, float))
    return np.asarray(x), np.asarray(y)


def _disc(radius_m, res):
    R = int(math.ceil(radius_m / res))
    dr, dc = np.mgrid[-R:R + 1, -R:R + 1]
    keep = (dr * res) ** 2 + (dc * res) ** 2 <= radius_m ** 2
    return dr[keep].astype(np.int32), dc[keep].astype(np.int32)


def densities_xy(x, y, radius_m=SITE_RADIUS_M, st=None, chunk=2000):
    """Habitat densities (n, K) and coverage (n,) for points in the stack's CRS."""
    st = st or load_stack()
    x = np.atleast_1d(np.asarray(x, float))
    y = np.atleast_1d(np.asarray(y, float))
    res = st["res"]
    H, W = st["valid"].shape
    dr, dc = _disc(radius_m, res)
    out = np.zeros((len(x), K), float)
    cov = np.zeros(len(x), float)
    frac, valid = st["frac"], st["valid"]
    for a in range(0, len(x), chunk):
        b = min(a + chunk, len(x))
        c0 = np.floor((x[a:b] - st["x0"]) / res).astype(np.int64)
        r0 = np.floor((st["y0"] - y[a:b]) / res).astype(np.int64)
        rr = r0[:, None] + dr[None, :]
        cc = c0[:, None] + dc[None, :]
        inside = (rr >= 0) & (rr < H) & (cc >= 0) & (cc < W)
        rr = np.clip(rr, 0, H - 1)
        cc = np.clip(cc, 0, W - 1)
        v = valid[rr, cc].astype(float) * inside              # (m, nd) 0..250
        tot = v.sum(1)
        cov[a:b] = tot / (250.0 * len(dr))
        f = frac[:, rr, cc].astype(float)                     # (K, m, nd) 0..250
        num = (f * v[None]).sum(2)                            # (K, m)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[a:b] = np.where(tot[None] > 0, num / (250.0 * tot[None]), 0.0).T
    return out, cov


def densities_lonlat(lon, lat, radius_m=SITE_RADIUS_M):
    st = load_stack()
    x, y = lonlat_to_stack(lon, lat, st)
    return densities_xy(x, y, radius_m, st)


def build_grid(st=None, radius_m=SITE_RADIUS_M, cell=GRID_CELL_MERC):
    """Statewide prediction grid in Web Mercator: habitat densities within radius_m of each cell centre, for
    cells on Rhode Island land or within GRID_LAND_BUFFER_M of it whose buffer the habitat layer covers."""
    from scipy import ndimage
    st = st or load_stack()
    H, W = st["valid"].shape
    res = st["res"]
    # land (RIGIS state boundary) grown by the buffer, on the 30 m grid
    land = st["land"] > 0
    grow = int(round(GRID_LAND_BUFFER_M / res))
    dist = ndimage.distance_transform_edt(~land)
    near_land = dist <= grow
    # stack extent in mercator
    xs = st["x0"] + res * np.array([0, W, 0, W])
    ys = st["y0"] - res * np.array([0, 0, H, H])
    mx, my = transformer(st["crs"], "EPSG:3857").transform(xs, ys)
    x0 = math.floor(min(mx) / cell) * cell
    x1 = math.ceil(max(mx) / cell) * cell
    y0 = math.floor(min(my) / cell) * cell
    y1 = math.ceil(max(my) / cell) * cell
    cols = int(round((x1 - x0) / cell))
    rows = int(round((y1 - y0) / cell))
    cc, rr = np.meshgrid(np.arange(cols), np.arange(rows))
    cx = x0 + (cc.ravel() + 0.5) * cell
    cy = y1 - (rr.ravel() + 0.5) * cell                      # row 0 at the top
    ax, ay = transformer("EPSG:3857", st["crs"]).transform(cx, cy)
    ci = np.floor((ax - st["x0"]) / res).astype(int)
    ri = np.floor((st["y0"] - ay) / res).astype(int)
    ok = (ci >= 0) & (ci < W) & (ri >= 0) & (ri < H)
    ok[ok] = near_land[ri[ok], ci[ok]]
    idx = np.flatnonzero(ok)
    dens, cov = densities_xy(ax[idx], ay[idx], radius_m, st)
    keep = cov >= GRID_MIN_COVERAGE
    idx, dens, cov = idx[keep], dens[keep], cov[keep]
    lat = np.degrees(2 * np.arctan(np.exp(cy[idx] / 6378137.0)) - np.pi / 2)
    ground_km2 = (cell * np.cos(np.radians(lat)) / 1000.0) ** 2   # each cell's area on the ground
    return {
        "crs": "EPSG:3857", "cell": cell, "x0": x0, "y1": y1, "cols": cols, "rows": rows,
        "radius_m": radius_m, "classes": CLASS_KEYS,
        "col": (idx % cols).tolist(), "row": (idx // cols).tolist(),
        "dens": np.round(dens * 100).astype(int).tolist(),       # percent, rows = cells
        "area_km2": np.round(ground_km2, 4).tolist(),
        "coverage": np.round(cov, 3).tolist(),
    }
