"""Centre-target xView3 chip classification with a shared split, mask and decision protocol."""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit

from ..data.download import file_hash
from ..data.storage import write_json
from ..data.training import Partition, TrainingSet

try:
    import torch
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, confusion_matrix
    from sklearn.preprocessing import StandardScaler
    from torch import nn
except ModuleNotFoundError as exc:
    if exc.name not in {"torch", "sklearn"}:
        raise
    raise ValueError("Install the ML extra with uv sync --extra ml") from exc

SEED = 4103
SIZE = 48
EPOCHS = (4, 8, 12, 16)
THRESHOLDS = np.arange(10, 91, 5) / 100


def centre_chip(pixels: np.ndarray, centre_xy: tuple[int, int]) -> np.ndarray:
    """Align the annotated object to (24,24). Pad outside the source chip with NaN."""
    if pixels.ndim != 3 or pixels.shape[0] != 2:
        raise ValueError("expected native VV/VH channels")
    cx, cy = centre_xy
    _, height, width = pixels.shape
    if not (0 <= cx < width and 0 <= cy < height):
        raise ValueError("object centre is outside the input")
    x0, y0 = cx - SIZE // 2, cy - SIZE // 2
    x, y = max(0, x0), max(0, y0)
    x1, y1 = min(width, x0 + SIZE), min(height, y0 + SIZE)
    a = np.full((2, SIZE, SIZE), np.nan, dtype=np.float32)
    a[:, y - y0 : y1 - y0, x - x0 : x1 - x0] = np.ma.asarray(
        pixels[:, y:y1, x:x1], dtype=np.float32
    ).filled(np.nan)
    a[:, ~np.isfinite(a).all(axis=0)] = np.nan
    return a


@dataclass
class Chips:
    x: np.ndarray
    y: np.ndarray
    metadata: pd.DataFrame
    excluded: list[dict]


