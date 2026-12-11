# Rhode Island Avian Flux

A self-updating page of Rhode Island's birds, week by week: which habitats each species is using, how much of the
state it is using, and what changed since the week before. Repeat eBird visits to established hotspots feed an
occupancy model built on **AGIKS habitat density**, mapped statewide.

Produced by **PPLT AGIKS** (Pocasset Pokanoket Land Trust; Ryan Healey). Bird data from
[eBird](https://ebird.org), Cornell Lab of Ornithology.

| Page | What it is |
|---|---|
| `https://<your-account>.github.io/<this-repo>/` | The weekly page |
| `…/?week=2026-W49&sp=amerob` | Deep link: a week, with a species selected on the map |
| `…/?week=2026-W49&guild=waterfowl` | Deep link: a week, with a guild on the map |

## What's on the page

- **Refresh line** (top of the page): when bird data last came in from eBird, whether a run is pulling new data
  right now (read from the workflow's public run list on GitHub) and when the next scheduled run is. Every 5 minutes,
  and whenever the tab comes back into view, the page checks for new data. The first data loads on its own; later
  updates show a **Load it** button so nobody loses their place.
- **This week**: hotspot sites and visits, species at sites and statewide, credible shifts in area used, arrivals,
  departures and the habitat whose bird community changed most.
- **Habitat flux**: for each habitat, the expected number of species using a site made entirely of that habitat,
  its change, community change (Bray–Curtis) against a noise floor, credible rises and drops, and species gained
  and lost. Click a habitat for the species that moved.
- **Map**: the AGIKS habitat layer and this week's sites, with a **species search** and a **guild picker** above
  it. The search takes an English or scientific name, a 4-letter alpha code (`SALS`) or an eBird code, and maps
  that species' predicted site use on a ~1 km grid, with filled dots where it was detected. A guild maps the
  expected number of its species using a site, filters the species list to the guild, and opens a guild panel:
  its statewide species per site and change, species per site in each habitat, its trend and its members.
- **Sample balance** (under the map): the week's sites in each habitat stratum against the stratum's share of
  Rhode Island, how many are personal locations or single visits, and the weight each stratum's sites carry.
- **Species**: area used this week with its 90% interval, change from last week, sites detected, detection on a
  1-hour visit and days reported in RI. Click a species for its occupancy by habitat and its trend.
- **Arrivals and departures**: first reports in RI in three weeks or more, and species on sites last week that went
  unreported this week, with the chance they'd have been missed if still there.

## How it refreshes

A GitHub Actions workflow ([`refresh.yml`](.github/workflows/refresh.yml)) runs twice a week. **Monday's run brings
in the week that ended Sunday.** Thursday's adds late checklists and finishes sampling. Each run:

1. Reads Rhode Island's eBird hotspot list (all-time checklist counts), the five counties' checklist feeds and
   the state's daily species lists for each week on the page. Days are re-read until 10 days after the fact, so
   late checklists land.
2. At every hotspot with at least 20 checklists all-time and at least two candidate checklists in the week, it
   requests up to four checklists, drawn at random and spread across days. It always tops up the site with the
   fewest eligible visits first, so a run that stops early leaves a balanced random sample.
3. Fits the occupancy model for each week, writes `data/weeks/<week>.json`, `data/index.json` and
   `data/trends.json`, commits them, and publishes the site. A week's fit is cached and reused until its
   visits change, so most runs refit only the newest two or three weeks. Bootstrap replicates run in parallel
   on the runner's cores, with the same results as a serial run.

**eBird's request limit.** The eBird API allows each key 500 requests an hour, with bursts of up to 25 in 5 seconds.
Each checklist is one request. The pipeline paces itself at 470 an hour, backs off when the API reports the hour's
remaining count running low, and stops at the run's budget (default 900 requests). A full week costs roughly 450
to 550 requests. If other tools share the key, they share the budget.

**History.** The page keeps the latest 8 complete weeks in play. The first runs fill them in: each run stops at its
budget and starts the next one automatically (the `continue` job) until the backfill is done, usually within a
day. A week with sampling still underway is marked **provisional** and shows its sampling coverage. A week turns
**final** once sampling is complete and 10 days have passed since it ended. Older weeks stay on the page as they were.

**Raw eBird data stays private.** Checklists live only in the Actions cache (`.cache/`, never committed), and the
page and `data/` carry only derived summaries and hotspot names. Personal locations aren't used.

The schedule is the `cron:` line in `refresh.yml` (UTC). You can start a run any time from
**Actions → Refresh bird data → Run workflow**, optionally with a larger request budget. A push that changes the
page, pipeline or `static/` rebuilds and republishes from the cached eBird data without fetching, so it goes live
in a few minutes, unless a data run is going: runs take turns, so the change publishes with the next run after it.

## Setting it up

1. Create an empty **public** repository on GitHub (Pages on a private repository needs a paid plan).
2. **Settings → Pages → Build and deployment → Source: GitHub Actions.**
3. Get an eBird API key at <https://ebird.org/api/keygen> and add it under **Settings → Secrets and variables →
   Actions → New repository secret**, named `EBIRD_API_KEY`.
4. Push this folder. The push starts the first run (**Actions** tab). The newest week is live after the first run
   (about 2 hours), and the history fills in over the next several chained runs.

If a run fails at **Commit the derived weekly data**, allow the workflow to write: **Settings → Actions → General →
Workflow permissions → Read and write permissions**.

If Pages stays on **Deploy from a branch**, the repository root still serves the same page (`index.html` with
`.nojekyll`), but GitHub then publishes twice on every push, and the branch copy lacks the refresh schedule. **GitHub
Actions** is the better source.

GitHub pauses scheduled workflows in public repositories after 60 days without activity. The weekly data commits
keep it active.

## The habitat layer

`static/` holds the **AGIKS statewide bird-habitat layer**, built once by
[`build_habitat.py`](pipeline/build_habitat.py) from NOAA C-CAP 2016 land cover (1 m), NWI 2014 wetlands and RIGIS
Soils 2025 drainage class. Each class's rule is in `static/habitat_classes.json`. In brief:

| Class | Rule |
|---|---|
| Upland deciduous forest | C-CAP deciduous forest on well or moderately well drained soils, outside NWI wetlands |
| Conifer and mixed oak / pine forest | C-CAP evergreen or mixed forest on the same soils |
| Dry outwash forest | C-CAP upland forest on excessively or somewhat excessively drained soils |
| Wet-mesic forest and swamp margin | C-CAP upland forest on hydric soils that NWI does not map as wetland |
| Deciduous swamp forest | C-CAP forested wetland, or forest inside NWI deciduous forested, shrub or emergent wetland |
| Atlantic white cedar and conifer swamp | Forest inside NWI needle-leaved evergreen forested wetland (PFO4) |
| Upland / coastal shrubland | C-CAP scrub/shrub, coastal within 1 km of salt water |
| Shrub swamp | C-CAP palustrine scrub/shrub, or shrub inside NWI palustrine wetland |
| Grassland, hay, pasture and cropland | C-CAP grassland, pasture/hay and cultivated land |
| Developed open space / built and bare | C-CAP developed open space; impervious and inland bare land |
| Freshwater marsh / salt marsh | C-CAP palustrine or estuarine emergent wetland (NWI E2EM decides salt) |
| Beach, dune and tidal flat | C-CAP unconsolidated shore and coastal bare land; grass within 150 m of a beach |
| Open fresh / salt water | C-CAP open water, split by NWI system and the RIGIS land boundary |

It is aggregated to 30 m class fractions (`habitat30.npz`, EPSG:5070) and a display raster (`habitat_map.png`).
`grid.json` is the ~1 km prediction grid with each cell's habitat densities. Mapped areas match RI's land area
(2,686 km² excluding fresh water) and county land areas. To rebuild after editing the rules, run **Actions →
Rebuild habitat layer**.

## Methods

**Sites and visits.** A site is an eBird hotspot with at least two eligible visits in the week. Each site
belongs to the habitat stratum that fills most of its 500 m circle: the 8 groups of AGIKS classes (upland forest,
wet forest and swamp, shrubland, grass and fields, developed, fresh marsh and water, salt marsh and shore, salt
water). Hotspots crowd the coast, so selection is balanced by stratum. Each stratum's target is its share of Rhode
Island's area times the week's candidate sites, and at least 3. Established hotspots (20 or more checklists
all-time) qualify everywhere. In strata with fewer of them than their target, more sites qualify, and the fetch
spends its requests on the stratum furthest below its target first:

- hotspots with 5 or more all-time checklists;
- eBird personal locations. A pin within 500 m of a hotspot that could be a site is left to that hotspot, and pins
  within 500 m of a busier pin join it, so one yard or trail logged under several pins is one site;
- any of these with a single eligible visit that week (elsewhere a site needs two).

Lowering the hotspot gateway alone added 0–2 upland-forest sites a week: inland, people mostly bird at their own
locations. `data/pool.json` counts each week's candidates per stratum: hotspots at the 20-, 10- and 5-checklist
gateways, hotspots with a single checklist, personal-location sites, and the sites used (with how many were
personal or had one visit). Up to four visits are used per site.

*Personal locations stay private.* A personal location is often someone's home. Its name, coordinates and habitat
are used inside the pipeline only: the weekly files list and map hotspots alone, and personal-location sites appear
only as counts (per stratum in the balance table, and per species as sites and detections summed over all of
them). A visit is a complete checklist, stationary or
traveling, 5 minutes to 6 hours, at most 5 km and 10 observers. Shared copies of a group checklist count once.
Subspecies groups and forms roll up to species, and spuhs, slashes, hybrids and domestics are dropped.
(Johnston et al. 2021; Strimas-Mackey et al. 2023.)

**Habitat density.** Each class's share of the classified area within 500 m of the hotspot. The densities act as
strata: a site counts toward each habitat in proportion to how much of it surrounds the site.

**Model.** For species *s* at site *i*, site use is ψ = 1 − exp(−Σₖ hᵢₖ λₖₛ), so a site is used if any of its
habitat is. The occupancy of habitat *k* is 1 − exp(−λₖₛ), the chance of use for a site made entirely of *k*.
Detection on a visit of *t* hours is 1 − (1 − qₛ)^(t^γ), with γ fitted each week across species. Fitted by penalized
maximum likelihood (EM, all species at once). Each habitat's rate is shrunk toward the species' statewide rate by
a gamma prior worth a quarter of a site.

*Site weights.* Each site carries its stratum's share of Rhode Island's area divided by the stratum's share of the
week's sites (rescaled to average 1, capped at 4; `pipeline/strata.py`). The weights enter the estimate of use (the
habitat rates and the statewide rate the shrinkage pulls toward), so each stratum counts by its area whatever the
sample's mix. Strata with no sites this week drop out and the rest share their area.

*Detection is fitted to every site equally.* Each species' *q* and the effort exponent γ come from an unweighted
fit and are then held while the weighted fit estimates use. Detectability belongs to the species and the visit, not
to how the sample's habitats are balanced. The first version weighted detection too. On the real weeks, a few
inland forest sites carrying weights of 3–4 then set *q*, and species seen once at each of them got a small *q* and
filled the map: Red-shouldered Hawk at over 95% of the state from 3 of 52 sites in 2026-W49, Common Raven at 99.4%
in W44, Eastern Towhee at 99.6% in W48. In a replay of the eight weeks (all visits set to an hour), estimates of 95%
or more of the state rose from 5 species-weeks under the old design to 14 with weighted detection. With detection
unweighted, 6 remain, all of them birds found almost everywhere: Blue Jay, American Crow, American Robin, Song Sparrow.

*Detection prior.* Every species' 1-hour detection *q* gets one beta prior, shared across species. It is centred
on the mean *q* of the species whose detection the data pin down (detected on two or more visits at three or more
sites), with a strength from how much their rates vary (method of moments), held to 2–30 visits' worth. Without it
a species seen once at each of a few sites, such as a passing eagle or raven, gets *q* near zero, so the model
explains every visit that missed it as a miss and puts it at nearly every site. With the prior it borrows
detectability from the rest.

Intervals are 90% site-bootstrap percentiles: 200 resamples of whole sites, drawn within strata. Every resample
refits detection (unweighted), the detection prior and the shrinkage target. Holding the target fixed made thinly
sampled habitats look far more precise than they are.

**Statewide prediction and flux.** Rates predict use on the grid from each cell's habitat densities. The
proportion of area occupied (PAO) is the area-weighted mean. Flux is the change from the previous week in PAO and
in each habitat's occupancy. A change in PAO is flagged credible when its 98% interval (paired bootstraps of the
two weeks) excludes zero. A change in a habitat's occupancy also has to be at least 10 percentage points. Community
change in a habitat is the Bray–Curtis dissimilarity between the two weeks' occupancies, shown against a noise
floor (replicate-to-replicate dissimilarity within a week). Arrivals come from eBird's statewide daily species
lists, given a full previous week of lists to compare against. Departures are species on sites last week and
reported nowhere in RI this week. They are marked credible when last week's fit gives under a 5% chance of missing
them at this week's sites.

