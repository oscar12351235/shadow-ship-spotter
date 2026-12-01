"""Reproducible, blinded paired radar patches for the Lagos v1 candidate audit."""

from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from matplotlib.figure import Figure
from rasterio.windows import Window

from ..data.download import file_hash
from ..data.storage import write_json
from .cfar import LAGOS

SEED = 4104


def sample(candidates, labels):
    rng = np.random.default_rng(SEED)
    unlabeled = candidates[candidates.outcome == "unassociated"].sort_values(
        ["power_ratio", "candidate_id"]
    )
    samples = []
    for quartile, chunk in enumerate(np.array_split(np.arange(len(unlabeled)), 4), 1):
        chosen = rng.choice(chunk, size=min(6, len(chunk)), replace=False)
        for r in unlabeled.iloc[chosen].itertuples():
            samples.append(("original_unassociated", quartile, r.candidate_id, r.row, r.col))
    excluded = labels[(labels.target == "vessel") & ~labels.scored].sort_values("review_id")
    for r in excluded.iloc[
        rng.choice(len(excluded), min(8, len(excluded)), replace=False)
    ].itertuples():
        samples.append(("original_excluded_vessel", 0, r.review_id, r.row, r.col))
    result = pd.DataFrame(
        samples, columns=["sample", "brightness_quartile", "original_id", "row", "col"]
    )
    result = result.iloc[rng.permutation(len(result))].reset_index(drop=True)
    result["patch"] = [f"P{i+1:02d}" for i in range(len(result))]
    return result


def make_review(data: Path, baseline: Path, out: Path) -> None:
    out.mkdir()
    original = pd.read_csv(baseline / "candidates.csv")
    labels = pd.read_csv(baseline / "reviewed_labels.csv")
    items = sample(original, labels)
    items.to_csv(out / "sampling_key.csv", index=False)
    assets = data / "raw/xview3/scenes" / LAGOS / LAGOS
    with rasterio.open(assets / "VV_dB.tif") as vv, rasterio.open(assets / "VH_dB.tif") as vh:
        for page, i in enumerate(range(0, len(items), 8), 1):
            fig = Figure(figsize=(15, 10), layout="constrained")
            axes = fig.subplots(4, 6)
            for ax in axes.flat:
                ax.axis("off")
            for j, r in enumerate(items.iloc[i : i + 8].itertuples()):
                for v, (band, side, title) in enumerate(
                    ((vv, 240, "VV context"), (vv, 64, "VV"), (vh, 64, "VH"))
                ):
                    ax = axes[j // 2, (j % 2) * 3 + v]
                    window = Window(r.col - side // 2, r.row - side // 2, side, side)
                    image = band.read(
                        1, window=window, masked=True, boundless=True, out_dtype="float32"
                    )
                    if image.count():
                        lo, hi = np.percentile(image.compressed(), [2, 99.5])
                        ax.imshow(
                            image,
                            cmap="gray",
                            vmin=lo,
                            vmax=max(lo + 1, hi),
                            interpolation="nearest",
                        )
                    ax.set_title(f"{r.patch}  {title}", fontsize=10)
                    c = side // 2
                    for sign in (-1, 1):
                        ax.plot(
                            [c + side * 0.05 * sign, c + side * 0.09 * sign],
                            [c, c],
                            color="#ff9850",
                            lw=0.8,
                        )
                        ax.plot(
                            [c, c],
                            [c + side * 0.05 * sign, c + side * 0.09 * sign],
                            color="#ff9850",
                            lw=0.8,
                        )
            fig.savefig(out / f"patches-{page}.png", dpi=100)
    write_json(
        out / "receipt.json",
        dict(
            seed=SEED,
            baseline_sha256=file_hash(baseline / "candidates.csv"),
            labels_sha256=file_hash(baseline / "reviewed_labels.csv"),
        ),
    )
    revised = data / "processed/ml-pilot/v2/candidates/lagos/reviewed_labels.csv"
    if revised.is_file():
        compare_coverage(assets / "VV_dB.tif", labels, revised, out)


def compare_coverage(native_raster: Path, original: pd.DataFrame, revised_file: Path, out: Path):
    """Show the same nearshore window and the same reviewed vessel centres in both runs."""
    from rasterio.enums import Resampling

    revised = pd.read_csv(revised_file)
    joined = original[original.target == "vessel"].merge(
        revised[["review_id", "outcome", "shore_km"]],
        on="review_id",
        suffixes=("_old", "_new"),
        how="left",
        validate="one_to_one",
    )
    if joined.outcome_new.isna().any():
        raise ValueError("the candidate runs have different reviewed vessel inventories")
    joined.to_csv(out / "vessel_comparison.csv", index=False)
    recovered = joined[
        joined.outcome_old.eq("excluded_from_scoring") & joined.outcome_new.eq("matched_vessel")
    ]
    if recovered.empty:
        return
    # Centre both panels on the 4,096-pixel grid cell with the most recovered centres.
    counts = recovered.groupby([recovered.row // 4096, recovered.col // 4096]).size()
    grid_y, grid_x = counts.idxmax()
    with rasterio.open(native_raster) as src:
        x, y = int(grid_x * 4096), int(grid_y * 4096)
        w, h = min(4096, src.width - x), min(4096, src.height - y)
        image = src.read(
            1,
            window=Window(x, y, w, h),
            masked=True,
            out_dtype="float32",
            out_shape=(768, 768),
            resampling=Resampling.average,
        )
    fig = Figure(figsize=(13, 6), layout="constrained")
    local = joined[joined.row.between(y, y + h - 1) & joined.col.between(x, x + w - 1)]
    for ax, field, name in zip(
        fig.subplots(1, 2), ("outcome_old", "outcome_new"), ("Original", "Revised"), strict=True
    ):
        ax.imshow(
            image,
            cmap="gray",
            vmin=-26,
            vmax=0,
            extent=(x - 0.5, x + w - 0.5, y + h - 0.5, y - 0.5),
        )
        for value, symbol, color, description in (
            ("matched_vessel", "o", "#4cdf98", "Credited"),
            ("missed", "+", "#ffad45", "Missed"),
            ("excluded_from_scoring", "x", "#c88bf7", "Outside scored area"),
        ):
            sub = local[local[field] == value]
            ax.scatter(
                sub.col,
                sub.row,
                marker=symbol,
                s=21,
                linewidths=0.8,
                facecolors="none" if symbol == "o" else color,
                color=color,
                label=f"{description} ({len(sub)})",
            )
        ax.set(
            xlim=(x, x + w), ylim=(y + h, y), title=name, xlabel="Image column", ylabel="Image row"
        )
        ax.legend(loc="lower right", fontsize=8)
    fig.suptitle("Lagos harbour area with the most newly credited vessel centres")
    fig.savefig(out / "lagos-before-after.png", dpi=140)
