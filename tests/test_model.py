"""Unit checks of the shared detection prior, site weights and unweighted detection in pipeline/model.py
(synthetic data, a few seconds).

    python tests/test_model.py
"""
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))
import model  # noqa: E402


def toy(seed=1, n=60, visits=3, S=15):
    """S ordinary species (use 0.3-0.8, 1 h detection 0.3-0.7) plus one seen exactly once at each of 10 sites."""
    rng = np.random.default_rng(seed)
    H = np.ones((n, 1))
    site = np.repeat(np.arange(n), visits)
    psi, q = rng.uniform(0.3, 0.8, S), rng.uniform(0.3, 0.7, S)
    z = rng.random((n, S)) < psi
    Y = (rng.random((n * visits, S)) < q) & z[site]
    once = np.zeros(n * visits, bool)
    for i in rng.choice(n, 10, replace=False):
        once[i * visits + rng.integers(visits)] = True
    return model.Data(H, site, np.ones(n * visits), np.column_stack([Y, once]).astype(np.uint8)), q


def main():
    d, q_true = toy()
    off = model.fit_full(d, 0.5, detection_prior=False)
    on = model.fit_full(d, 0.5, detection_prior=True)
    assert on["qprior"] is not None and 0.2 < on["qprior"][0] < 0.8, on["qprior"]
    psi_off, psi_on = off["psi"][:, -1].mean(), on["psi"][:, -1].mean()
    print(f"one-off species: q {off['q'][-1]:.3f} -> {on['q'][-1]:.3f}, use {psi_off:.2f} -> {psi_on:.2f} "
          f"(seen at 10 of 60 sites); prior mean {on['qprior'][0]:.2f}, strength {on['qprior'][1]:.1f} visits")
    assert on["q"][-1] > 2 * off["q"][-1] and psi_on < 0.6 * psi_off, "the prior pulls the one-off species in"
    shift = np.abs(on["q"][:-1] - off["q"][:-1]).mean()
    print(f"ordinary species: mean |change in q| {shift:.3f}")
    assert shift < 0.05, "well-detected species barely move"
    # weights: unit weights are the unweighted fit (priors are in site and visit units, so weights are kept at
    # mean 1); weighting up the sites where a species was seen raises its use but leaves detection alone
    w1 = model.fit_full(d, 0.5, m=np.ones(d.n))
    assert np.allclose(w1["Lam"], on["Lam"], rtol=1e-3, atol=1e-6), "unit weights change nothing"
    seen = d.detected[:, 0]
    m = np.where(seen, 1.5, 0.5)
    w = model.fit_full(d, 0.5, m=m / m.mean())
    assert w["psi"][:, 0].mean() > on["psi"][:, 0].mean(), "weights move use toward the heavier sites"
    assert np.allclose(w["q"], on["q"]), "detection is fitted to every site equally"
    # the failure that unweighted detection fixes: a species seen once at each of a few heavily weighted sites
    d2, heavy = few_heavy()
    m2 = np.where(heavy, 4.0, 0.4)
    m2 = m2 / m2.mean()
    wd = model.fit_full(d2, 0.5, m=m2, weighted_detection=True)
    ud = model.fit_full(d2, 0.5, m=m2)
    print(f"species seen once at 6 of 10 heavy sites: weighted detection q {wd['q'][-1]:.3f}, use "
          f"{wd['psi'][:, -1].mean():.2f}; unweighted detection q {ud['q'][-1]:.3f}, use {ud['psi'][:, -1].mean():.2f}")
    assert ud["q"][-1] > wd["q"][-1] and ud["psi"][:, -1].mean() < wd["psi"][:, -1].mean()
    # weighted, within-stratum bootstraps run, with detection weighted or not
    strata = np.arange(d.n) % 3
    sw = np.where(strata == 0, 2.0, 0.5)
    for point in (on, model.fit_full(d, 0.5, m=sw / sw.mean())):
        b = model.bootstrap(d, point, reps=20, seed=1, workers=1, strata=strata, weights=sw / sw.mean())
        assert b["theta"].shape == (20, 1, d.S) and np.isfinite(b["theta"]).all()
    print("ok")


def few_heavy(seed=2, n=60, visits=3, S=15):
    """Ordinary species everywhere; one more seen exactly once at 6 of the first 10 sites, which weights will
    count 10 times as heavily as the rest (an under-sampled stratum)."""
    rng = np.random.default_rng(seed)
    site = np.repeat(np.arange(n), visits)
    psi, q = rng.uniform(0.3, 0.8, S), rng.uniform(0.3, 0.7, S)
    z = rng.random((n, S)) < psi
    Y = (rng.random((n * visits, S)) < q) & z[site]
    once = np.zeros(n * visits, bool)
    for i in rng.choice(10, 6, replace=False):
        once[i * visits + rng.integers(visits)] = True
    heavy = np.arange(n) < 10
    return model.Data(np.ones((n, 1)), site, np.ones(n * visits), np.column_stack([Y, once]).astype(np.uint8)), heavy


if __name__ == "__main__":
    main()