**Guilds.** A guild's map is the expected number of its species using a site, Σₛ ψᵢₛ over its members. Its statewide
figure is the sum of their areas used (the expected number of the guild's species using a 500 m site, averaged over
the state), and its habitat figures sum their habitat occupancies. Every bootstrap replicate resamples whole sites
for all species at once, so the summed intervals carry the species' covariation. A guild's change is marked credible
when its 99% interval excludes zero (`GUILD_CHANGE_CI` in `pipeline/build_weeks.py`), a notch stricter than the 98%
used for single species, because simulation showed it halves false flags at little cost (see Validation).
Habitat-level guild changes carry no credibility mark, since habitat levels are the model's weakest part.

### Validation

`tests/validate_model.py` simulates the design on real Rhode Island habitat mixes. Each week has 70 sites placed
like real hotspots: in the mix of habitat strata the eight real weeks had (40% salt water, 23% developed, 18%
upland forest and so on), leaning coastal within each stratum. The stratified designs add 12 recruits in the strata
short of their area share, 82 sites in all. The shipped design adds 36 personal-location sites in the strata still
short, placed with no coastal lean and visited 1–4 times a week (55% once, 25% twice, 12% three times, 8% four
times; my pick, until the real weeks show their spread), 118 sites in all. The species:

- 100 ordinary species tied to 1–3 AGIKS classes, with 1-hour detection 0.15–0.8. Each one's use near salt water
  differs from its use inland by a species factor, so habitat alone doesn't explain use and where sites sit matters,
  as with real birds.
