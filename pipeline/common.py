"""Shared settings, habitat legend, week arithmetic and small helpers for the RI avian flux pipeline."""
from __future__ import annotations

import datetime as dt
import gzip
import json
import math
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE = pathlib.Path(os.environ.get("FLUX_CACHE", ROOT / ".cache"))   # raw eBird data: never committed
STATIC = ROOT / "static"                                              # habitat layer, legend, outlines
DATA = pathlib.Path(os.environ.get("FLUX_DATA", ROOT / "data"))       # derived weekly results: committed
SITE = ROOT / "_site"

# ---------------------------------------------------------------- settings (env overrides)
def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default

HISTORY_WEEKS = env_int("HISTORY_WEEKS", 8)     # complete weeks kept on the page and backfilled
CALL_BUDGET = env_int("CALL_BUDGET", 2000)      # eBird requests per run (the key limit is 500 an hour)
WALL_MINUTES = env_int("WALL_MINUTES", 280)     # stop requesting after this many minutes
CALLS_PER_HOUR = env_int("CALLS_PER_HOUR", 470) # pacing, kept under eBird's 500/hour policy
BOOT_REPS = env_int("BOOT_REPS", 200)           # site-bootstrap replicates per week
FINAL_AFTER_DAYS = 10                           # a week is final once its Sunday is this many days old
SEED = 20261209

COUNTIES = {
    "US-RI-001": "Bristol",
    "US-RI-003": "Kent",
    "US-RI-005": "Newport",
    "US-RI-007": "Providence",
    "US-RI-009": "Washington",
}

# ---------------------------------------------------------------- sites, visits and the activity gateway
SITE_RADIUS_M = 500.0          # habitat densities are measured within this radius of a hotspot (78.5 ha)
MIN_ALLTIME_CHECKLISTS = 20    # an established hotspot
MIN_VISITS = 2                 # eligible visits a hotspot needs in a week to be a site that week
MIN_VISITS_SHORT = 1           # ...in a habitat stratum short of its share of Rhode Island's area
PERSONAL_PREFIX = "P"          # site ids of eBird personal-location sites ("P" + the busiest pin's locId); never published
MAX_VISITS = 4                 # visits sampled per site-week
MAX_FETCH_PER_SITE = 6         # checklists requested per site-week while looking for eligible visits

# Visit eligibility (eBird best practices: Johnston et al. 2021; Strimas-Mackey et al. 2023), tightened to
# 5 km so a visit stays near its hotspot
PROTOCOLS = {"P21": "Stationary", "P22": "Traveling"}
MIN_HOURS = 5 / 60
MAX_HOURS = 6.0
MAX_KM = 5.0
MAX_OBSERVERS = 10

# ---------------------------------------------------------------- statewide prediction grid
GRID_CELL_MERC = 1300.0        # Web Mercator metres; about 975 m on the ground at 41.5 N
GRID_LAND_BUFFER_M = 1000.0    # predict on land and within this distance of it
GRID_MIN_COVERAGE = 0.5        # share of a cell's 500 m buffer that the habitat layer must cover

