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
    out_base = os.environ.get('WF_OUT_BASE') or ROOT
    input_dir = os.path.join(out_base, 'retrieve')
    output_dir = os.path.join(out_base, 'yaml')
    os.makedirs(output_dir, exist_ok=True)
    cmd = [sys.executable, os.path.join(ROOT, 'modules', 'tsv_to_yaml.py'), '--input-dir', input_dir, '--output-dir', output_dir, '--overwrite']
    print('+', ' '.join(cmd))
    subprocess.check_call(cmd, cwd=ROOT)

if __name__ == '__main__':
    main()