- 10 secretive species, with 1-hour detection 0.04–0.10.
- 10 one-off transients: at a used site the bird is there on one day of the week, and a visit that day finds it 60%
  of the time.

Between the two weeks, 10 ordinary species arrive, 10 leave and 10 take up a new class. Three datasets and 200
bootstrap replicates, five designs fitted to the same data:

| | Current | Stratified, all weighted | + detection prior, weighted detection | Hotspots only: + prior, unweighted detection | **Shipped**: + personal locations, single visits |
|---|---|---|---|---|---|
| Area used, ordinary species: RMSE | 0.076 | 0.071 | 0.056 | 0.056 | **0.045** |
| … bias | −0.002 | +0.002 | −0.009 | −0.010 | **−0.011** |
| … 90% interval coverage | 0.80 | 0.79 | 0.77 | 0.76 | **0.80** |
| Area used, forest species: RMSE | 0.087 | 0.079 | 0.063 | 0.063 | **0.050** |
| Secretive species: bias (coverage) | −0.046 (0.32) | −0.044 (0.35) | −0.069 (0.28) | −0.070 (0.23) | **−0.068 (0.18)** |
| One-off transients: bias (RMSE) | −0.019 (0.092) | −0.016 (0.088) | −0.057 (0.071) | −0.058 (0.072) | **−0.059 (0.071)** |
| False change flags, unchanged ordinary species | 10 of 210 | 10 of 210 | 10 of 210 | 11 of 210 | **5 of 210** |
| False change flags, transients | 1 of 30 | 4 of 30 | 4 of 30 | 4 of 30 | **2 of 30** |
| Arrivals caught | 19 of 30 | 22 of 30 | 22 of 30 | 22 of 30 | **24 of 30** |
| Departures caught | 19 of 30 | 24 of 30 | 24 of 30 | 24 of 30 | **25 of 30** |
| Habitat false flags (classes on 5+ site-equivalents) | 24 of 840 | 19 of 840 | 18 of 840 | 17 of 840 | **34 of 1,750** |
| Habitat shifts caught (of those testable) | 3 of 4 | 3 of 4 | 4 of 4 | 4 of 4 | **8 of 14** |
| Habitat-level 90% interval coverage | 0.45 | 0.46 | 0.41 | 0.40 | **0.45** |