def load_split(ds: TrainingSet, split: Partition) -> Chips:
    inputs, labels, records, excluded = [], [], [], []
    for e in ds.examples(split):
        row = dict(
            example_id=e.id,
            scene=e.scene,
            split=e.split,
            acquisition_group=e.group,
            annotation_source=e.annotation_source,
            target=e.presence,
        )
        if e.presence is None:
            excluded.append(dict(row, reason="unknown_centre_label"))
            continue
        sample = ds.read(e.id)
        assert e.center_xy and sample.channels == ("VV", "VH")
        chip = centre_chip(sample.pixels, e.center_xy)
        if not np.isfinite(chip[:, SIZE // 2, SIZE // 2]).all():
            excluded.append(dict(row, reason="invalid_centre_pixel"))
            continue
        inputs.append(chip)
        labels.append(e.presence)
        records.append(row)
    if len(set(labels)) != 2:
        raise ValueError(f"{split} needs eligible reviewed examples of both classes")
    return Chips(np.stack(inputs), np.asarray(labels, dtype=int), pd.DataFrame(records), excluded)


def descriptors(x: np.ndarray) -> np.ndarray:
    """Per-band centre brightness, surrounding clutter, contrast and valid fraction."""
    c = SIZE // 2
    surround = np.ones((SIZE, SIZE), dtype=bool)
    surround[c - 8 : c + 9, c - 8 : c + 9] = False
    features = []
    for chip in x:
        row = []
        for band in chip:
            background = band[surround & np.isfinite(band)]
            # With no usable outer ring, use the valid centre and record zero coverage.
            median = float(np.median(background)) if background.size else float(band[c, c])
            row.extend(
                [
                    median,
                    float(background.std()) if background.size else 0,
                    background.size / surround.sum(),
                ]
            )
            for radius in (3, 8):
                region = band[c - radius : c + radius + 1, c - radius : c + radius + 1]
                vals = region[np.isfinite(region)]
                q50, q90 = np.percentile(vals, [50, 90])
                row.extend(
                    [
                        q50,
                        q90,
                        vals.max(),
                        vals.std(),
                        q90 - median,
                        np.mean(vals > median + 6),
                        vals.size / region.size,
                    ]
                )
        features.append(row)
    return np.asarray(features)


def network() -> nn.Sequential:
    return nn.Sequential(
        nn.Conv2d(3, 8, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Conv2d(8, 16, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Conv2d(16, 24, 3, padding=1),
        nn.ReLU(),
        nn.AdaptiveMaxPool2d((3, 3)),
        nn.Flatten(),
        nn.Linear(24 * 9, 1),
        nn.Flatten(start_dim=0),
    )


def tensors(x, mean, std):
    valid = np.isfinite(x).all(axis=1, keepdims=True)
    values = np.where(valid, (x - mean) / std, 0)
    return torch.from_numpy(np.concatenate([values, valid], axis=1).astype(np.float32))


@torch.no_grad()
def cnn_scores(net, values):
    net.eval()
    return torch.cat([net(batch).sigmoid() for batch in values.split(64)]).numpy()


def select_threshold(y, score):
    # Maximise validation balanced accuracy. Ties prefer the threshold closest to 0.5.
    return max(
        (
            (float(((score[y == 1] >= t).mean() + (score[y == 0] < t).mean()) / 2), float(t))
            for t in THRESHOLDS
        ),
        key=lambda pair: (pair[0], -abs(pair[1] - 0.5)),
    )


def metrics(y, score, threshold):
    tn, fp, fn, tp = map(int, confusion_matrix(y, score >= threshold, labels=[0, 1]).ravel())
    return dict(
        n=len(y),
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=tp / max(1, tp + fp),
        recall=tp / (tp + fn),
        specificity=tn / (tn + fp),
        f1=2 * tp / (2 * tp + fp + fn),
        balanced_accuracy=0.5 * (tp / (tp + fn) + tn / (tn + fp)),
        average_precision=float(average_precision_score(y, score)),
    )


def fit(train: Chips, validation: Chips, out: Path) -> tuple[dict, list[dict]]:
    tx, vx = descriptors(train.x), descriptors(validation.x)
    scaler = StandardScaler().fit(tx)
    best = -1.0
    trials = []
    for strength in (0.1, 1.0, 10.0):
        model = LogisticRegression(C=strength, class_weight="balanced", max_iter=1000)
        model.fit(scaler.transform(tx), train.y)
        score = model.predict_proba(scaler.transform(vx))[:, 1]
        acc, threshold = select_threshold(validation.y, score)
        trials.append(
            dict(model="features", C=strength, threshold=threshold, balanced_accuracy=acc)
        )
        if acc > best:
            best = acc
            best_linear = dict(C=strength, threshold=threshold)
            np.savez(
                out / "features.npz",
                mean=scaler.mean_,
                scale=scaler.scale_,
                coef=model.coef_[0],
                intercept=model.intercept_[0],
            )
    mean = (
        np.nanmean(train.x, axis=(0, 2, 3), dtype=np.float64).astype(np.float32).reshape(1, 2, 1, 1)
    )
    std = (
        np.nanstd(train.x, axis=(0, 2, 3), dtype=np.float64).astype(np.float32).reshape(1, 2, 1, 1)
    )
    std = np.maximum(std, 1e-6)
    train_x, val_x = tensors(train.x, mean, std), tensors(validation.x, mean, std)
    y = torch.from_numpy(train.y.astype(np.float32))
    net = network()
    optimizer = torch.optim.Adam(net.parameters(), lr=0.001)
    weight = (len(y) - y.sum()) / y.sum()
    loss = nn.BCEWithLogitsLoss(pos_weight=weight)
    best = -1.0
    for epoch in range(1, max(EPOCHS) + 1):
        net.train()
        for ids in torch.randperm(len(y)).split(32):
            optimizer.zero_grad()
            loss(net(train_x[ids]), y[ids]).backward()
            optimizer.step()
        if epoch in EPOCHS:
            acc, threshold = select_threshold(validation.y, cnn_scores(net, val_x))
            trials.append(
                dict(model="cnn", epoch=epoch, threshold=threshold, balanced_accuracy=acc)
            )
            if acc > best:
                best = acc
                best_cnn = dict(epoch=epoch, threshold=threshold)
                torch.save(net.state_dict(), out / "cnn.pt")
    np.savez(out / "cnn_normalisation.npz", mean=mean, std=std)
    return {"features": best_linear, "cnn": best_cnn}, trials


def predict_chips(
    out: Path, chips: np.ndarray, *, product: str, bands: tuple[str, ...]
) -> dict[str, np.ndarray]:
    """Score aligned native-dB chips prepared by centre_chip with the saved pilot models."""
    freeze = json.loads((out / "frozen.json").read_text(encoding="utf-8"))
    if freeze["version"] != "reviewed-centre-v1" or product != freeze["product"]:
        raise ValueError("model requires the calibrated xView3 product")
    if bands != tuple(freeze["channels"]) or not np.issubdtype(chips.dtype, np.floating):
        raise ValueError("model requires ordered floating-point VV/VH backscatter")
    if chips.ndim != 4 or chips.shape[1:] != (2, SIZE, SIZE):
        raise ValueError(f"expected batches of two aligned {SIZE} x {SIZE} radar channels")
    if len(chips) == 0:
        return {name: np.empty(0) for name in ("features", "cnn")}
    if not np.isfinite(chips[:, :, SIZE // 2, SIZE // 2]).all():
        raise ValueError("unscorable chip centre")
    for filename, digest in freeze["model_files"].items():
        if file_hash(out / filename) != digest:
            raise ValueError(f"frozen model file integrity check failed for {filename}")
    with np.load(out / "features.npz", allow_pickle=False) as p:
        linear = expit(((descriptors(chips) - p["mean"]) / p["scale"]) @ p["coef"] + p["intercept"])
    net = network()
    net.load_state_dict(torch.load(out / "cnn.pt", weights_only=True, map_location="cpu"))
    with np.load(out / "cnn_normalisation.npz", allow_pickle=False) as p:
        deep = cnn_scores(net, tensors(chips, p["mean"], p["std"]))
    return {"features": linear, "cnn": deep}


def run(data: Path, out: Path) -> dict:
    torch.set_num_threads(2)
    torch.manual_seed(SEED)
    torch.use_deterministic_algorithms(True)
    with TrainingSet(data, "xview3") as ds:
        train, validation = load_split(ds, "train"), load_split(ds, "validation")
        selection, trials = fit(train, validation, out)
        freeze = dict(
            version="reviewed-centre-v1",
            seed=SEED,
            training_manifest_sha256=ds.manifest_sha256,
            product="xview3-db-10m",
            task="vessel at annotated centre",
            channels=["VV", "VH"],
            crop=SIZE,
            selection_score="validation balanced accuracy",
            thresholds=THRESHOLDS.tolist(),
            selected=selection,
            model_files={
                name: file_hash(out / name)
                for name in ("features.npz", "cnn.pt", "cnn_normalisation.npz")
            },
            validation_trials=trials,
            versions={p: version(p) for p in ("numpy", "scipy", "scikit-learn", "torch")},
        )
        write_json(out / "frozen.json", freeze)
        # Model selection is complete before reading the holdout chips.
        test = load_split(ds, "test")
        results = {}
        records = []
        excluded = []
        for name, part in (("train", train), ("validation", validation), ("test", test)):
            prediction = part.metadata.copy()
            excluded.extend(part.excluded)
            report = {}
            for model, s in predict_chips(
                out, part.x, product="xview3-db-10m", bands=("VV", "VH")
            ).items():
                t = selection[model]["threshold"]
                prediction[f"{model}_score"] = s
                prediction[f"{model}_vessel"] = s >= t
                report[model] = metrics(part.y, s, t)
            results[name] = report
            records.append(prediction)
        pd.concat(records).to_csv(out / "chip_predictions.csv", index=False)
        pd.DataFrame(excluded, columns=[*train.metadata.columns, "reason"]).to_csv(
            out / "excluded.csv", index=False
        )
        summary = dict(
            version=freeze["version"],
            manifest_sha256=ds.manifest_sha256,
            selection=selection,
            metrics=results,
            excluded=len(excluded),
        )
        write_json(out / "summary.json", summary)
        return summary
