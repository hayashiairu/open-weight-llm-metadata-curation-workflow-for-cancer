#!/usr/bin/env python3
import os
import sys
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
    out_base = os.environ.get('WF_OUT_BASE') or ROOT
    out_path = os.path.join(out_base, 'strict', 'compact.tsv')
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    # Determine polite sleep from config.network and API key presence
    network = cfg.get('network', {}) or {}
    has_key = bool(os.environ.get('NCBI_API_KEY'))
    sleep = float(network.get('polite_delay_with_key', 0.10) if has_key else network.get('polite_delay_without_key', 0.34))

    cmd = [
        sys.executable,
        os.path.join(ROOT, 'modules', 'bioproject_strict_query.py'),
        '--compact',
        '--sleep', str(sleep),
        '-o', out_path,
    ]
    # Optional: override BioProject strict search term from config.search.bioproject_term
    search_cfg = (cfg.get('search') or {})
    env_term = (os.environ.get('WF_BIOPROJECT_TERM') or os.environ.get('BIOPROJECT_TERM') or '').strip()
    biop_term = env_term or (search_cfg.get('bioproject_term') or '').strip()
    if biop_term:
        cmd.extend(['--term', biop_term])
    print('+', ' '.join(cmd))
    subprocess.check_call(cmd, cwd=ROOT)


if __name__ == '__main__':
    main()
