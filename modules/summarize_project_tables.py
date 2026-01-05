#!/usr/bin/env python3
"""
集計スクリプト: results/PRJxxxx/PRJxxxx_combined.tsv を走査し、
プロジェクト単位で以下の情報をTSVで要約する。

- db_type: PRJDB / PRJEB / PRJNA（ディレクトリ名の接頭辞）
- project_id: PRJxxxx（ディレクトリ名）
- first_public: 列 first_public の最小値（YYYY-MM-DD 優先、文字列比較可能な形式に正規化）
- last_updated: 列 last_updated の最大値
- sample_count: データ行数（ヘッダーを除く全行数）
- library_layout: SINGLE / PAIRED / BOTH（プロジェクト内ユニーク値に基づく）
- scientific_name: ユニーク値を "; " で結合
- tax_id: ユニーク値を "; " で結合
- instrument_model: 可能なら instrument_model、無ければ instrument_platform を代替
- ena.study_title, ena.project_name: ユニーク値を "; " で結合

出力先: 既定は WF_OUT_BASE/tsv/project_summary.tsv。--out で上書き可能。
"""

from __future__ import annotations

import csv
import os
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple
import argparse


def find_results_dir(base_dir: Path) -> Path:
    candidate = base_dir / "results"
    if not candidate.is_dir():
        raise FileNotFoundError(f"results ディレクトリが見つかりません: {candidate}")
    return candidate


def safe_read_tsv_header(path: Path) -> Optional[List[str]]:
    try:
        with path.open("r", encoding="utf-8") as f:
            reader = csv.reader(f, delimiter="\t")
            for row in reader:
                if not row:
                    continue
                return row
    except Exception:
        return None
    return None


def iter_tsv_rows(path: Path) -> Iterable[List[str]]:
    with path.open("r", encoding="utf-8") as f:
        reader = csv.reader(f, delimiter="\t")
        for i, row in enumerate(reader):
            if i == 0:
                # ヘッダー
                continue
            if not row:
                continue
            yield row


def normalize_date_for_compare(value: str) -> Optional[str]:
    """
    日付比較用に YYYY-MM-DD のみを抽出する。該当しない場合は None。
    例: "2022-08-11 12:34:56" -> "2022-08-11"
    """
    if not value:
        return None
    # 最初に YYYY-MM-DD を抽出
    m = re.search(r"(\d{4}-\d{2}-\d{2})", value)
    if m:
        return m.group(1)
    return None


def join_unique(values: Iterable[str]) -> str:
    uniq: List[str] = []
    seen: Set[str] = set()
    for v in values:
        v = (v or "").strip()
        if not v:
            continue
        if v in seen:
            continue
        seen.add(v)
        uniq.append(v)
    return "; ".join(uniq)


