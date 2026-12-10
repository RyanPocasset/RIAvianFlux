"""Assemble _site/ for GitHub Pages: the page, the habitat layer and the derived weekly data."""
from __future__ import annotations

import os
import re
import shutil

from common import DATA, ROOT, SITE, STATIC, log, read_json, write_json


def build():
    if SITE.exists():
        shutil.rmtree(SITE)
    (SITE / "data" / "weeks").mkdir(parents=True)
    (SITE / "static").mkdir(parents=True)
    # same layout as the repository root, so a Pages build straight from the branch serves the same page
    shutil.copy2(ROOT / "index.html", SITE / "index.html")
    for f in (ROOT / "page").rglob("*"):
        if f.is_file():
            dst = SITE / f.relative_to(ROOT)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
    for name in ("habitat_map.png", "habitat_map.json", "outlines.json", "grid.json", "habitat_classes.json",
                 "riwap_status.json", "guilds.json"):
        if (STATIC / name).exists():
            shutil.copy2(STATIC / name, SITE / "static" / name)
    index = read_json(DATA / "index.json", {"weeks": []})
    write_json(SITE / "data" / "index.json", index)
    for e in index.get("weeks", []):
        src = DATA / "weeks" / f"{e['week']}.json"
        if src.exists():
            shutil.copy2(src, SITE / "data" / "weeks" / src.name)
    if (DATA / "trends.json").exists():
        shutil.copy2(DATA / "trends.json", SITE / "data" / "trends.json")
    else:
        write_json(SITE / "data" / "trends.json", {"weeks": [], "species": {}, "classes": {}, "guilds": {}, "names": {}})
    # the refresh schedule (cron lines of the workflow, UTC) and, on GitHub, the repository whose runs the page
    # checks for a refresh in progress
    wf = ROOT / ".github" / "workflows" / "refresh.yml"
    crons = re.findall(r'cron:\s*"([^"]+)"', wf.read_text()) if wf.exists() else []
    schedule = {"crons": crons, "workflow": "refresh.yml", "check_minutes": 5}
    write_json(SITE / "static" / "schedule.json", {**schedule, "repo": os.environ.get("GITHUB_REPOSITORY")})
    write_json(STATIC / "schedule.json", schedule, compact=False)   # the copy a branch build serves (repo from its URL)
    (SITE / ".nojekyll").write_text("")
    log(f"site: {sum(1 for _ in SITE.rglob('*') if _.is_file())} files")


if __name__ == "__main__":
    build()
