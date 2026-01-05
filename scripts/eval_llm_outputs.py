#!/usr/bin/env python
"""LLM出力集計TSVと正解CSVを突合し評価指標を算出するスクリプト。

目的:
    LLMの推論結果をまとめたTSVと正解データを突合し、モデルごとの分類指標と
    可視化を生成する。
前提:
    - 正解CSVはヘッダーを持ち、ID列と0/1の正解ラベル列を含む。
    - 集計TSVはヘッダーを持ち、ID列と各モデル列(0/1)を含む。
    - tsへの列名はCLI引数で指定可能である。
入出力:
    入力: 正解CSVファイル、集計TSVファイル。
    出力: `output/eval_*/` 配下に評価指標CSV・混同行列CSV・FP/FN明細CSV・PNGグラフ。
    オプション: `--include-positive-baseline` で "Keyword Search Only (Baseline)"
        （全件陽性と仮定したベースライン）を比較対象に追加可能。
処理概要:
    1. 正解CSVと集計TSVを読み込み、IDで内部結合する。
    2. モデル列ごとにTP/FP/FN/TNを算出し、基本的な分類指標を計算する。
    3. 指標をCSVへ書き出し、棒グラフ・混同行列CSV・FP/FN明細を生成する。
    4. 結果概要を標準出力へ表示する。
使い方:
    python scripts/eval_llm_outputs.py \
        --ground-truth-csv 出力精度評価/20251010_正解データキュレーション更新版/20251010_正解データキュレーション更新版.csv \
        --aggregated-tsv out/20251009_193440/aggregated_treatment_aba_20251015_103830.tsv \
        --ground-truth-id-column "Project ID" \
        --aggregated-id-column Accession \
        --ground-truth-column 正解データ \
        --output-dir output/eval_metrics_20251015
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple, Optional

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ImportError as exc:  # noqa: F401
    raise SystemExit(
        "matplotlib is required. Install with `python -m pip install matplotlib`."
    ) from exc


DEFAULT_GROUND_TRUTH_ID = "Project ID"
DEFAULT_GROUND_TRUTH_COL = "正解データ"
DEFAULT_AGGREGATED_ID = "Accession"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="LLM集計TSVと正解CSVから評価指標を生成する"
    )
    parser.add_argument(
        "--ground-truth-csv",
        required=True,
        type=Path,
        help="正解データCSVのパス",
    )
    parser.add_argument(
        "--aggregated-tsv",
        required=True,
        type=Path,
        help="モデル出力集計TSVのパス",
    )
    parser.add_argument(
        "--ground-truth-id-column",
        default=DEFAULT_GROUND_TRUTH_ID,
        help=f"正解CSVのID列名 (既定: {DEFAULT_GROUND_TRUTH_ID})",
    )
    parser.add_argument(
        "--ground-truth-column",
        default=DEFAULT_GROUND_TRUTH_COL,
        help=f"正解CSVのラベル列名 (既定: {DEFAULT_GROUND_TRUTH_COL})",
    )
    parser.add_argument(
        "--aggregated-id-column",
        default=DEFAULT_AGGREGATED_ID,
        help=f"集計TSVのID列名 (既定: {DEFAULT_AGGREGATED_ID})",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        help="評価対象とするモデル列名。未指定時はID列以外すべてを対象とする",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="結果を書き出すディレクトリ。未指定時は `output/eval_metrics_YYYYMMDD_HHMMSS`",
    )
    parser.add_argument(
        "--include-positive-baseline",
        action="store_true",
        help="全件を陽性判定するベースライン 'Keyword Search Only (Baseline)' を比較対象に追加する",
    )
    parser.add_argument(
        "--missing-as-error",
        action="store_true",
        default=True,
        help="集計TSVに存在しないIDを誤判定として数える（GT=1→FN, GT=0→FP）。既定: 有効。",
    )
    parser.add_argument(
        "--ignore-missing",
        dest="missing_as_error",
        action="store_false",
        help="集計TSVに存在しないIDを評価から除外する（従来動作）。",
    )
    return parser.parse_args()


def ensure_output_dir(path: Path | None) -> Path:
    if path is None:
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        path = Path("output") / f"eval_metrics_{timestamp}"
    if "eval" not in path.name:
        raise ValueError("Include 'eval' in the output directory name to indicate an evaluation run.")
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_divide(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


def compute_confusion(ground_truth: Iterable[int], prediction: Iterable[int]) -> Dict[str, int]:
    tp = fp = fn = tn = 0
    for gt, pred in zip(ground_truth, prediction):
        if gt == 1 and pred == 1:
            tp += 1
        elif gt == 0 and pred == 1:
            fp += 1
        elif gt == 1 and pred == 0:
            fn += 1
        else:
            tn += 1
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn}


def compute_metrics(confusion: Dict[str, int]) -> Dict[str, float]:
    tp = confusion["tp"]
    fp = confusion["fp"]
    fn = confusion["fn"]
    tn = confusion["tn"]
    precision = safe_divide(tp, tp + fp)
    recall = safe_divide(tp, tp + fn)
    accuracy = safe_divide(tp + tn, tp + tn + fp + fn)
    if precision + recall:
        f1 = 2 * precision * recall / (precision + recall)
    else:
        f1 = 0.0
    return {
        "precision": precision,
        "recall": recall,
        "accuracy": accuracy,
        "f1": f1,
    }


def load_ground_truth(
    path: Path, id_col: str, label_col: str
) -> Tuple[List[str], List[int]]:
    ids: List[str] = []
    labels: List[int] = []
    with path.open(newline="", encoding="utf-8-sig") as csv_file:
        reader = csv.DictReader(csv_file)
        if reader.fieldnames is None:
            raise ValueError(f"No header row found in {path}.")
        for column in (id_col, label_col):
            if column not in reader.fieldnames:
                available = ", ".join(reader.fieldnames)
                raise ValueError(
                    f"Ground truth CSV is missing column '{column}'. Available columns: {available}"
                )
        for row in reader:
            ids.append(row[id_col].strip())
            try:
                labels.append(int(row[label_col].strip()))
            except Exception as exc:  # noqa: BLE001
                raise ValueError(
                    f"Could not convert ground truth column '{label_col}' to int: {row[label_col]!r}"
                ) from exc
    if not ids:
        raise ValueError(f"No data rows found in {path}.")
    return ids, labels


def load_predictions(
    path: Path,
    id_col: str,
    model_names: Sequence[str] | None,
) -> Tuple[Dict[str, Dict[str, Optional[int]]], List[str]]:
    predictions: Dict[str, Dict[str, Optional[int]]] = {}
    with path.open(newline="", encoding="utf-8-sig") as tsv_file:
        reader = csv.DictReader(tsv_file, delimiter="\t")
        if reader.fieldnames is None:
            raise ValueError(f"No header row found in {path}.")
        if id_col not in reader.fieldnames:
            available = ", ".join(reader.fieldnames)
            raise ValueError(
                f"Aggregated TSV is missing ID column '{id_col}'. Available columns: {available}"
            )
        if model_names is None:
            model_names = [name for name in reader.fieldnames if name != id_col]
        missing_models = [name for name in model_names if name not in reader.fieldnames]
        if missing_models:
            available = ", ".join(reader.fieldnames)
            raise ValueError(
                f"Specified model columns not found in TSV: {missing_models}. Available columns: {available}"
            )
        for row in reader:
            identifier = row[id_col].strip()
            if not identifier:
                continue
            per_model: Dict[str, int] = {}
            for model in model_names:
                try:
                    raw_value = row[model].strip()
                    if raw_value == "":
                        per_model[model] = None
                    else:
                        per_model[model] = int(raw_value)
                except Exception as exc:  # noqa: BLE001
                    raise ValueError(
                        f"Could not parse model column '{model}' as int (ID={identifier}): {row[model]!r}"
                    ) from exc
            predictions[identifier] = per_model
    if not predictions:
        raise ValueError(f"No data rows found in {path}.")
    return predictions, list(model_names)


def align_predictions(
    gt_ids: Sequence[str],
    gt_labels: Sequence[int],
    pred_map: Dict[str, Dict[str, Optional[int]]],
    model_names: Sequence[str],
    missing_as_error: bool,
) -> Tuple[List[str], List[int], Dict[str, List[int]], List[str]]:
    """Ground truth を基準に予測を並べ、欠損 ID を記録する。

    missing_as_error=True のとき、予測欠損は「誤判定」として GT の反転を代入する。
    missing_as_error=False のとき、従来どおり欠損行を評価から除外する。
    """
    aligned_ids: List[str] = []
    aligned_labels: List[int] = []
    model_values: Dict[str, List[int]] = {name: [] for name in model_names}
    missing_in_pred: List[str] = []

    for identifier, label in zip(gt_ids, gt_labels):
        prediction_row = pred_map.get(identifier)
        if prediction_row is None:
            missing_in_pred.append(identifier)
            if not missing_as_error:
                continue
            prediction_row = {model: 1 - label for model in model_names}

        aligned_ids.append(identifier)
        aligned_labels.append(label)
        for model in model_names:
            value = prediction_row.get(model)
            if value is None:
                if missing_as_error:
                    # 欠損は誤判定として GT を反転
                    value = 1 - label
                else:
                    # 従来同様、欠損は 0 として扱う
                    value = 0
            model_values[model].append(int(value))

    return aligned_ids, aligned_labels, model_values, missing_in_pred


def format_metric(value: float) -> str:
    return f"{value:.4f}"


def generate_bar_chart(results: Dict[str, Dict[str, float]], figure_path: Path) -> None:
    # 表示順を Accuracy → Precision → Recall → F1 に揃える
    metrics = ["accuracy", "precision", "recall", "f1"]
    model_names = list(results.keys())
    if not model_names:
        raise ValueError("No models available to plot bar charts.")

    # モデル数が多い場合の重なりを緩和
    metric_spacing = 1.6
    x_positions = [idx * metric_spacing for idx in range(len(metrics))]
    total_models = len(model_names)
    # モデル数に応じて棒幅を自動調整（上限 0.18、下限 0.05）
    bar_width = min(max(0.9 / total_models, 0.05), 0.18)
    offsets = [bar_width * (i - (total_models - 1) / 2) for i in range(total_models)]

    # 横幅を拡張して棒の重なりをさらに緩和
    fig, ax = plt.subplots(figsize=(28.0, 6.2))
    for idx, model_name in enumerate(model_names):
        values = [results[model_name][metric] for metric in metrics]
        adjusted_positions = [x + offsets[idx] for x in x_positions]
        bars = ax.bar(
            adjusted_positions,
            values,
            width=bar_width,
            label=model_name,
        )
        for bar, value in zip(bars, values):
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height() + 0.015,
                f"{value:.3g}",
                ha="center",
                va="bottom",
                fontsize=5,
                rotation=0,
            )

    ax.set_xticks(x_positions)
    ax.set_xticklabels([metric.capitalize() for metric in metrics])
    ax.set_ylabel("Score")
    ax.set_ylim(0, 1.05)
    ax.set_title("Model Evaluation Metrics", pad=18)
    ax.margins(x=0.08)
    legend = ax.legend(title="Models", loc="upper left", bbox_to_anchor=(1.16, 1))
    legend.set_frame_on(True)
    legend.get_frame().set_edgecolor("#777777")

    fig.tight_layout(rect=(0, 0, 0.8, 1))
    figure_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(figure_path, dpi=300)
    plt.close(fig)


def write_confusion_counts(
    ground_truth: Iterable[int],
    confusions: Dict[str, Dict[str, int]],
    output_path: Path,
    ground_truth_label: str,
) -> None:
    positives = sum(1 for value in ground_truth if value == 1)
    negatives = sum(1 for value in ground_truth if value == 0)

    header = ["model", "tn", "fp", "tp", "fn"]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as out_file:
        writer = csv.DictWriter(out_file, fieldnames=header)
        writer.writeheader()
        writer.writerow(
            {
                "model": ground_truth_label,
                "tn": negatives,
                "fp": 0,
                "tp": positives,
                "fn": 0,
            }
        )
        for model_name, counts in confusions.items():
            writer.writerow(
                {
                    "model": model_name,
                    "tn": counts["tn"],
                    "fp": counts["fp"],
                    "tp": counts["tp"],
                    "fn": counts["fn"],
                }
            )


def write_false_cases(
    ids: Sequence[str],
    ground_truth: Sequence[int],
    model_values: Dict[str, List[int]],
    output_path: Path,
) -> None:
    header = ["ID", "Model", "False"]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as out_file:
        writer = csv.DictWriter(out_file, fieldnames=header)
        writer.writeheader()
        for index, identifier in enumerate(ids):
            gt_value = ground_truth[index]
            for model_name, predictions in model_values.items():
                # Baseline 系列（全件陽性）は誤差分析の対象外
                if model_name.startswith("Keyword Search Only (Baseline)"):
                    continue
                pred_value = predictions[index]
                if gt_value == 0 and pred_value == 1:
                    writer.writerow({"ID": identifier, "Model": model_name, "False": "FP"})
                elif gt_value == 1 and pred_value == 0:
                    writer.writerow({"ID": identifier, "Model": model_name, "False": "FN"})


def main() -> int:
    args = parse_args()

    output_dir = ensure_output_dir(args.output_dir)
    metrics_path = output_dir / "model_eval_metrics.csv"
    figure_path = output_dir / "model_eval_metrics.png"
    confusion_path = output_dir / "model_eval_confusion_counts.csv"
    cases_path = output_dir / "model_eval_false_cases.csv"

    gt_ids, gt_labels = load_ground_truth(
        args.ground_truth_csv,
        args.ground_truth_id_column,
        args.ground_truth_column,
    )
    pred_map, model_names = load_predictions(
        args.aggregated_tsv,
        args.aggregated_id_column,
        args.models,
    )

    aligned_ids, aligned_labels, model_values, missing_ids = align_predictions(
        gt_ids,
        gt_labels,
        pred_map,
        model_names,
        args.missing_as_error,
    )

    if args.include_positive_baseline:
        baseline_name = "Keyword Search Only (Baseline)"
        if baseline_name in model_values:
            print(
                f"[WARN] Baseline name '{baseline_name}' duplicates an existing model; adding suffix _baseline.",
                file=sys.stderr,
            )
            suffix = 1
            while f"{baseline_name}_{suffix}" in model_values:
                suffix += 1
            baseline_name = f"{baseline_name}_{suffix}"
        baseline_predictions = [1] * len(aligned_labels)
        model_values[baseline_name] = baseline_predictions

    if missing_ids:
        if args.missing_as_error:
            msg = "Treating them as mispredictions (flipping GT)."
        else:
            msg = "Excluding them from evaluation (--ignore-missing)."
        print(f"[WARN] {len(missing_ids)} IDs are missing from the aggregated TSV. {msg}", file=sys.stderr)

    results: Dict[str, Dict[str, float]] = {}
    confusions: Dict[str, Dict[str, int]] = {}
    for model_name, predictions in model_values.items():
        confusion = compute_confusion(aligned_labels, predictions)
        metrics = compute_metrics(confusion)
        results[model_name] = metrics
        confusions[model_name] = confusion

    metrics_path.parent.mkdir(parents=True, exist_ok=True)
    with metrics_path.open("w", newline="", encoding="utf-8") as out_file:
        # CSV も Accuracy → Precision → Recall → F1 の順に統一
        header = ["model", "accuracy", "precision", "recall", "f1"]
        writer = csv.DictWriter(out_file, fieldnames=header)
        writer.writeheader()
        for model_name, metrics in results.items():
            writer.writerow(
                {
                    "model": model_name,
                    "accuracy": format_metric(metrics["accuracy"]),
                    "precision": format_metric(metrics["precision"]),
                    "recall": format_metric(metrics["recall"]),
                    "f1": format_metric(metrics["f1"]),
                }
            )

    generate_bar_chart(results, figure_path)
    write_confusion_counts(aligned_labels, confusions, confusion_path, args.ground_truth_column)
    write_false_cases(aligned_ids, aligned_labels, model_values, cases_path)

    print("Ground truth column:", args.ground_truth_column)
    print("ID count:", len(aligned_ids))
    if missing_ids:
        label = "treated as errors" if args.missing_as_error else "excluded from eval"
        print(f"Missing IDs {label}:", ", ".join(missing_ids[:5]))
        if len(missing_ids) > 5:
            print(f"... (total {len(missing_ids)} IDs)")
    print("Model metrics:")
    for model_name, metrics in results.items():
        print(
            f"  {model_name}: "
            f"accuracy={format_metric(metrics['accuracy'])}, "
            f"precision={format_metric(metrics['precision'])}, "
            f"recall={format_metric(metrics['recall'])}, "
            f"f1={format_metric(metrics['f1'])}"
        )
    print("Results saved to:")
    print("  metrics:", metrics_path)
    print("  figure:", figure_path)
    print("  confusion:", confusion_path)
    print("  false cases:", cases_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
