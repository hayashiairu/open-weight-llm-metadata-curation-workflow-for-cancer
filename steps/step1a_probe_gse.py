#!/usr/bin/env python3
import os
import sys
import csv
import time
import json
import argparse
from typing import Any, Dict, List
import xml.etree.ElementTree as ET

import requests
import io
import yaml

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

_SESSION = requests.Session()
try:
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    _retries = Retry(total=3, backoff_factor=0.3, status_forcelist=[429,500,502,503,504])
    _SESSION.mount("https://", HTTPAdapter(max_retries=_retries))
except Exception:
    pass


def _req(path: str, params: dict[str, Any], timeout: int = 120) -> requests.Response:
    r = _SESSION.get(f"{EUTILS}/{path}", params=params, timeout=timeout)
    r.raise_for_status()
    return r

def _req_post(path: str, data: dict[str, Any], timeout: int = 120) -> requests.Response:
    r = _SESSION.post(f"{EUTILS}/{path}", data=data, timeout=timeout)
    r.raise_for_status()
    return r


def esearch_count(term: str, api_key: str = "", email: str = "") -> int:
    p = {"db": "gds", "term": term, "retmode": "json", "retmax": 0}
    if api_key:
        p["api_key"] = api_key
    if email:
        p["email"] = email
    j = _req('esearch.fcgi', p).json()
    return int(j.get('esearchresult', {}).get('count', 0) or 0)


def esearch_page(term: str, retstart: int, retmax: int, api_key: str = "", email: str = "") -> list[str]:
    p = {"db": "gds", "term": term, "retmode": "json", "retstart": retstart, "retmax": retmax}
    if api_key:
        p["api_key"] = api_key
    if email:
        p["email"] = email
    j = _req('esearch.fcgi', p).json()
    return j.get('esearchresult', {}).get('idlist', []) or []


def esummary_gds(uids: list[str], api_key: str = "", email: str = "") -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not uids:
        return out
    p = {"db": "gds", "id": ",".join(uids), "retmode": "json"}
    if api_key:
        p["api_key"] = api_key
    if email:
        p["email"] = email
    j = _req('esummary.fcgi', p).json()
    res = j.get('result', {})
    for uid in res.get('uids', []) or []:
        d = res.get(uid, {})
        out[uid] = d
    return out


def _elink_map(uids: list[str], dbfrom: str, dbto: str, linkname: str | None = None,
               api_key: str = "", email: str = "", chunk: int = 100) -> dict[str, list[str]]:
    """ELink マッパ（高速・堅牢・バッチ）。入力順で対応付け、ids/idsfrom にフォールバック。"""
    out: dict[str, list[str]] = {u: [] for u in uids}
    if not uids:
        return out
    base = {"dbfrom": dbfrom, "db": dbto, "retmode": "json"}
    if linkname:
        base["linkname"] = linkname
    if api_key:
        base["api_key"] = api_key
    if email:
        base["email"] = email
    def _merge_linksets(j: dict[str, Any], sub_ids: list[str]) -> None:
        linksets = (j.get('linksets') or [])
        for idx, ls in enumerate(linksets):
            src = None
            ids_in = (ls.get('ids') or ls.get('idsfrom') or [])
            if ids_in:
                src = str(ids_in[0])
            elif idx < len(sub_ids):
                src = sub_ids[idx]
            if not src:
                continue
            tgt: list[str] = []
            for ldb in (ls.get('linksetdbs') or []):
                if ldb.get('dbto') != dbto:
                    continue
                for lk in (ldb.get('links') or []):
                    if isinstance(lk, dict):
                        v = str(lk.get('id') or lk.get('Id') or lk.get('uid') or '').strip()
                    else:
                        v = str(lk).strip()
                    if v:
                        tgt.append(v)
            if tgt:
                out[src] = sorted(set(tgt))

    def _process_sub(sub_ids: list[str]) -> None:
        if not sub_ids:
            return
        data = dict(base)
        data["id"] = ",".join(sub_ids)
        # retry a few times for transient HTML/errors or JSON decode glitches
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                resp = _req_post('elink.fcgi', data)
                j = resp.json()
                _merge_linksets(j, sub_ids)
                return
            except Exception as e:
                last_err = e
                # small exponential backoff
                time.sleep(0.2 * (2 ** attempt))
        # if still failing, split and recurse; if single, warn and skip
        if len(sub_ids) > 1:
            mid = len(sub_ids) // 2
            _process_sub(sub_ids[:mid])
            _process_sub(sub_ids[mid:])
        else:
            try:
                msg = str(last_err) if last_err else 'unknown error'
            except Exception:
                msg = 'unknown error'
            print(f"[WARN] ELink failed for id {sub_ids[0]}: {msg}")

    for i in range(0, len(uids), chunk):
        sub = uids[i:i+chunk]
        _process_sub(sub)
        # polite delay (API key ありなら短め)
        time.sleep(0.11 if api_key else 0.34)
    return out