The first three designs come from one recorded run; the hotspots-only and shipped designs each from a later run on
the same datasets and seeds (`VALIDATE_DESIGNS=...`). The personal-location sites draw from their own random stream,
so every design sees the same hotspots, species and visits.

- **Accuracy.** The stratified sample and the detection prior cut the error of statewide area used by about a
  quarter (ordinary species 0.076 to 0.056, forest species 0.087 to 0.063). Personal locations and single visits
  cut it about a fifth more (to 0.045 and 0.050), halved false change flags (11 to 5 of 210 unchanged species) and
  caught a few more arrivals and departures. With more inland sites, more habitat classes have enough sites to
  test: 14 habitat shifts were testable instead of 4, and 8 were caught.
- **What the simulation can't show.** Its personal sites sit at random within their stratum. Real ones are often
  yards with feeders, at clearings and edges, so real inland sites lean toward feeder birds (see Limits).
- **What the prior costs.** It pulls area used down slightly for ordinary species (bias −0.011) and more for
  secretive species (−0.068) and one-off transients (−0.059), whose true detection is far below the community's.
  Their intervals cover the truth less often (0.18 and 0.40). Read rails, owls and passing raptors as low.
- **Intervals run narrow.** In every design, 90% intervals for area used covered the truth 76–80% of the time. The
  species' coastal-versus-inland factor is something habitat can't see.
