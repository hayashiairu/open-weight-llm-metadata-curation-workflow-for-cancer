#!/usr/bin/env python3
import os
import sys
import csv
from typing import List, Tuple

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)

from modules.classification_config import load_classification  # type: ignore


def _strip_md(text: str) -> str:
    if text is None:
        return ""
    s = str(text).strip()
    if s.startswith('```') and s.endswith('```'):
        s = s.strip('`').strip()
    s = s.replace('**', '').replace('*', '').replace('`', '')
    return s.strip()


def _parse_table_lines(lines: List[str]) -> Tuple[str, List[str]] | Tuple[None, None]:
    header_idx = -1
    for i, ln in enumerate(lines):
        if ln.strip().startswith("| Sample ID |"):
            header_idx = i
            break
    if header_idx < 0 or header_idx + 1 >= len(lines):
        return None, None
    body = []
    j = header_idx + 2
    while j < len(lines):
        t = lines[j].rstrip('\n')
        if not t.strip().startswith('|'):
            break
        body.append(t)
        j += 1
    return lines[header_idx].rstrip('\n'), body


def _iter_markdown_rows(md_dir: str, err_log: str) -> List[dict]:
    header_expected = [
        'Sample ID', 'Classification', 'Species', 'Genotype', 'Tissue / Sample Source', 'Treatment', 'Concentration', 'Time Point / Duration'
    ]
    rows_out = []
    for fn in sorted(os.listdir(md_dir)):
        if not fn.endswith('.step8.md'):
            continue
        proj_id = fn.replace('.step8.md', '')
        path = os.path.join(md_dir, fn)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
        except Exception as e:
            with open(err_log, 'a', encoding='utf-8') as ef:
                ef.write(f"{proj_id}\tread_error\t{e}\n")
            continue

        header_line, body_lines = _parse_table_lines(lines)
        if not header_line or body_lines is None:
            with open(err_log, 'a', encoding='utf-8') as ef:
                ef.write(f"{proj_id}\tno_table_found\n")
            continue
        hdr_cells = [c.strip() for c in header_line.strip().strip('|').split('|')]
        if len(hdr_cells) != len(header_expected):
            with open(err_log, 'a', encoding='utf-8') as ef:
                ef.write(f"{proj_id}\theader_mismatch\t{hdr_cells}\n")
            continue
        for ln in body_lines:
            cells = [_strip_md(c) for c in ln.strip().strip('|').split('|')]
            if len(cells) != len(header_expected):
                with open(err_log, 'a', encoding='utf-8') as ef:
                    ef.write(f"{proj_id}\trow_col_count_mismatch\t{ln.strip()}\n")
                continue
            row = {'project_id': proj_id}
            for idx, key in enumerate(header_expected):
                row[key] = cells[idx]
            rows_out.append(row)
    return rows_out


def main():
    import yaml

    with open(os.path.join(ROOT, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    out_base = os.environ.get('WF_OUT_BASE') or ROOT
    os.makedirs(os.path.join(out_base, 'tsv'), exist_ok=True)
    os.makedirs(os.path.join(out_base, 'logs'), exist_ok=True)

    classification = load_classification(cfg.get('search') or {})
    categories = classification.get('categories', [])
    if not categories:
        print('[INFO] No categories defined; skipping Step9 TSV conversion.')
        return

    for cat in categories:
        slug = cat.get('slug') or 'category'
        label = cat.get('label') or slug
        md_dir = os.path.join(out_base, f'{slug}_md')
        if not os.path.isdir(md_dir):
            print(f"[INFO] Category '{label}' has no markdown directory {md_dir}; skipping.")
            continue
        err_log = os.path.join(out_base, 'logs', f'step9_errors_{slug}.log')
        rows_out = _iter_markdown_rows(md_dir, err_log)
        if not rows_out:
            print(f"[INFO] Category '{label}' produced no rows; skipping TSV write.")
            continue
        out_tsv = os.path.join(out_base, 'tsv', f'{slug}_md_summary.tsv')
        with open(out_tsv, 'w', encoding='utf-8', newline='') as f:
            cols = ['project_id', 'Sample ID', 'Classification', 'Species', 'Genotype', 'Tissue / Sample Source', 'Treatment', 'Concentration', 'Time Point / Duration']
            writer = csv.DictWriter(f, delimiter='\t', fieldnames=cols)
            writer.writeheader()
            for row in rows_out:
                writer.writerow(row)
        print(f"wrote: {out_tsv} rows: {len(rows_out)} (category={label})")


if __name__ == '__main__':
    main()
