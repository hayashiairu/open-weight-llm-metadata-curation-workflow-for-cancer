#!/usr/bin/env python3
import os
import sys
import json
import time
from typing import Dict, Any, List, Tuple

import requests
import yaml

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def req(endpoint: str, params: Dict[str, Any]) -> Dict[str, Any] | str:
    r = requests.get(f"{EUTILS}/{endpoint}", params=params, timeout=60)
    r.raise_for_status()
    ct = r.headers.get('Content-Type','')
    if 'json' in ct:
        return r.json()
    return r.text


def esearch_gds(term: str, retmax: int, api_key: str = "", email: str = "") -> List[str]:
    p = {
        'db': 'gds',
        'term': term,
        'retmode': 'json',
        'retmax': retmax,
    }
    if api_key:
        p['api_key'] = api_key
    if email:
        p['email'] = email
    j = req('esearch.fcgi', p)
    if not isinstance(j, dict):
        return []
    return j.get('esearchresult', {}).get('idlist', []) or []


def esummary_gds(ids: List[str], api_key: str = "", email: str = "") -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if not ids:
        return out
    p = {
        'db': 'gds',
        'id': ','.join(ids),
        'retmode': 'json',
    }
    if api_key:
        p['api_key'] = api_key
    if email:
        p['email'] = email
    j = req('esummary.fcgi', p)
    if not isinstance(j, dict):
        return out
    res = j.get('result', {})
    uids = res.get('uids', [])
    for uid in uids:
        d = res.get(uid, {})
        out[uid] = d
    return out


def elink_gds_to_bioproject(ids: List[str], api_key: str = "", email: str = "") -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {i: [] for i in ids}
    if not ids:
        return out
    p = {
        'dbfrom': 'gds',
        'db': 'bioproject',
        'id': ','.join(ids),
        'retmode': 'json',
    }
    if api_key:
        p['api_key'] = api_key
    if email:
        p['email'] = email
    j = req('elink.fcgi', p)
    if not isinstance(j, dict):
        return out
    linksets = j.get('linksets', [])
    for ls in linksets:
        ids_from = ls.get('idsfrom', [])
        gds_id = str(ids_from[0]) if ids_from else None
        if not gds_id:
            continue
        biop = []
        for ldb in ls.get('linksetdbs', []) or []:
            if ldb.get('dbto') == 'bioproject':
                biop = [str(x) for x in (ldb.get('links') or [])]
        out[gds_id] = biop
    return out


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    cfg_path = os.path.join(os.path.dirname(base), 'config.yaml')
    with open(cfg_path, 'r') as f:
        cfg = yaml.safe_load(f)
    search_cfg = (cfg.get('search') or {})
    term = (search_cfg.get('gse_term') or 'Arabidopsis thaliana[Organism] AND gse[ETYP]').strip()
    retmax = int(((search_cfg.get('limits') or {}).get('gse_max')) or 10)
    api_key = os.environ.get('NCBI_API_KEY', '')
    email = os.environ.get('NCBI_EMAIL', '')

    ids = esearch_gds(term, retmax=retmax, api_key=api_key, email=email)
    if not ids:
        print('# No GDS ids found for term:', term)
        return 0
    sums = esummary_gds(ids, api_key=api_key, email=email)
    links = elink_gds_to_bioproject(ids, api_key=api_key, email=email)

    # Output TSV to stdout for quick probe
    print('\t'.join(['gds_uid', 'GSE', 'title', 'taxon', 'samples', 'gpl', 'bioproject_ids']))
    for uid in ids:
        d = sums.get(uid, {})
        acc = str(d.get('acc') or d.get('accession') or '')
        title = str(d.get('title') or '')
        taxon = str(d.get('taxon') or d.get('organism') or '')
        samples = str(d.get('n_samples') or d.get('samples') or '')
        gpl = ''
        try:
            plats = d.get('gpl', []) or d.get('platform', [])
            if isinstance(plats, list):
                gpl = ','.join(plats)
            else:
                gpl = str(plats)
        except Exception:
            gpl = ''
        biop = links.get(uid) or []
        print('\t'.join([uid, acc, title.replace('\t',' ').replace('\n',' '), taxon, str(samples), gpl, ','.join(biop)]))
    return 0


if __name__ == '__main__':
    sys.exit(main())

