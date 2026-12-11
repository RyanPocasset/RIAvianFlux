"""Habitat-density occupancy model, fitted for all species at once.

For species s at site i (a hotspot and its 500 m radius) with AGIKS habitat densities h_i1..h_iK:
    psi_is = 1 - exp(-sum_k h_ik * lambda_ks)          site use this week, lambda_ks >= 0
so a site made entirely of class k has psi = 1 - exp(-lambda_ks) (the class-k occupancy, theta_ks), and a mixed
site is used if the species uses any of its habitat patches. On visit v (a complete checklist of t_v hours):
    p_vs = 1 - (1 - q_s) ** (t_v ** gamma)             detection given use; q_s = detection on a 1 h visit
Fitted by maximum penalized likelihood with an EM algorithm (latent use z_is and, for lambda, latent Poisson
habitat counts, which gives multiplicative updates). Each class-k rate is shrunk toward the species' statewide
rate by PRIOR_SITES site-equivalents (a gamma prior), so sparse classes borrow strength instead of swinging.
Each species' 1 h detection q_s has a beta prior shared across species (community_prior): centred on the species
whose detection the data identify (detected twice or more at several sites), as strong as their spread allows. A
species seen once per site then borrows detection from the rest instead of taking a tiny q and a huge psi.
Sites can carry weights m (post-stratification to habitat area: strata.py). Uncertainty comes from a site
bootstrap: whole sites, with their visits, are resampled within their strata.
"""
from __future__ import annotations

import numpy as np

PRIOR_SITES = 0.25      # site-equivalents of shrinkage toward the species' statewide rate
Q_PRIOR = 0.5           # pseudo detections and non-detections on 1 h visits that keep q off 0 and 1
MIN_REPEAT_SITES = 3    # a species' detection is identified when it was detected twice or more at this many sites
KAPPA_RANGE = (2.0, 30.0)   # bounds on the shared detection prior's strength, in 1 h visits
T_MIN, T_MAX = 0.25, 4.0
EPS = 1e-10


class Data:
    """Sites (n, K densities), visits (V: site index, hours), detections Y (V, S)."""

    def __init__(self, H, site_of_visit, hours, Y):
        self.H = np.asarray(H, float)
        self.site = np.asarray(site_of_visit, int)
        self.hours = np.clip(np.asarray(hours, float), T_MIN, T_MAX)
        self.Y = np.asarray(Y, np.uint8)
        self.n, self.K = self.H.shape
        self.V, self.S = self.Y.shape
        self.Ind = np.zeros((self.n, self.V))
        self.Ind[self.site, np.arange(self.V)] = 1.0      # site-by-visit indicator
        self.D = self.Ind @ self.Y                        # detections per site ("summed numbers")
        self.detected = self.D > 0

    def efforts(self, gamma):
        e = self.hours ** gamma
        E = np.bincount(self.site, weights=e, minlength=self.n)
        return e, E


def _loglik(d: Data, Lam, r, e, E, m):
    """Per-species log-likelihood (weights m per site) and site use psi."""
    eta = np.maximum(d.H @ Lam, EPS)
    psi = np.clip(-np.expm1(-eta), EPS, 1 - EPS)
    u = np.exp(np.minimum(e[:, None] * r[None, :], -EPS))         # visit non-detection prob, (V, S)
    lv = np.where(d.Y > 0, np.log1p(-u), np.log(u))                # log p or log(1-p)
    L1 = d.Ind @ lv                                                # log P(y_i | used)
    ll_i = np.where(d.detected, np.log(psi) + L1, np.logaddexp(np.log(psi) + L1, np.log1p(-psi)))
    return (m[:, None] * ll_i).sum(0), psi