- **Weighted or unweighted detection** made no difference in simulation, where all 12 recruits land in upland
  forest and hold its weight near 2. On the real hotspot weeks forest weights ran 2.8–4, and there weighted detection
  filled the map (see Methods), so detection is unweighted.
- **Guilds.** Under the shipped design, a 99% interval flagged 6 of 180 unchanged guilds of 3–15 species (3.3%; 4 of
  180 for hotspots only). An earlier simulation (the first design: 130 grid cells, no coastal factor) gave 1.7% at
  99% and 3.9% at 98%. It flagged 15% of guilds that gained or lost one or two species (19% at 98%), and the summed
  area used covered the truth 88% of the time. So the guild mark picks out guild-wide shifts; one or two species
  moving inside a guild of several shows in the species list instead.
- **Habitat-level occupancy** stays approximate: 90% intervals covered the truth 40–46% of the time. The changes and
  the statewide numbers are the reliable part. Grouping the classes into 8 strata (`MODEL_UNITS=strata`) didn't
  fix this in the earlier simulation.
- An earlier version held the bootstrap's shrinkage target fixed. That cut runtime but more than doubled false
  habitat flags (28%), so every replicate now re-estimates it.

## Limits

- Sites aren't a random sample of the state. The weights make each habitat stratum count by its area, but within
  a stratum sites still lean coastal and accessible, and a stratum with few sites rests on those few. Among
  hotspots, inland forest was the thin one (14–22% of sites against 59% of the state, weights 2.8–4). With
  personal locations and single visits it holds 31–48% of 98–130 sites a week (2026-W42 to W49), weights 1.2–1.9.
  Whether a stratum is short is decided from established hotspots before any of this, so a stratum can overshoot
  (developed reached 35% of sites in W49 against 20% of the state); the weights then count it down.
