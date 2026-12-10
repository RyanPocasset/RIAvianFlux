"""Simulation check of the occupancy model on real Rhode Island habitat mixes (about 10 minutes).

Sites are 130 cells of the statewide grid, drawn with extra weight on coastal and wetland cells the way hotspots
are. Each of 100 species uses 1-3 AGIKS classes heavily and the rest lightly; detection on a 1 h visit is 0.15-0.8;
sites get 2-4 visits of varied length (true effort exponent 0.5). Between two weeks, 10 species arrive, 10 depart,
10 take up a new class and 70 stay the same. Reports PAO accuracy and interval coverage, change-flag false
positive rates of the shipped change flags (98% interval excludes zero; habitats also need 10 points), and
detection of the known changes. Guilds (the page's guild picker sums area used over a group of species): null
guilds of 3-15 unchanged species give the false-flag rate of a guild's change, guilds that gain or lose one or two
species give its power, and the guild sum's level gets its interval coverage.

    python tests/validate_model.py [datasets]
"""
import json
import os
import pathlib
import sys
import time

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import model  # noqa: E402


def main(n_sets=3):
    grid = json.loads((ROOT / "static" / "grid.json").read_text())
    G = np.asarray(grid["dens"], float) / 100.0
    G /= np.maximum(G.sum(1, keepdims=True), 1e-9)
    area = np.asarray(grid["area_km2"])
    A = area / area.sum()
    K = G.shape[1]

    def pao(L):
        return A @ (-np.expm1(-(G @ L)))

    out = {k: [] for k in ("pao_err", "pao_cov", "pao_fp", "cls_fp", "lvl_cov",
                           "g_fp98", "g_fp99", "g_cov", "g_err", "g_pow98", "g_pow99")}
    arr_hits = dep_hits = shift_hit = shift_n = 0
    for rep in range(n_sets):
        rng = np.random.default_rng(100 + rep)
        coastal = G[:, [7, 12, 13, 14, 15, 16]].sum(1)
        w = 0.3 + 3 * coastal
        H = G[rng.choice(len(G), 130, replace=False, p=w / w.sum())]
        S = 100
        th = np.zeros((K, S))
        for s in range(S):
            pref = rng.choice(K, rng.integers(1, 4), replace=False)
            th[:, s] = rng.uniform(0, 0.08, K)
            th[pref, s] = rng.uniform(0.3, 0.9, len(pref))
        lamA = -np.log1p(-th)
        q = rng.uniform(0.15, 0.8, S)
        lamB = lamA.copy()
        grp = rng.permutation(S)
        arr, dep, shift, same = grp[:10], grp[10:20], grp[20:30], grp[30:]
        lamA[:, arr] = 1e-6
        lamB[:, dep] = 1e-6
        shift_to = {}
        for s in shift:
            k = rng.integers(0, K)
            lamB[k, s] = -np.log1p(-0.85)
            shift_to[s] = k

        def simulate(lam, seed):
            r = np.random.default_rng(seed)
            z = r.random((len(H), S)) < -np.expm1(-(H @ lam))
            J = r.choice([2, 3, 4], len(H), p=[0.3, 0.3, 0.4])
            site = np.repeat(np.arange(len(H)), J)
            hrs = np.clip(r.lognormal(0, 0.7, len(site)), 0.25, 4)
            p = 1 - (1 - q[None]) ** (hrs[:, None] ** 0.5)
            return model.Data(H, site, hrs, ((r.random(p.shape) < p) & z[site]).astype(np.uint8))

        t = time.time()
        fits = []
        for lam, sd in ((lamA, 7 * rep + 1), (lamB, 7 * rep + 2)):
            d = simulate(lam, sd)
            P = model.fit_full(d, model.profile_gamma(d))
            fits.append((P, model.bootstrap(d, P, reps=200, seed=sd)))
        (PA, BA), (PB, BB) = fits
        pa = np.stack([pao(x.astype(float)) for x in BA["lam"]])
        pb = np.stack([pao(x.astype(float)) for x in BB["lam"]])
        for P, pbx, lam in ((PA, pa, lamA), (PB, pb, lamB)):
            tru, est = pao(lam), pao(P["Lam"])
            m = tru > 0.01
            lo, hi = np.percentile(pbx, [5, 95], 0)
            out["pao_err"] += list((est - tru)[m])
            out["pao_cov"] += list(((lo <= tru) & (tru <= hi))[m])
        # the shipped flag rule: 98% interval excludes zero (habitats: and a change of at least 10 points)
        dl, dh = np.percentile(pb - pa, [1, 99], 0)
        out["pao_fp"] += list(((dl > 0) | (dh < 0))[same])
        arr_hits += int((dl > 0)[arr].sum())
        dep_hits += int((dh < 0)[dep].sum())
        tl, thh = np.percentile(BB["theta"] - BA["theta"], [1, 99], 0)
        dth = -np.expm1(-PB["Lam"]) + np.expm1(-PA["Lam"])
        flag = ((tl > 0) | (thh < 0)) & (np.abs(dth) >= 0.10)
        sup = H.sum(0) >= 5
        out["cls_fp"] += list(flag[sup][:, same].ravel())
        for s in shift:
            k = shift_to[s]
            if sup[k] and (-np.expm1(-lamB[k, s]) + np.expm1(-lamA[k, s])) > 0.15:
                shift_n += 1
                shift_hit += int(flag[k, s] and dth[k, s] > 0)
        lo, hi = np.percentile(BA["theta"], [5, 95], 0)
        tt = -np.expm1(-lamA)
        out["lvl_cov"] += list(((lo <= tt) & (tt <= hi))[sup].ravel())
        # guilds, with their own random draws so the numbers above stay as they were
        gr = np.random.default_rng(500 + rep)
        tru_a, est_a, dg = pao(lamA), pao(PA["Lam"]), pb - pa
        for _ in range(60):
            J = gr.choice(same, gr.integers(3, 16), replace=False)
            d = dg[:, J].sum(1)
            for lvl, q in (("98", (1, 99)), ("99", (0.5, 99.5))):
                lo, hi = np.percentile(d, q)
                out["g_fp" + lvl].append(bool((lo > 0) | (hi < 0)))
            lo, hi = np.percentile(pa[:, J].sum(1), [5, 95])
            out["g_cov"].append(bool(lo <= tru_a[J].sum() <= hi))
            out["g_err"].append(float(est_a[J].sum() - tru_a[J].sum()))
        for movers, sign in ((arr, 1), (dep, -1)):
            for _ in range(20):
                J = np.r_[gr.choice(movers, gr.integers(1, 3), replace=False),
                          gr.choice(same, gr.integers(3, 12), replace=False)]
                for lvl, q in (("98", (1, 99)), ("99", (0.5, 99.5))):
                    lo, hi = np.percentile(dg[:, J].sum(1), q)
                    out["g_pow" + lvl].append(bool(lo > 0) if sign > 0 else bool(hi < 0))
        print(f"dataset {rep + 1}: {time.time() - t:.0f} s", flush=True)
    print(f"PAO bias {np.mean(out['pao_err']):+.4f}, RMSE {np.sqrt(np.mean(np.square(out['pao_err']))):.4f}, "
          f"90% interval coverage {np.mean(out['pao_cov']):.2f}")
    print(f"PAO change flagged for unchanged species: {np.mean(out['pao_fp']):.3f} (nominal 0.10)")
    print(f"arrivals flagged {arr_hits}/{10 * n_sets}, departures flagged {dep_hits}/{10 * n_sets}")
    print(f"class change flagged for unchanged species, classes with 5+ site-equivalents: {np.mean(out['cls_fp']):.3f}")
    print(f"class shifts detected: {shift_hit}/{shift_n}; class-level 90% interval coverage {np.mean(out['lvl_cov']):.2f}")
    print(f"guild sum of area used: bias {np.mean(out['g_err']):+.4f} species, 90% interval coverage "
          f"{np.mean(out['g_cov']):.2f} ({len(out['g_cov'])} guilds)")
    print(f"guild change flagged for unchanged guilds: {np.mean(out['g_fp98']):.3f} at 98%, "
          f"{np.mean(out['g_fp99']):.3f} at 99% (nominal 0.02, 0.01)")
    print(f"guilds gaining or losing 1-2 species flagged: {np.mean(out['g_pow98']):.2f} at 98%, "
          f"{np.mean(out['g_pow99']):.2f} at 99% ({len(out['g_pow98'])} guilds)")
    keep = os.environ.get("VALIDATE_OUT")              # optional: every unit's value, for follow-up questions
    if keep:
        try:
            np.savez_compressed(keep, **{k: np.asarray(v) for k, v in out.items()},
                                counts=np.array([arr_hits, dep_hits, shift_hit, shift_n, 10 * n_sets]))
        except OSError as e:
            print(f"could not save {keep}: {e}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 3)
