#!/usr/bin/env python3
"""Generate BioProject/GSE search terms from keyword categories.

Usage:
  python scripts/generate_search_terms.py --config config.yaml --out-dir output/queries
  python scripts/generate_search_terms.py --config config.yaml --preview

Inputs:
  - YAML config file with `search.keywords` mapping.
Outputs:
  - Text files containing generated query strings (when --out-dir is provided).
Processing summary:
  1. Read keyword categories.
  2. Build BioProject and GSE terms while keeping fixed filter clauses.
  3. Optionally write results and/or print for inspection.
"""
from __future__ import annotations

import argparse
import os
import sys
import yaml

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from modules.search_query_builder import build_queries, format_preview, write_query_files


def main() -> int:
    parser = argparse.ArgumentParser(description='Generate BioProject/GSE search terms from keywords')
    parser.add_argument('--config', default='config.yaml', help='Path to workflow config YAML (default: config.yaml)')
    parser.add_argument('--out-dir', default='', help='Optional directory to write generated queries')
    parser.add_argument('--preview', action='store_true', help='Print generated queries to stdout')
    args = parser.parse_args()

    if not os.path.exists(args.config):
        parser.error(f'config file not found: {args.config}')

    with open(args.config, 'r', encoding='utf-8') as fp:
        cfg = yaml.safe_load(fp) or {}

    search_cfg = (cfg.get('search') or {})
    bioproject_term, gse_term = build_queries(search_cfg)

    if args.preview:
        print(format_preview(bioproject_term, gse_term))

    if args.out_dir:
        write_query_files(args.out_dir, bioproject_term, gse_term)

    return 0


if __name__ == '__main__':
    sys.exit(main())