def summarize_project(project_dir: Path) -> Optional[Dict[str, str]]:
    project_id = project_dir.name
    db_type = project_id[:5]

    combined_path = project_dir / f"{project_id}_combined.tsv"
    if not combined_path.is_file():
        # combined が無ければスキップ
        return None

    header = safe_read_tsv_header(combined_path)
    if not header:
        return None

    # 列インデックス解決（存在しない場合は -1）
    def col_idx(col_name: str) -> int:
        try:
            return header.index(col_name)
        except ValueError:
            return -1

    idx_first_public = col_idx("first_public")
    idx_last_updated = col_idx("last_updated")
    idx_library_layout = col_idx("library_layout")
    idx_scientific_name = col_idx("scientific_name")
    idx_tax_id = col_idx("tax_id")
    idx_instrument_model = col_idx("instrument_model")
    idx_instrument_platform = col_idx("instrument_platform")
    idx_ena_study_title = col_idx("ena.study_title")
    idx_ena_project_name = col_idx("ena.project_name")

    first_public_min: Optional[str] = None
    last_updated_max: Optional[str] = None
    library_layout_values: Set[str] = set()
    scientific_name_values: List[str] = []
    tax_id_values: List[str] = []
    instrument_model_values: List[str] = []
    instrument_platform_values: List[str] = []
    ena_study_title_values: List[str] = []
    ena_project_name_values: List[str] = []

    data_row_count = 0

    for row in iter_tsv_rows(combined_path):
        data_row_count += 1

        if idx_first_public >= 0 and idx_first_public < len(row):
            v = normalize_date_for_compare(row[idx_first_public])
            if v is not None:
                if first_public_min is None or v < first_public_min:
                    first_public_min = v

        if idx_last_updated >= 0 and idx_last_updated < len(row):
            v = normalize_date_for_compare(row[idx_last_updated])
            if v is not None:
                if last_updated_max is None or v > last_updated_max:
                    last_updated_max = v

        if idx_library_layout >= 0 and idx_library_layout < len(row):
            v = (row[idx_library_layout] or "").strip()
            if v:
                library_layout_values.add(v)

        if idx_scientific_name >= 0 and idx_scientific_name < len(row):
            scientific_name_values.append(row[idx_scientific_name])

        if idx_tax_id >= 0 and idx_tax_id < len(row):
            tax_id_values.append(row[idx_tax_id])

        if idx_instrument_model >= 0 and idx_instrument_model < len(row):
            instrument_model_values.append(row[idx_instrument_model])

        if idx_instrument_platform >= 0 and idx_instrument_platform < len(row):
            instrument_platform_values.append(row[idx_instrument_platform])

        if idx_ena_study_title >= 0 and idx_ena_study_title < len(row):
            ena_study_title_values.append(row[idx_ena_study_title])

        if idx_ena_project_name >= 0 and idx_ena_project_name < len(row):
            ena_project_name_values.append(row[idx_ena_project_name])

    if data_row_count == 0:
        # データ行が無ければスキップ
        return None

    # library_layout の正規化
    layout_value: str = ""
    if library_layout_values:
        # SINGLE/PAIRED の混在を検出
        normalized = {v.upper() for v in library_layout_values}
        has_single = "SINGLE" in normalized
        has_paired = "PAIRED" in normalized
        if has_single and has_paired:
            layout_value = "BOTH"
        elif has_single:
            layout_value = "SINGLE"
        elif has_paired:
            layout_value = "PAIRED"
        else:
            # その他の値のみ
            layout_value = join_unique(library_layout_values)

    # instrument_model の代替（なければ platform を採用）
    instrument_value = join_unique(instrument_model_values)
    if not instrument_value:
        instrument_value = join_unique(instrument_platform_values)

    result: Dict[str, str] = {
        "db_type": db_type,
        "project_id": project_id,
        "first_public": first_public_min or "",
        "last_updated": last_updated_max or "",
        "sample_count": str(data_row_count),
        "library_layout": layout_value,
        "scientific_name": join_unique(scientific_name_values),
        "tax_id": join_unique(tax_id_values),
        "instrument_model": instrument_value,
        "ena.study_title": join_unique(ena_study_title_values),
        "ena.project_name": join_unique(ena_project_name_values),
    }

    return result


def main(argv: List[str]) -> int:
    base_dir = Path(__file__).resolve().parent
    results_dir = find_results_dir(base_dir)

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="出力TSVパス (省略時: WF_OUT_BASE/tsv/project_summary.tsv)")
    args = ap.parse_args(argv[1:])

    rows: List[Dict[str, str]] = []
    for entry in sorted(results_dir.iterdir()):
        if not entry.is_dir():
            continue
        name = entry.name
        if not name.startswith("PRJ"):
            continue
        summary = summarize_project(entry)
        if summary is None:
            continue
        rows.append(summary)

    # 並び順: db_type, project_id
    rows.sort(key=lambda r: (r.get("db_type", ""), r.get("project_id", "")))

    if args.out:
        out_path = Path(args.out)
    else:
        wf_out_base = os.environ.get("WF_OUT_BASE")
        if wf_out_base:
            out_path = Path(wf_out_base) / "tsv" / "project_summary.tsv"
        else:
            out_path = base_dir / "project_summary.tsv"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "db_type",
        "project_id",
        "first_public",
        "last_updated",
        "sample_count",
        "library_layout",
        "scientific_name",
        "tax_id",
        "instrument_model",
        "ena.study_title",
        "ena.project_name",
    ]

    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)

    print(f"Wrote summary: {out_path} ({len(rows)} projects)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))


