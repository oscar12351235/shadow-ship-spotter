from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from shadow_ship_spotter.ml import chip_ranker as cr
from shadow_ship_spotter.ml.candidates import Scan


def test_chips_normalise_and_pad_edges():
    bands = np.full((2, 64, 64), -25.0, dtype=np.float32)
    bands[:, 30, 30] = 5.0
    water = np.zeros((64, 64), bool)
    water[:, 32:] = True
    x = cr.chips(bands, water, np.array([30, 0]), np.array([30, 0]))
    assert x.shape == (2, 5, cr.CHIP, cr.CHIP) and x.dtype == np.float16
    c = cr.CHIP // 2
    assert float(x[0, 0, c, c]) == pytest.approx(2.0)  # (5 + 15) / 10
    assert float(x[0, 2, c, c]) == pytest.approx(3.0)  # 30 dB above the patch median
    assert float(x[0, 2, 0, 0]) == pytest.approx(0.0)
    assert x[0, 4, :, : c + 2].max() == 0 and x[0, 4, :, c + 2 :].min() == 1
    assert float(x[1, 0, 0, 0]) == 0.0  # outside the raster


def test_blend_fields_keep_unfiltered_peaks_last():
    c = pd.DataFrame(dict(review_score=[2.0, -1.0, -9.0]))
    out = cr.blend_fields(c, np.array([4.0, 0.0]), np.array([0, 1]))
    assert out[cr.field(0.25)].tolist()[:2] == pytest.approx([3.5, -0.25])
    assert out[cr.field(0.0)].iloc[2] == cr.LOW


def test_examples_weight_each_class_by_its_mass():
    labels = pd.DataFrame(
        dict(
            review_id=["v", "n"],
            row=[100, 300],
            col=[100, 300],
            target=["vessel", "non_vessel"],
            scored=True,
            shore_km=np.nan,
        )
    )
    rng = np.random.default_rng(0)
    bg = rng.integers(500, 900, size=(40, 2))
    peaks = pd.DataFrame(
        dict(
            row=np.r_[101, 300, bg[:, 0]],
            col=np.r_[100, 301, bg[:, 1]],
            review_score=np.r_[1.0, 1.0, np.linspace(-10, 5, 40)],
        )
    )
    peaks["candidate_id"] = [f"c{i}" for i in range(len(peaks))]
    scan = Scan(SimpleNamespace(alias="s"), peaks, labels, 1.0)
    ex = cr.examples(scan, cut=0.0, rng=np.random.default_rng(1))
    assert set(ex.kind) == {"vessel", "non_vessel", "background"}
    assert (ex[ex.kind == "background"].review_score >= 0).all()
    totals = ex.groupby("kind").weight.sum()
    for kind, mass in cr.MASSES.items():
        assert totals[kind] == pytest.approx(mass)


def test_network_scores_a_batch():
    import torch

    net = cr.network()
    logits = cr.cnn_logits(net, np.zeros((3, 5, cr.CHIP, cr.CHIP), dtype=np.float16))
    assert logits.shape == (3,) and np.isfinite(logits).all()
    assert sum(p.numel() for p in net.parameters()) < 200_000
    assert isinstance(torch.__version__, str)
