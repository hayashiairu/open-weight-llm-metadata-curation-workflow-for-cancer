#!/usr/bin/env python
"""
Model metrics plotting utility.

Purpose:
    Generate bar charts and a precision-recall scatter with iso-F1 curves from a
    metrics CSV (e.g., precision/recall/accuracy/f1). Designed to reproduce the
    notebook `metrics_bars_and_scatters.ipynb` flow in a CLI-friendly, repeatable
    way.

Inputs:
    - CSV file containing at least the columns: precision, recall, accuracy, f1.
    - Optional label column (defaults to `pretty`, falls back to `model_id` or `model`)
      for plot annotations.

Outputs:
    - PNG files under the chosen output directory:
        * bar_{precision|recall|accuracy|f1}.png
        * scatter_precision_recall_iso_f1_zoomed.png
        * scatter_precision_recall_iso_f1_zoomed_no_baseline.png (when applicable)
        * scatter_precision_recall_iso_f1_full_scale.png
        * scatter_precision_recall_iso_f1_full_scale_no_baseline.png (when applicable)
        * scatter_precision_recall_iso_f1_full_scale_from_<min>.png (when --full-scale-axis-min is set)
        * scatter_precision_recall_iso_f1_full_scale_no_baseline_from_<min>.png (when applicable)
        * grouped_metrics_top5_f1.png (top-N + baseline, grouped bars by metric)
    - Optional zip archive collecting the generated PNGs.

Usage examples:
    python scripts/metrics_bars_and_scatters.py \\
        --input model_eval_metrics.csv \\
        --output output/figs

    python scripts/metrics_bars_and_scatters.py \\
        --input model_eval_metrics.csv \\
        --output output/figs \\
        --label-col model \\
        --baseline-label \"Keyword Search Only (Baseline)\" \\
        --iso-levels 0.85 0.9 0.95 \\
        --full-scale-axis-min 0.40
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Iterable, List, Optional

# Ensure writable config/cache locations to avoid font cache warnings in sandboxed envs.
# 既定の出力先がリポジトリ直下の `output/` を汚さないよう、tmp 配下をデフォルトにする。
DEFAULT_MPLCONFIGDIR = Path("tmp/.mpl")
DEFAULT_CACHE_DIR = Path("tmp/.cache")
mplconfig_dir = Path(os.environ.get("MPLCONFIGDIR", DEFAULT_MPLCONFIGDIR))
cache_dir = Path(os.environ.get("XDG_CACHE_HOME", DEFAULT_CACHE_DIR))
os.environ.setdefault("MPLCONFIGDIR", str(mplconfig_dir.resolve()))
os.environ.setdefault("XDG_CACHE_HOME", str(cache_dir.resolve()))
mplconfig_dir.mkdir(parents=True, exist_ok=True)
cache_dir.mkdir(parents=True, exist_ok=True)

import matplotlib

# Headless backend for CLI execution
matplotlib.use("Agg")
import math  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.patches as mpatches  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402


REQUIRED_COLS = ["precision", "recall", "accuracy", "f1"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate bar and scatter plots for model evaluation metrics."
    )
    parser.add_argument(
        "-i",
        "--input",
        type=Path,
        default=None,
        help="Path to metrics CSV. If omitted, will look under --eval-root/output/eval_baseline_run/model_eval_metrics.csv",
    )
    parser.add_argument(
        "--eval-root",
        type=Path,
        default=None,
        help="Root of evaluation directory (default: sibling ../Curation_tools_with_local_LLM_with_AUC_multi_conduct2/evaluation when available).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output directory for images. Default: <eval-root>/output/figs if eval-root is set; otherwise output/figs",
    )
    parser.add_argument(
        "--label-col",
        type=str,
        default="pretty",
        help="Column to use for labels/xticks (fallback to model_id/model)",
    )
    parser.add_argument(
        "--baseline-label",
        type=str,
        default="Keyword Search Only (Baseline)",
        help="Label name to drop for baseline-free scatter plot.",
    )
    parser.add_argument(
        "--iso-levels",
        type=float,
        nargs="+",
        default=[0.85, 0.90, 0.925, 0.95],
        help="List of iso-F1 levels to draw on the scatter plot.",
    )
    parser.add_argument(
        "--zoom-pad-frac",
        type=float,
        default=0.05,
        help="Fractional padding around precision/recall axis limits.",
    )
    parser.add_argument(
        "--full-scale-axis-min",
        type=float,
        default=None,
        help="If set, also generate additional full-scale scatter plots whose axes start from this value (e.g., 0.40).",
    )
    parser.add_argument(
        "--full-scale-axis-max",
        type=float,
        default=1.0,
        help="Upper bound for the full-scale axis-min variant (default: 1.0).",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=300,
        help="DPI for saved figures (default: 300).",
    )
    parser.add_argument(
        "--skip-zip",
        action="store_true",
        help="Do not create a zip archive of generated figures.",
    )
    parser.add_argument(
        "--show",
        action="store_true",
        help="Display plots interactively (useful for debugging).",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=5,
        help="Top-N models by F1 to include in the comparison grid (default: 5).",
    )
    parser.add_argument(
        "--grouped-metrics",
        type=str,
        nargs="+",
        default=["accuracy", "precision", "recall", "f1"],
        help="Metrics shown on the x-axis of grouped bar chart (default: accuracy precision recall f1).",
    )
    parser.add_argument(
        "--grouped-out",
        type=Path,
        default=None,
        help="Output path for grouped metric chart (default: <output>/grouped_metrics_top5_f1.png).",
    )
    return parser.parse_args()


def _axis_tag(value: float) -> str:
    """Filename-friendly tag like 0p40 from 0.40."""
    return f"{value:.2f}".replace(".", "p")


def pretty_name(model: str) -> str:
    """Normalize model names for readability."""
    if not isinstance(model, str):
        return str(model)
    s = model
    # Drop leading provider prefixes like "openai/" when present
    if "/" in s:
        s = s.split("/")[-1]
    # Provider/series normalizations
    s = s.replace("meta-llama", "Llama").replace("meta/llama", "Llama").replace("llama", "Llama")
    s = s.replace("openai/gpt-oss", "GPT-OSS").replace("gpt-oss", "GPT-OSS")
    s = s.replace("qwen/qwen3-4b", "Qwen3-4B")
    s = s.replace("qwen3-next-80b-a3b", "Qwen3-Next-80B-A3B")
    s = s.replace("qwen3-30b-a3b", "Qwen3-30B-A3B")
    # Ensure any remaining 'qwen' prefix is capitalized to 'Qwen'
    if s.startswith("qwen"):
        s = "Q" + s[1:]
    s = s.replace("_high", " (High)").replace("_low", " (Low)").replace("_medium", " (Medium)")
    s = s.replace("-instruct", " (Instruct)").replace("-thinking", " (Thinking)")
    s = s.replace("70b", "70B").replace("20b", "20B").replace("120b", "120B").replace("4b", "4B")
    s = s.replace("/", " ")
    return s


def load_dataframe(csv_path: Path, label_col: str) -> pd.DataFrame:
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV not found: {csv_path.resolve()}")

    df_raw = pd.read_csv(csv_path)
    drop_cols = [c for c in df_raw.columns if str(c).lower().startswith("unnamed") or str(c).strip() == ""]
    df = df_raw.drop(columns=drop_cols)

    if label_col not in df.columns:
        if "model_id" in df.columns:
            df[label_col] = df["model_id"]
        elif "model" in df.columns:
            df[label_col] = df["model"].apply(pretty_name)
        else:
            raise ValueError(f"Label column '{label_col}' not found and no model/model_id columns to fall back on.")

    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"Missing columns: {missing}. Found columns: {list(df.columns)}")

    df[label_col] = df[label_col].astype(str)
    return df


def add_value_labels(ax, rects, fmt="{:.3f}", fontsize=8, dy=2):
    """Attach a text label above each bar in rects, nudging up to avoid overlap."""
    fig = ax.figure
    texts = []
    for r in rects:
        height = r.get_height()
        x = r.get_x() + r.get_width() / 2.0
        t = ax.text(x, height, fmt.format(height), ha="center", va="bottom", fontsize=fontsize, rotation=0, clip_on=False)
        texts.append(t)

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()

    def point_to_data_y(points):
        xpix, ypix = ax.transData.transform((0, 0))
        xpix2, ypix2 = xpix, ypix + points * fig.dpi / 72.0
        _, ydata = ax.transData.inverted().transform((xpix, ypix))
        _, ydata2 = ax.transData.inverted().transform((xpix2, ypix2))
        return ydata2 - ydata

    bump = point_to_data_y(dy)

    order = sorted(range(len(texts)), key=lambda i: rects[i].get_x())
    for i in order:
        txt = texts[i]
        bb = txt.get_window_extent(renderer=renderer)
        for j in order:
            if j >= i:
                break
            other = texts[j]
            bb2 = other.get_window_extent(renderer=renderer)
            if bb.padded(1).overlaps(bb2.padded(1)):
                while bb.padded(1).overlaps(bb2.padded(1)):
                    txt.set_y(txt.get_position()[1] + bump)
                    fig.canvas.draw()
                    bb = txt.get_window_extent(renderer=renderer)

    for r, txt in zip(rects, texts):
        top = r.get_height()
        y = txt.get_position()[1]
        if y <= top:
            txt.set_y(top + bump)


def plot_bar(df: pd.DataFrame, metric: str, label_col: str, out_path: Path, dpi: int, show: bool = False) -> Path:
    if metric not in df.columns:
        raise ValueError(f"Metric '{metric}' not found in dataframe columns.")

    d = df.sort_values(metric, ascending=False)
    width = max(9, min(16, 0.5 * len(d)))
    positions = np.arange(len(d))
    fig, ax = plt.subplots(figsize=(width, 5))
    rects = ax.bar(positions, d[metric])
    ax.set_xticks(positions)
    ax.set_xticklabels(d[label_col], rotation=55, ha="right")
    ax.set_ylabel(metric.capitalize())
    ax.set_title(f"{metric.capitalize()} by Model")
    # add headroom so value labels sit comfortably above bars
    top_val = d[metric].max()
    ax.set_ylim(0, top_val * 1.05 + 0.05)
    add_value_labels(ax, rects, fmt="{:.3f}", fontsize=8, dy=2)
    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=dpi)
    if show:
        plt.show()
    plt.close(fig)
    return out_path


def _calc_marker_radius_data_coords(ax, marker_size: float = 36.0) -> float:
    """
    scatter() のマーカーサイズ (s) に相当する半径をデータ座標で計算する。
    marker_size は scatter() の s 引数と同じ単位（ポイント^2）。
    """
    # マーカーの半径（ポイント）：面積 = π*r^2 なので r = sqrt(s/π)
    radius_points = math.sqrt(marker_size / math.pi)
    # ポイントをインチに変換（1ポイント = 1/72インチ）
    radius_inches = radius_points / 72.0
    # 図の dpi を取得してピクセルに変換
    fig = ax.figure
    dpi = fig.dpi
    radius_pixels = radius_inches * dpi
    # 軸の範囲とサイズからデータ座標に変換
    xlim = ax.get_xlim()
    ylim = ax.get_ylim()
    bbox = ax.get_window_extent(renderer=fig.canvas.get_renderer())
    data_per_pixel_x = (xlim[1] - xlim[0]) / bbox.width
    data_per_pixel_y = (ylim[1] - ylim[0]) / bbox.height
    # 等アスペクト比を想定して平均を使用
    radius_data = radius_pixels * (data_per_pixel_x + data_per_pixel_y) / 2.0
    return radius_data


def plot_iso_f1_zoomed(
    dataframe: pd.DataFrame,
    label_col: str,
    iso_levels: Iterable[float],
    zoom_pad_frac: float,
    path: Path,
    dpi: int,
    title: str = "Precision vs Recall with iso-F1 curves",
    figsize=(9.0, 7.5),
    show: bool = False,
    label_style: str = "legend",  # "legend" or "text"
    marker_size: float = 50.0,  # scatter() の s 引数と同じ単位（デフォルト50）
    baseline_label: Optional[str] = None,
    fixed_scale: bool = False,  # True: 0-1固定, False: データ範囲に基づくズーム
    fixed_xlim: Optional[tuple[float, float]] = None,
    fixed_ylim: Optional[tuple[float, float]] = None,
) -> Path:
    if dataframe.empty:
        raise ValueError("Provided dataframe is empty; cannot plot iso-F1 chart.")

    df_plot = dataframe.copy().sort_values(label_col)
    if baseline_label:
        base_rows = df_plot[df_plot[label_col] == baseline_label]
        non_base_rows = df_plot[df_plot[label_col] != baseline_label]
        df_plot = pd.concat([non_base_rows, base_rows], ignore_index=True)

    if fixed_scale:
        # 常に指定範囲で固定し、どのようなデータでも同じ縮尺で表示する
        xmin, xmax = fixed_xlim if fixed_xlim is not None else (0.0, 1.0)
        ymin, ymax = fixed_ylim if fixed_ylim is not None else (0.0, 1.0)
        if not (0.0 <= xmin < xmax <= 1.0):
            raise ValueError(f"Invalid fixed_xlim={fixed_xlim}; expected 0.0 <= xmin < xmax <= 1.0")
        if not (0.0 <= ymin < ymax <= 1.0):
            raise ValueError(f"Invalid fixed_ylim={fixed_ylim}; expected 0.0 <= ymin < ymax <= 1.0")
    else:
        # データ範囲に基づいてズーム表示（点が見やすい）
        r_min, r_max = df_plot["recall"].min(), df_plot["recall"].max()
        p_min, p_max = df_plot["precision"].min(), df_plot["precision"].max()
        pad_r = zoom_pad_frac * max(1e-9, (r_max - r_min))
        pad_p = zoom_pad_frac * max(1e-9, (p_max - p_min))
        # 最低限の余白を確保
        pad_r = max(pad_r, 0.02)
        pad_p = max(pad_p, 0.02)
        xmin, xmax = max(0.0, r_min - pad_r), min(1.0, r_max + pad_r)
        ymin, ymax = max(0.0, p_min - pad_p), min(1.0, p_max + pad_p)

    fig, ax = plt.subplots(figsize=figsize)

    # Color per model
    colors = plt.cm.tab20.colors
    labels = list(df_plot[label_col])
    label_to_color = {lbl: colors[i % len(colors)] for i, lbl in enumerate(labels)}

    # group by coordinate
    point_groups: dict[tuple[float, float], list[str]] = {}
    for _, row in df_plot.iterrows():
        key = (row["recall"], row["precision"])
        point_groups.setdefault(key, []).append(row[label_col])

    # 軸の範囲を先に設定してからマーカー半径を計算
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("equal", adjustable="box")
    fig.canvas.draw()  # レンダラーを確定

    # scatter と同じサイズになるよう半径を計算
    radius = _calc_marker_radius_data_coords(ax, marker_size=marker_size)

    used_labels = set()
    for (rec, prec), lbls in point_groups.items():
        n = len(lbls)
        if n == 1:
            lbl = lbls[0]
            c = label_to_color[lbl]
            ax.scatter(
                rec,
                prec,
                s=marker_size,
                color=c,
                edgecolors="black",
                linewidths=0.5,
                zorder=2,
                label=lbl if (label_style == "legend" and lbl not in used_labels) else None,
                clip_on=False,
            )
            used_labels.add(lbl)
        else:
            # 複数モデルが重なる場合は扇形に分割表示
            # ズーム版（fixed_scale=False）は0.8倍、固定スケール版（fixed_scale=True）は1.2倍
            wedge_size_multiplier = 0.8 if not fixed_scale else 1.2
            wedge_radius = radius * wedge_size_multiplier
            angle_step = 360.0 / n
            for i, lbl in enumerate(lbls):
                start = i * angle_step
                end = start + angle_step
                wedge = mpatches.Wedge(
                    (rec, prec),
                    r=wedge_radius,
                    theta1=start,
                    theta2=end,
                    facecolor=label_to_color[lbl],
                    edgecolor="black",
                    linewidth=0.5,
                    zorder=3,
                )
                ax.add_patch(wedge)
                if label_style == "legend" and lbl not in used_labels:
                    used_labels.add(lbl)
                    # 凡例用ダミー（scatter と同サイズ）
                    ax.scatter([], [], s=marker_size, color=label_to_color[lbl],
                               edgecolors="black", linewidths=0.5, label=lbl)

    ax.set_xlabel("Recall")
    ax.set_ylabel("Precision")
    # 余白を少し広げてタイトルをグラフから離す
    ax.set_title(title, pad=14)
    ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.7)
    # remove top/right spines per request
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    # F1-isoカーブの計算範囲を決定
    if fixed_scale and fixed_xlim is None and fixed_ylim is None:
        # 固定スケール(0-1)版では、グラフの外まで延長するため範囲を拡張
        r_range = np.linspace(max(0.0001, xmin - 0.1), min(1.0, xmax + 0.1), 800)
        extend_curves = True  # グラフの外に延長
    else:
        # ズーム版/カスタム固定範囲版では通常通りグラフ範囲内のみ
        r_range = np.linspace(max(0.0001, xmin), min(1.0, xmax), 600)
        extend_curves = False
    
    iso_handles_info = []
    if iso_levels:
        min_iso = min(iso_levels)
        max_iso = max(iso_levels)
    else:
        min_iso = 0.0
        max_iso = 1.0
    denom_iso = max(max_iso - min_iso, 1e-6)
    cmap_iso = plt.cm.plasma

    for f in iso_levels:
        r_valid = r_range[r_range > f / 2]
        denom = 2 * r_valid - f
        safe = denom != 0
        r_valid = r_valid[safe]
        denom = denom[safe]
        p_vals = (f * r_valid) / denom
        color = cmap_iso((f - min_iso) / denom_iso)
        # 最高値の iso（例: 0.95）だけは白背景で視認性の高い赤に固定
        if np.isclose(f, max_iso, rtol=1e-5, atol=1e-8):
            color = "#d62728"
        
        if extend_curves:
            # 固定スケール版：グラフの外まで延長表示（clip_on=False）
            # ただし、precisionが1を超える部分は除外
            mask = p_vals <= 1.0
            r_plot, p_plot = r_valid[mask], p_vals[mask]
            if len(r_plot) > 0:
                ax.plot(r_plot, p_plot, linestyle="--", linewidth=1.0, alpha=0.85, clip_on=False, color=color)
                f_label = f"{f:.3f}".rstrip("0").rstrip(".")
        else:
            # ズーム版：通常通りグラフ範囲内のみ
            mask = (p_vals >= ymin) & (p_vals <= min(1.0, ymax))
            r_plot, p_plot = r_valid[mask], p_vals[mask]
            if len(r_plot) > 0:
                ax.plot(r_plot, p_plot, linestyle="--", linewidth=1.0, alpha=0.85, color=color)
                f_label = f"{f:.3f}".rstrip("0").rstrip(".")
        # 凡例用ハンドルを収集（曲線を描いた場合のみ）
        if len(r_plot) > 0:
            iso_handles_info.append(
                (
                    f,
                    f_label,
                    matplotlib.lines.Line2D([], [], linestyle="--", color=color, alpha=0.85),
                )
            )

    model_legend = None
    iso_legend = None
    if label_style == "legend":
        # model legend
        model_legend = ax.legend(
            title="Models",
            bbox_to_anchor=(1.02, 0.5),
            loc="center left",
            frameon=False,
            fontsize=7,
            title_fontsize=8,
        )
        ax.add_artist(model_legend)
        # iso-F1 legend (dashed lines) placed above to avoid重なり with model legend
        if iso_handles_info:
            iso_handles_info_sorted = sorted(iso_handles_info, key=lambda t: t[0], reverse=True)
            iso_handles = [t[2] for t in iso_handles_info_sorted]
            iso_labels_for_legend = [f"F1={t[1]}" for t in iso_handles_info_sorted]
            iso_legend = ax.legend(
                handles=iso_handles,
                labels=iso_labels_for_legend,
                title="iso-F1",
                bbox_to_anchor=(1.02, 1.0),
                loc="upper left",
                frameon=False,
                fontsize=7,
                title_fontsize=8,
            )
    # leave more room on the right for two legends; add top padding for title
    plt.tight_layout(rect=(0, 0, 0.80, 0.96))
    path.parent.mkdir(parents=True, exist_ok=True)
    bbox_extra_artists = [a for a in (model_legend, iso_legend) if a is not None]
    if bbox_extra_artists:
        fig.savefig(path, dpi=dpi, bbox_inches="tight", pad_inches=0.25, bbox_extra_artists=bbox_extra_artists)
    else:
        fig.savefig(path, dpi=dpi, bbox_inches="tight", pad_inches=0.25)
    if show:
        plt.show()
    plt.close(fig)
    return path


def plot_grouped_metrics_with_baseline(
    df: pd.DataFrame,
    label_col: str,
    metrics: List[str],
    top_n: int,
    baseline_label: str,
    out_path: Path,
    dpi: int,
    show: bool = False,
) -> Path:
    """
    Create a grouped bar chart across metrics, including top-N by F1 plus baseline as last entry when present.
    Metrics are shown on the x-axis; for each metric, bars for models are grouped.
    """
    for m in metrics:
        if m not in df.columns:
            raise ValueError(f"Metric '{m}' not found in dataframe columns.")

    df_sorted = df.sort_values("f1", ascending=False)
    df_top = df_sorted.head(max(1, top_n)).copy()

    # Append baseline if not already included and exists
    if (df[label_col] == baseline_label).any() and (df_top[label_col] != baseline_label).all():
        baseline_row = df[df[label_col] == baseline_label].iloc[0]
        df_top = pd.concat([df_top, baseline_row.to_frame().T], ignore_index=True)

    models = df_top[label_col].tolist()
    num_models = len(models)
    x = np.arange(len(metrics))
    # Requested: widen bars (x1.2) to improve visibility
    width = (0.8 / max(num_models, 1)) * 1.2

    fig, ax = plt.subplots(figsize=(12, 6))

    colors = plt.cm.tab10.colors
    baseline_color = "#8c5a4a"
    handles = []
    labels = []

    for idx, model in enumerate(models):
        offsets = (idx - (num_models - 1) / 2) * width
        vals = [df_top.loc[df_top[label_col] == model, m].values[0] for m in metrics]
        color = baseline_color if model == baseline_label else colors[idx % len(colors)]
        rects = ax.bar(x + offsets, vals, width, label=model, color=color)
        # Requested: shrink value label font (0.8x) to reduce overlap
        add_value_labels(ax, rects, fmt="{:.3f}", fontsize=6.4, dy=2)
        handles.append(rects[0])
        labels.append(model)

    ax.set_xticks(x)
    ax.set_xticklabels([m.capitalize() for m in metrics])
    ax.set_ylabel("Score")
    ax.set_ylim(0, max(1.05, df_top[metrics].max().max() * 1.05))
    ax.set_title("Top models (by F1) with baseline")
    ax.legend(handles, labels, title="Models", loc="center left", bbox_to_anchor=(1.02, 0.5))

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=dpi, bbox_inches="tight")
    if show:
        plt.show()
    plt.close(fig)
    return out_path


def create_zip(paths: Iterable[Path], zip_path: Path) -> Path:
    from zipfile import ZipFile

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(zip_path, "w") as z:
        for p in paths:
            if p.exists():
                z.write(p, arcname=p.name)
    return zip_path


def main():
    args = parse_args()

    script_root = Path(__file__).resolve().parents[1]  # model_comparision/
    default_eval_root = script_root.parent / "Curation_tools_with_local_LLM_with_AUC_multi_conduct2" / "evaluation"
    eval_root = args.eval_root if args.eval_root else default_eval_root

    # Resolve input path
    if args.input is not None:
        input_path = args.input
    else:
        input_path = eval_root / "output" / "eval_baseline_run" / "model_eval_metrics.csv"

    # Resolve output path
    if args.output is not None:
        output_dir = args.output
    else:
        output_dir = (eval_root / "output" / "figs") if eval_root else Path("output/figs")

    df = load_dataframe(input_path, args.label_col)

    output_dir.mkdir(parents=True, exist_ok=True)

    outputs: List[Path] = []
    outputs.append(plot_bar(df, "precision", args.label_col, output_dir / "bar_precision.png", dpi=args.dpi, show=args.show))
    outputs.append(plot_bar(df, "recall", args.label_col, output_dir / "bar_recall.png", dpi=args.dpi, show=args.show))
    outputs.append(plot_bar(df, "accuracy", args.label_col, output_dir / "bar_accuracy.png", dpi=args.dpi, show=args.show))
    outputs.append(plot_bar(df, "f1", args.label_col, output_dir / "bar_f1.png", dpi=args.dpi, show=args.show))

    # 散布図の標準キャンバスサイズ（10x10 inch）
    scatter_figsize = (10.0, 10.0)

    # ズーム版（データ範囲に基づく表示、点が見やすい）
    outputs.append(
        plot_iso_f1_zoomed(
            df,
            label_col=args.label_col,
            iso_levels=args.iso_levels,
            zoom_pad_frac=args.zoom_pad_frac,
            path=output_dir / "scatter_precision_recall_iso_f1_zoomed.png",
            dpi=args.dpi,
            title="Precision vs Recall with iso-F1 curves",
            show=args.show,
            figsize=scatter_figsize,
            label_style="legend",
            baseline_label=args.baseline_label,
            fixed_scale=False,
        )
    )

    # 固定スケール版（0-1範囲、比較用）
    outputs.append(
        plot_iso_f1_zoomed(
            df,
            label_col=args.label_col,
            iso_levels=args.iso_levels,
            zoom_pad_frac=args.zoom_pad_frac,
            path=output_dir / "scatter_precision_recall_iso_f1_full_scale.png",
            dpi=args.dpi,
            title="Precision vs Recall with iso-F1 curves (0-1 scale)",
            show=args.show,
            figsize=scatter_figsize,
            label_style="legend",
            baseline_label=args.baseline_label,
            fixed_scale=True,
        )
    )

    # 固定スケール派生版（軸下限を指定した full-scale 版）
    if args.full_scale_axis_min is not None:
        tag = _axis_tag(args.full_scale_axis_min)
        axis_min = float(args.full_scale_axis_min)
        axis_max = float(args.full_scale_axis_max)
        outputs.append(
            plot_iso_f1_zoomed(
                df,
                label_col=args.label_col,
                iso_levels=args.iso_levels,
                zoom_pad_frac=args.zoom_pad_frac,
                path=output_dir / f"scatter_precision_recall_iso_f1_full_scale_from_{tag}.png",
                dpi=args.dpi,
                title=f"Precision vs Recall with iso-F1 curves ({axis_min:.2f}-{axis_max:.2f} scale)",
                show=args.show,
                figsize=scatter_figsize,
                label_style="legend",
                baseline_label=args.baseline_label,
                fixed_scale=True,
                fixed_xlim=(axis_min, axis_max),
                fixed_ylim=(axis_min, axis_max),
            )
        )

    grouped_out = args.grouped_out or (output_dir / "grouped_metrics_top5_f1.png")
    outputs.append(
        plot_grouped_metrics_with_baseline(
            df,
            label_col=args.label_col,
            metrics=args.grouped_metrics,
            top_n=args.top_n,
            baseline_label=args.baseline_label,
            out_path=grouped_out,
            dpi=args.dpi,
            show=args.show,
        )
    )

    # Optional plot without baseline label
    if args.baseline_label and (df[args.label_col] == args.baseline_label).any():
        df_no_base = df[df[args.label_col] != args.baseline_label].copy()
        # ズーム版（no baseline）
        outputs.append(
            plot_iso_f1_zoomed(
                df_no_base,
                label_col=args.label_col,
                iso_levels=args.iso_levels,
                zoom_pad_frac=args.zoom_pad_frac,
                path=output_dir / "scatter_precision_recall_iso_f1_zoomed_no_baseline.png",
                dpi=args.dpi,
                title="Precision vs Recall with iso-F1 curves (no baseline)",
                show=args.show,
                figsize=scatter_figsize,
                label_style="legend",
                fixed_scale=False,
            )
        )
        # 固定スケール版（no baseline）
        outputs.append(
            plot_iso_f1_zoomed(
                df_no_base,
                label_col=args.label_col,
                iso_levels=args.iso_levels,
                zoom_pad_frac=args.zoom_pad_frac,
                path=output_dir / "scatter_precision_recall_iso_f1_full_scale_no_baseline.png",
                dpi=args.dpi,
                title="Precision vs Recall with iso-F1 curves (0-1 scale, no baseline)",
                show=args.show,
                figsize=scatter_figsize,
                label_style="legend",
                fixed_scale=True,
            )
        )
        # 固定スケール派生版（軸下限を指定した full-scale no-baseline 版）
        if args.full_scale_axis_min is not None:
            tag = _axis_tag(args.full_scale_axis_min)
            axis_min = float(args.full_scale_axis_min)
            axis_max = float(args.full_scale_axis_max)
            outputs.append(
                plot_iso_f1_zoomed(
                    df_no_base,
                    label_col=args.label_col,
                    iso_levels=args.iso_levels,
                    zoom_pad_frac=args.zoom_pad_frac,
                    path=output_dir / f"scatter_precision_recall_iso_f1_full_scale_no_baseline_from_{tag}.png",
                    dpi=args.dpi,
                    title=f"Precision vs Recall with iso-F1 curves ({axis_min:.2f}-{axis_max:.2f} scale, no baseline)",
                    show=args.show,
                    figsize=scatter_figsize,
                    label_style="legend",
                    fixed_scale=True,
                    fixed_xlim=(axis_min, axis_max),
                    fixed_ylim=(axis_min, axis_max),
                )
            )

    if not args.skip_zip:
        zip_path = output_dir / "all_charts.zip"
        create_zip(outputs, zip_path)

    print(f"[INFO] Generated {len(outputs)} figure(s) in {output_dir.resolve()}")
    if not args.skip_zip:
        print(f"[INFO] Archived figures -> {zip_path.resolve()}")


if __name__ == "__main__":
    main()
