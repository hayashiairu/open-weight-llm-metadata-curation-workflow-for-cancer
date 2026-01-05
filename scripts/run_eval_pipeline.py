#!/usr/bin/env python
"""Run the post-processing evaluation pipeline in one shot.

Steps executed (sequential, stop on first failure):
 1) aggregate_model_column.py (treatment.aba 0/1 集計)
 2) eval_llm_outputs.py（指標算出 + ベースライン含む）
 3) metrics_bars_and_scatters.py（バー/散布図生成）
    - full-scale の派生版（軸下限指定; 既定 0.40）も生成し、PDFに含める
 4) analyze_reasoning_runtime.py（reasoning effort 別の時間集計）
 5) analyze_treatment_scores.py（All vs High-confidence + ヒストグラム）

Defaults mirror the README のコマンド例。
パスはリポジトリルートからの相対指定を想定しています。

Usage:
    python scripts/run_eval_pipeline.py \
        --input-root out/20251009_193440 \
        --ground-truth evaluation/input/20251010_curated_ground_truth.csv \
        --column treatment.aba \
        --category aba

Arguments allow overriding paths/labels; see --help for details.
"""

import argparse
import subprocess
import sys
from pathlib import Path
from typing import List

import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages


def run_cmd(cmd: List[str], cwd: Path) -> None:
    print(f"[RUN] {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=cwd)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run evaluation pipeline end-to-end.")
    parser.add_argument("--input-root", default="out/20251009_193440", help="LLM 出力ディレクトリ (Step6 出力ルート)")
    parser.add_argument("--column", default="treatment.aba", help="aggregate_model_column で集計する列名")
    parser.add_argument("--id-column", default="Accession", help="集計対象 TSV の ID 列名")
    parser.add_argument("--ground-truth", default="evaluation/input/20251010_curated_ground_truth.csv", help="正解データ CSV パス")
    parser.add_argument("--aggregated-tsv", default="evaluation/output/aggregated_treatment_aba.tsv", help="集計 TSV 出力先")
    parser.add_argument("--eval-output", default="evaluation/output/eval_baseline_run", help="eval_llm_outputs の出力先ディレクトリ")
    parser.add_argument("--fig-output", default="evaluation/output/figs", help="グラフ出力先ディレクトリ")
    parser.add_argument("--grouped-out", default=None, help="metrics_bars_and_scatters の grouped メトリクス出力先 (png)")
    parser.add_argument("--baseline-label", default="Keyword Search Only (Baseline)", help="ベースラインのラベル名")
    parser.add_argument(
        "--full-scale-axis-min",
        type=float,
        default=0.40,
        help="metrics_bars_and_scatters の full-scale 派生版で使用する軸下限 (default: 0.40)",
    )
    parser.add_argument(
        "--full-scale-axis-max",
        type=float,
        default=1.0,
        help="metrics_bars_and_scatters の full-scale 派生版で使用する軸上限 (default: 1.0)",
    )
    parser.add_argument(
        "--skip-full-scale-axis-min",
        action="store_true",
        help="full-scale の軸下限指定派生図（from_0p40 等）の生成をスキップ",
    )
    parser.add_argument("--category", default="aba", help="analyze_treatment_scores で使用するカテゴリスラグ")
    parser.add_argument("--analysis-output", default="evaluation/output/analysis_treatment_score/aba", help="analyze_treatment_scores の出力先ディレクトリ")
    parser.add_argument("--hist-bins", nargs="+", type=float, default=[0, 0.25, 0.5, 0.76, 1], help="ヒストグラムのビン境界")
    parser.add_argument("--save-hist-table", action="store_true", default=True, help="ヒストグラム集計 TSV を保存するフラグ（既定で保存）")
    parser.add_argument(
        "--pdf-output",
        default=None,
        help="生成した画像をまとめる PDF の出力先（未指定なら evaluation/output/all_figures.pdf）",
    )
    parser.add_argument("--skip-pdf", action="store_true", help="画像の PDF まとめ出力をスキップ")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]

    # 1) aggregate_model_column
    run_cmd(
        [
            sys.executable,
            "scripts/aggregate_model_column.py",
            "--input-root",
            args.input_root,
            "--column",
            args.column,
            "--id-column",
            args.id_column,
            "--output",
            args.aggregated_tsv,
        ],
        cwd=repo_root,
    )

    # 2) eval_llm_outputs
    run_cmd(
        [
            sys.executable,
            "scripts/eval_llm_outputs.py",
            "--ground-truth-csv",
            args.ground_truth,
            "--aggregated-tsv",
            args.aggregated_tsv,
            "--ground-truth-id-column",
            "Project ID",
            "--ground-truth-column",
            "GroundTruth",
            "--aggregated-id-column",
            args.id_column,
            "--output-dir",
            args.eval_output,
            "--include-positive-baseline",
        ],
        cwd=repo_root,
    )

    generated_imgs: List[Path] = []

    # 3) metrics_bars_and_scatters
    cmd_mbs = [
        sys.executable,
        "scripts/metrics_bars_and_scatters.py",
        "--input",
        str(Path(args.eval_output) / "model_eval_metrics.csv"),
        "--output",
        args.fig_output,
        "--baseline-label",
        args.baseline_label,
    ]
    if not args.skip_full_scale_axis_min:
        cmd_mbs.extend(
            [
                "--full-scale-axis-min",
                str(args.full_scale_axis_min),
                "--full-scale-axis-max",
                str(args.full_scale_axis_max),
            ]
        )
    run_cmd(cmd_mbs, cwd=repo_root)
    # 画像の順序を保持するために、生成予定ファイルを追加（存在チェックは後段で行う）
    # fig_outputはrepo_rootからの相対パスとして解決
    fig_dir = (repo_root / args.fig_output).resolve()
    generated_imgs.extend(
        [
            fig_dir / "bar_accuracy.png",
            fig_dir / "bar_precision.png",
            fig_dir / "bar_recall.png",
            fig_dir / "bar_f1.png",
            # ズーム版はPDFに含めない
            # fig_dir / "scatter_precision_recall_iso_f1_zoomed.png",
            # fig_dir / "scatter_precision_recall_iso_f1_zoomed_no_baseline.png",
            fig_dir / "scatter_precision_recall_iso_f1_full_scale.png",
        ]
    )
    if not args.skip_full_scale_axis_min:
        tag = f"{args.full_scale_axis_min:.2f}".replace(".", "p")
        generated_imgs.append(fig_dir / f"scatter_precision_recall_iso_f1_full_scale_from_{tag}.png")
    generated_imgs.append(
        (repo_root / args.grouped_out).resolve() if (args.grouped_out) else fig_dir / "grouped_metrics_top5_f1.png"
    )

    # 4) analyze_reasoning_runtime
    run_cmd(
        [
            sys.executable,
            "scripts/analyze_reasoning_runtime.py",
            "--input-root",
            args.input_root,
            "--output-dir",
            "evaluation/output/reasoning_runtime",
        ],
        cwd=repo_root,
    )
    # runtime 図を PDF まとめ対象に追加（固定出力パス）
    runtime_fig_dir = (repo_root / "evaluation/output/reasoning_runtime/figs").resolve()
    generated_imgs.extend(
        [
            runtime_fig_dir / "runtime_total_by_model_effort.png",
            runtime_fig_dir / "runtime_total_by_model.png",
            runtime_fig_dir / "runtime_box_model.png",
        ]
    )

    # 5) analyze_treatment_scores
    cmd_ats = [
        sys.executable,
        "scripts/analyze_treatment_scores.py",
        "--input-root",
        args.input_root,
        "--category",
        args.category,
        "--metrics-csv",
        str(Path(args.eval_output) / "model_eval_metrics.csv"),
        "--aggregated-tsv",
        args.aggregated_tsv,
        "--ground-truth-csv",
        args.ground_truth,
        "--output-dir",
        args.analysis_output,
        "--include-tsv-prob",
    ]
    if args.hist_bins:
        cmd_ats.extend(["--hist-bins", *[str(b) for b in args.hist_bins]])
    if args.save_hist_table:
        cmd_ats.append("--save-hist-table")

    run_cmd(cmd_ats, cwd=repo_root)

    # analyze_treatment_scores で生成される代表的な画像を追記
    analysis_dir = (repo_root / args.analysis_output).resolve()
    generated_imgs.extend([
        analysis_dir / "all_vs_high_confidence_precision.png",
        analysis_dir / "all_vs_high_confidence_recall.png",
        analysis_dir / "all_vs_high_confidence_f1.png",
        analysis_dir / "score_histograms.png",
        analysis_dir / "score_histograms_grouped.png",
    ])

    # PDF まとめ
    if not args.skip_pdf:
        pdf_path = (repo_root / args.pdf_output).resolve() if args.pdf_output else (repo_root / "evaluation/output/all_figures.pdf").resolve()
        # 存在する画像のみを対象にし、読み込み可能なものだけを追加
        existing_imgs = [p for p in generated_imgs if p and p.exists()]
        # デバッグ用：見つからなかった画像を表示
        missing_imgs = [p for p in generated_imgs if p and not p.exists()]
        if missing_imgs:
            print(f"[DEBUG] Missing images (will be skipped): {[str(p) for p in missing_imgs]}")
        if existing_imgs:
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            with PdfPages(pdf_path) as pdf:
                for img_path in existing_imgs:
                    try:
                        img = plt.imread(img_path)
                        # 画像のピクセルに応じて高解像度でPDF化（300 dpi 相当）
                        dpi_pdf = 300
                        h, w = img.shape[0], img.shape[1]
                        fig = plt.figure(figsize=(w / dpi_pdf, h / dpi_pdf), dpi=dpi_pdf)
                        ax = fig.add_axes([0, 0, 1, 1])
                        ax.axis('off')
                        ax.imshow(img)
                        pdf.savefig(fig, bbox_inches='tight', pad_inches=0.05, dpi=dpi_pdf)
                        plt.close(fig)
                    except Exception as e:
                        print(f"[WARN] Failed to add {img_path} to PDF: {e}")
            print(f"[INFO] Combined figures saved to {pdf_path}")
        else:
            print("[WARN] No images found to combine into PDF.")

    print("[INFO] Evaluation pipeline completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
