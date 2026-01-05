#!/usr/bin/env python3
import os
import sys
import csv
import subprocess
import yaml

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)


def main():
    with open(os.path.join(ROOT, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    paths = cfg['paths']
    inputs = cfg['inputs']
    network = cfg.get('network', {}) or {}
    # Prefer IDs from strict compact.tsv if available
    out_base = os.environ.get('WF_OUT_BASE') or ROOT
    retrieve_dir = os.path.join(out_base, 'retrieve')
    os.makedirs(retrieve_dir, exist_ok=True)
    logs_dir = os.path.join(out_base, 'logs')
    os.makedirs(logs_dir, exist_ok=True)
    strict_compact = os.path.join(out_base, 'strict', 'compact.tsv')
    ids_from_strict = os.path.join(out_base, 'strict', 'ids_from_strict.txt')
    ids_filtered = os.path.join(out_base, 'strict', 'ids_from_strict.filtered.txt')

    use_ids = None
    # Prefer merged ids if present
    ids_merged = os.path.join(out_base, 'strict', 'ids_merged.txt')
    if os.path.exists(ids_merged) and os.path.getsize(ids_merged) > 0:
        use_ids = ids_merged
    if not use_ids and os.path.exists(strict_compact):
        prjs = []
        with open(strict_compact, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f, delimiter='\t')
            for row in reader:
                acc = (row.get('Accession') or '').strip()
                proj = (row.get('Project_Acc') or '').strip()
                pid = acc or proj
                if pid and pid.startswith(('PRJNA','PRJEB','PRJDB')):
                    prjs.append(pid)
        prjs = sorted(set(prjs))
        if prjs:
            # Filter out projects already retrieved (combined.tsv exists and non-empty)
            kept = []
            for pid in prjs:
                comb = os.path.join(retrieve_dir, pid, f"{pid}_combined.tsv")
                if os.path.exists(comb):
                    try:
                        # consider non-empty header+rows as downloaded
                        nonempty = os.path.getsize(comb) > 0
                    except Exception:
                        nonempty = True
                    if nonempty:
                        continue
                kept.append(pid)
            os.makedirs(os.path.dirname(ids_from_strict), exist_ok=True)
            with open(ids_from_strict, 'w', encoding='utf-8') as wf:
                wf.write("\n".join(prjs) + "\n")
            with open(ids_filtered, 'w', encoding='utf-8') as wf:
                if kept:
                    wf.write("\n".join(kept) + "\n")
            # choose filtered ids if any, otherwise nothing to do
            use_ids = ids_filtered if kept else None
    if not use_ids:
        # Fallback to configured ids file
        use_ids = inputs['ids_file']
        # Resolve relative to workflow root
        if not os.path.isabs(use_ids):
            use_ids = os.path.normpath(os.path.join(ROOT, use_ids))
        # Guard: if the configured ids file does not exist, stop early to avoid
        # accidentally treating the path string as an accession.
        if not os.path.exists(use_ids):
            raise SystemExit(
                f"IDs file not found: {use_ids}. Run Step1 to generate strict/compact.tsv or set inputs.ids_file to an existing file."
            )

    # Report which IDs source is used (for reproducibility)
    try:
        with open(os.path.join(logs_dir, 'retrieve_ids_source.txt'), 'w', encoding='utf-8') as sf:
            sf.write(str(use_ids) + "\n")
    except Exception:
        pass

    # If use_ids is a file path, filter out projects already retrieved under retrieve_dir
    if os.path.isfile(use_ids):
        try:
            with open(use_ids, 'r', encoding='utf-8') as rf:
                ids_all = [ln.strip() for ln in rf if ln.strip() and not ln.strip().startswith('#')]
        except Exception as e:
            ids_all = []
        # Optional limit for controlled test runs (e.g., first 100 projects)
        try:
            limit_projects = int(os.environ.get('WF_LIMIT_PROJECTS', '0') or 0)
        except Exception:
            limit_projects = 0
        if limit_projects > 0:
            ids_all = ids_all[:limit_projects]
        kept2 = []
        for pid in ids_all:
            comb = os.path.join(retrieve_dir, pid, f"{pid}_combined.tsv")
            if os.path.exists(comb):
                try:
                    nonempty = os.path.getsize(comb) > 0
                except Exception:
                    nonempty = True
                if nonempty:
                    continue
            kept2.append(pid)
        filtered_ids_path = os.path.join(out_base, 'strict', 'ids_filtered_for_step2.txt')
        os.makedirs(os.path.dirname(filtered_ids_path), exist_ok=True)
        # Always snapshot the incoming IDs for traceability
        try:
            with open(os.path.join(logs_dir, 'retrieve_input_ids.txt'), 'w', encoding='utf-8') as snapf:
                snapf.write("\n".join(ids_all) + ("\n" if ids_all else ""))
        except Exception:
            pass

        if kept2:
            with open(filtered_ids_path, 'w', encoding='utf-8') as wf:
                wf.write("\n".join(sorted(set(kept2))) + "\n")
            use_ids = filtered_ids_path
        else:
            print('[INFO] All projects already retrieved. Nothing to do for Step2.')
            return

    # Propagate ENA fields and polite delay based on API key presence
    ena_fields = (inputs.get('ena_fields') or 'all')
    has_key = bool(os.environ.get('NCBI_API_KEY'))
    delay = float(network.get('polite_delay_with_key', 0.10) if has_key else network.get('polite_delay_without_key', 0.34))

    cmd = [
        sys.executable,
        os.path.join(ROOT, 'modules', 'sra_ena_retriever.py'),
        '-i', use_ids,
        '-o', retrieve_dir,
        '--ena-fields', str(ena_fields),
        '--delay', str(delay),
    ]
    print(f"[INFO] Using IDs file: {use_ids}")
    print('+', ' '.join(cmd))
    subprocess.check_call(cmd, cwd=ROOT)


if __name__ == '__main__':
    main()