def elink_gds_to_bioproject(uids: list[str], api_key: str = "", email: str = "") -> dict[str, list[str]]:
    return _elink_map(uids, 'gds', 'bioproject', linkname='gds_bioproject', api_key=api_key, email=email)


def efetch_bioproject_accessions(uids: list[str], api_key: str = "", email: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if not uids:
        return out
    base = f"{EUTILS}/efetch.fcgi"
    common = {"db": "bioproject", "retmode": "xml"}
    if api_key:
        common["api_key"] = api_key
    if email:
        common["email"] = email
    for i in range(0, len(uids), 150):
        sub = [u for u in uids[i:i+150] if u]
        if not sub:
            continue
        p = dict(common)
        p["id"] = ",".join(sub)
        r = _req('efetch.fcgi', p)
        root = ET.fromstring(r.text)
        for ds in root.findall('.//DocumentSummary'):
            uid = (ds.get('uid') or '').strip()
            arch = ds.find('.//Project/ProjectID/ArchiveID')
            acc = (arch.get('accession') or '').strip() if arch is not None else ''
            if uid and acc:
                out[uid] = acc
    return out


def elink_gds_to_sra(uids: list[str], api_key: str = "", email: str = "") -> dict[str, list[str]]:
    return _elink_map(uids, 'gds', 'sra', linkname=None, api_key=api_key, email=email)


def elink_sra_to_bioproject(uids: list[str], api_key: str = "", email: str = "") -> dict[str, list[str]]:
    return _elink_map(uids, 'sra', 'bioproject', linkname='sra_bioproject', api_key=api_key, email=email)


def load_strict_prj(out_base: str) -> dict[str, str]:
    """uid -> Accession(PRJ*) from strict/compact.tsv if available."""
    path = os.path.join(out_base, 'strict', 'compact.tsv')
    mp: Dict[str, str] = {}
    if not os.path.exists(path):
        return mp
    with open(path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            uid = (row.get('uid') or '').strip()
            acc = (row.get('Accession') or row.get('Project_Acc') or '').strip()
            if uid and acc:
                mp[uid] = acc
    return mp


def load_strict_by_localid(out_base: str) -> dict[str, str]:
    """Map LocalID (e.g., GSE accession) -> Accession(PRJ*)."""
    path = os.path.join(out_base, 'strict', 'compact.tsv')
    mp: Dict[str, str] = {}
    if not os.path.exists(path):
        return mp
    with open(path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            lid = (row.get('LocalID') or '').strip()
            acc = (row.get('Accession') or row.get('Project_Acc') or '').strip()
            if lid and acc and (acc.startswith(('PRJNA','PRJEB','PRJDB'))):
                mp[lid] = acc
    return mp


def fetch_miniml_bioprojects(gse_acc: str) -> list[str]:
    """Fetch GEO MINiML for a GSE accession and extract PRJ accessions from Relations."""
    out: list[str] = []
    if not gse_acc:
        return out
    url = "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi"
    p = {"acc": gse_acc, "targ": "self", "form": "xml", "view": "full"}
    try:
        r = requests.get(url, params=p, timeout=120)
        r.raise_for_status()
        import re
        for m in re.finditer(r"PRJ[EDBNA]{2}\d+", r.text):
            out.append(m.group(0))
    except Exception:
        return []
    seen = set(); uniq = []
    for a in out:
        if a not in seen:
            seen.add(a); uniq.append(a)
    return uniq


def togoid_convert_gse_to_bioproject(gse_accs: list[str], chunk: int = 180, timeout: int = 60) -> dict[str, list[str]]:
    """TogoID APIを用いて GSE → BioProject を変換する（ベストエフォート）。

    例:
      https://api.togoid.dbcls.jp/convert?route=geo_series,TIO_000001,bioproject&ids=GSE34984,GSE41433&report=all&format=csv&output=id

    返却CSVヘッダ: geo_series_id,bioproject_id （対応が複数ある場合は複数行）
    失敗時はそのチャンクをスキップして続行。
    """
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
            p["ids"] = ",".join(sub)
            r = requests.get(base, params=p, timeout=timeout)
            r.raise_for_status()
            reader = csv.DictReader(io.StringIO(r.text))
            for row in reader:
                gse = (row.get("geo_series_id") or row.get("source_id") or row.get("source") or "").strip()
                prj = (row.get("bioproject_id") or row.get("target_id") or row.get("target") or "").strip()
                if gse and prj:
                    out.setdefault(gse, []).append(prj)
        except Exception:
            continue
    for k, arr in list(out.items()):
        out[k] = sorted({x for x in arr if x})
    return out


def main():
    ap = argparse.ArgumentParser(description='Probe GEO(GSE) and map to BioProject')
    ap.add_argument('--term', default='', help='Override search term for GSE')
    ap.add_argument('--page', type=int, default=500, help='ESearch page size (default 500)')
    args = ap.parse_args()

    base = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(base)
    with open(os.path.join(root, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    out_base = os.environ.get('WF_OUT_BASE') or root
    # GEO関連ファイルは geo/ 配下へ
    geo_dir = os.path.join(out_base, 'geo')
    os.makedirs(geo_dir, exist_ok=True)

    search_cfg = (cfg.get('search') or {})
    term_cfg = (search_cfg.get('gse_term') or '').strip()
    env_term = (os.environ.get('WF_GSE_TERM') or os.environ.get('GSE_TERM') or '').strip()
    # default production term (provided)
    term_default = '("ABA"[All Fields] OR "abscisic acid"[All Fields] OR "salt"[All Fields] OR "NaCl"[All Fields] OR "salinity"[All Fields] OR "dehydration"[All Fields] OR "drought"[All Fields]) AND "Arabidopsis thaliana"[porgn] AND "Expression profiling by high throughput sequencing"[Filter] AND ("0001/01/01"[PDAT] : "2022/08/03"[PDAT])'
    term = (args.term or env_term or term_cfg or term_default)

    api_key = os.environ.get('NCBI_API_KEY', '')
    email = os.environ.get('NCBI_EMAIL', '')

    # 1) ESearch all pages
    count = esearch_count(term, api_key=api_key, email=email)
    print(f"# GSE search count: {count}")
    uids: list[str] = []
    retmax = max(1, int(args.page))
    for start in range(0, count, retmax):
        ids = esearch_page(term, retstart=start, retmax=retmax, api_key=api_key, email=email)
        if not ids:
            break
        uids.extend(ids)
        time.sleep(0.1)
    uids = sorted(set(uids))

    # 2) ESummary in chunks
    gds_map: dict[str, dict[str, Any]] = {}
    for i in range(0, len(uids), 200):
        chunk = uids[i:i+200]
        gds_map.update(esummary_gds(chunk, api_key=api_key, email=email))
        time.sleep(0.1)

    # 3) ELink 経由で UID を収集 → 後段で UID→PRJ を解決
    g2b: Dict[str, List[str]] = {}
    for i in range(0, len(uids), 200):
        chunk = uids[i:i+200]
        g2b.update(elink_gds_to_bioproject(chunk, api_key=api_key, email=email))
        time.sleep(0.1)

    g2s: Dict[str, List[str]] = {}
    for i in range(0, len(uids), 200):
        chunk = uids[i:i+200]
        g2s.update(elink_gds_to_sra(chunk, api_key=api_key, email=email))
        time.sleep(0.1)
    sra_uids: List[str] = sorted({s for arr in g2s.values() for s in (arr or [])})
    s2b: Dict[str, List[str]] = {}
    for i in range(0, len(sra_uids), 200):
        chunk = sra_uids[i:i+200]
        s2b.update(elink_sra_to_bioproject(chunk, api_key=api_key, email=email))
        time.sleep(0.1)

    g2bs: Dict[str, List[str]] = {}
    for i in range(0, len(uids), 200):
        chunk = uids[i:i+200]
        g2bs.update(_elink_map(chunk, 'gds', 'biosample', linkname='gds_biosample', api_key=api_key, email=email))
        time.sleep(0.1)
    bios_uids: List[str] = sorted({b for arr in g2bs.values() for b in (arr or [])})
    bs2bp: Dict[str, List[str]] = {}
    for i in range(0, len(bios_uids), 200):
        chunk = bios_uids[i:i+200]
        bs2bp.update(_elink_map(chunk, 'biosample', 'bioproject', linkname='biosample_bioproject', api_key=api_key, email=email))
        time.sleep(0.1)

    uid2prj = load_strict_prj(out_base)
    gse2prj = load_strict_by_localid(out_base)
    unresolved: List[str] = []
    gse_prj_accessions: Dict[str, List[str]] = {}
    for uid in uids:
        prjs: List[str] = []
        for b in g2b.get(uid, []) or []:
            acc = uid2prj.get(b)
            if acc:
                prjs.append(acc)
            else:
                unresolved.append(b)
        for s in g2s.get(uid, []) or []:
            for b in s2b.get(s, []) or []:
                acc = uid2prj.get(b)
                if acc:
                    prjs.append(acc)
                else:
                    unresolved.append(b)
        for bs in g2bs.get(uid, []) or []:
            for b in bs2bp.get(bs, []) or []:
                acc = uid2prj.get(b)
                if acc:
                    prjs.append(acc)
                else:
                    unresolved.append(b)
        gse_prj_accessions[uid] = prjs
    if unresolved:
        m = efetch_bioproject_accessions(sorted(set(unresolved)), api_key=api_key, email=email)
        for uid in uids:
            lst = gse_prj_accessions.get(uid) or []
            for b in g2b.get(uid, []) or []:
                if b not in uid2prj and b in m and m[b]:
                    lst.append(m[b])
            for s in g2s.get(uid, []) or []:
                for b in s2b.get(s, []) or []:
                    if b not in uid2prj and b in m and m[b]:
                        lst.append(m[b])
            for bs in g2bs.get(uid, []) or []:
                for b in bs2bp.get(bs, []) or []:
                    if b not in uid2prj and b in m and m[b]:
                        lst.append(m[b])
            gse_prj_accessions[uid] = sorted(set(lst))

    # TogoID 補完: まだ PRJ が付かない GSE のみ対象
    still_empty_uids: list[str] = []
    acc_list: list[str] = []
    for uid in uids:
        if not (gse_prj_accessions.get(uid) or []):
            acc = str((gds_map.get(uid, {}) or {}).get('acc') or '')
            if acc:
                still_empty_uids.append(uid)
                acc_list.append(acc)
    if acc_list:
        tg = togoid_convert_gse_to_bioproject(acc_list, chunk=180, timeout=60)
        need_efetch: list[str] = []
        gse2uids: dict[str, list[str]] = {}
        for uid, gse_acc in zip(still_empty_uids, acc_list):
            for t in tg.get(gse_acc, []) or []:
                if t.startswith(("PRJNA","PRJEB","PRJDB")):
                    gse_prj_accessions.setdefault(uid, []).append(t)
                elif t.isdigit():
                    need_efetch.append(t)
                    gse2uids.setdefault(uid, []).append(t)
        if need_efetch:
            m2 = efetch_bioproject_accessions(sorted(set(need_efetch)), api_key=api_key, email=email)
            for uid, bp_u in gse2uids.items():
                for b in bp_u:
                    acc = m2.get(b)
                    if acc:
                        gse_prj_accessions.setdefault(uid, []).append(acc)
        # 重複除去
        for uid in list(gse_prj_accessions.keys()):
            gse_prj_accessions[uid] = sorted(set(gse_prj_accessions[uid]))

    for uid in uids:
        acc_gse = str((gds_map.get(uid, {}) or {}).get('acc') or '')
        if acc_gse and acc_gse in gse2prj:
            lst = gse_prj_accessions.get(uid) or []
            lst.append(gse2prj[acc_gse])
            gse_prj_accessions[uid] = sorted(set(lst))

    for uid in uids:
        if gse_prj_accessions.get(uid):
            continue
        acc_gse = str((gds_map.get(uid, {}) or {}).get('acc') or '')
        if not acc_gse:
            continue
        prjs = fetch_miniml_bioprojects(acc_gse) or []
        if prjs:
            gse_prj_accessions[uid] = sorted(set(prjs))

    # 5) Prepare normalized mapping outputs and probe TSV
    #    - logs/gse_to_bioproject_uids.tsv : one gds_uid-bioproject_uid per row
    #    - logs/gse_to_bioproject_ids.tsv  : one gds_uid-bioproject_id(PRJ*) per row
    map_uid: Dict[str, List[str]] = {}
    map_prj: Dict[str, List[str]] = {}

    # Write probe TSV（bioproject_ids/bioproject_uids 列は出力しない）
    probe_path = os.path.join(geo_dir, 'gse_probe.tsv')
    with open(probe_path, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, delimiter='\t')
        w.writerow(['gds_uid', 'GSE', 'title', 'taxon', 'n_samples', 'gpl'])
        for uid in uids:
            d = gds_map.get(uid, {})
            gse_acc = str(d.get('acc') or d.get('accession') or '')
            title = str(d.get('title') or '').replace('\t', ' ').replace('\n', ' ')
            taxon = str(d.get('taxon') or d.get('organism') or '')
            n_samples = str(d.get('n_samples') or d.get('samples') or '')
            gpl = ''
            plats = d.get('gpl') or d.get('platform') or []
            if isinstance(plats, list):
                gpl = ','.join(plats)
            else:
                gpl = str(plats or '')
            # Resolve PRJ ids (ELink/EFetch + TogoID補完済み)
            bp_uids_set = set(g2b.get(uid, []) or [])
            for s in g2s.get(uid, []) or []:
                for b in s2b.get(s, []) or []:
                    if b:
                        bp_uids_set.add(b)
            for bs in g2bs.get(uid, []) or []:
                for b in bs2bp.get(bs, []) or []:
                    if b:
                        bp_uids_set.add(b)
            resolved_prj = set(gse_prj_accessions.get(uid) or [])
            for b in bp_uids_set:
                acc = uid2prj.get(b)
                if acc:
                    resolved_prj.add(acc)
            try:
                m_map = locals().get('m', {}) or {}
            except Exception:
                m_map = {}
            for b in bp_uids_set:
                acc = m_map.get(b)
                if acc:
                    resolved_prj.add(acc)
            prj_sorted = sorted(resolved_prj)
            map_prj[uid] = prj_sorted
            w.writerow([uid, gse_acc, title, taxon, n_samples, gpl])
    print('wrote:', probe_path, len(uids), 'rows')

    # 5b) Write normalized mapping TSVs
    # Do not create gse_to_bioproject_uids.tsv anymore (requirement change)

    map_prj_path = os.path.join(geo_dir, 'gse_to_bioproject_ids.tsv')
    with open(map_prj_path, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, delimiter='\t')
        w.writerow(['gds_uid', 'bioproject_id'])
        rows = 0
        for uid, lst in map_prj.items():
            for b in lst:
                if b:
                    w.writerow([uid, b])
                    rows += 1
    print('wrote:', map_prj_path, rows)

    # 6) Compare with strict PRJs（strict/compact.tsvが存在すれば比較）
    prj_from_strict = set()
    strict_path = os.path.join(out_base, 'strict', 'compact.tsv')
    if os.path.exists(strict_path):
        with open(strict_path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f, delimiter='\t')
            for row in reader:
                acc = (row.get('Accession') or row.get('Project_Acc') or '').strip()
                if acc.startswith(('PRJNA','PRJEB','PRJDB')):
                    prj_from_strict.add(acc)
    prj_from_gse = set()
    for lst in map_prj.values():
        for p in lst:
            if p.startswith(('PRJNA','PRJEB','PRJDB')):
                prj_from_gse.add(p)
    inter = sorted(prj_from_strict & prj_from_gse)
    only_gse = sorted(prj_from_gse - prj_from_strict)
    only_strict = sorted(prj_from_strict - prj_from_gse)

    cmp_path = os.path.join(geo_dir, 'gse_bioproject_compare.txt')
    with open(cmp_path, 'w', encoding='utf-8') as wf:
        wf.write(f"strict_count\t{len(prj_from_strict)}\n")
        wf.write(f"gse_count\t{len(prj_from_gse)}\n")
        wf.write(f"intersection\t{len(inter)}\n")
        wf.write(f"only_gse\t{len(only_gse)}\n")
        wf.write(f"only_strict\t{len(only_strict)}\n")
    print('wrote:', cmp_path)

    # also dump lists
    for name, arr in [('only_gse_ids.txt', only_gse), ('only_strict_ids.txt', only_strict), ('intersection_ids.txt', inter)]:
        p = os.path.join(geo_dir, name)
        with open(p, 'w', encoding='utf-8') as wf:
            wf.write('\n'.join(arr) + ('\n' if arr else ''))
        print('wrote:', p, len(arr))

    return 0


if __name__ == '__main__':
    sys.exit(main())