def fit(d: Data, gamma=0.5, m=None, Lam0=None, r0=None, lam_bar=None, prior=PRIOR_SITES, iters=600, tol=1e-8,
        qa=None, qb=None):
    """Returns dict(Lam (K,S), q (S,), ll (S,), psi (n,S), iters). qa, qb: pseudo detections and non-detections
    on 1 h visits for each species' q (default Q_PRIOR each)."""
    pa = Q_PRIOR if qa is None else qa
    pb = Q_PRIOR if qb is None else qb
    n, K, S = d.n, d.K, d.S
    m = np.ones(n) if m is None else np.asarray(m, float)
    e, E = d.efforts(gamma)
    mv = m[d.site]                                                  # site weight on each visit
    if r0 is None:
        r = np.full(S, np.log(1 - 0.4))
    else:
        r = np.array(r0, float)
    if Lam0 is None:
        naive = np.clip((m[:, None] * d.detected).sum(0) / max(m.sum(), EPS), 0.02, 0.98)
        Lam = np.tile(-np.log1p(-naive), (K, 1))
    else:
        Lam = np.array(Lam0, float)
    Lam = np.maximum(Lam, 1e-8)
    if lam_bar is None:
        lam_bar = Lam.mean(0)
    hsum = (m[:, None] * d.H).sum(0)                                # (K,) site-equivalents per class
    prev = -np.inf
    for it in range(iters):
        eta = np.maximum(d.H @ Lam, EPS)
        psi = np.clip(-np.expm1(-eta), EPS, 1 - EPS)
        p0 = np.exp(E[:, None] * r[None, :])                        # no detection over all visits, if used
        w = np.where(d.detected, 1.0, psi * p0 / (psi * p0 + 1 - psi))
        # lambda: E[latent habitat counts] / exposure, shrunk toward the statewide rate
        Lam = (Lam * (d.H.T @ (m[:, None] * w / psi)) + prior * lam_bar[None, :]) / (hsum[:, None] + prior)
        Lam = np.maximum(Lam, 1e-10)
        # detection: a few Newton steps on r = log(1 - q), concave, weighted by use
        a = mv[:, None] * w[d.site]                                 # (V, S)
        for _ in range(3):
            u = np.exp(np.minimum(e[:, None] * r[None, :], -EPS))
            g1 = np.where(d.Y > 0, -e[:, None] * u / (1 - u), e[:, None])
            g2 = np.where(d.Y > 0, -(e[:, None] ** 2) * u / (1 - u) ** 2, 0.0)
            u1 = np.exp(np.minimum(r, -EPS))
            grad = (a * g1).sum(0) + pa * (-u1 / (1 - u1)) + pb
            hess = (a * g2).sum(0) + pa * (-u1 / (1 - u1) ** 2)
            r = np.clip(r - grad / np.minimum(hess, -1e-9), np.log(1 - 0.999), np.log(1 - 1e-4))
        if it % 10 == 9 or it == iters - 1:
            ll, _ = _loglik(d, Lam, r, e, E, m)
            tot = ll.sum()
            if abs(tot - prev) < tol * max(1.0, abs(tot)):
                break
            prev = tot
    ll, psi = _loglik(d, Lam, r, e, E, m)
    return {"Lam": Lam, "q": -np.expm1(r), "r": r, "ll": ll, "psi": psi, "iters": it + 1, "gamma": gamma}


def fit_pooled(d: Data, gamma=0.5, m=None, qa=None, qb=None, Lam0=None, r0=None, iters=600):
    """One statewide rate per species (K = 1): the shrinkage target and a fast profile for gamma."""
    pooled = Data(np.ones((d.n, 1)), d.site, d.hours, d.Y)
    return fit(pooled, gamma, m=m, prior=0.0, qa=qa, qb=qb, Lam0=Lam0, r0=r0, iters=iters)


def profile_gamma(d: Data, grid=(0.0, 0.2, 0.4, 0.6, 0.8, 1.0), m=None):
    """Effort exponent with the best total pooled log-likelihood across species."""
    best = max(grid, key=lambda g: fit_pooled(d, g, m=m)["ll"].sum())
    return float(best)


def community_prior(d: Data, q, m=None):
    """(mean, strength in 1 h visits) of the beta prior shared by every species' 1 h detection, from the species
    whose detection the data identify: detected twice or more at MIN_REPEAT_SITES sites (with weight). Strength
    by the method of moments from how much their rates vary, within KAPPA_RANGE. None if fewer than 5 qualify."""
    w = np.ones(d.n) if m is None else np.asarray(m, float)
    rep = ((d.D >= 2) & (w[:, None] > 0)).sum(0)
    good = rep >= MIN_REPEAT_SITES
    if good.sum() < 5:
        return None
    qq = np.clip(np.asarray(q, float)[good], 0.01, 0.99)
    qbar = float(qq.mean())
    kappa = qbar * (1 - qbar) / max(float(qq.var(ddof=1)), 1e-6) - 1
    return qbar, float(np.clip(kappa, *KAPPA_RANGE))


