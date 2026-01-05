#!/usr/bin/env python3
import os
import sys
import yaml
import subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)


def main():
    with open(os.path.join(ROOT, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    # summarize_project_tables expects ./results under its own directory (modules/)
    # Create a symlink modules/results -> out/retrieve
    out_base = os.environ.get('WF_OUT_BASE') or ROOT
    retrieve_dir = os.path.join(out_base, 'retrieve')
    modules_dir = os.path.join(ROOT, 'modules')
    results_dir = os.path.join(modules_dir, 'results')
    # Cleanup stale path if exists and is not a symlink dir to retrieve
    try:
        if os.path.islink(results_dir) or os.path.exists(results_dir):
            try:
                os.remove(results_dir)
            except IsADirectoryError:
                pass
    except Exception:
        pass
    rel_target = os.path.relpath(retrieve_dir, modules_dir)
    if not os.path.exists(results_dir):
        os.symlink(rel_target, results_dir)
    out_tsv = os.path.join(out_base, 'tsv', 'project_summary.tsv')
    os.makedirs(os.path.dirname(out_tsv), exist_ok=True)
    cmd = [sys.executable, os.path.join(ROOT, 'modules', 'summarize_project_tables.py'), '--out', out_tsv]
    print('+', ' '.join(cmd))
    subprocess.check_call(cmd, cwd=ROOT)

if __name__ == '__main__':
    main()
