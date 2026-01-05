#!/usr/bin/env python
"""
Analyze treatment_scores: compare Precision / Recall / F1 between all and high-confidence scores.

Outputs:
  - all_vs_high_confidence_metrics.tsv  (precision/recall/f1 all vs high-confidence-only)
  - all_vs_high_confidence_precision.png
  - all_vs_high_confidence_recall.png
  - all_vs_high_confidence_f1.png
  - score_histograms.png
  - score_histograms_grouped.png
  - score_histogram_bins.tsv (when --save-hist-table)
"""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import math
import statistics
from collections import defaultdict

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ImportError as exc:  # pragma: no cover
    raise SystemExit("matplotlib is required. Install with `python -m pip install matplotlib`.") from exc


TARGET_TSV = "bioproject_analysis_results_all.tsv"
BASELINE_PREFIX = "Keyword Search Only (Baseline)"


@dataclass
class ModelScores:
    name: str
    values: List[float]
    scores_by_project: Dict[str, float]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="treatment_scores を用いて All vs High-confidence の Precision/Recall/F1 を比較する"
    )
    p.add_argument("--input-root", required=True, help="モデル出力ルート (out/<timestamp>)")
    p.add_argument("--category", required=True, help="対象カテゴリのスラグ (例: aba)")
    p.add_argument("--metrics-csv", required=True, help="model_eval_metrics.csv (precision/recall/f1 を含む)")
    p.add_argument("--aggregated-tsv", required=True, help="aggregated_treatment_*.tsv（予測ラベル）")
    p.add_argument("--ground-truth-csv", required=True, help="正解ラベル CSV")
    p.add_argument(
        "--output-dir",
        default="evaluation/output/treatment_score_analysis",
        help="結果出力ディレクトリ (既定: evaluation/output/treatment_score_analysis)",
    )
    p.add_argument("--include-tsv-prob", action="store_true", help="tsv の treatment_prob.* も補完に使用")
    p.add_argument("--include-run-json", action="store_true", help="json_runs もスコアソースとして使用")
    # デフォルトのヒストグラム階級: 0–0.24, 0.25–0.49, 0.50–0.75, 0.76–1.00
    p.add_argument("--hist-bins", nargs="+", type=float, default=[0.0, 0.25, 0.5, 0.76, 1.0])
    p.add_argument("--save-hist-table", action="store_true")
    p.add_argument("--mid-range-low", type=float, default=0.25, help="high-confidence 判定の下限（未満が high-confidence）")
    p.add_argument("--mid-range-high", type=float, default=0.75, help="high-confidence 判定の上限（超過が high-confidence）")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


