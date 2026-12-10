"""Build the statewide AGIKS bird-habitat layer (static/) from public statewide sources.

Sources (downloaded with --download):
  NOAA C-CAP high-resolution land cover, Rhode Island 2016 (1 m)
  RIGIS National Wetlands Inventory 2014, Soils 2025 (drainage class), State Boundary 1997, Counties 1997

Usage:
  python pipeline/build_habitat.py --src .cache/habitat_src --download     # fetch sources (about 450 MB)
  python pipeline/build_habitat.py --src .cache/habitat_src --out static    # build

Writes to --out:
  habitat30.npz        30 m class fractions, classified share and land mask (EPSG:5070, C-CAP grid)
  habitat_classes.json legend with rules, colours and mapped areas
  habitat_map.png/.json display raster in Web Mercator and its bounds
  grid.json            statewide prediction grid with habitat densities (see habitat.build_grid)
  outlines.json        county outlines for the map
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import re
import sys
import time

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import CLASS_KEYS, HABITAT_CLASSES, K, log, write_json  # noqa: E402

CCAP_URL = ("https://chs.coast.noaa.gov/htdata/raster1/landcover/bulkdownload/hires/ri/"
            "ri_final_ccap_hr_land_cover_20201020.tif")
CCAP_FILE = "ri_final_ccap_hr_land_cover_20201020.tif"
CCAP_BYTES = 299279256
RIGIS = "https://services2.arcgis.com/S8zZg9pg23JUEexQ/arcgis/rest/services"
LAYERS = {
    "soils": ("SOIL_Soils22_spf", "OBJECTID,MUKEY,MUSYM,MUNAME,DRAINAGE,HYDRIC,PARENT_M"),
    "nwi": ("BIO_NWI_Wetlands_2014_spf", "OBJECTID,ATTRIBUTE,WETLAND_TY"),
    "counties": ("Counties_", "OBJECTID,COUNTY,LAND"),
    "state": ("BND_State_1997_spf", "OBJECTID,LAND"),
}

# NWI groups (Cowardin system / subsystem / class)
NWI_SALT_SUBTIDAL, NWI_SALT_SHORE, NWI_SALT_MARSH, NWI_SALT_SHRUB = 1, 2, 3, 4
NWI_FRESH_WATER, NWI_FRESH_EM, NWI_PSS, NWI_PFO_DECID, NWI_PFO_CONIFER = 5, 6, 7, 8, 9
N_NWI = 10
# Soil drainage groups (RIGIS Soils 2025 DRAINAGE)
DRAIN = {"ED": 1, "SED": 1, "ED and WD": 1, "WD-ED": 1,          # dry outwash
         "WD": 2, "MWD": 2, "WD to MWD": 2,                      # mesic
         "PD": 3, "PD and VPD": 3, "VPD": 3,                     # hydric
         "SUBAQUIC": 4}                                          # subaqueous; VARIABLE and blanks stay 0
N_DRAIN = 5
N_CTX = 32       # 5 context bits from the 30 m layers
BLOCK = 3000     # 1 m pixels per processing window (a multiple of 10 and 30)


def nwi_group(attr: str) -> int:
    a = (attr or "").strip().upper()
    if not a:
        return 0
    s = a[0]
    if s in "EM":
        sub, cls = a[1:2], a[2:4]
        if sub == "1":
            return NWI_SALT_SUBTIDAL
        if cls == "EM":
            return NWI_SALT_MARSH
        if cls in ("SS", "FO"):
            return NWI_SALT_SHRUB
        return NWI_SALT_SHORE
    if s in "LR":
        return NWI_FRESH_EM if a[2:4] == "EM" else NWI_FRESH_WATER
    if s == "P":
        cls = a[1:3]
        if cls == "EM":
            return NWI_FRESH_EM
        if cls == "SS":
            return NWI_PSS
        if cls == "FO":
            m = re.match(r"PFO(\d)", a)
            return NWI_PFO_CONIFER if m and m.group(1) in "247" else NWI_PFO_DECID
        return NWI_FRESH_WATER
    return 0


def classify(c, ng, dg, ctx):
    """AGIKS class index (1..K, 0 = unclassified) for C-CAP code c, NWI group ng, drainage group dg and the
    context bits ctx: 1 = within 300 m of salt water, 2 = within 500 m, 4 = within 1000 m,
    8 = within 150 m of a beach (C-CAP unconsolidated shore), 16 = on land (RIGIS state boundary)."""
    I = {k: i + 1 for i, k in enumerate(CLASS_KEYS)}
    c, ng, dg, ctx = (np.asarray(v) for v in (c, ng, dg, ctx))
    s300, s500, s1k = (ctx & 1) > 0, (ctx & 2) > 0, (ctx & 4) > 0
    beach150, land = (ctx & 8) > 0, (ctx & 16) > 0
    out = np.zeros(np.broadcast(c, ng, dg, ctx).shape, np.uint8)
    wet_nwi = np.isin(ng, (NWI_FRESH_EM, NWI_PSS, NWI_PFO_DECID))
    forest = np.where(c == 9, I["upland_decid"], I["conifer_mixed"])
    forest = np.where(dg == 1, I["dry_outwash"], forest)
    forest = np.where(dg == 3, I["wetmesic_decid"], forest)
    forest = np.where(wet_nwi, I["swamp_decid"], forest)
    forest = np.where(ng == NWI_PFO_CONIFER, I["awc_swamp"], forest)
    shrub = np.where(s1k, I["coastal_shrub"], I["upland_shrub"])
    shrub = np.where(np.isin(ng, (NWI_FRESH_EM, NWI_PSS, NWI_PFO_DECID, NWI_PFO_CONIFER)), I["shrub_swamp"], shrub)
    salt_ng = np.isin(ng, (NWI_SALT_SUBTIDAL, NWI_SALT_SHORE, NWI_SALT_MARSH, NWI_SALT_SHRUB))
    rules = [
        (c == 2, I["developed"]),
        (c == 5, I["developed_open"]),
        ((c == 6) | (c == 7), I["grass_field"]),
        (c == 8, np.where(beach150 & s500, I["shore"], I["grass_field"])),
        ((c == 9) | (c == 10) | (c == 11), forest),
        (c == 12, shrub),
        (c == 13, np.where(ng == NWI_PFO_CONIFER, I["awc_swamp"], I["swamp_decid"])),
        (c == 14, I["shrub_swamp"]),
        (c == 15, np.where(ng == NWI_SALT_MARSH, I["salt_marsh"], I["emergent_marsh"])),
        (c == 16, I["swamp_decid"]),
        (c == 17, I["coastal_shrub"]),
        (c == 18, I["salt_marsh"]),
        (c == 19, np.where(s1k, I["shore"], I["water_fresh"])),
        (c == 20, np.where(s300, I["shore"], I["developed"])),
        (c == 21, np.where(salt_ng | ~land, I["water_salt"], I["water_fresh"])),
        (c == 22, I["water_fresh"]),
        (c == 23, I["water_salt"]),
    ]
    for mask, val in rules:
        out = np.where(mask, val, out).astype(np.uint8)
    return out


def build_lut():
    c, ng, dg, ctx = np.meshgrid(np.arange(24), np.arange(N_NWI), np.arange(N_DRAIN), np.arange(N_CTX), indexing="ij")
    return classify(c, ng, dg, ctx).ravel()       # index = ((c*N_NWI + ng)*N_DRAIN + dg)*N_CTX + ctx


# ------------------------------------------------------------------------------------------- download
def download(src: pathlib.Path):
    import requests
    src.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = "PPLT-AGIKS habitat build (pocassetlandtrust.org)"
    for key, (svc, fields) in LAYERS.items():
        out = src / f"{key}.geojson"
        if out.exists() and out.stat().st_size > 1000:
            continue
        feats, off = [], 0
        while True:
            for attempt in range(6):
                try:
                    r = s.get(f"{RIGIS}/{svc}/FeatureServer/0/query", timeout=180, params={
                        "where": "1=1", "outFields": fields, "outSR": 4326, "f": "geojson", "resultOffset": off,
                        "resultRecordCount": 2000, "orderByFields": "OBJECTID", "geometryPrecision": 7})
                    r.raise_for_status()
                    d = r.json()
                    break
                except Exception as e:  # noqa: BLE001
                    log(f"{key}: retry at {off}: {e}")
                    time.sleep(5 * (attempt + 1))
            else:
                raise SystemExit(f"{key}: download failed at offset {off}")
            fs = d.get("features", [])
            feats += fs
            off += len(fs)
            if len(fs) < 2000:
                break
        json.dump({"type": "FeatureCollection", "features": feats}, open(out, "w"))
        log(f"{key}: {len(feats)} features")
    tif = src / CCAP_FILE
    if not (tif.exists() and tif.stat().st_size == CCAP_BYTES):
        with s.get(CCAP_URL, stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(tif, "wb") as f:
                for chunk in r.iter_content(1 << 22):
                    f.write(chunk)
    log("sources ready")


# ------------------------------------------------------------------------------------------- build
def load_shapes(path, crs, value_fn):
    from shapely.geometry import shape
    import shapely
    from habitat import transformer
    tf = transformer("EPSG:4326", crs)
    out = []
    for f in json.load(open(path))["features"]:
        if not f.get("geometry"):
            continue
        v = value_fn(f["properties"])
        if v is None:
            continue
        g = shapely.transform(shape(f["geometry"]), lambda xy: np.column_stack(tf.transform(xy[:, 0], xy[:, 1])))
        if not g.is_valid:
            g = g.buffer(0)
        if not g.is_empty:
            out.append((g, v))
    return out


def rasterize(shapes, shape, transform):
    from rasterio import features
    if not shapes:
        return np.zeros(shape, np.uint8)
    return features.rasterize(shapes, out_shape=shape, transform=transform, fill=0, dtype="uint8")


def read_block(ds, r0, c0):
    from rasterio.windows import Window
    h = min(BLOCK, ds.height - r0)
    w = min(BLOCK, ds.width - c0)
    a = ds.read(1, window=Window(c0, r0, w, h))
    if a.shape != (BLOCK, BLOCK):
        a = np.pad(a, ((0, BLOCK - a.shape[0]), (0, BLOCK - a.shape[1])))
    return a


def build(src: pathlib.Path, out: pathlib.Path):
    import rasterio
    from affine import Affine
    from scipy import ndimage
    t0 = time.time()
    ds = rasterio.open(src / CCAP_FILE)
    crs = ds.crs.to_string()
    x0, y0 = ds.transform.c, ds.transform.f
    W1, H1 = ds.width, ds.height
    W10, H10 = math.ceil(W1 / 10), math.ceil(H1 / 10)
    W30, H30 = math.ceil(W1 / 30), math.ceil(H1 / 30)
    T10 = Affine(10, 0, x0, 0, -10, y0)
    T30 = Affine(30, 0, x0, 0, -30, y0)
    log(f"C-CAP {W1}x{H1} px, {crs}; 30 m grid {W30}x{H30}")

    nwi = load_shapes(src / "nwi.geojson", crs, lambda p: nwi_group(p.get("ATTRIBUTE")) or None)
    soils = load_shapes(src / "soils.geojson", crs, lambda p: DRAIN.get((p.get("DRAINAGE") or "").strip()))
    land_shapes = load_shapes(src / "state.geojson", crs, lambda p: 1 if p.get("LAND") == "Y" else None)
    county_names = sorted({f["properties"]["COUNTY"] for f in json.load(open(src / "counties.geojson"))["features"]})
    county_shapes = load_shapes(src / "counties.geojson", crs,
                                lambda p: county_names.index(p["COUNTY"]) + 1 if p.get("LAND") == "Y" else None)
    log(f"vectors: NWI {len(nwi)}, soils {len(soils)}, land {len(land_shapes)}, counties {len(county_shapes)} "
        f"({time.time() - t0:.0f} s)")
    nwi10 = rasterize(nwi, (H10, W10), T10)
    drain10 = rasterize(soils, (H10, W10), T10)
    nwi30 = rasterize(nwi, (H30, W30), T30)
    land30 = rasterize(land_shapes, (H30, W30), T30)
    county30 = rasterize(county_shapes, (H30, W30), T30)
    log(f"rasterized ({time.time() - t0:.0f} s)")

    nb = BLOCK // 30
    cell = ((np.arange(BLOCK) // 30)[:, None] * nb + (np.arange(BLOCK) // 30)[None, :]).astype(np.int32).ravel()
    rows = range(0, H1, BLOCK)
    cols = range(0, W1, BLOCK)

    # Pass 1: C-CAP code counts per 30 m cell (all 24 codes)
    code30 = np.zeros((24, H30, W30), np.uint16)
    for r0 in rows:
        for c0 in cols:
            a = read_block(ds, r0, c0)
            if not a.any():
                continue
            n = np.bincount(cell * 24 + a.ravel().astype(np.int32), minlength=nb * nb * 24).reshape(nb, nb, 24)
            R0, C0 = r0 // 30, c0 // 30
            h, w = min(nb, H30 - R0), min(nb, W30 - C0)
            code30[:, R0:R0 + h, C0:C0 + w] = np.moveaxis(n[:h, :w], 2, 0)
    log(f"pass 1 done ({time.time() - t0:.0f} s)")

    # Salt water, beaches and the 30 m context bits
    salt_nwi = np.isin(nwi30, (NWI_SALT_SUBTIDAL, NWI_SALT_SHORE, NWI_SALT_MARSH))
    salt = (((code30[21] >= 90) & (salt_nwi | (land30 == 0))) | (code30[23] >= 90) | (code30[18] >= 90) | salt_nwi)
    beach = code30[19] >= 30
    d_salt = ndimage.distance_transform_edt(~salt) * 30.0
    d_beach = ndimage.distance_transform_edt(~beach) * 30.0
    ctx30 = ((d_salt <= 300) * 1 + (d_salt <= 500) * 2 + (d_salt <= 1000) * 4 + (d_beach <= 150) * 8
             + (land30 > 0) * 16).astype(np.int32)
    del d_salt, d_beach

    # Pass 2: AGIKS class per 1 m pixel through the lookup table, counted per 30 m cell
    lut = build_lut()
    counts = np.zeros((K + 1, H30, W30), np.uint16)
    stride_c = N_NWI * N_DRAIN * N_CTX
    for r0 in rows:
        for c0 in cols:
            a = read_block(ds, r0, c0)
            if not a.any():
                continue
            R10, C10, R30, C30 = r0 // 10, c0 // 10, r0 // 30, c0 // 30
            n10 = BLOCK // 10
            ng = np.zeros((n10, n10), np.int32)
            dg = np.zeros((n10, n10), np.int32)
            h10, w10 = min(n10, H10 - R10), min(n10, W10 - C10)
            ng[:h10, :w10] = nwi10[R10:R10 + h10, C10:C10 + w10]
            dg[:h10, :w10] = drain10[R10:R10 + h10, C10:C10 + w10]
            cx = np.zeros((nb, nb), np.int32)
            h30, w30 = min(nb, H30 - R30), min(nb, W30 - C30)
            cx[:h30, :w30] = ctx30[R30:R30 + h30, C30:C30 + w30]
            cx10 = np.repeat(np.repeat(cx, 3, 0), 3, 1)
            key10 = (ng * N_DRAIN + dg) * N_CTX + cx10
            key = a.astype(np.int32) * stride_c + np.repeat(np.repeat(key10, 10, 0), 10, 1)
            cls = lut[key].ravel().astype(np.int32)
            n = np.bincount(cell * (K + 1) + cls, minlength=nb * nb * (K + 1)).reshape(nb, nb, K + 1)
            counts[:, R30:R30 + h30, C30:C30 + w30] = np.moveaxis(n[:h30, :w30], 2, 0)
    log(f"pass 2 done ({time.time() - t0:.0f} s)")
    ds.close()

    classified = counts[1:].sum(0).astype(np.int32)                 # classified 1 m pixels per cell (0..900)
    with np.errstate(invalid="ignore", divide="ignore"):
        frac = np.where(classified > 0, np.round(counts[1:] * 250.0 / np.maximum(classified, 1)), 0).astype(np.uint8)
    valid = np.round(classified * 250.0 / 900.0).astype(np.uint8)
    meta = {"crs": crs, "x0": x0, "y0": y0, "res": 30.0, "classes": CLASS_KEYS,
            "source": "C-CAP 2016 1 m (NOAA), NWI 2014 and Soils 2025 (RIGIS)", "built": time.strftime("%Y-%m-%d")}
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / "habitat30.npz", frac=frac, valid=valid, land=land30, meta=json.dumps(meta))
    log(f"habitat30.npz {(out / 'habitat30.npz').stat().st_size / 1e6:.1f} MB")

    # Areas (ha) by class, statewide on land and in the C-CAP extent, and by county (land)
    area_all = counts[1:].reshape(K, -1).sum(1) / 1e4
    on_land = land30.ravel() > 0
    area_land = counts[1:].reshape(K, -1)[:, on_land].sum(1) / 1e4
    by_county = {}
    for i, name in enumerate(county_names, start=1):
        m = county30.ravel() == i
        by_county[name.title()] = [round(float(v), 1) for v in counts[1:].reshape(K, -1)[:, m].sum(1) / 1e4]
    legend = []
    for i, c in enumerate(HABITAT_CLASSES):
        legend.append({**c, "index": i + 1, "area_ha": round(float(area_all[i]), 1),
                       "area_land_ha": round(float(area_land[i]), 1)})
    write_json(out / "habitat_classes.json", {"classes": legend, "by_county_ha": by_county, "meta": meta}, compact=False)

    # Display raster in Web Mercator (majority class where at least half the 30 m cell is classified)
    from rasterio.warp import calculate_default_transform, reproject, Resampling
    from PIL import Image
    major = np.where(classified >= 450, np.argmax(counts[1:], axis=0) + 1, 0).astype(np.uint8)
    bounds = (x0, y0 - 30 * H30, x0 + 30 * W30, y0)
    dst_t, dw, dh = calculate_default_transform(crs, "EPSG:3857", W30, H30, *bounds, resolution=45)
    disp = np.zeros((dh, dw), np.uint8)
    reproject(major, disp, src_transform=T30, src_crs=crs, dst_transform=dst_t, dst_crs="EPSG:3857",
              resampling=Resampling.nearest, src_nodata=0, dst_nodata=0)
    rows_any = np.flatnonzero(disp.any(1))
    cols_any = np.flatnonzero(disp.any(0))
    disp = disp[rows_any[0]:rows_any[-1] + 1, cols_any[0]:cols_any[-1] + 1]
    mx0 = dst_t.c + cols_any[0] * dst_t.a
    my1 = dst_t.f + rows_any[0] * dst_t.e
    mx1 = mx0 + disp.shape[1] * dst_t.a
    my0 = my1 + disp.shape[0] * dst_t.e
    pal = [0, 0, 0]
    for c in HABITAT_CLASSES:
        pal += [int(c["color"][i:i + 2], 16) for i in (1, 3, 5)]
    img = Image.frombytes("P", (disp.shape[1], disp.shape[0]), np.ascontiguousarray(disp).tobytes())
    img.putpalette(pal + [0] * (768 - len(pal)))
    img.save(out / "habitat_map.png", optimize=True, transparency=0)
    from habitat import transformer
    lon, lat = transformer("EPSG:3857", "EPSG:4326").transform([mx0, mx1], [my0, my1])
    write_json(out / "habitat_map.json", {"south": lat[0], "west": lon[0], "north": lat[1], "east": lon[1],
                                         "width": int(disp.shape[1]), "height": int(disp.shape[0])}, compact=False)
    log(f"habitat_map.png {disp.shape[1]}x{disp.shape[0]} ({(out / 'habitat_map.png').stat().st_size / 1e6:.1f} MB)")

    # County outlines (simplified) for the map
    import shapely
    from shapely.geometry import mapping
    tf_back = transformer(crs, "EPSG:4326")
    feats = []
    for i, name in enumerate(county_names, start=1):
        g = shapely.union_all([s for s, v in county_shapes if v == i]).simplify(60)
        g = shapely.transform(g, lambda xy: np.round(np.column_stack(tf_back.transform(xy[:, 0], xy[:, 1])), 5))
        feats.append({"type": "Feature", "properties": {"name": name.title()}, "geometry": mapping(g)})
    write_json(out / "outlines.json", {"type": "FeatureCollection", "features": feats})

    # Statewide prediction grid
    from habitat import build_grid
    st = {"frac": frac, "valid": valid, "land": land30, **meta}
    grid = build_grid(st)
    write_json(out / "grid.json", grid)
    log(f"grid.json {len(grid['col'])} cells ({time.time() - t0:.0f} s total)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=".cache/habitat_src")
    ap.add_argument("--out", default="static")
    ap.add_argument("--download", action="store_true")
    a = ap.parse_args()
    src = pathlib.Path(a.src)
    if a.download:
        download(src)
        return
    build(src, pathlib.Path(a.out))


if __name__ == "__main__":
    main()