- Personal locations are often yards with feeders, so inland sites lean toward feeder birds (chickadees, titmice,
  woodpeckers, jays) and toward clearings and edges rather than forest interior.
- A single-visit site says where a species was or wasn't seen but nothing about how often it is missed: those sites
  lean on the detection rates estimated where there are repeat visits.
  Statewide numbers are model-based predictions, not design-based estimates. Cells whose habitat mix is unlike any
  sampled site are faded on the map.
- The detection prior assumes a species is about as detectable as the week's well-detected species unless its own
  repeat visits say otherwise. Secretive species that most visits miss (rails, bitterns, owls) have little of that
  evidence, so their detection is pulled up and their area used pulled down: read their numbers as low.
- During migration birds move through within a week, so ψ is site *use* during the week, not closed occupancy.
- Habitat-specific occupancy levels are approximate (see Validation). Changes and statewide PAO are the reliable
  part. Read thinly sampled habitats with care.
- eBird withholds sensitive species from its API.
- The habitat layer is C-CAP 2016.

## Conservation status

`static/riwap_status.json` maps eBird species codes to 2025 RI Wildlife Action Plan status (`SGCN` or `SAPS`,
Assessment Priority). The species tables tag them. RIDEM publishes the RIWAP database only as a Power BI view, so
fill this file from it by hand: `{"status": {"<eBird species code>": "SGCN", ...}}`. A species' code shows in the
page's address (`?sp=…`) when it's selected.

## Guilds

`static/guilds.json` defines the map's guild picker. Each guild takes whole eBird families (`familySciName` in
the eBird taxonomy) and can `add` or `drop` single species by English name or eBird code, so membership follows
eBird's taxonomy updates. Edit it freely: the next run applies the change, and the run log names any family or
species it can't find. The shipped set:

- **Waterbirds:** waterfowl; loons, grebes and seabirds; gulls and terns; shorebirds; wading birds (herons,
  egrets, ibises, cranes); marsh birds (rails, gallinules and coots with the bitterns and Pied-billed Grebe, the
  focal species of the Standardized North American Marsh Bird Monitoring Protocol, Conway 2011).
- **Raptors:** diurnal raptors; owls.
- **Landbirds:** gamebirds; woodpeckers; aerial insectivores (swallows, swifts, nightjars and tyrant flycatchers,
  Nebel et al. 2010); chickadees, nuthatches, wrens and kinglets; thrushes and mimids; vireos; wood-warblers;
  sparrows and longspurs; blackbirds and orioles; cardinals, grosbeaks and tanagers; finches; jays and crows.
- **Habitat guilds:** tidal marsh specialists (Clapper Rail, Saltmarsh Willet, Nelson's, Saltmarsh and Seaside Sparrows,
  the northeastern tidal-marsh specialists SHARP follows); beach-nesting birds (Piping Plover, Least Tern, American
  Oystercatcher); grassland birds (the eight eastern grassland obligates of Wells and Rosenberg 1999, with Northern
  Harrier and Short-eared Owl).

Families in no guild (doves, cuckoos, hummingbirds, kingfishers, shrikes, larks, starlings, waxwings, pipits, Old
World sparrows) are still in the species search and the full species list.

## Repository layout