def prior_counts(cp):
    """Pseudo detections and non-detections (on 1 h visits) for a community prior (mean, strength)."""
    qbar, kappa = cp
    return kappa * qbar, kappa * (1 - qbar)


def fit_full(d: Data, gamma, m=None, detection_prior=True):
    pooled = fit_pooled(d, gamma, m=m)
    cp = qa = qb = None
    if detection_prior:
        cp = community_prior(d, pooled["q"], m)
        if cp is not None:
            qa, qb = prior_counts(cp)
            pooled = fit_pooled(d, gamma, m=m, qa=qa, qb=qb, Lam0=pooled["Lam"], r0=pooled["r"])
    lam_bar = pooled["Lam"][0]
    res = fit(d, gamma, m=m, Lam0=np.tile(lam_bar, (d.K, 1)), r0=pooled["r"], lam_bar=lam_bar, qa=qa, qb=qb)
    res.update(lam_bar=lam_bar, qprior=cp, detection_prior=bool(detection_prior))
    return res


_BOOT = {}


def _boot_one(task):
    """One replicate (runs in a worker): returns lambda (K, S) and q (S,) as float32."""
    b, m = task
    d, point, pooled_d, iters = _BOOT["d"], _BOOT["point"], _BOOT["pooled_d"], _BOOT["iters"]
    # re-estimate the shrinkage target in every replicate: holding it fixed drops its uncertainty and makes
    # thinly sampled classes look precise (validated: false change flags 0.28 fixed vs 0.11 re-estimated);
    # the same holds for the shared detection prior, which is re-estimated from the replicate too
    pooled = fit(pooled_d, point["gamma"], m=m, prior=0.0, Lam0=point["lam_bar"][None, :], r0=point["r"],
                 iters=iters)
    qa = qb = None
    if point.get("detection_prior"):
        cp = community_prior(d, pooled["q"], m)
        if cp is not None:
            qa, qb = prior_counts(cp)
            pooled = fit(pooled_d, point["gamma"], m=m, prior=0.0, Lam0=pooled["Lam"], r0=pooled["r"], qa=qa, qb=qb,
                         iters=iters)
    res = fit(d, point["gamma"], m=m, Lam0=point["Lam"], r0=point["r"], lam_bar=pooled["Lam"][0], qa=qa, qb=qb,
              iters=iters)
    return b, res["Lam"].astype(np.float32), res["q"].astype(np.float32)


def bootstrap(d: Data, point: dict, reps=200, seed=0, iters=300, workers=None, strata=None, weights=None):
    """Site bootstrap: returns arrays theta (B,K,S), q (B,S), lam (B,K,S). Sites are resampled within their strata
    (when given) and keep their weights. Resamples are drawn up front in a fixed order, so the result is the same
    however many worker processes share the replicates."""
    import os
    rng = np.random.default_rng(seed)
    w = np.ones(d.n) if weights is None else np.asarray(weights, float)
    groups = [np.arange(d.n)] if strata is None else [np.flatnonzero(np.asarray(strata) == u) for u in np.unique(strata)]
    tasks = []
    for b in range(reps):
        cnt = np.zeros(d.n)
        for g in groups:
            cnt += np.bincount(g[rng.integers(0, len(g), len(g))], minlength=d.n)
        tasks.append((b, cnt * w))
    _BOOT.update(d=d, point=point, pooled_d=Data(np.ones((d.n, 1)), d.site, d.hours, d.Y), iters=iters)
    workers = workers or int(os.environ.get("FIT_WORKERS", 0)) or (os.cpu_count() or 1)
    lam = np.zeros((reps, d.K, d.S), np.float32)
    q = np.zeros((reps, d.S), np.float32)
    if workers > 1:
        import multiprocessing as mp
        with mp.get_context("fork").Pool(workers) as pool:
            for b, L, qq in pool.imap_unordered(_boot_one, tasks, chunksize=4):
                lam[b], q[b] = L, qq
    else:
        for t in tasks:
            b, L, qq = _boot_one(t)
            lam[b], q[b] = L, qq
    _BOOT.clear()
    return {"lam": lam, "theta": -np.expm1(-lam.astype(float)), "q": q}


def predict_psi(G, Lam):
    """Site use on grid cells with densities G (C, K): (C, S)."""
    return -np.expm1(-(np.asarray(G, float) @ Lam))
