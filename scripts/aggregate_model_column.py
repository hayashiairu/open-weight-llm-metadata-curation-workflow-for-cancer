#!/usr/bin/env python
"""
モデル別 TSV から指定列を集計し、単一の TSV へ統合するユーティリティ。

Example:
    python scripts/aggregate_model_column.py \
        --input-root out/20251009_193440 \
        --column treatment.aba \
        --id-column Accession
"""

import argparse
import csv
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Set, Tuple


TARGET_FILENAME = "bioproject_analysis_results_all.tsv"


@dataclass(frozen=True)
class DatasetInfo:
    model_slug: str
    path: str
    effort: Optional[str]


def _discover_datasets(input_root: str) -> List[DatasetInfo]:
    """Find target TSVs beneath the input root (excluding shared outputs)."""
    datasets: List[DatasetInfo] = []
    for root, dirs, files in os.walk(input_root):
        if TARGET_FILENAME not in files:
            continue
        full_path = os.path.join(root, TARGET_FILENAME)
        rel_path = os.path.relpath(full_path, input_root)
        parts = rel_path.split(os.sep)
        if not parts:
            continue
        top_level = parts[0]
        if top_level == "shared":
            continue
        effort: Optional[str] = None
        if len(parts) > 1 and parts[1].startswith("reasoning_"):
            suffix = parts[1][len("reasoning_") :]
            effort = suffix or "default"
        datasets.append(DatasetInfo(model_slug=top_level, path=full_path, effort=effort))
    return sorted(datasets, key=lambda d: (d.model_slug, d.effort or "", d.path))


def _resolve_model_names(input_root: str, datasets: Iterable[DatasetInfo]) -> Dict[str, str]:
    """Return mapping of model slug -> effective display name."""
    names: Dict[str, str] = {}
    for dataset in datasets:
        slug = dataset.model_slug
        if slug in names:
            continue
        info_path = os.path.join(input_root, slug, "logs", "model_info.json")
        display = slug
        if os.path.isfile(info_path):
            try:
                with open(info_path, "r", encoding="utf-8") as handle:
                    info = json.load(handle) or {}
                display = info.get("effective_name") or info.get("configured_name") or slug
            except (OSError, json.JSONDecodeError):
                display = slug
        names[slug] = str(display)
    return names


def _build_header(dataset: DatasetInfo, model_names: Dict[str, str]) -> str:
    """Construct column header from model name and reasoning effort."""
    model_name = model_names.get(dataset.model_slug, dataset.model_slug)
    if dataset.effort:
        return f"{model_name}_{dataset.effort}"
    return model_name


def _split_base_suffix(name: str, suffixes: List[str]) -> Tuple[str, Optional[str]]:
    lower = name.lower()
    for sfx in sorted(suffixes, key=len, reverse=True):
        if lower.endswith(sfx):
            return name[: len(name) - len(sfx)], name[len(name) - len(sfx) :]
    return name, None