# ---------------------------------------------------------------- AGIKS statewide bird-habitat classes
# Keys and labels follow the AGIKS forest-type-by-hydrology legend where a statewide equivalent exists.
# "rule" is the plain-language crosswalk from C-CAP 2016 (1 m), NWI 2014 and RIGIS Soils 2025 drainage.
HABITAT_CLASSES = [
    {"key": "upland_decid", "label": "Upland deciduous forest (oak, hickory, beech)", "short": "Upland deciduous",
     "group": "Forest", "color": "#5f9d3b",
     "rule": "C-CAP deciduous forest on well or moderately well drained soils, outside NWI wetlands"},
    {"key": "conifer_mixed", "label": "Conifer and mixed oak / pine forest", "short": "Conifer and mixed",
     "group": "Forest", "color": "#2c6a3c",
     "rule": "C-CAP evergreen or mixed forest on well or moderately well drained soils, outside NWI wetlands"},
    {"key": "dry_outwash", "label": "Dry outwash forest (pitch pine and oak on sand and gravel)", "short": "Dry outwash forest",
     "group": "Forest", "color": "#a89a3c",
     "rule": "C-CAP upland forest on excessively or somewhat excessively drained soils"},
    {"key": "wetmesic_decid", "label": "Wet-mesic forest and swamp margin", "short": "Wet-mesic forest",
     "group": "Forest", "color": "#6aa58c",
     "rule": "C-CAP upland forest on poorly or very poorly drained (hydric) soils that NWI does not map as wetland"},
    {"key": "swamp_decid", "label": "Deciduous swamp forest (red maple, ash)", "short": "Deciduous swamp",
     "group": "Forest", "color": "#3a8a8c",
     "rule": "C-CAP forested wetland, or forest inside NWI deciduous forested, shrub or emergent wetland"},
    {"key": "awc_swamp", "label": "Atlantic white cedar and conifer swamp (NWI PFO4)", "short": "Cedar / conifer swamp",
     "group": "Forest", "color": "#1d5560",
     "rule": "Forest inside NWI needle-leaved evergreen forested wetland (PFO4, PFO4/1)"},
    {"key": "upland_shrub", "label": "Upland shrubland or thicket", "short": "Upland shrub",
     "group": "Shrub", "color": "#a9733a",
     "rule": "C-CAP upland scrub/shrub more than 1 km from salt water"},
    {"key": "coastal_shrub", "label": "Coastal shrubland and thicket", "short": "Coastal shrub",
     "group": "Shrub", "color": "#d9984a",
     "rule": "C-CAP upland or estuarine scrub/shrub within 1 km of salt water"},
    {"key": "shrub_swamp", "label": "Shrub swamp or wet thicket", "short": "Shrub swamp",
     "group": "Shrub", "color": "#8b8a45",
     "rule": "C-CAP palustrine scrub/shrub wetland, or shrub inside an NWI palustrine wetland"},
    {"key": "grass_field", "label": "Grassland, hay, pasture and cropland", "short": "Grass and fields",
     "group": "Open", "color": "#e3c86a",
     "rule": "C-CAP grassland, pasture/hay and cultivated land (except dune grass)"},
    {"key": "developed_open", "label": "Developed open space and lawn", "short": "Developed open",
     "group": "Open", "color": "#b9c2a0",
     "rule": "C-CAP developed open space (managed grass in parks, cemeteries, yards and golf courses)"},
    {"key": "developed", "label": "Built, paved and bare ground", "short": "Built and bare",
     "group": "Open", "color": "#8c8c8c",
     "rule": "C-CAP impervious surface, and bare land more than 300 m from salt water"},
    {"key": "emergent_marsh", "label": "Freshwater emergent marsh or wet meadow", "short": "Fresh marsh",
     "group": "Wetland and coast", "color": "#82c08f",
     "rule": "C-CAP palustrine emergent wetland outside NWI estuarine marsh"},
    {"key": "salt_marsh", "label": "Salt marsh", "short": "Salt marsh",
     "group": "Wetland and coast", "color": "#c07ab4",
     "rule": "C-CAP estuarine emergent wetland, or emergent wetland inside NWI estuarine marsh (E2EM)"},
    {"key": "shore", "label": "Beach, dune and tidal flat", "short": "Beach and flat",
     "group": "Wetland and coast", "color": "#efdcab",
     "rule": "C-CAP unconsolidated shore near salt water, bare land within 300 m of salt water, and grass within 150 m of a beach"},
    {"key": "water_fresh", "label": "Open fresh water (ponds, lakes, rivers)", "short": "Fresh water",
     "group": "Water", "color": "#6aa6dc",
     "rule": "C-CAP open water or palustrine aquatic bed on land, outside NWI estuarine and marine units"},
    {"key": "water_salt", "label": "Open salt water (bays, salt ponds, sound)", "short": "Salt water",
     "group": "Water", "color": "#245a8f",
     "rule": "C-CAP open water inside NWI estuarine or marine units or off the RIGIS land boundary; estuarine aquatic bed"},
]
CLASS_KEYS = [c["key"] for c in HABITAT_CLASSES]
K = len(HABITAT_CLASSES)

