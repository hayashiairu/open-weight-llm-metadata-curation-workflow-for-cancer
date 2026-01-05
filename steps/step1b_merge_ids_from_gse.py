#!/usr/bin/env python3
import os
import sys
import csv
import yaml
import requests
import xml.etree.ElementTree as ET
import io

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)


def load_uid_to_prj(compact_path: str) -> dict:
    mp = {}
    if not os.path.exists(compact_path):
        return mp
    with open(compact_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            uid = (row.get('uid') or '').strip()
            acc = (row.get('Accession') or row.get('Project_Acc') or '').strip()
            if uid and acc:
                mp[uid] = acc
    return mp


def parse_gse_probe(probe_path: str) -> list[tuple[str, list[str]]]:
    """Probe TSV を読み取り、(gds_uid, 統合IDリスト) を返す。

    - 列順に依存せず、ヘッダ名で取得（gds_uid, bioproject_ids, bioproject_uids）
    - 行末の空欄（trailing empty field）が落ちても安全
    - bioproject_ids（PRJ*）と bioproject_uids（数値UID）を統合・重複排除
    """
    out: list[tuple[str, list[str]]] = []
    if not os.path.exists(probe_path):
        return out
    with open(probe_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            if not row:
                continue
            gds_uid = (row.get('gds_uid') or row.get('GDS_UID') or '').strip()
            if not gds_uid:
                continue
            ids_raw = (row.get('bioproject_ids') or '').strip()
            uids_raw = (row.get('bioproject_uids') or '').strip()
            merged: list[str] = []
            seen: set[str] = set()
            for s in (ids_raw, uids_raw):
                if not s:
                    continue
                for x in s.split(','):
                    x = x.strip()
                    if x and x not in seen:
                        merged.append(x)
                        seen.add(x)
            out.append((gds_uid, merged))
    return out


def parse_gse_prj_map(map_path: str) -> list[tuple[str, list[str]]]:
    out: dict[str, list[str]] = {}
    if not os.path.exists(map_path):
        return []
    with open(map_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='\t')
        # Expect headers: gds_uid, bioproject_id
        for row in reader:
            g = (row.get('gds_uid') or '').strip()
            p = (row.get('bioproject_id') or '').strip()
            if not g or not p:
                continue
            out.setdefault(g, []).append(p)
    return list(out.items())


def read_gse_acc_map(probe_path: str) -> dict[str, str]:
    """gds_uid -> GSE accession (e.g., GSE34984) from probe TSV. Missing values skipped."""
    mp: dict[str, str] = {}
    if not os.path.exists(probe_path):
        return mp
    with open(probe_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            if not row:
                continue
            uid = (row.get('gds_uid') or '').strip()
            acc = (row.get('GSE') or '').strip()
            if uid and acc:
                mp[uid] = acc
    return mp


def togoid_convert_gse_to_bioproject(gse_accs: list[str], chunk: int = 180, timeout: int = 60) -> dict[str, list[str]]:
    """Use TogoID API to convert GEO Series to BioProject accessions (best-effort)."""
    out: dict[str, list[str]] = {}
    base = "https://api.togoid.dbcls.jp/convert"
    params_fixed = {
        "route": "geo_series,TIO_000001,bioproject",
        "report": "all",
        "format": "csv",
        "output": "id",
    }
    gse_accs = [a for a in (gse_accs or []) if a]
    for i in range(0, len(gse_accs), chunk):
        sub = gse_accs[i:i+chunk]
        if not sub:
            continue
        try:
            p = dict(params_fixed)
            p['ids'] = ','.join(sub)
            r = requests.get(base, params=p, timeout=timeout)
            r.raise_for_status()
            reader = csv.DictReader(io.StringIO(r.text))
            for row in reader:
                gse = (row.get('geo_series_id') or '').strip()
                prj = (row.get('bioproject_id') or '').strip()
                if gse and prj:
                    out.setdefault(gse, []).append(prj)
        except Exception:
            continue
    for k, arr in list(out.items()):
        out[k] = sorted({x for x in arr if x})
    return out


def fetch_bioproject_accessions(uids: list[str], api_key: str = "", email: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if not uids:
        return out
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
    params_common = {"db": "bioproject", "retmode": "xml"}
    if api_key:
        params_common["api_key"] = api_key
    if email:
        params_common["email"] = email
    chunk = 150
    for i in range(0, len(uids), chunk):
        sub = [u for u in uids[i:i+chunk] if u]
        if not sub:
            continue
        p = dict(params_common)
        p["id"] = ",".join(sub)
        r = requests.get(base, params=p, timeout=120)
        r.raise_for_status()
        root = ET.fromstring(r.text)
        for ds in root.findall(".//DocumentSummary"):
            uid = (ds.get("uid") or "").strip()
            arch = ds.find(".//Project/ProjectID/ArchiveID")
            acc = (arch.get("accession") or "").strip() if arch is not None else ""
            if uid and acc:
                out[uid] = acc
    return out


def main():
    with open(os.path.join(ROOT, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    out_base = os.environ.get('WF_OUT_BASE') or ROOT

    strict_dir = os.path.join(out_base, 'strict')
    os.makedirs(strict_dir, exist_ok=True)
    compact_path = os.path.join(strict_dir, 'compact.tsv')
    uid2prj = load_uid_to_prj(compact_path)

    # GEOファイルは geo/ 配下
    geo_dir = os.path.join(out_base, 'geo')
    os.makedirs(geo_dir, exist_ok=True)
    # Prefer normalized PRJ mapping if present
    prj_map_path = os.path.join(geo_dir, 'gse_to_bioproject_ids.tsv')
    pairs = parse_gse_prj_map(prj_map_path)
    if not pairs:
        # fallback to probe (metadata-only; may not contain IDs)
        probe_path = os.path.join(geo_dir, 'gse_probe.tsv')
        pairs = parse_gse_probe(probe_path)
    # Build gds_uid -> GSE accession map for TogoID (best-effort)
    probe_path = os.path.join(geo_dir, 'gse_probe.tsv')
    gds2gse = read_gse_acc_map(probe_path)

    # Collect PRJ IDs from strict compact and from GSE mapping
    prj_set: set[str] = set()
    # from strict
    for uid, acc in uid2prj.items():
        if acc.startswith(('PRJNA', 'PRJEB', 'PRJDB')):
            prj_set.add(acc)
    # from gse
    unresolved_uids: set[str] = set()
    for gds_uid, items in pairs:
        for it in items:
            up = it.upper()
            if up.startswith(('PRJNA', 'PRJEB', 'PRJDB')):
                prj_set.add(up)
            else:
                # try uid mapping (from strict compact)
                acc = uid2prj.get(it) or uid2prj.get(it.lstrip('0'))
                if acc and acc.startswith(('PRJNA', 'PRJEB', 'PRJDB')):
                    prj_set.add(acc)
                else:
                    if it.isdigit():
                        unresolved_uids.add(it)

    # (optional) no TogoID augmentation during merge in revert

    # Resolve remaining numeric BioProject uids directly via EFetch
    if unresolved_uids:
        api_key = os.environ.get('NCBI_API_KEY', '')
        email = os.environ.get('NCBI_EMAIL', '')
        try:
            uid_map = fetch_bioproject_accessions(sorted(unresolved_uids), api_key=api_key, email=email)
            for uid, acc in uid_map.items():
                if acc.upper().startswith(('PRJNA', 'PRJEB', 'PRJDB')):
                    prj_set.add(acc.upper())
        except Exception as e:
            print('[WARN] EFetch resolve failed:', e, file=sys.stderr)

    out_ids = os.path.join(strict_dir, 'ids_merged.txt')
    if prj_set:
        with open(out_ids, 'w', encoding='utf-8') as wf:
            for pid in sorted(prj_set):
                wf.write(pid + '\n')
        print('wrote:', out_ids, len(prj_set), 'ids')
    else:
        # create empty file to be explicit
        with open(out_ids, 'w', encoding='utf-8') as wf:
            pass
        print('wrote empty:', out_ids)


if __name__ == '__main__':
    main()