| Path | What it is |
|---|---|
| `index.html` | The page (at the root, so a Pages build straight from the branch serves it too, with `.nojekyll`) |
| `page/` | The page's script and styles, `app.js` and `style.css`, and a vendored copy of d3 v7 |
| `pipeline/fetch.py` | eBird requests within the run's budget, into `.cache/ebird/` |
| `pipeline/ebird.py` | The API client: pacing, retries, the request budget |
| `pipeline/build_weeks.py` | Sites, the model fit, flux, arrivals and departures; writes `data/` |
| `pipeline/model.py` | The habitat-density occupancy model, its detection prior and the site bootstrap |
| `pipeline/strata.py` | Hotspots' habitat strata, per-stratum targets, site weights and the sample-balance table |
| `pipeline/habitat.py` | Habitat densities around points; the prediction grid |
| `pipeline/build_habitat.py` | Builds the AGIKS habitat layer in `static/` |
| `pipeline/guilds.py` | Resolves `static/guilds.json` against the eBird taxonomy |
| `pipeline/build_site.py` | Assembles `_site/` |
| `pipeline/common.py` | Settings: gateway, visit filters, radius, budget, habitat classes |
| `data/` | Derived weekly results and `pool.json`, the hotspot pool per stratum (committed by the workflow) |
| `static/` | Habitat layer, legend, grid, county outlines, RIWAP status, guild definitions |
| `tests/` | Offline end-to-end test with a fake eBird API (`test_pipeline.py`), model checks (`test_model.py`), the validation simulation (`validate_model.py`) and a headless render check |

### Running it locally

```bash
pip install -r requirements.txt
export EBIRD_API_KEY=...            # your key
python pipeline/fetch.py            # respects CALL_BUDGET (default 2000) and pacing
python pipeline/build_weeks.py
python pipeline/build_site.py
python -m http.server 8000 --directory _site
```

`python tests/test_pipeline.py` runs everything offline against synthetic data, and `python tests/test_model.py`
checks the weights and the detection prior.

## Data sources

- eBird. An online database of bird distribution and abundance. Cornell Lab of Ornithology, Ithaca, New York.
  <https://ebird.org>, through the eBird API 2.0 under its terms of use (non-commercial; attribution to eBird.org).
- NOAA Office for Coastal Management, C-CAP high-resolution land cover, Rhode Island 2016:
  <https://coast.noaa.gov/digitalcoast/data/ccaphighres.html>
- U.S. Fish and Wildlife Service National Wetlands Inventory 2014; RIGIS Soils 2025 (NRCS SSURGO); RIGIS state and
  county boundaries: <https://www.rigis.org>
- Johnston, A. et al. 2021. Analytical guidelines to increase the value of community science data. *Diversity and
  Distributions* 27:1265–1277. Strimas-Mackey, M. et al. 2023. *Best Practices for Using eBird Data*.
  MacKenzie, D. I. et al. 2002. Estimating site occupancy rates when detection probabilities are less than one.
  *Ecology* 83:2248–2255.
- Guilds: Conway, C. J. 2011. Standardized North American Marsh Bird Monitoring Protocol. *Waterbirds* 34:319–346.
  Nebel, S. et al. 2010. Declines of aerial insectivores in North America follow a geographic gradient. *Avian
  Conservation and Ecology* 5(2):1. Wells, J. V. and K. V. Rosenberg. 1999. Grassland bird conservation in
  northeastern North America. *Studies in Avian Biology* 19:72–80. Saltmarsh Habitat and Avian Research Program
  (SHARP), <https://www.tidalmarshbirds.org>. USFWS, RIDEM and The Nature Conservancy, Rhode Island beach-nesting
  bird protection (piping plovers, least terns, American oystercatchers).
- Basemap © Esri, HERE, Garmin, © OpenStreetMap contributors. Leaflet (BSD-2-Clause). d3 © Mike Bostock (ISC).

## License

© 2026 Pocasset Pokanoket Land Trust. All rights reserved. You're welcome to use the site, link to it and embed it
unchanged with its credit; the code, text and data aren't licensed for reuse without permission. eBird data and
other third-party material keep their own terms. See [`LICENSE`](LICENSE).