# Habitat units the occupancy model is fitted on. Default: the 17 AGIKS classes. MODEL_UNITS=strata fits these 8
# groups of classes instead (in simulation, grouping barely improved habitat-level intervals, and change detection
# was equally sound either way; see README, Validation).
STRATA = [
    {"key": "upland_forest", "label": "Upland forest (deciduous, conifer and mixed, dry outwash)", "short": "Upland forest",
     "color": "#4f8f3a", "members": ["upland_decid", "conifer_mixed", "dry_outwash"]},
    {"key": "wet_forest", "label": "Wet forest and swamp (wet-mesic, red maple, Atlantic white cedar)",
     "short": "Wet forest and swamp", "color": "#2e8088", "members": ["wetmesic_decid", "swamp_decid", "awc_swamp"]},
    {"key": "shrubland", "label": "Shrubland and thicket (upland, coastal, shrub swamp)", "short": "Shrubland",
     "color": "#c98a3f", "members": ["upland_shrub", "coastal_shrub", "shrub_swamp"]},
    {"key": "grass_field", "label": "Grassland, hay, pasture and cropland", "short": "Grass and fields",
     "color": "#e3c86a", "members": ["grass_field"]},
    {"key": "developed", "label": "Developed open space and built land", "short": "Developed",
     "color": "#9b9b91", "members": ["developed_open", "developed"]},
    {"key": "fresh_wet", "label": "Freshwater marsh and open water", "short": "Fresh marsh and water",
     "color": "#6aa6dc", "members": ["emergent_marsh", "water_fresh"]},
    {"key": "salt_shore", "label": "Salt marsh, beach and tidal flat", "short": "Salt marsh and shore",
     "color": "#c07ab4", "members": ["salt_marsh", "shore"]},
    {"key": "water_salt", "label": "Open salt water (bays, salt ponds, sound)", "short": "Salt water",
     "color": "#245a8f", "members": ["water_salt"]},
]
MODEL_UNITS = os.environ.get("MODEL_UNITS", "classes")


def model_units():
    """The habitat units the model is fitted on, and the (K, U) matrix summing class densities into them."""
    import numpy as np
    if MODEL_UNITS == "classes":
        units = [{**{k: c[k] for k in ("key", "label", "short", "color")}, "members": [c["key"]]} for c in HABITAT_CLASSES]
    else:
        units = STRATA
    M = np.zeros((K, len(units)))
    for u, unit in enumerate(units):
        for m in unit["members"]:
            M[CLASS_KEYS.index(m), u] = 1.0
    assert (M.sum(1) == 1).all(), "every AGIKS class must belong to exactly one unit"
    return units, M

# ---------------------------------------------------------------- weeks (Monday to Sunday, by observation date)
def week_start(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())

def week_id(d: dt.date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"

def week_bounds(wid: str) -> tuple[dt.date, dt.date]:
    y, w = wid.split("-W")
    start = dt.date.fromisocalendar(int(y), int(w), 1)
    return start, start + dt.timedelta(days=6)

def week_days(wid: str) -> list[dt.date]:
    s, _ = week_bounds(wid)
    return [s + dt.timedelta(days=i) for i in range(7)]

def prev_week(wid: str, n: int = 1) -> str:
    s, _ = week_bounds(wid)
    return week_id(s - dt.timedelta(days=7 * n))

def today_local() -> dt.date:
    """Today's date in Rhode Island (UTC-5 standard; a few hours off at most in summer, which is harmless here)."""
    override = os.environ.get("FLUX_TODAY")
    if override:
        return dt.date.fromisoformat(override)
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).date()

def last_complete_week(today: dt.date | None = None) -> str:
    today = today or today_local()
    return week_id(week_start(today) - dt.timedelta(days=7))

def target_weeks(today: dt.date | None = None) -> list[str]:
    """Complete weeks shown on the page, newest first."""
    w0 = last_complete_week(today)
    return [prev_week(w0, i) for i in range(HISTORY_WEEKS)]

def week_is_final(wid: str, today: dt.date | None = None) -> bool:
    today = today or today_local()
    return (today - week_bounds(wid)[1]).days >= FINAL_AFTER_DAYS

# ---------------------------------------------------------------- io helpers
def log(*a):
    print(*a, file=sys.stderr, flush=True)

def read_json(path, default=None):
    path = pathlib.Path(path)
    if not path.exists():
        return default
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        return json.load(f)

def write_json(path, obj, compact=True):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(tmp, "wt", encoding="utf-8") as f:
        if compact:
            json.dump(obj, f, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        else:
            json.dump(obj, f, indent=1, ensure_ascii=False, allow_nan=False)
    os.replace(tmp, path)

def rnd(x, nd=4):
    """Round for JSON; NaN/inf become None."""
    if x is None:
        return None
    x = float(x)
    if not math.isfinite(x):
        return None
    return round(x, nd)
