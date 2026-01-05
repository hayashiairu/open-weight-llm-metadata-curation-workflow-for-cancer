#!/usr/bin/env python
"""Rebuild Step6 TSVs (JSON->TSV and vote_summary) without rerunning LLM.

- json_runs から最終 JSON が欠けている場合は多数決で再生成して json/ に書き戻すオプションを追加
  （デフォルトで有効）

Usage example:
    python scripts/regenerate_step6_outputs.py \
        --base out/20251009_193440/gemini-3-pro-preview

Options:
    --base      Step6 出力ルート（json / json_runs / logs / tsv があるディレクトリ）
    --config    config.yaml パス（既定: リポジトリルートの config.yaml）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, Any, List

import yaml

# Ensure repo root is on sys.path so `modules.*` can be imported when run via `python scripts/...`
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules.classification_config import load_classification
from modules.llm.json_to_tsv import convert
from modules.llm.vote import aggregate_votes


def rebuild_tsv(base: Path, classification: Dict[str, Any]) -> Path:
    json_dir = base / "json"
    tsv_dir = base / "tsv"
    tsv_dir.mkdir(parents=True, exist_ok=True)
    out_path = tsv_dir / "bioproject_analysis_results_all.tsv"
    convert(str(json_dir), str(out_path), classification=classification)
    return out_path


def rebuild_vote_summary(base: Path, classification: Dict[str, Any], requested_runs: int) -> Path:
    runs_root = base / "json_runs"
    out_path = base / "logs" / "step6_vote_summary.tsv"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    header = "Accession\tEffort\tRequestedRuns\tCompletedRuns\tFlagsJSON\n"
    lines: List[str] = []

    for proj_dir in sorted(runs_root.glob("*")):
        if not proj_dir.is_dir():
            continue
        runs = sorted(proj_dir.glob("run_*.json"))
        if not runs:
            continue
        payloads: List[Dict[str, Any]] = []
        for r in runs:
            with open(r, "r", encoding="utf-8") as f:
                payloads.append(json.load(f))

        acc = proj_dir.name
        final_payload, summary = aggregate_votes(
            accession=acc,
            payloads=payloads,
            classification=classification,
            requested_runs=requested_runs,
        )
        flags_json = json.dumps(summary.get("flags", {}), ensure_ascii=False, sort_keys=True)
        lines.append("\t".join([
            acc,
            "null",  # effort 列（reasoning 無効時）
            str(requested_runs),
            str(len(payloads)),
            flags_json,
        ]))

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(header)
        if lines:
            f.write("\n".join(lines) + "\n")
    return out_path


def rebuild_final_jsons(base: Path, classification: Dict[str, Any], requested_runs: int, overwrite: bool) -> int:
    """Use json_runs to reconstruct json/<acc>.json files. Returns count written."""
    json_dir = base / "json"
    json_dir.mkdir(parents=True, exist_ok=True)
    runs_root = base / "json_runs"
    written = 0
    for proj_dir in sorted(runs_root.glob("*")):
        if not proj_dir.is_dir():
            continue
        acc = proj_dir.name
        final_json = json_dir / f"{acc}.json"
        if final_json.exists() and not overwrite:
            continue
        runs = sorted(proj_dir.glob("run_*.json"))
        if not runs:
            continue
        payloads: List[Dict[str, Any]] = []
        for r in runs:
            with open(r, "r", encoding="utf-8") as f:
                payloads.append(json.load(f))
        final_payload, _ = aggregate_votes(
            accession=acc,
            payloads=payloads,
            classification=classification,
            requested_runs=requested_runs,
        )
        with open(final_json, "w", encoding="utf-8") as f:
            json.dump(final_payload, f, ensure_ascii=False, indent=2)
        written += 1
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="Regenerate Step6 TSVs from existing JSON outputs (no LLM calls).")
    parser.add_argument("--base", required=True, help="Step6 出力ディレクトリ (json/json_runs 配下を含む)")
    parser.add_argument("--config", default="config.yaml", help="config.yaml のパス")
    parser.add_argument("--rebuild-json", action="store_true", default=True, help="json_runs から最終 json を再生成してから TSV を作成 (既定オン)")
    parser.add_argument("--no-rebuild-json", dest="rebuild_json", action="store_false", help="最終 json を再生成しない")
    parser.add_argument("--overwrite-json", action="store_true", default=True, help="既存 json/<acc>.json を上書きする (既定オン)")
    parser.add_argument("--no-overwrite-json", dest="overwrite_json", action="store_false", help="既存 json は残し、欠損のみ補完")
    args = parser.parse_args()

    base = Path(args.base).resolve()
    if not base.exists():
        raise SystemExit(f"Base directory not found: {base}")

    with open(args.config, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    classification = load_classification(cfg.get("search") or {})
    requested_runs = int((cfg.get("llm") or {}).get("vote_runs", 1) or 1)

    if args.rebuild_json:
        filled = rebuild_final_jsons(base, classification, requested_runs, overwrite=args.overwrite_json)
        if filled:
            print(f"[INFO] Rebuilt {filled} final JSON files from json_runs")

    tsv_path = rebuild_tsv(base, classification)
    vote_path = rebuild_vote_summary(base, classification, requested_runs)

    print(f"[INFO] TSV regenerated -> {tsv_path}")
    print(f"[INFO] Vote summary regenerated -> {vote_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
