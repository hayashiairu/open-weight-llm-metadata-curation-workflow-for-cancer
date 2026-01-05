#!/usr/bin/env python3
import os
import sys
import csv
import glob
import argparse
from typing import Dict, List, Set, Tuple
import yaml

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)


def norm_text(s: str) -> str:
    if s is None:
        return ""
    t = " ".join(str(s).strip().split())
    return t.lower()


def load_summary(path: str) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    with open(path, 'r', encoding='utf-8') as f:
        rdr = csv.DictReader(f, delimiter='\t')
        for r in rdr:
            rows.append(r)
    return rows


def read_srs_to_runs(path: str) -> Dict[str, Set[str]]:
    """Build mapping: SRS (secondary_sample_accession) -> set(run_accession). Robust to header variants."""
    srs_to_runs: Dict[str, Set[str]] = {}
    with open(path, 'r', encoding='utf-8') as f:
        rdr = csv.DictReader(f, delimiter='\t')
        fields = [fn or '' for fn in (rdr.fieldnames or [])]
        fields_l = [fn.lower() for fn in fields]

        # detect SRS key
        srs_key = None
        for cand in (
            'secondary_sample_accession', 'ena.secondary_sample_accession',
            'sample_accession', 'ena.sample_accession', 'biosample_accession'
        ):
            if cand in fields_l:
                srs_key = fields[fields_l.index(cand)]
                break
        if srs_key is None:
            for i, fl in enumerate(fields_l):
                if 'secondary_sample_accession' in fl or fl.endswith('sample_accession'):
                    srs_key = fields[i]
                    break

        # detect RUN key (prefer *run_accession*)
        run_key = None
        for i, fl in enumerate(fields_l):
            if 'run_accession' in fl:
                run_key = fields[i]
                break
        if run_key is None:
            for cand in ('ena.run_accession', 'run', 'Run', 'sra_run_accession'):
                if cand in fields:
                    run_key = cand
                    break

        if srs_key is None or run_key is None:
            return srs_to_runs

        for r in rdr:
            srs_raw = (r.get(srs_key) or '').strip()
            if not srs_raw:
                continue
            srs_items = [x.strip() for x in srs_raw.replace(';', ',').split(',') if x.strip()]
            run_id = (r.get(run_key) or '').strip()
            if not run_id:
                continue
            for s in srs_items:
                key = s.upper()
                srs_to_runs.setdefault(key, set()).add(run_id)
    return srs_to_runs


def process_one_summary(summary_path: str, out_base: str, retrieve_dir: str, logs_dir: str) -> Tuple[int, int, str]:
    """Return (rows_out, unmatched_count, out_tsv_path)."""
    rows = load_summary(summary_path)
    proj2samples: Dict[str, List[Dict[str, str]]] = {}
    for r in rows:
        pid = (r.get('project_id') or '').strip()
        if not pid:
            continue
        proj2samples.setdefault(pid, []).append(r)

    # decide output name by replacing suffix
    base_name = os.path.basename(summary_path)
    if base_name.endswith('_md_summary.tsv'):
        out_name = base_name.replace('_md_summary.tsv', '_sample_runs.tsv')
    else:
        stem, ext = os.path.splitext(base_name)
        out_name = f"{stem}_sample_runs.tsv"

    out_tsv = os.path.join(out_base, 'tsv', out_name)
    os.makedirs(os.path.dirname(out_tsv), exist_ok=True)
    unmatched_log = os.path.join(logs_dir, f"step10_unmatched_{os.path.splitext(base_name)[0]}.tsv")

    out_rows: List[Dict[str, str]] = []
    unmatched: List[Tuple[str, str, str]] = []

    for pid, srows in sorted(proj2samples.items()):
        comb = os.path.join(retrieve_dir, pid, f"{pid}_combined.tsv")
        if not os.path.exists(comb):
            for r in srows:
                unmatched.append((pid, (r.get('Sample ID') or '').strip(), 'combined.tsv missing'))
            continue
        srs_to_runs = read_srs_to_runs(comb)
        for r in srows:
            sid_raw = (r.get('Sample ID') or '').strip()
            key = sid_raw.upper()
            if key in srs_to_runs:
                run_ids = srs_to_runs[key]
                out_rows.append({
                    'project_id': pid,
                    'Sample ID': sid_raw,
                    'run_ids': ",".join(sorted(run_ids)),
                    'match_field': 'secondary_sample_accession',
                    'matched_value': sid_raw,
                    'notes': ''
                })
            else:
                unmatched.append((pid, sid_raw, 'sample_id not in retrieve mapping'))

    with open(out_tsv, 'w', encoding='utf-8', newline='') as f:
        cols = ['project_id', 'Sample ID', 'run_ids', 'match_field', 'matched_value', 'notes']
        w = csv.DictWriter(f, delimiter='\t', fieldnames=cols)
        w.writeheader()
        for r in out_rows:
            w.writerow(r)
    if unmatched:
        with open(unmatched_log, 'w', encoding='utf-8', newline='') as f:
            w = csv.writer(f, delimiter='\t')
            w.writerow(['project_id', 'Sample ID', 'reason'])
            for pid, sid, reason in unmatched:
                w.writerow([pid, sid, reason])
    print(f"[Step10] wrote: {out_tsv} rows: {len(out_rows)} (unmatched: {len(unmatched)})")
    return len(out_rows), len(unmatched), out_tsv


def main():
    ap = argparse.ArgumentParser(description='Step10: map Sample ID to Run IDs for all *_md_summary.tsv files')
    ap.add_argument('--tsv-dir', default='', help='Override TSV directory (default: $WF_OUT_BASE/tsv)')
    ap.add_argument('--retrieve-dir', default='', help='Override retrieve directory (default: prefer $WF_SHARED_BASE/retrieve, fallback to $WF_OUT_BASE/retrieve)')
    args = ap.parse_args()

    with open(os.path.join(ROOT, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    out_base = os.environ.get('WF_OUT_BASE') or ROOT
    shared_base = os.environ.get('WF_SHARED_BASE')
    tsv_dir = args.tsv_dir or os.path.join(out_base, 'tsv')

    if args.retrieve_dir:
        retrieve_dir = os.path.abspath(args.retrieve_dir)
    else:
        candidates = []
        if shared_base:
            candidates.append(os.path.join(shared_base, 'retrieve'))
        candidates.append(os.path.join(out_base, 'retrieve'))
        retrieve_dir = None
        for cand in candidates:
            if os.path.isdir(cand):
                retrieve_dir = cand
                break
        if retrieve_dir is None:
            retrieve_dir = candidates[0]
    print(f"[Step10] using retrieve dir: {retrieve_dir}")
    logs_dir = os.path.join(out_base, 'logs')
    os.makedirs(logs_dir, exist_ok=True)

    # find all *_md_summary.tsv files
    summary_files = sorted(glob.glob(os.path.join(tsv_dir, '*_md_summary.tsv')))
    if not summary_files:
        print(f"[Step10] no *_md_summary.tsv found under {tsv_dir}; nothing to do")
        return 0

    total_rows = 0
    total_unmatched = 0
    for sp in summary_files:
        try:
            r, u, out_path = process_one_summary(sp, out_base, retrieve_dir, logs_dir)
            total_rows += r
            total_unmatched += u
        except Exception as e:
            print(f"[Step10] ERROR processing {sp}: {e}", file=sys.stderr)
            continue
    print(f"[Step10] done. total_rows={total_rows} total_unmatched={total_unmatched}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
