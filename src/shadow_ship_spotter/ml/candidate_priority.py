"""Fit review priorities using adjudicated objects and explicitly unlabelled radar background."""

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from sklearn.ensemble import GradientBoostingClassifier

from . import cfar


def training_rows(scans, features):
    rows = []
    rng = np.random.default_rng(4104)
    for scan in scans:
        labels = scan.labels.copy()
        peaks = scan.candidates.copy()
        cfar.associate(labels, peaks, 20.0)
        clean = peaks.loc[
            (peaks.distance_m <= 50) & peaks.outcome.isin(["matched_vessel", "reviewed_non_vessel"])
        ].copy()
        for own, other in (("matched_vessel", "non_vessel"), ("reviewed_non_vessel", "vessel")):
            idx = clean.index[clean.outcome == own]
            coords = labels.loc[labels.target == other, ["row", "col"]]
            if len(idx) and len(coords):
                dist, _ = cKDTree(coords).query(clean.loc[idx, ["row", "col"]])
                clean = clean.drop(idx[dist <= 20])
        # Far from EVERY annotation. This is a sample from the unlabelled distribution,
        # and may contain vessels. Never count it as confirmed negatives in evaluation.
        distance, _ = cKDTree(labels[["row", "col"]]).query(peaks[["row", "col"]])
        far = np.flatnonzero(distance > 25)
        background = peaks.iloc[rng.choice(far, size=min(6000, len(far)), replace=False)].copy()
        background["outcome"] = "unreviewed_background"
        columns = ["scene", "candidate_id", "outcome", *features]
        rows.extend([clean[columns], background[columns]])
    return pd.concat(rows, ignore_index=True)


def fit(scans, features, n_estimators=64, max_depth=3, learning_rate=0.08):
    """Defaults reproduce the frozen v2 ranker."""
    train = training_rows(scans, features)
    masses = {"matched_vessel": 0.50, "reviewed_non_vessel": 0.10, "unreviewed_background": 0.40}
    counts = train.groupby(["scene", "outcome"]).candidate_id.transform("size")
    weight = train.outcome.map(masses) / counts
    if set(train.outcome) != set(masses):
        raise ValueError("priority training needs reviewed vessels, non-vessels and background")
    model = GradientBoostingClassifier(
        init="zero",
        n_estimators=n_estimators,
        learning_rate=learning_rate,
        max_depth=max_depth,
        min_samples_leaf=8,
        random_state=4104,
    )
    model.fit(train[features], train.outcome == "matched_vessel", sample_weight=weight)
    trees = []
    for estimator in model.estimators_[:, 0]:
        t = estimator.tree_
        trees.append(
            dict(
                left=t.children_left.tolist(),
                right=t.children_right.tolist(),
                feature=t.feature.tolist(),
                threshold=t.threshold.tolist(),
                value=t.value.ravel().tolist(),
            )
        )
    return (
        dict(
            features=features,
            trees=trees,
            learning_rate=model.learning_rate,
            max_depth=max_depth,
            counts=train.outcome.value_counts().to_dict(),
            training_scenes=sorted(train.scene.unique()),
        ),
        train,
    )


def scores(peaks, model):
    # Portable tree representation, with no executable model deserialisation.
    values = peaks[model["features"]].to_numpy(dtype=np.float32)
    result = np.zeros(len(values))
    idx = np.arange(len(values))
    for state in model["trees"]:
        left, right, feature, cut, value = [
            np.asarray(state[k]) for k in ("left", "right", "feature", "threshold", "value")
        ]
        nodes = np.zeros(len(values), dtype=int)
        # Models saved before depth was recorded (frozen v2) used depth-3 trees.
        for _ in range(model.get("max_depth", 3)):
            go = idx[left[nodes] >= 0]
            current = nodes[go]
            nodes[go] = np.where(
                values[go, feature[current]] <= cut[current], left[current], right[current]
            )
        result += value[nodes]
    return result * model["learning_rate"]