def _load_dataset(path: str, id_column: str, target_column: str) -> Dict[str, Optional[str]]:
    """Load a TSV file and return mapping of ID -> target value."""
    result: Dict[str, Optional[str]] = {}
    with open(path, "r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if reader.fieldnames is None:
            raise ValueError(f"TSV header row is missing: {path}")
        missing: List[str] = [
            column for column in (id_column, target_column) if column not in reader.fieldnames
        ]
        if missing:
            raise ValueError(f"Required columns {missing} not found: {path}")
        for row in reader:
            raw_id = row.get(id_column)
            if raw_id is None:
                continue
            identifier = raw_id.strip()
            if not identifier:
                continue
            result[identifier] = row.get(target_column)
    return result


def _write_output(
    output_path: str,
    id_column: str,
    dataset_labels: Iterable[str],
    all_ids: Iterable[str],
    values: Dict[str, Dict[str, Optional[str]]],
) -> None:
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    fieldnames = [id_column, *dataset_labels]
    with open(output_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t")
        writer.writerow(fieldnames)
        for identifier in all_ids:
            row = [identifier]
            for label in dataset_labels:
                row.append(values.get(label, {}).get(identifier, "") or "")
            writer.writerow(row)


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="モデル出力 TSV から指定列を抽出し、ID で結合した表を生成します。"
    )
    parser.add_argument(
        "--input-root",
        required=True,
        help="モデル出力ディレクトリ（例: out/20251009_193440）",
    )
    parser.add_argument(
        "--column",
        default="treatment.aba",
        help="抽出対象列名（デフォルト: treatment.aba）",
    )
    parser.add_argument(
        "--id-column",
        default="Accession",
        help="結合に利用する ID 列名（デフォルト: Accession）",
    )
    parser.add_argument(
        "--output",
        help="生成する TSV の出力パス。未指定の場合は output/aggregated_<timestamp>.tsv に保存。",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        help="出力に含めるモデル名（ヘッダ名）。未指定なら検出した全モデルを含める。",
    )
    parser.add_argument(
        "--suffix-patterns",
        nargs="+",
        help="判定に使う接尾辞（例: _high _mid _low）。未指定時はデフォルトセットを使用。",
    )
    parser.add_argument(
        "--include-non-suffix-models",
        action="store_true",
        help="接尾辞を持たないモデル（reasoning非対応）も必ず含める（デフォルトでは、同一baseにsuffixがあれば無印を除外）。",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="検出した TSV とラベルを表示するだけでファイルは生成しません。",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = parse_args(argv)
    input_root = os.path.abspath(args.input_root)
    if not os.path.isdir(input_root):
        print(f"[ERROR] Input directory not found: {input_root}", file=sys.stderr)
        return 1

    datasets = _discover_datasets(input_root)
    if not datasets:
        print(f"[ERROR] {TARGET_FILENAME} not found under: {input_root}", file=sys.stderr)
        return 1

    model_names = _resolve_model_names(input_root, datasets)

    if args.dry_run:
        for dataset in datasets:
            rel_path = os.path.relpath(dataset.path, input_root)
            header = _build_header(dataset, model_names)
            print(f"[DRY-RUN] {header}: {rel_path}")
        return 0

    allowed = set(args.models) if args.models else None
    default_suffixes = ["_high", "_mid", "_low", "_medium", "_default"]
    keep_suffixes = [s.lower() for s in args.suffix_patterns] if args.suffix_patterns else default_suffixes
    include_non_suffix = args.include_non_suffix_models
    collected_values: Dict[str, Dict[str, Optional[str]]] = {}
    all_ids: List[str] = []
    seen_ids: Set[str] = set()
    ordered_headers: List[str] = []

    for dataset in datasets:
        header = _build_header(dataset, model_names)
        if allowed is not None and header not in allowed:
            continue

        try:
            mapping = _load_dataset(dataset.path, args.id_column, args.column)
        except ValueError as exc:
            print(f"[WARN] {exc}", file=sys.stderr)
            continue
        # 重複ヘッダが出た場合は _dupN を付与して区別
        orig_header = header
        dup_idx = 2
        while header in collected_values:
            header = f"{orig_header}_dup{dup_idx}"
            dup_idx += 1
        collected_values[header] = mapping
        ordered_headers.append(header)
        for identifier in mapping.keys():
            if identifier not in seen_ids:
                seen_ids.add(identifier)
                all_ids.append(identifier)

    if not collected_values:
        print("[ERROR] No valid datasets found. Please verify column names.", file=sys.stderr)
        return 1

    # base/suffix ごとに無印を除外するルールを適用
    base_to_headers: Dict[str, List[str]] = {}
    for header in ordered_headers:
        base, suffix = _split_base_suffix(header, keep_suffixes)
        base_to_headers.setdefault(base, []).append((suffix, header))

    filtered_headers: List[str] = []
    for base, items in base_to_headers.items():
        suffix_headers = [h for sfx, h in items if sfx is not None]
        base_headers = [h for sfx, h in items if sfx is None]
        if suffix_headers:
            filtered_headers.extend(suffix_headers)
            if include_non_suffix:
                filtered_headers.extend(base_headers)
        else:
            filtered_headers.extend([h for _, h in items])

    # 保持順に重複なく整列
    seen_headers: Set[str] = set()
    ordered_labels: List[str] = []
    for header in filtered_headers:
        if header not in seen_headers and header in collected_values:
            seen_headers.add(header)
            ordered_labels.append(header)

    output_path = args.output
    if not output_path:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_dir = os.environ.get("WF_OUT_BASE") or input_root
        output_path = os.path.abspath(
            os.path.join(output_dir, f"aggregated_{args.column.replace('.', '_')}_{timestamp}.tsv")
        )
    else:
        output_path = os.path.abspath(output_path)

    _write_output(output_path, args.id_column, ordered_labels, all_ids, collected_values)
    print(f"[INFO] Wrote aggregated results: {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
