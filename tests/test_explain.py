"""Bootstrap intervals and helpers of ``ml.explain`` on synthetic acquisitions."""

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("sklearn")

from shadow_ship_spotter.ml import explain  # noqa: E402
from shadow_ship_spotter.ml.candidates import Scan  # noqa: E402


def synthetic_scan(seed: int, vessels: int = 6, clutter: int = 400) -> Scan:
    rng = np.random.default_rng(seed)
    vy, vx = rng.uniform(100, 900, vessels), rng.uniform(100, 900, vessels)
    labels = pd.DataFrame(
        dict(
            review_id=[f"v{seed}-{i}" for i in range(vessels)],
            row=vy,
            col=vx,
            target="vessel",
            annotation_source="manual",
            shore_km=10.0,
            domain="scored",
            owi=0,
            worldcover=80,
            scored=True,
        )
    )
    cy, cx = rng.uniform(0, 1000, clutter), rng.uniform(0, 1000, clutter)
    rows = np.r_[vy, cy]
    cols = np.r_[vx, cx]
    is_vessel = np.r_[np.ones(vessels), np.zeros(clutter)]
    good = np.where(is_vessel == 1, rng.normal(3, 0.5, len(rows)), rng.normal(0, 1, len(rows)))
    bad = rng.normal(0, 1, len(rows))
    cand = pd.DataFrame(dict(row=rows, col=cols, good=good, bad=bad))
    return Scan(None, cand, labels, 100.0)


def spec(field: str, recall_cut: float, budget_cut: float) -> dict:
    return dict(
        recall_field=field, recall_cut=recall_cut, budget_field=field, budget_cut=budget_cut
    )


def test_interpolated_operating_points():
    recall = np.array([0.2, 0.5, 0.8, 0.9])
    alerts = np.array([1.0, 4.0, 6.0, 20.0])
    assert explain._recall_at(recall, alerts, 5.0) == pytest.approx(0.65)
    assert explain._alerts_at(recall, alerts, 0.85) == pytest.approx(13.0)
    assert np.isnan(explain._alerts_at(recall, alerts, 0.95))
    assert explain._recall_at(recall, alerts + 10, 5.0) == 0.0
    r, a = explain._curve(
        np.ones(2),
        np.array([[1, 2], [1, 3]]),
        np.array([[2, 6], [1, 5]]),
        np.array([4, 4]),
        np.array([100, 100]),
    )
    assert r.tolist() == [[0.25, 0.625]] and a.tolist() == [[0.5, 3.0]]


def test_bootstrap_is_paired_and_brackets_the_estimate():
    scans = [synthetic_scan(s) for s in range(12)]
    sp = dict(
        contrast=spec("bad", 0.0, 2.5),
        v3=spec("good", 1.5, 2.5),
        cnn_alone=spec("good", 1.5, 2.5),
        chip=spec("good", 1.5, 2.5),
    )
    out = explain.bootstrap(scans, sp, replicates=300, seed=1)
    m = out["metrics"]
    for model in explain.MODELS:
        for v in m[model].values():
            lo, hi = v["ci95"]
            if np.isfinite(v["estimate"]):
                assert lo - 1e-9 <= v["estimate"] <= hi + 1e-9
    assert (
        m["chip"]["recall_at_5_alerts"]["estimate"]
        > m["contrast"]["recall_at_5_alerts"]["estimate"]
    )
    assert out["paired"]["chip_vs_contrast"]["share_of_resamples_chip_better_at_5_alerts"] > 0.95
    # Identical models: every paired difference is exactly zero.
    assert out["paired"]["chip_vs_v3"]["recall_at_5_alerts_gain"] == dict(
        estimate=0.0, ci95=[0.0, 0.0]
    )
    assert out["acquisitions"] == 12 and out["reviewed_vessels"] == 72
