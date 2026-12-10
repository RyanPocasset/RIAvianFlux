"""End-to-end test on synthetic data: fetch (with a budget cut and a resume) and the weekly model build.

    python tests/test_pipeline.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
TMP = pathlib.Path(tempfile.mkdtemp(prefix="flux-test-"))
os.environ.update({"FLUX_CACHE": str(TMP / "cache"), "FLUX_DATA": str(TMP / "data"), "FLUX_TODAY": "2026-12-09",
                   "HISTORY_WEEKS": "3", "BOOT_REPS": "40", "EBIRD_API_KEY": "test"})
sys.path[:0] = [str(ROOT / "pipeline"), str(ROOT / "tests")]

import build_weeks  # noqa: E402
import fetch  # noqa: E402
from common import week_bounds  # noqa: E402
from ebird import Client  # noqa: E402
from fake_ebird import FakeEbird  # noqa: E402


def run_fetch(fake, budget):
    fetch.Client = lambda: Client(key="test", budget=budget, transport=fake.transport, sleep=lambda s: None)
    fetch.main()
    return json.loads((TMP / "cache" / "ebird" / "last_fetch.json").read_text())


def main():
    start, _ = week_bounds("2026-W44")
    fake = FakeEbird(start, dt.date(2026, 12, 8))
    s1 = run_fetch(fake, budget=300)
    assert s1.get("stopped"), "the first run should stop at its budget"
    s2 = run_fetch(fake, budget=100000)
    assert not s2.get("stopped"), s2
    calls_full = fake.calls
    s3 = run_fetch(fake, budget=100000)                      # nothing left to do: only re-reads due by date
    print(f"fetch: run 1 stopped after {s1['requests']} requests; run 2 {s2['requests']}; idle run {s3['requests']}")
    assert s3["requests"] < 60, s3
    build_weeks.build()
    idx = json.loads((TMP / "data" / "index.json").read_text())
    assert len(idx["weeks"]) == 3, idx
    for e in idx["weeks"]:
        doc = json.loads((TMP / "data" / "weeks" / f"{e['week']}.json").read_text())
        S = doc["species"]
        nS, nK = len(S["codes"]), len(doc["classes"])
        assert all(len(r) == nK for r in S["theta"]), "theta rows"
        assert len(S["theta"]) == nS and len(S["pao"]) == nS
        assert "tbird0e" not in S["codes"] and "bird1" not in S["codes"], "issf rolled up, spuh dropped"
        assert all(0 <= p[0] <= 1 and p[1] <= p[0] + 1e-9 <= p[2] + 2e-9 for p in S["pao"]), "PAO inside its CI"
        assert doc["effort"]["sites"] >= 15
        assert all(v[4] >= 2 for v in doc["sites"]), "every site has 2+ visits"
        low = {h["locId"] for h in fake.hotspots if h["numChecklistsAllTime"] < 20}
        assert not low & {v[0] for v in doc["sites"]}, "activity gateway: established hotspots only"
        print(f"{e['week']} {doc['status']}: {doc['effort']['sites']} sites, {doc['effort']['visits']} visits, "
              f"{nS} species, gamma {doc['model']['gamma']}, coverage {doc['effort']['coverage']}, "
              f"arrivals {len(doc['arrivals'])}, departures {len(doc.get('departures', []))}, "
              f"has flux: {'d_pao' in S}")
    # a second build with nothing new must reuse every cached fit and reproduce the same numbers
    def strip(d):
        d = dict(d); d.pop("built", None); return d
    before = {p.name: strip(json.loads(p.read_text())) for p in (TMP / "data" / "weeks").glob("*.json")}
    build_weeks.build()
    after = {p.name: strip(json.loads(p.read_text())) for p in (TMP / "data" / "weeks").glob("*.json")}
    assert before == after, "cached rebuild changed the results"
    print("cached rebuild reproduces every week")
    print(f"ok ({calls_full} requests in total); output in {TMP}")


if __name__ == "__main__":
    main()
