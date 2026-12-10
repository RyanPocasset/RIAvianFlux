"""Minimal eBird API 2.0 client with pacing for the key's request policy (500 requests an hour, bursts of 25 in
5 s, as reported in the API's RateLimit-Policy header), retries and a per-run budget."""
from __future__ import annotations

import datetime as dt
import os
import re
import time

from common import CALL_BUDGET, CALLS_PER_HOUR, WALL_MINUTES, log

API = "https://api.ebird.org/v2"


class BudgetExhausted(Exception):
    """The run's request budget or time allowance is used up; stop fetching and build from what is cached."""


class Client:
    def __init__(self, key=None, budget=CALL_BUDGET, wall_minutes=WALL_MINUTES, per_hour=CALLS_PER_HOUR,
                 transport=None, sleep=time.sleep, clock=time.monotonic):
        self.key = key if key is not None else os.environ.get("EBIRD_API_KEY", "")
        self.budget = budget
        self.deadline = clock() + 60 * wall_minutes
        self.interval = 3600.0 / max(per_hour, 1)
        self.calls = 0
        self.last = -1e9
        self.sleep, self.clock = sleep, clock
        self.transport = transport or self._http
        self.remaining_policy = None
        self.log = []          # (path, status) for the run summary

    # ------------------------------------------------------------------ plumbing
    def _http(self, path, params):
        import requests
        if not hasattr(self, "_session"):
            self._session = requests.Session()
            self._session.headers.update({"X-eBirdApiToken": self.key,
                                          "User-Agent": "PPLT-AGIKS RI avian flux (github.com/RyanPocasset)"})
        r = self._session.get(API + path, params=params, timeout=90)
        body = None
        if r.headers.get("content-type", "").startswith("application/json"):
            try:
                body = r.json()
            except ValueError:
                body = None
        return r.status_code, body, dict(r.headers)

    def _pace(self):
        if self.calls >= self.budget or self.clock() > self.deadline:
            raise BudgetExhausted(f"{self.calls} requests used")
        wait = self.last + self.interval - self.clock()
        if self.remaining_policy is not None and self.remaining_policy <= 3:
            wait = max(wait, 600.0)                   # nearly out for this hour: let the window roll over
            self.remaining_policy = None
        if wait > 0:
            if self.clock() + wait > self.deadline:
                raise BudgetExhausted("time allowance reached")
            self.sleep(wait)
        self.last = self.clock()

    def get(self, path, params=None):
        """JSON body, or None for 400/404 (bad or deleted item). Raises BudgetExhausted when out of budget."""
        params = dict(params or {})
        for attempt in range(5):
            self._pace()
            self.calls += 1
            try:
                status, body, headers = self.transport(path, params)
            except Exception as e:  # noqa: BLE001  network trouble: back off and retry
                log(f"  {path}: {type(e).__name__}: {e}")
                status, body, headers = 0, None, {}
            m = re.search(r'"policy";r=(\d+)', headers.get("ratelimit", "") or headers.get("RateLimit", ""))
            if m:
                self.remaining_policy = int(m.group(1))
            self.log.append((path, status))
            if status == 200:
                return body
            if status in (400, 404):
                return None
            if status in (401, 403):
                raise SystemExit(f"eBird refused the API key ({status}). Check the EBIRD_API_KEY secret.")
            if status == 429:
                retry = headers.get("retry-after") or headers.get("Retry-After")
                pause = float(retry) if retry and str(retry).isdigit() else 900.0
                log(f"  rate limited; pausing {pause:.0f} s")
                if self.clock() + pause > self.deadline:
                    raise BudgetExhausted("rate limited near the time allowance")
                self.sleep(pause)
                continue
            self.sleep(min(30 * 2 ** attempt, 300))
        log(f"  giving up on {path} after repeated errors")
        return None

    # ------------------------------------------------------------------ endpoints
    def taxonomy(self):
        return self.get("/ref/taxonomy/ebird", {"fmt": "json", "locale": "en"})

    def hotspots(self, region="US-RI"):
        return self.get(f"/ref/hotspot/{region}", {"fmt": "json"})

    def feed(self, region, day: dt.date):
        return self.get(f"/product/lists/{region}/{day.year}/{day.month}/{day.day}", {"maxResults": 200})

    def checklist(self, sub_id):
        return self.get(f"/product/checklist/view/{sub_id}")

    def species_on(self, region, day: dt.date):
        """One record per taxon reported in the region on that date (reviewed or not flagged)."""
        return self.get(f"/data/obs/{region}/historic/{day.year}/{day.month}/{day.day}",
                        {"rank": "mrec", "detail": "simple", "cat": "species,issf,form"})