def canon(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def load_metrics(path: str) -> Dict[str, Dict[str, float]]:
    result: Dict[str, Dict[str, float]] = {}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"model", "precision", "recall", "f1"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError("metrics CSV must contain columns: model, precision, recall, f1.")
        for row in reader:
            name = row["model"].strip()
            if not name or name.startswith(BASELINE_PREFIX):
                continue
            try:
                result[name] = {
                    "precision": float(row["precision"]),
                    "recall": float(row["recall"]),
                    "f1": float(row["f1"]),
                }
            except Exception:
                continue
    # add canonical lookup
    canon_map = {canon(k): k for k in result.keys()}
    return {"by_name": result, "canon_map": canon_map}


def read_json_scores(json_path: Path, category: str) -> Optional[float]:
    try:
        with json_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        scores = data.get("treatment_scores") or {}
        if not isinstance(scores, dict):
            return None
        v = scores.get(category)
        return float(v) if v is not None else None
    except Exception:
        return None


def collect_scores_from_json_map(model_dir: Path, category: str, include_runs: bool) -> Dict[str, float]:
    def gather(target: Path) -> Dict[str, float]:
        found: Dict[str, float] = {}
        if not target.exists():
            return found
        for path in target.rglob("*.json"):
            pid = path.stem
            score = read_json_scores(path, category)
            if score is None:
                continue
            found[pid] = score
        return found

    final_scores = gather(model_dir / "json")
    if final_scores:
        return final_scores
    if include_runs:
        return gather(model_dir / "json_runs")
    return {}


def collect_scores_from_tsv_map(model_dir: Path, category: str) -> Dict[str, float]:
    tsv_path = model_dir / "tsv" / TARGET_TSV
    if not tsv_path.exists():
        return {}
    col = f"treatment_prob.{category}"
    values: Dict[str, float] = {}
    with tsv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if reader.fieldnames is None or col not in reader.fieldnames:
            return {}
        pid_col = reader.fieldnames[0]
        for row in reader:
            pid = row.get(pid_col)
            raw = row.get(col)
            if not pid or raw is None or raw == "":
                continue
            try:
                values[pid] = float(raw)
            except Exception:
                continue
    return values


def load_ground_truth(path: str) -> Dict[str, int]:
    truth: Dict[str, int] = {}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        pid_col = reader.fieldnames[0]
        lbl_col = reader.fieldnames[1]
        for row in reader:
            pid = row.get(pid_col)
            if not pid:
                continue
            try:
                truth[pid] = int(row.get(lbl_col, ""))
            except Exception:
                continue
    return truth


def load_predictions(path: str) -> Dict[str, Dict[str, Dict[str, int]]]:
    preds_by_name: Dict[str, Dict[str, int]] = defaultdict(dict)
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if reader.fieldnames is None:
            return {"by_name": {}, "canon_map": {}}
        pid_col = reader.fieldnames[0]
        for row in reader:
            pid = row.get(pid_col)
            if not pid:
                continue
            for model in reader.fieldnames[1:]:
                val = row.get(model)
                if val is None or val == "":
                    continue
                try:
                    preds_by_name[model][pid] = int(val)
                except Exception:
                    continue
    canon_map = {canon(k): k for k in preds_by_name.keys()}
    return {"by_name": preds_by_name, "canon_map": canon_map}


def compute_prf1(truths: List[int], preds: List[int]) -> Tuple[float, float, float]:
    tp = sum(1 for t, p in zip(truths, preds) if t == 1 and p == 1)
    fp = sum(1 for t, p in zip(truths, preds) if t == 0 and p == 1)
    fn = sum(1 for t, p in zip(truths, preds) if t == 1 and p == 0)
    precision = tp / (tp + fp) if tp + fp > 0 else 0.0
    recall = tp / (tp + fn) if tp + fn > 0 else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall > 0 else 0.0
    return precision, recall, f1


def calc_extreme_metrics(
    models: List[ModelScores],
    truth_map: Dict[str, int],
    pred_map: Dict[str, Dict[str, int]],
    low: float,
    high: float,
) -> Dict[str, Tuple[int, float, float, float]]:
    result: Dict[str, Tuple[int, float, float, float]] = {}
    for m in models:
        scores = m.scores_by_project
        preds = pred_map.get(m.name, {})
        if not scores or not preds:
            continue
        pids = [pid for pid, sc in scores.items() if pid in truth_map and pid in preds and (sc < low or sc > high)]
        if not pids:
            continue
        y_true = [truth_map[pid] for pid in pids]
        y_pred = [preds[pid] for pid in pids]
        prec, rec, f1 = compute_prf1(y_true, y_pred)
        result[m.name] = (len(pids), prec, rec, f1)
    return result


def plot_metric_bars(output_dir: Path, models: List[str], overall: Dict[str, float], extreme: Dict[str, float], label: str, filename: str) -> None:
    x = range(len(models))
    width = 0.35
    fig, ax = plt.subplots(figsize=(max(8, len(models) * 0.8), 5))
    ov = [overall.get(m, 0.0) for m in models]
    ex = [extreme.get(m, 0.0) for m in models]
    bars_ov = ax.bar([i - width / 2 for i in x], ov, width, label=f"All {label}", color="#4c72b0", alpha=0.85)
    bars_ex = ax.bar([i + width / 2 for i in x], ex, width, label=f"High-confidence {label}", color="#dd8452", alpha=0.85)
    ax.set_ylabel(label)
    ax.set_ylim(0, 1.05)
    ax.set_xticks(list(x))
    ax.set_xticklabels(models, rotation=30, ha="right")
    ax.set_title(f"All vs High-confidence {label}")
    ax.grid(True, axis="y", alpha=0.3, linestyle=":")
    ax.legend(loc="center left", bbox_to_anchor=(1.02, 0.5), frameon=False)
    # value labels
    def autolabel(bar_container, vals):
        for rect, v in zip(bar_container, vals):
            height = rect.get_height()
            ax.text(
                rect.get_x() + rect.get_width() / 2,
                height + 0.01,
                f"{v:.3f}",
                ha="center",
                va="bottom",
                fontsize=4.2,
                color="#333333",
            )
    autolabel(bars_ov, ov)
    autolabel(bars_ex, ex)
    fig.tight_layout()
    fig.savefig(output_dir / filename, dpi=300, bbox_inches="tight")
    plt.close(fig)


def save_overall_extreme_table(
    output_dir: Path,
    overall_counts: Dict[str, int],
    metrics: Dict[str, Dict[str, float]],
    extreme: Dict[str, Tuple[int, float, float, float]],
) -> None:
    path = output_dir / "all_vs_high_confidence_metrics.tsv"
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(["model", "band", "n", "precision", "recall", "f1"])
        for model, vals in metrics.items():
            if model.startswith(BASELINE_PREFIX):
                continue
            # overall row
            writer.writerow(
                [
                    model,
                    "all",
                    overall_counts.get(model, ""),
                    f"{vals['precision']:.4f}",
                    f"{vals['recall']:.4f}",
                    f"{vals['f1']:.4f}",
                ]
            )
            # high-confidence row
            n_ext, ext_prec, ext_rec, ext_f1 = extreme.get(model, (0, 0.0, 0.0, 0.0))
            writer.writerow(
                [
                    model,
                    "high-confidence",
                    n_ext,
                    f"{ext_prec:.4f}",
                    f"{ext_rec:.4f}",
                    f"{ext_f1:.4f}",
                ]
            )


def _format_bin_labels(edges: List[float]) -> List[str]:
    labels: List[str] = []
    for i in range(len(edges) - 1):
        lo, hi = edges[i], edges[i + 1]
        # 右端が 1.0 のときだけ 1.00 を明示、それ以外は「hi-0.01」相当の表記で境界含有を誤解させない
        if math.isclose(hi, 1.0, abs_tol=1e-6):
            labels.append(f"{lo:.2f}-1.00")
        else:
            # 0.76 などの境界値を含まないことを明示したいので、右端をわずかに手前で丸めて表示
            display_hi = hi - 0.01 if hi > lo else hi
            labels.append(f"{lo:.2f}-{display_hi:.2f}")
    return labels


def _format_range_label(lo: float, hi: float) -> str:
    if math.isclose(hi, 1.0, abs_tol=1e-6):
        return f"{lo:.2f}-1.00"
    display_hi = hi - 0.01 if hi > lo else hi
    return f"{lo:.2f}-{display_hi:.2f}"


def plot_histograms(output_dir: Path, models: List[ModelScores], bins_for_ticks: List[float]) -> None:
    """モデル×ビンのマトリクスをテーブル風の横棒で可視化する（HTML風デザイン）。"""
    valid = [m for m in models if m.values]
    if not valid:
        return

    # ビン境界とラベル
    custom_bins = sorted(set(bins_for_ticks)) if bins_for_ticks else []
    bins_sorted = custom_bins if len(custom_bins) >= 2 else [0.0, 0.25, 0.5, 0.76, 1.0]
    bin_labels = _format_bin_labels(list(bins_sorted))
    bin_count = len(bins_sorted) - 1

    # カウントを事前計算
    counts_matrix: List[List[int]] = []
    max_per_bin = [1] * bin_count
    for m in valid:
        vals = [max(0.0, min(1.0, v)) for v in m.values]
        counts = [0] * bin_count
        for v in vals:
            for i in range(bin_count):
                lo, hi = bins_sorted[i], bins_sorted[i + 1]
                if (lo <= v < hi) or (i == bin_count - 1 and lo <= v <= hi):
                    counts[i] += 1
                    break
        counts_matrix.append(counts)
        for i, c in enumerate(counts):
            if c > max_per_bin[i]:
                max_per_bin[i] = c

    # レイアウト寸法 & フォント
    row_h = 0.65
    header_h = 0.8
    label_w = 5.5
    col_w = 2.6
    font_header = 13
    font_model = 11
    font_value = 11
    label_text_x = 0.075
    bar_padding_ratio = 0.0375
    bar_text_pad = 0.02
    fig_w = label_w + col_w * bin_count + 0.5
    fig_h = header_h + row_h * len(valid) + 0.3

    # HTMLベースのカラーパレット（少し濃い目に調整）
    # c1 (0.00-0.24): bar=濃い青, text=濃い青
    # c2 (0.25-0.49): bar=濃い水色, text=濃い水色
    # c3 (0.50-0.75): bar=濃いベージュ, text=濃いオレンジ
    # c4 (0.76-1.00): bar=濃いオレンジ, text=濃いオレンジ
    bar_colors = ["#b8cef0", "#a8d4ec", "#f5d9a8", "#f9c98a"]
    text_colors = ["#3a5a8a", "#4a7aa5", "#c49040", "#d07820"]
    header_text_colors = ["#5580c8", "#70aad0", "#e8b860", "#e8a040"]
    header_bg_colors = ["#dce8fa", "#e4f2fc", "#fef4e8", "#fef0dc"]
    header_border_colors = ["#5580c8", "#70aad0", "#e8b860", "#e8a040"]

    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    ax.set_xlim(0, fig_w)
    ax.set_ylim(fig_h, 0)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    # ヘッダー背景（モデル名列）
    ax.add_patch(
        plt.Rectangle(
            (0, 0),
            label_w,
            header_h,
            facecolor="white",
            edgecolor="none",
        )
    )
    # ヘッダー各列背景
    for j in range(bin_count):
        x0 = label_w + j * col_w
        ax.add_patch(
            plt.Rectangle(
                (x0, 0),
                col_w,
                header_h,
                facecolor=header_bg_colors[j % len(header_bg_colors)],
                edgecolor="none",
            )
        )
        # ヘッダー下線（色付き）
        ax.plot(
            [x0, x0 + col_w],
            [header_h - 0.02, header_h - 0.02],
            color=header_border_colors[j % len(header_border_colors)],
            linewidth=2.5,
        )

    # ヘッダーテキスト
    ax.text(label_text_x, header_h * 0.5, "Model Name", fontsize=font_header, weight="bold", va="center", color="#555555")
    for j, label in enumerate(bin_labels):
        x = label_w + j * col_w + col_w * 0.5
        ax.text(
            x,
            header_h * 0.5,
            label,
            fontsize=font_header,
            weight="bold",
            ha="center",
            va="center",
            color=header_text_colors[j % len(header_text_colors)],
        )

    # ヘッダー下の全体罫線
    ax.plot([0, fig_w], [header_h, header_h], color="#cccccc", linewidth=0.5)

    # 行描画
    for row_idx, (model, counts) in enumerate(zip(valid, counts_matrix)):
        y_center = header_h + row_idx * row_h + row_h * 0.5
        y_bottom = header_h + (row_idx + 1) * row_h

        # 行の背景（偶数行で薄いグレー）
        if row_idx % 2 == 1:
            ax.add_patch(
                plt.Rectangle(
                    (0, header_h + row_idx * row_h),
                    fig_w,
                    row_h,
                    facecolor="#fafafa",
                    edgecolor="none",
                )
            )

        # 行の下線
        ax.plot([0, fig_w], [y_bottom, y_bottom], color="#eeeeee", linewidth=0.5)

        # モデル名
        ax.text(label_text_x, y_center, model.name, fontsize=font_model, va="center", color="#333333", weight="medium")

        for j, c in enumerate(counts):
            x0 = label_w + j * col_w
            x_center = x0 + col_w * 0.5

            if c <= 0:
                ax.text(x_center, y_center, "-", color="#cccccc", fontsize=font_value, ha="center", va="center")
                continue

            # バーの幅: 最大値に対する相対幅（左寄せ）
            bar_max_width = col_w * (1.0 - bar_padding_ratio)
            width = bar_max_width * (c / max_per_bin[j])
            rect_x = x0 + (col_w - bar_max_width) / 2  # 左寄せの開始位置
            rect_y = y_center - row_h * 0.3
            rect_h = row_h * 0.6

            color = bar_colors[j % len(bar_colors)]
            ax.add_patch(
                plt.Rectangle(
                    (rect_x, rect_y),
                    width,
                    rect_h,
                    facecolor=color,
                    edgecolor="none",
                    alpha=1.0,
                )
            )
            # テキストをバーの左端から少し内側に配置
            ax.text(
                rect_x + bar_text_pad,
                y_center,
                f"{c}",
                ha="left",
                va="center",
                fontsize=font_value,
                weight="bold",
                color=text_colors[j % len(text_colors)],
            )

    fig.tight_layout(pad=0.2)
    fig.savefig(output_dir / "score_histograms.png", dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_histograms_grouped(output_dir: Path, models: List[ModelScores], bins_for_ticks: List[float]) -> None:
    """High-confidence (both extremes) vs mid-range counts per model."""
    valid = [m for m in models if m.values]
    if not valid:
        return

    custom_bins = sorted(set(bins_for_ticks)) if bins_for_ticks else []
    bins_sorted = custom_bins if len(custom_bins) >= 2 else [0.0, 0.25, 0.5, 0.76, 1.0]
    bin_count = len(bins_sorted) - 1
    if bin_count < 2:
        return

    bin_labels = _format_bin_labels(list(bins_sorted))
    high_label = f"High-confidence\n({bin_labels[0]}, {bin_labels[-1]})"
    if bin_count >= 3:
        mid_lo = bins_sorted[1]
        mid_hi = bins_sorted[-2]
        low_label = f"Low-confidence\n({_format_range_label(mid_lo, mid_hi)})"
    else:
        low_label = "Low-confidence"

    counts_matrix: List[List[int]] = []
    max_per_col = [1, 1]
    for m in valid:
        vals = [max(0.0, min(1.0, v)) for v in m.values]
        counts = [0] * bin_count
        for v in vals:
            for i in range(bin_count):
                lo, hi = bins_sorted[i], bins_sorted[i + 1]
                if (lo <= v < hi) or (i == bin_count - 1 and lo <= v <= hi):
                    counts[i] += 1
                    break
        high_count = counts[0] + counts[-1] if bin_count >= 2 else counts[0]
        mid_count = sum(counts[1:-1]) if bin_count > 2 else 0
        grouped = [high_count, mid_count]
        counts_matrix.append(grouped)
        for i, c in enumerate(grouped):
            if c > max_per_col[i]:
                max_per_col[i] = c

    row_h = 0.65
    header_h = 1.05
    label_w = 5.5
    col_w = 3.4
    font_header = 13.2
    font_model = 11
    font_value = 11
    label_text_x = 0.075
    bar_padding_ratio = 0.0375
    bar_text_pad = 0.02
    fig_w = label_w + col_w * 2 + 0.5
    fig_h = header_h + row_h * len(valid) + 0.3

    bar_colors = ["#f9c98a", "#b8cef0"]
    text_colors = ["#d07820", "#3a5a8a"]
    header_text_colors = ["#e8a040", "#5580c8"]
    header_bg_colors = ["#fef0dc", "#dce8fa"]
    header_border_colors = ["#e8a040", "#5580c8"]

    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    ax.set_xlim(0, fig_w)
    ax.set_ylim(fig_h, 0)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    ax.add_patch(
        plt.Rectangle(
            (0, 0),
            label_w,
            header_h,
            facecolor="white",
            edgecolor="none",
        )
    )

    header_labels = [high_label, low_label]
    for j in range(2):
        x0 = label_w + j * col_w
        ax.add_patch(
            plt.Rectangle(
                (x0, 0),
                col_w,
                header_h,
                facecolor=header_bg_colors[j],
                edgecolor="none",
            )
        )
        ax.plot(
            [x0, x0 + col_w],
            [header_h - 0.02, header_h - 0.02],
            color=header_border_colors[j],
            linewidth=2.5,
        )

    ax.text(label_text_x, header_h * 0.5, "Model Name", fontsize=font_header, weight="bold", va="center", color="#555555")
    for j, label in enumerate(header_labels):
        x = label_w + j * col_w + col_w * 0.5
        ax.text(
            x,
            header_h * 0.5,
            label,
            fontsize=font_header,
            weight="bold",
            ha="center",
            va="center",
            color=header_text_colors[j],
        )

    ax.plot([0, fig_w], [header_h, header_h], color="#cccccc", linewidth=0.5)

    for row_idx, (model, counts) in enumerate(zip(valid, counts_matrix)):
        y_center = header_h + row_idx * row_h + row_h * 0.5
        y_bottom = header_h + (row_idx + 1) * row_h

        if row_idx % 2 == 1:
            ax.add_patch(
                plt.Rectangle(
                    (0, header_h + row_idx * row_h),
                    fig_w,
                    row_h,
                    facecolor="#fafafa",
                    edgecolor="none",
                )
            )

        ax.plot([0, fig_w], [y_bottom, y_bottom], color="#eeeeee", linewidth=0.5)
        ax.text(label_text_x, y_center, model.name, fontsize=font_model, va="center", color="#333333", weight="medium")

        for j, c in enumerate(counts):
            x0 = label_w + j * col_w
            x_center = x0 + col_w * 0.5
            if c <= 0:
                ax.text(x_center, y_center, "-", color="#cccccc", fontsize=font_value, ha="center", va="center")
                continue
            bar_max_width = col_w * (1.0 - bar_padding_ratio)
            width = bar_max_width * (c / max_per_col[j])
            rect_x = x0 + (col_w - bar_max_width) / 2
            rect_y = y_center - row_h * 0.3
            rect_h = row_h * 0.6
            ax.add_patch(
                plt.Rectangle(
                    (rect_x, rect_y),
                    width,
                    rect_h,
                    facecolor=bar_colors[j],
                    edgecolor="none",
                    alpha=1.0,
                )
            )
            ax.text(
                rect_x + bar_text_pad,
                y_center,
                f"{c}",
                ha="left",
                va="center",
                fontsize=font_value,
                weight="bold",
                color=text_colors[j],
            )

    fig.tight_layout(pad=0.2)
    fig.savefig(output_dir / "score_histograms_grouped.png", dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def save_hist_table(output_dir: Path, models: List[ModelScores], bins: List[float]) -> None:
    if len(bins) < 2:
        return
    bins_sorted = sorted(set(bins))
    rows: List[List[str | float | int]] = []
    for m in models:
        vals = [max(0.0, min(1.0, v)) for v in m.values]
        counts = [0] * (len(bins_sorted) - 1)
        for v in vals:
            for i in range(len(bins_sorted) - 1):
                lo, hi = bins_sorted[i], bins_sorted[i + 1]
                if (lo <= v < hi) or (i == len(bins_sorted) - 2 and lo <= v <= hi):
                    counts[i] += 1
                    break
        for i, c in enumerate(counts):
            lo, hi = bins_sorted[i], bins_sorted[i + 1]
            display_hi = hi if math.isclose(hi, 1.0, abs_tol=1e-6) else max(lo, hi - 0.01)
            rows.append([m.name, f"{lo:.2f}-{display_hi:.2f}", c])
    path = output_dir / "score_histogram_bins.tsv"
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(["model", "bin_range", "count"])
        writer.writerows(rows)


def discover_model_variants(input_root: Path) -> List[Tuple[str, Path]]:
    variants: List[Tuple[str, Path]] = []
    for model_dir in input_root.iterdir():
        if not model_dir.is_dir() or model_dir.name in {"shared", "__pycache__"} or model_dir.name.startswith("."):
            continue
        variants.append((model_dir.name, model_dir))
        for sub in model_dir.iterdir():
            if sub.is_dir() and sub.name.startswith("reasoning_"):
                variants.append((f"{model_dir.name}_{sub.name}", sub))
    return variants


def main() -> int:
    args = parse_args()
    input_root = Path(args.input_root).resolve()
    if not input_root.is_dir():
        print(f"[ERROR] Input directory not found: {input_root}")
        return 1

    metrics_data = load_metrics(args.metrics_csv)
    metrics = metrics_data["by_name"]
    metrics_canon = metrics_data["canon_map"]
    variants = discover_model_variants(input_root)

    truth_map = load_ground_truth(args.ground_truth_csv)
    preds_data = load_predictions(args.aggregated_tsv)
    pred_by_name = preds_data["by_name"]
    pred_canon = preds_data["canon_map"]

    # align pred map with metrics names
    aligned_preds: Dict[str, Dict[str, int]] = {}
    for m in metrics.keys():
        c = canon(m)
        src_name = None
        if m in pred_by_name:
            src_name = m
        elif c in pred_canon:
            src_name = pred_canon[c]
        if src_name:
            aligned_preds[m] = pred_by_name[src_name]

    models: List[ModelScores] = []
    overall_counts: Dict[str, int] = {}
    for display_name, model_path in variants:
        if display_name.startswith(BASELINE_PREFIX):
            continue
        # try multiple mappings to align variant folders with metrics/pred names
        candidates = [
            display_name,
            display_name.replace("_reasoning_", "_"),
            display_name.replace("_reasoning_high", "_high"),
            display_name.replace("_reasoning_medium", "_medium"),
            display_name.replace("_reasoning_low", "_low"),
            display_name.split("_reasoning_")[0],
        ]
        resolved_name = None
        for cand in candidates:
            c = canon(cand)
            if c in metrics_canon:
                resolved_name = metrics_canon[c]
                break
        if resolved_name is None:
            continue
        if resolved_name not in metrics:
            continue
        score_map = collect_scores_from_json_map(model_path, args.category, include_runs=args.include_run_json)
        if args.include_tsv_prob and not score_map:
            score_map = collect_scores_from_tsv_map(model_path, args.category)
        if not score_map:
            continue
        values = list(score_map.values())
        models.append(ModelScores(name=resolved_name, values=values, scores_by_project=score_map))
        preds_for_model = aligned_preds.get(resolved_name, {})
        overall_counts[resolved_name] = len([pid for pid in preds_for_model if pid in truth_map])

    if not models:
        print("[ERROR] No models contained usable scores.")
        return 1

    extreme = calc_extreme_metrics(models, truth_map, aligned_preds, args.mid_range_low, args.mid_range_high)

    if args.dry_run:
        for m in models:
            print(f"[DRY-RUN] {m.name}: scores n={len(m.values)}, high-confidence n={extreme.get(m.name,(0,0,0,0))[0]}")
        return 0

    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    # tables
    save_overall_extreme_table(output_dir, overall_counts, metrics, extreme)

    # plots
    models_sorted = sorted(metrics.keys())
    plot_metric_bars(output_dir, models_sorted, {k: v["precision"] for k, v in metrics.items()}, {k: v[1] for k, v in extreme.items()}, "Precision", "all_vs_high_confidence_precision.png")
    plot_metric_bars(output_dir, models_sorted, {k: v["recall"] for k, v in metrics.items()}, {k: v[2] for k, v in extreme.items()}, "Recall", "all_vs_high_confidence_recall.png")
    plot_metric_bars(output_dir, models_sorted, {k: v["f1"] for k, v in metrics.items()}, {k: v[3] for k, v in extreme.items()}, "F1", "all_vs_high_confidence_f1.png")

    plot_histograms(output_dir, models, bins_for_ticks=args.hist_bins)
    plot_histograms_grouped(output_dir, models, bins_for_ticks=args.hist_bins)
    if args.save_hist_table:
        save_hist_table(output_dir, models, args.hist_bins)

    print(f"[INFO] Output directory: {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
