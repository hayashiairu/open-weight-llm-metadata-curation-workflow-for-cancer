#!/usr/bin/env python
"""Aggregate and visualize reasoning step runtimes across models.

This script scans model output directories (e.g. out/<timestamp>/<model>/.../logs)
for TSV files that contain an ``ElapsedSeconds`` column (default pattern:
``step6_reasoning_metrics.tsv``). It then aggregates runtime statistics per model
and optionally per reasoning effort, writing summary tables and generating
comparison plots.

Usage example:

    python scripts/analyze_reasoning_runtime.py \
        --input-root out/20251009_193440 \
        --output-dir output/runtime_analysis \
        --group-by-effort

The script is workflow-agnostic and can be executed independently.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import matplotlib

# Ensure we can render without a display (CLI usage)
matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd


DEFAULT_PATTERN = "step6_reasoning_metrics.tsv"
DEFAULT_REF_TABLE = Path(__file__).resolve().parents[1] / "evaluation" / "input" / "LLM_lists_ref_table.csv"
OPEN_LABEL = "Open-weight"
CLOSED_LABEL = "Closed"
UNKNOWN_LABEL = "Unkown label"


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Aggregate reasoning runtimes across models and visualize results"
    )
    parser.add_argument(
        "--input-root",
        required=True,
        type=Path,
        help="Root directory containing per-model outputs (e.g. out/20251009_193440)",
    )
    parser.add_argument(
        "--pattern",
        default=DEFAULT_PATTERN,
        help="Filename pattern to search for (default: step6_reasoning_metrics.tsv)",
    )
    parser.add_argument(
        "--output-dir",
        default=Path("output/runtime_analysis"),
        type=Path,
        help="Base directory to write analysis results (default: output/runtime_analysis)",
    )
    parser.add_argument(
        "--model-ref-table",
        type=Path,
        default=DEFAULT_REF_TABLE,
        help="Model reference table CSV (default: evaluation/input/LLM_lists_ref_table.csv)",
    )
    parser.add_argument(
        "--group-by-effort",
        dest="group_by_effort",
        action="store_true",
        help="Include reasoning effort in the aggregated summary tables and plots (default)",
    )
    parser.add_argument(
        "--no-group-by-effort",
        dest="group_by_effort",
        action="store_false",
        help="Disable grouping by reasoning effort",
    )
    parser.set_defaults(group_by_effort=True)
    parser.add_argument(
        "--top-n",
        type=int,
        default=0,
        help="Limit bar chart to top-N models by total elapsed time (0 = all)",
    )
    parser.add_argument(
        "--no-plots",
        action="store_true",
        help="Skip figure generation (still writes summary tables)",
    )
    parser.add_argument(
        "--include-errors",
        action="store_true",
        help="エラー行（Status が success 以外）も集計に含める。既定は除外。",
    )
    return parser.parse_args(argv)


def normalize_access_label(value: str) -> str:
    lowered = value.strip().lower()
    if "open" in lowered:
        return OPEN_LABEL
    if "closed" in lowered:
        return CLOSED_LABEL
    return UNKNOWN_LABEL


def load_model_access_table(path: Path) -> Dict[str, str]:
    if not path.is_file():
        print(f"[WARN] Model reference table not found: {path}", file=sys.stderr)
        return {}
    try:
        df = pd.read_csv(path)
    except Exception as exc:
        print(f"[WARN] Failed to read model reference table {path}: {exc}", file=sys.stderr)
        return {}

    columns = {str(col).strip().lower(): col for col in df.columns}
    name_col = columns.get("model name")
    type_col = columns.get("open-weight model or closed model")
    if not name_col or not type_col:
        print(
            f"[WARN] Reference table is missing required columns: {path}",
            file=sys.stderr,
        )
        return {}

    mapping: Dict[str, str] = {}
    for _, row in df.iterrows():
        raw_name = row.get(name_col)
        if raw_name is None or pd.isna(raw_name):
            continue
        name = str(raw_name).strip()
        if not name:
            continue
        raw_type = row.get(type_col)
        if raw_type is None or pd.isna(raw_type):
            label = UNKNOWN_LABEL
        else:
            label = normalize_access_label(str(raw_type))
        mapping[name] = label
    return mapping


def find_metric_files(root: Path, pattern: str) -> List[Path]:
    return sorted(root.rglob(pattern))


def resolve_model_display(model_dir: Path) -> str:
    """Return a human-readable model name if available."""

    info_path = model_dir / "logs" / "model_info.json"
    if info_path.is_file():
        try:
            data = json.loads(info_path.read_text(encoding="utf-8"))
            for key in ("effective_name", "configured_name", "model_name"):
                value = data.get(key)
                if value:
                    return str(value)
        except Exception:
            pass
    return model_dir.name


def extract_effort(rel_parts: List[str]) -> Optional[str]:
    for part in rel_parts[1:]:
        if part.startswith("reasoning_"):
            return part[len("reasoning_") :]
    return None


def load_metrics(files: List[Path], root: Path, include_errors: bool) -> pd.DataFrame:
    records: List[Dict[str, object]] = []

    for path in files:
        try:
            df = pd.read_csv(path, sep="\t")
        except Exception as exc:
            print(f"[WARN] Failed to read {path}: {exc}", file=sys.stderr)
            continue

        if "ElapsedSeconds" not in df.columns:
            print(f"[WARN] Missing 'ElapsedSeconds' column in {path}", file=sys.stderr)
            continue

        rel_parts = path.relative_to(root).parts
        if not rel_parts:
            continue
        model_slug = rel_parts[0]
        model_dir = root / model_slug
        model_display = resolve_model_display(model_dir)
        effort = extract_effort(list(rel_parts))

        has_project = "Accession" in df.columns

        for idx, row in df.iterrows():
            status_ok = True
            if "Status" in df.columns and not include_errors:
                status_val = str(row.get("Status", "")).strip().lower()
                if status_val and status_val not in {"success", "ok", "completed", "done"}:
                    status_ok = False
            if not status_ok:
                continue
            try:
                elapsed = float(row["ElapsedSeconds"])
            except Exception:
                continue

            records.append(
                {
                    "model_slug": model_slug,
                    "model": model_display,
                    "effort": effort or "",
                    "file": str(path),
                    "row_index": idx,
                    "project_id": str(row["Accession"]).strip() if has_project else None,
                    "elapsed_seconds": elapsed,
                }
            )

    if not records:
        return pd.DataFrame()

    df_all = pd.DataFrame(records)
    # Normalize empty effort to NaN for cleaner grouping
    df_all.loc[df_all["effort"].eq(""), "effort"] = pd.NA
    return df_all


def average_per_project(df_all: pd.DataFrame) -> pd.DataFrame:
    """同一プロジェクトIDの複数試行がある場合は平均で1行にまとめる。"""
    if "project_id" not in df_all.columns:
        return df_all
    if df_all["project_id"].isna().all():
        return df_all
    grouped = (
        df_all.groupby(["model", "model_slug", "effort", "project_id"], dropna=False)
        .agg(
            elapsed_seconds=("elapsed_seconds", "mean"),
            attempt_count=("elapsed_seconds", "count"),
        )
        .reset_index()
    )
    return grouped


def summarize(df: pd.DataFrame, group_cols: List[str]) -> pd.DataFrame:
    agg = (
        df.groupby(group_cols, dropna=False)
        .agg(
            total_seconds=("elapsed_seconds", "sum"),
            mean_seconds=("elapsed_seconds", "mean"),
            median_seconds=("elapsed_seconds", "median"),
            min_seconds=("elapsed_seconds", "min"),
            max_seconds=("elapsed_seconds", "max"),
            step_count=("elapsed_seconds", "count"),
        )
        .reset_index()
        .sort_values("total_seconds", ascending=False)
    )
    return agg


def format_seconds(seconds: float) -> str:
    return f"{seconds:.2f}s ({seconds/60:.2f}m)"


def print_summary(agg: pd.DataFrame, group_label: str) -> None:
    print("\n=== Runtime summary:", group_label, "===")
    for _, row in agg.iterrows():
        if "model_effort" in row and str(row["model_effort"]).strip():
            label = str(row["model_effort"]).strip()
        else:
            base = str(row.get("model", ""))
            effort = str(row.get("effort", "")).strip()
            label = base if not effort else f"{base} ({effort})"
        print(
            f"- {label}: total {format_seconds(row['total_seconds'])}, "
            f"mean {row['mean_seconds']:.2f}s, steps {int(row['step_count'])}"
        )


def ensure_output_dir(base: Path) -> Path:
    # 固定ディレクトリに出力し、既存ファイルは上書きする
    target = base
    target.mkdir(parents=True, exist_ok=True)
    (target / "figs").mkdir(parents=True, exist_ok=True)
    return target


def save_tables(
    df_all: pd.DataFrame,
    output_dir: Path,
    agg_model: pd.DataFrame,
    agg_model_effort: Optional[pd.DataFrame],
) -> None:
    df_all.to_csv(output_dir / "runtime_records.tsv", sep="\t", index=False)

    combined = agg_model.copy()
    combined = combined.assign(effort="")

    models_with_effort: set[str] = set()

    if agg_model_effort is not None:
        agg_write = agg_model_effort.copy()
        agg_write["effort"] = agg_write["effort"].fillna("")
        models_with_effort = set(agg_write["model_slug"].unique())
        combined = combined[~combined["model_slug"].isin(models_with_effort)].reset_index(drop=True)
        combined = pd.concat([combined, agg_write], ignore_index=True)

    combined.to_csv(
        output_dir / "runtime_summary_by_model_effort.tsv", sep="\t", index=False
    )


def order_by_access(
    data: pd.DataFrame, model_access_map: Dict[str, str], unknown_label: str
) -> pd.DataFrame:
    if data.empty:
        return data
    ordered = data.copy()
    ordered["model_access"] = ordered["model_slug"].map(model_access_map).fillna(unknown_label)
    rank_map = {OPEN_LABEL: 0, CLOSED_LABEL: 1, unknown_label: 2}
    ordered["access_rank"] = ordered["model_access"].map(rank_map).fillna(2)
    ordered = ordered.sort_values(["access_rank", "total_seconds"], ascending=[True, False])
    return ordered


def add_open_closed_markers(
    ax: plt.Axes, model_access_order: List[str], zero_based: bool
) -> None:
    open_count = sum(label == OPEN_LABEL for label in model_access_order)
    closed_count = sum(label == CLOSED_LABEL for label in model_access_order)

    if open_count > 0 and closed_count > 0:
        boundary = open_count - 0.5 if zero_based else open_count + 0.5
        ax.axvline(boundary, linestyle="--", color="#999999", linewidth=1, zorder=0)

    label_y = 0.97
    if open_count > 0:
        center = (open_count - 1) / 2 if zero_based else (open_count + 1) / 2
        ax.text(
            center,
            label_y,
            OPEN_LABEL,
            transform=ax.get_xaxis_transform(),
            ha="center",
            va="top",
            fontsize=9,
            color="#555555",
        )
    if closed_count > 0:
        start = open_count
        center = start + (closed_count - 1) / 2 if zero_based else start + (closed_count + 1) / 2
        ax.text(
            center,
            label_y,
            CLOSED_LABEL,
            transform=ax.get_xaxis_transform(),
            ha="center",
            va="top",
            fontsize=9,
            color="#555555",
        )


def plot_bar_total(
    agg_model: pd.DataFrame,
    agg_model_effort: Optional[pd.DataFrame],
    output_dir: Path,
    top_n: int,
    use_effort: bool,
    model_access_map: Dict[str, str],
    unknown_label: str,
) -> None:
    if use_effort and agg_model_effort is not None and not agg_model_effort.empty:
        data = agg_model_effort.copy()
        data["effort"] = data["effort"].fillna("")
        data["label"] = data.apply(
            lambda row: row["model"] if not row["effort"] else f"{row['model']} ({row['effort']})",
            axis=1,
        )
        data = data.sort_values("total_seconds", ascending=False)
        if top_n > 0:
            data = data.head(top_n)
        if data.empty:
            return
        data = order_by_access(data, model_access_map, unknown_label)
        fig, ax = plt.subplots(figsize=(12, 6))
        ax.bar(range(len(data)), data["total_seconds"], color="#4C72B0")
        ax.set_xticks(range(len(data)))
        ax.set_xticklabels(data["label"], rotation=20, ha="right")
        ax.set_ylabel("Total elapsed seconds")
        ax.set_title("Total runtime by model")
        # add headroom for value labels to avoid clipping
        ymax = data["total_seconds"].max()
        # 棒と上枠の間に少しだけ余白を確保（先ほど縮めた分から+3%程度戻す）
        ax.set_ylim(0, ymax * 1.08 if ymax > 0 else 1)
        ax.margins(x=0.02, y=0.03)
        for idx, value in enumerate(data["total_seconds"]):
            minutes = value / 60.0
            ax.text(
                idx,
                value * 1.01,
                f"{value:.1f}s\n({minutes:.2f} min)",
                ha="center",
                va="bottom",
                fontsize=6.2,
            )
        add_open_closed_markers(ax, data["model_access"].tolist(), zero_based=True)
        plt.tight_layout(pad=0.4)
        plt.savefig(output_dir / "figs" / "runtime_total_by_model_effort.png", dpi=300)
        plt.close(fig)
        return

    if agg_model.empty:
        return

    data = agg_model.sort_values("total_seconds", ascending=False)
    if top_n > 0:
        data = data.head(top_n)
    data = order_by_access(data, model_access_map, unknown_label)
    fig, ax = plt.subplots(figsize=(12, 6))
    ax.bar(data["model"], data["total_seconds"], color="#4C72B0")
    ax.set_ylabel("Total elapsed seconds")
    ax.set_title("Total runtime by model")
    plt.setp(ax.get_xticklabels(), rotation=20, ha="right")
    ymax = data["total_seconds"].max()
    # effortなし版も同じヘッドルームを設定
    ax.set_ylim(0, ymax * 1.08 if ymax > 0 else 1)
    ax.margins(x=0.02, y=0.03)
    for idx, value in enumerate(data["total_seconds"]):
        ax.text(idx, value * 1.01, f"{value:.1f}s", ha="center", va="bottom", fontsize=6.2)
    add_open_closed_markers(ax, data["model_access"].tolist(), zero_based=True)
    plt.tight_layout(pad=0.4)
    plt.savefig(output_dir / "figs" / "runtime_total_by_model.png", dpi=300)
    plt.close(fig)


def plot_box(
    df_plot: pd.DataFrame,
    label_column: str,
    output_dir: Path,
    title: str,
    order_labels: Optional[List[str]] = None,
    order_access: Optional[List[str]] = None,
) -> None:
    if df_plot.empty:
        return

    # 縦方向を 1.2 倍に拡張して箱ひげが潰れにくいようにする
    fig, ax = plt.subplots(figsize=(12, 7.2))

    if order_labels:
        # order_labels に従って並べ替え、データが無いラベルは除外
        data = []
        labels = []
        access_order: List[str] = []
        for idx, lbl in enumerate(order_labels):
            vals = df_plot.loc[df_plot[label_column] == lbl, "elapsed_seconds"].dropna().values
            if len(vals) == 0:
                continue
            data.append(vals)
            labels.append(lbl)
            if order_access is not None and idx < len(order_access):
                access_order.append(order_access[idx])
        if not data:
            plt.close(fig)
            return
        ax.boxplot(data, labels=labels, vert=True)
        if order_access is not None:
            add_open_closed_markers(ax, access_order, zero_based=False)
    else:
        df_plot.boxplot(column="elapsed_seconds", by=label_column, ax=ax)
        plt.suptitle("")

    ax.set_ylabel("Elapsed seconds")
    # 下端は 0 に固定し、余白を最小化
    ax.set_ylim(bottom=0)
    ax.set_title(title)
    plt.xticks(rotation=25, ha="right")
    plt.tight_layout(pad=0.6)
    plt.savefig(output_dir / "figs" / "runtime_box_model.png", dpi=300)
    plt.close(fig)


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = parse_args(argv)

    input_root = args.input_root
    if not input_root.is_dir():
        print(f"[ERROR] Input root not found: {input_root}", file=sys.stderr)
        return 1

    metric_files = find_metric_files(input_root, args.pattern)
    if not metric_files:
        print(f"[ERROR] No files matching pattern '{args.pattern}' under {input_root}", file=sys.stderr)
        return 1

    df_raw = load_metrics(metric_files, input_root, include_errors=args.include_errors)
    if df_raw.empty:
        print("[ERROR] No valid metric records found.", file=sys.stderr)
        return 1

    df_all = average_per_project(df_raw)
    if df_all.empty:
        print("[ERROR] No valid metric records found.", file=sys.stderr)
        return 1

    output_dir = ensure_output_dir(args.output_dir)

    model_access_map = load_model_access_table(args.model_ref_table)
    if not model_access_map:
        print(
            f"[WARN] Model reference table is empty; all models will be tagged as '{UNKNOWN_LABEL}'.",
            file=sys.stderr,
        )
    else:
        available_slugs = set(df_all["model_slug"].dropna().unique())
        unknown_slugs = sorted(available_slugs - set(model_access_map.keys()))
        if unknown_slugs:
            print(
                f"[WARN] Model slug not in reference table (assigned '{UNKNOWN_LABEL}'): {', '.join(unknown_slugs)}",
                file=sys.stderr,
            )

    agg_model = summarize(df_all, ["model", "model_slug"])
    agg_effort = None

    df_summary = None
    if args.group_by_effort:
        effort_presence = df_all.groupby("model_slug")["effort"].transform(lambda s: s.notna().any())
        df_summary = df_all[(~effort_presence) | df_all["effort"].notna()].copy()
        df_summary["effort"] = df_summary["effort"].fillna("")
        df_summary["model_effort"] = df_summary.apply(
            lambda row: row["model"] if not row["effort"] else f"{row['model']} ({row['effort']})",
            axis=1,
        )
        agg_effort = summarize(df_summary, ["model", "model_slug", "effort"])
        agg_effort["effort"] = agg_effort["effort"].fillna("")
        agg_effort["model_effort"] = agg_effort.apply(
            lambda row: row["model"] if not row["effort"] else f"{row['model']} ({row['effort']})",
            axis=1,
        )

    save_tables(df_all, output_dir, agg_model, agg_effort)
    # by model は冗長なので、effort がある場合は by model & effort のみ表示する
    if agg_effort is not None:
        print_summary(agg_effort, "by model & effort")
    else:
        print_summary(agg_model, "by model")

    if not args.no_plots:
        plot_bar_total(
            agg_model,
            agg_effort,
            output_dir,
            args.top_n,
            args.group_by_effort,
            model_access_map,
            UNKNOWN_LABEL,
        )
        if args.group_by_effort and df_summary is not None:
            df_box = df_summary[["elapsed_seconds", "model_effort"]].copy()
            order_effort = None
            order_access = None
            if agg_effort is not None:
                ordered = order_by_access(agg_effort, model_access_map, UNKNOWN_LABEL)
                order_effort = ordered["model_effort"].tolist()
                order_access = ordered["model_access"].tolist()
            plot_box(
                df_box,
                "model_effort",
                output_dir,
                "Elapsed time distribution by model",
                order_labels=order_effort,
                order_access=order_access,
            )
        else:
            df_box = df_all[["elapsed_seconds", "model"]].copy()
            df_box = df_box.rename(columns={"model": "model_label"})
            ordered = order_by_access(agg_model, model_access_map, UNKNOWN_LABEL)
            order_model = ordered["model"].tolist()
            order_access = ordered["model_access"].tolist()
            plot_box(
                df_box,
                "model_label",
                output_dir,
                "Elapsed time distribution by model",
                order_labels=order_model,
                order_access=order_access,
            )

    print(f"\n[INFO] Analysis complete. Results written to {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
