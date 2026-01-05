#!/usr/bin/env python
"""
テスト用: iso-F1 散布図の軸下限を 0.40 にして再生成する。

Purpose:
    `evaluation/output/figs/scatter_precision_recall_iso_f1_full_scale*.png` の派生版として、
    Recall/Precision の両軸を [axis-min, axis-max] に固定した PNG を生成する。

Assumptions:
    - 入力CSVには少なくとも precision/recall/accuracy/f1 列が存在すること。
    - ラベル列は `--label-col` で指定し、存在しない場合は metrics_bars_and_scatters 側のフォールバックに従う。

Inputs:
    - --input: metrics CSV (default: evaluation/output/eval_baseline_run/model_eval_metrics.csv)

Outputs:
    - <output>/scatter_precision_recall_iso_f1_full_scale_from_<min>.png
    - <output>/scatter_precision_recall_iso_f1_full_scale_no_baseline_from_<min>.png (baseline が存在する場合)

Usage:
    python scripts/test_scatter_axis_min_0p40.py \
      --input evaluation/output/eval_baseline_run/model_eval_metrics.csv \
      --output evaluation/output/figs \
      --axis-min 0.40
"""

from __future__ import annotations

import argparse
from pathlib import Path

from metrics_bars_and_scatters import load_dataframe, plot_iso_f1_zoomed


def _axis_tag(value: float) -> str:
    return f"{value:.2f}".replace(".", "p")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate iso-F1 scatter plots with axes starting from a specified minimum (test script)."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("evaluation/output/eval_baseline_run/model_eval_metrics.csv"),
        help="Path to metrics CSV (default: evaluation/output/eval_baseline_run/model_eval_metrics.csv).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("evaluation/output/figs"),
        help="Output directory for images (default: evaluation/output/figs).",
    )
    parser.add_argument(
        "--label-col",
        type=str,
        default="pretty",
        help="Column to use for labels (default: pretty).",
    )
    parser.add_argument(
        "--baseline-label",
        type=str,
        default="Keyword Search Only (Baseline)",
        help="Label name to treat as baseline when generating baseline-free plot.",
    )
    parser.add_argument(
        "--iso-levels",
        type=float,
        nargs="+",
        default=[0.85, 0.90, 0.925, 0.95],
        help="List of iso-F1 levels to draw on the scatter plot.",
    )
    parser.add_argument(
        "--axis-min",
        type=float,
        default=0.40,
        help="Lower bound for both axes (default: 0.40).",
    )
    parser.add_argument(
        "--axis-max",
        type=float,
        default=1.00,
        help="Upper bound for both axes (default: 1.00).",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=300,
        help="DPI for saved figures (default: 300).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    df = load_dataframe(args.input, args.label_col)
    args.output.mkdir(parents=True, exist_ok=True)

    tag = _axis_tag(args.axis_min)
    fixed_xlim = (args.axis_min, args.axis_max)
    fixed_ylim = (args.axis_min, args.axis_max)

    out_full = args.output / f"scatter_precision_recall_iso_f1_full_scale_from_{tag}.png"
    out_no_base = args.output / f"scatter_precision_recall_iso_f1_full_scale_no_baseline_from_{tag}.png"

    title_suffix = f"{args.axis_min:.2f}-{args.axis_max:.2f} scale"

    plot_iso_f1_zoomed(
        df,
        label_col=args.label_col,
        iso_levels=args.iso_levels,
        zoom_pad_frac=0.05,
        path=out_full,
        dpi=args.dpi,
        title=f"Precision vs Recall with iso-F1 curves ({title_suffix})",
        figsize=(10.0, 10.0),
        label_style="legend",
        baseline_label=args.baseline_label,
        fixed_scale=True,
        fixed_xlim=fixed_xlim,
        fixed_ylim=fixed_ylim,
    )

    if (df[args.label_col] == args.baseline_label).any():
        df_no_base = df[df[args.label_col] != args.baseline_label].copy()
        plot_iso_f1_zoomed(
            df_no_base,
            label_col=args.label_col,
            iso_levels=args.iso_levels,
            zoom_pad_frac=0.05,
            path=out_no_base,
            dpi=args.dpi,
            title=f"Precision vs Recall with iso-F1 curves ({title_suffix}, no baseline)",
            figsize=(10.0, 10.0),
            label_style="legend",
            fixed_scale=True,
            fixed_xlim=fixed_xlim,
            fixed_ylim=fixed_ylim,
        )
        print(f"[INFO] Generated: {out_full.resolve()}")
        print(f"[INFO] Generated: {out_no_base.resolve()}")
    else:
        print(f"[INFO] Generated: {out_full.resolve()}")
        print(f"[WARN] Baseline label not found; skipped: {out_no_base.name}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

