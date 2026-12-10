"""Bird guilds for the page's guild picker, from static/guilds.json and the eBird taxonomy.

A guild takes whole eBird families (familySciName) and adds or drops single species, named by English name or eBird
species code. Membership is resolved against the cached taxonomy each run, so a guild follows eBird's taxonomy
updates without edits here.
"""
from __future__ import annotations

import re

from common import STATIC, log, read_json


def _norm(s) -> str:
    """Name matching that ignores case, apostrophes and hyphens: "Nelson's Sparrow" == "nelsons sparrow"."""
    s = str(s or "").lower().replace("’", "'").replace("'", "").replace("-", " ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", s)).strip()


def load_guilds(info: dict, spec: dict | None = None, quiet: bool = False) -> list[dict]:
    """Resolve each guild to a set of species codes. info: {speciesCode: taxon} for species-level taxa."""
    spec = spec if spec is not None else (read_json(STATIC / "guilds.json") or {})
    by_name = {_norm(t.get("comName")): code for code, t in info.items() if t.get("comName")}
    families = {t.get("familySciName") for t in info.values()} - {None}
    if info and not families and not quiet:
        log("guilds: the cached eBird taxonomy has no family names yet; guilds hold only their named species "
            "until the next taxonomy refresh")
    out = []
    for g in spec.get("guilds", []):
        fam = set(g.get("families", []))
        members = {code for code, t in info.items() if t.get("familySciName") in fam}

        def resolve(name):
            if name in info:
                return name
            code = by_name.get(_norm(name))
            if code is None and info and not quiet:
                log(f"guilds: {g['key']}: no species '{name}' in the eBird taxonomy")
            return code

        for name in g.get("add", []):
            code = resolve(name)
            if code:
                members.add(code)
        for name in g.get("drop", []):
            code = resolve(name)
            if code:
                members.discard(code)
        if families and not quiet:
            for f in sorted(fam - families):
                log(f"guilds: {g['key']}: no family '{f}' in the eBird taxonomy")
        out.append({"key": g["key"], "label": g.get("label", g["key"]), "group": g.get("group", ""),
                    "members": members})
    return out
