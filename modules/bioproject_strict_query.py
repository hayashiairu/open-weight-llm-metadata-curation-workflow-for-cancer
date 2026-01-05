#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NCBI BioProject 検索（ESearch→ESummary, ネット接続がある場合のみ）

与えられた検索クエリを *そのまま* 用いて BioProject を検索し、
History Server（WebEnv/QueryKey）経由で ESummary をページング取得して
一覧用のメタデータ（DocSum）を TSV で出力します。

【検索クエリ（そのまま使用）】
(((RNA-seq[All Fields] OR RNA-sequencing[All Fields] OR "RNA sequencing"[All Fields] OR RNA-Seq[All Fields]) AND "Arabidopsis thaliana"[orgn]) AND bioproject_sra[filter] AND ("transcriptome gene expression"[Filter] AND "material transcriptome"[Filter] AND "method sequencing"[Filter] AND "org plants"[Filter])) AND ("abscisic acid"[All Fields] OR "ABA"[All Fields])

((RNA-seq[All Fields] OR RNA-sequencing[All Fields] OR "RNA sequencing"[All Fields] OR RNA-Seq[All Fields]) AND "Arabidopsis thaliana"[orgn]) AND bioproject_sra[filter] AND ("transcriptome gene expression"[Filter] AND "material transcriptome"[Filter] AND "method sequencing"[Filter] AND "org plants"[Filter])

使い方（実運用・APIキー任意）:
  pip install requests
  export NCBI_EMAIL="you@example.com"
  export NCBI_API_KEY="xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"  # 任意（あるとレート緩和）
  export NCBI_TOOL="bioproject_query_script"                  # 任意
  python bioproject_strict_query.py > result.tsv

オプション:
  -o/--output       出力TSVパス（省略時は標準出力）
  --max-docsum      最大取得件数の上限（既定: 5000）
  --batch           ESummary 1回あたりの取得件数（既定: 500）
  --sleep           リクエスト間スリープ秒（既定: 0.34 ≒ 3 req/sec）

出力列（DocSumに存在しない場合は空欄）:
  Project_Acc, Project_Title, Organism_Name, Project_Data_Type, Project_MethodType,
  Submitter_Organization, Registration_Date, uid, Project_Description
"""
import os
import sys
import time
import argparse
from typing import Dict, Any, List, Tuple
import xml.etree.ElementTree as ET

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
DB = "bioproject"

# 与えられた検索クエリ（そのまま使用）: 外部モジュールから読込（フォールバックつき）
TERM_DEFAULT = r'''(("arabidopsis"[All Fields] OR "Arabidopsis thaliana"[Organism]) AND ("transcriptome gene expression"[Filter] AND "material transcriptome"[Filter] AND "method sequencing"[Filter])) AND (("abscisic acid"[All Fields] OR ABA[All Fields]) OR ("drought"[All Fields] OR "dehydration"[All Fields] OR "desiccation"[All Fields]) OR ("sodium chloride"[All Fields] OR "salt"[All Fields] OR ("sodium"[All Fields] AND "chloride"[All Fields]) OR "nacl"[All Fields]))'''

# 出力列
OUTPUT_FIELDS = [
    "Project_Acc",
    "Project_Title",
    "Organism_Name",
    "Project_Data_Type",
    "Project_MethodType",
    "Submitter_Organization",
    "Registration_Date",
    "uid",
    "Project_Description",
]


def make_session(api_key: str = "", email: str = "", tool: str = "") -> requests.Session:
    """requests.Session を作成（リトライつき / 共通クエリパラメータ付与）"""
    s = requests.Session()
    # 軽めのリトライ（HTTP 5xx/429）
    retries = Retry(
        total=5,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]),
        raise_on_status=False,
    )
    s.mount("https://", HTTPAdapter(max_retries=retries))
    # User-Agent 相当
    ua = f"{tool or 'bioproject_query_script'}/{os.getenv('USER','')} (mailto:{email})"
    s.headers.update({"User-Agent": ua})
    # 共通パラメータを session に覚えさせるためのラッパを返す
    s.params = {}
    if api_key:
        s.params["api_key"] = api_key
    if email:
        s.params["email"] = email
    if tool:
        s.params["tool"] = tool
    return s


def esearch(session: requests.Session, term: str) -> Tuple[int, str, str]:
    """ESearch でヒット総数・WebEnv・QueryKey を取得"""
    url = f"{BASE}/esearch.fcgi"
    params = {
        "db": DB,
        "term": term,
        "retmode": "json",
        "usehistory": "y",
        "retmax": 0,  # 件数のみ先取り
    }
    r = session.get(url, params=params, timeout=30)
    r.raise_for_status()
    js = r.json()
    res = js["esearchresult"]
    count = int(res["count"])
    webenv = res["webenv"]
    query_key = res["querykey"]
    return count, webenv, query_key


def esummary(session: requests.Session, webenv: str, query_key: str, retstart: int, retmax: int) -> List[Dict[str, Any]]:
    """ESummary（DocSum JSON）を取得"""
    url = f"{BASE}/esummary.fcgi"
    params = {
        "db": DB,
        "retmode": "json",
        "webenv": webenv,
        "query_key": query_key,
        "retstart": retstart,
        "retmax": retmax,
    }
    r = session.get(url, params=params, timeout=60)
    r.raise_for_status()
    js = r.json()

    # 典型的な ESummary JSON 形式: result.uids と result[uid]
    result = js.get("result", {})
    uids = result.get("uids", [])
    if uids and isinstance(uids, list):
        return [result.get(uid, {}) for uid in uids]

    # 旧/代替形式（DocumentSummarySet）へのフォールバック
    ds = js.get("DocumentSummarySet", {}).get("DocumentSummary", [])
    return ds


def extract_row(doc: Dict[str, Any]) -> List[str]:
    """DocSum から所望の列を抽出（欠損は空文字）"""
    def val(*keys):
        for k in keys:
            if k in doc and doc[k] is not None:
                return str(doc[k])
        return ""

    row = [
        val("Project_Acc", "project_acc"),
        val("Project_Title", "project_title", "Project_Name"),
        val("Organism_Name", "organism_name", "Organism_Label"),
        val("Project_Data_Type", "project_data_type"),
        val("Project_MethodType", "project_methodtype"),
        val("Submitter_Organization", "submitter_organization"),
        val("Registration_Date", "registration_date"),
        val("uid", "Id"),
        val("Project_Description", "project_description"),
    ]
    # タブ/改行の無害化
    return [x.replace("\t", " ").replace("\n", " ").strip() for x in row]


def main():
    ap = argparse.ArgumentParser(description="NCBI BioProject strict query (ESearch→ESummary)")
    ap.add_argument("--term", default="", help="Override search term for ESearch (optional)")
    ap.add_argument("-o", "--output", default="-", help="出力TSV（省略時は標準出力）")
    ap.add_argument("--max-docsum", type=int, default=5000, help="最大取得件数の上限（既定: 5000）")
    ap.add_argument("--batch", type=int, default=500, help="ESummary 1回の取得件数（既定: 500）")
    ap.add_argument("--efetch-chunk", type=int, default=150, help="EFetch 1回あたりのID件数（URL長回避のため, 既定: 150）")
    ap.add_argument("--sleep", type=float, default=0.34, help="連続リクエスト間スリープ秒（既定: 0.34）")
    ap.add_argument("--with-efetch", action="store_true", help="EFetch(XML)で詳細列を取得（uid, Accession, Archive, Center, CenterID, LocalID, Name, Title, Description, Access）を出力")
    ap.add_argument("--merged", action="store_true", help="DocSum と EFetch の両方の情報を横持ちで結合した完全テーブルを出力")
    ap.add_argument("--compact", action="store_true", help="重複列を統合したコンパクト出力（Accession/Title/Description はDocSum/EFetchの統合）")
    args = ap.parse_args()

    api_key = os.environ.get("NCBI_API_KEY", "")
    email   = os.environ.get("NCBI_EMAIL", "")
    tool    = os.environ.get("NCBI_TOOL", "bioproject_query_script")

    session = make_session(api_key=api_key, email=email, tool=tool)

    # Determine search term in order: CLI --term > env BIOPROJECT_TERM > default TERM
    env_term = os.environ.get("BIOPROJECT_TERM", "").strip()
    cli_term = (args.term or "").strip()
    term_query = cli_term or env_term or TERM_DEFAULT

    # STDERR にクエリ情報
    print(f"# Query: {term_query}", file=sys.stderr)

    # ESearch
    count, webenv, query_key = esearch(session, term_query)
    print(f"# Hit count: {count}", file=sys.stderr)

    # 出力準備
    out_fp = sys.stdout if args.output == "-" else open(args.output, "w", encoding="utf-8")
    try:
        target = min(count, args.max_docsum)
        fetched = 0
        retstart = 0

        if args.merged:
            # DocSum + EFetch をマージした広い表
            merged_header = [
                "uid",
                "Project_Acc",
                "Accession",
                "Archive",
                "Center",
                "CenterID",
                "LocalID",
                "Name",
                "Project_Title",
                "Title",
                "Organism_Name",
                "Project_Data_Type",
                "Project_MethodType",
                "Submitter_Organization",
                "Registration_Date",
                "Project_Description",
                "Description",
                "Access",
            ]
            print("\t".join(merged_header), file=out_fp)

            def sanitize(text: str) -> str:
                return (text or "").replace("\t", " ").replace("\n", " ").strip()

            while fetched < target:
                n = min(args.batch, target - fetched)
                docs = esummary(session, webenv, query_key, retstart, n)
                if not docs:
                    break

                # uid を抽出
                uids = [str(d.get("uid") or d.get("Id") or "") for d in docs]

                # EFetch を小分割取得
                efetch_map: Dict[str, Dict[str, str]] = {}
                for i in range(0, len(uids), args.efetch_chunk):
                    sub_ids = [u for u in uids[i:i + args.efetch_chunk] if u]
                    if not sub_ids:
                        continue
                    url = f"{BASE}/efetch.fcgi"
                    params = {
                        "db": DB,
                        "retmode": "xml",
                        "id": ",".join(sub_ids),
                    }
                    if api_key:
                        params["api_key"] = api_key
                    if email:
                        params["email"] = email
                    if tool:
                        params["tool"] = tool

                    r = session.get(url, params=params, timeout=120)
                    r.raise_for_status()
                    root = ET.fromstring(r.text)

                    for ds in root.findall(".//DocumentSummary"):
                        uid = sanitize(ds.get("uid", ""))
                        arch = ds.find(".//Project/ProjectID/ArchiveID")
                        accession = sanitize(arch.get("accession")) if arch is not None else ""
                        archive = sanitize(arch.get("archive")) if arch is not None else ""
                        cent = ds.find(".//Project/ProjectID/CenterID")
                        center = sanitize(cent.get("center")) if cent is not None else ""
                        center_id = sanitize(cent.get("id")) if cent is not None else ""
                        local_id = sanitize(cent.text or "") if cent is not None else ""
                        name = sanitize((ds.findtext(".//Project/ProjectDescr/Name") or ""))
                        title = sanitize((ds.findtext(".//Project/ProjectDescr/Title") or ""))
                        desc = sanitize((ds.findtext(".//Project/ProjectDescr/Description") or ""))
                        access = sanitize((ds.findtext(".//Submission/Description/Access") or ""))
                        # 追加: XMLからの補完（登録日・提出機関）
                        reg_date_xml = sanitize(ds.findtext(".//Registration_Date") or "")
                        sub_org_xml  = sanitize(ds.findtext(".//Submitter_Organization") or "")
                        efetch_map[uid] = {
                            "Accession": accession,
                            "Archive": archive,
                            "Center": center,
                            "CenterID": center_id,
                            "LocalID": local_id,
                            "Name": name,
                            "Title": title,
                            "Description": desc,
                            "Access": access,
                            "Registration_Date": reg_date_xml,
                            "Submitter_Organization": sub_org_xml,
                        }
                    time.sleep(args.sleep)

                # 行出力（DocSumとマージ）
                for d in docs:
                    uid_val = sanitize(str(d.get("uid") or d.get("Id") or ""))
                    acc_doc = sanitize(d.get("Project_Acc") or d.get("project_acc") or "")
                    title_doc = sanitize(d.get("Project_Title") or d.get("project_title") or d.get("Project_Name") or "")
                    org_doc = sanitize(d.get("Organism_Name") or d.get("organism_name") or d.get("Organism_Label") or "")
                    dtype_doc = sanitize(d.get("Project_Data_Type") or d.get("project_data_type") or "")
                    mtype_doc = sanitize(d.get("Project_MethodType") or d.get("project_methodtype") or "")
                    submit_doc = sanitize(d.get("Submitter_Organization") or d.get("submitter_organization") or "")
                    rdate_doc = sanitize(d.get("Registration_Date") or d.get("registration_date") or "")
                    pdesc_doc = sanitize(d.get("Project_Description") or "")

                    ef = efetch_map.get(uid_val, {})
                    row = [
                        uid_val,
                        acc_doc,
                        ef.get("Accession", ""),
                        ef.get("Archive", ""),
                        ef.get("Center", ""),
                        ef.get("CenterID", ""),
                        ef.get("LocalID", ""),
                        ef.get("Name", ""),
                        title_doc,
                        ef.get("Title", ""),
                        org_doc,
                        dtype_doc,
                        mtype_doc,
                        submit_doc,
                        rdate_doc,
                        pdesc_doc,
                        ef.get("Description", ""),
                        ef.get("Access", ""),
                    ]
                    print("\t".join(row), file=out_fp)

                got = len(docs)
                fetched += got
                retstart += got
                time.sleep(args.sleep)

            print(f"# Fetched(Merged): {fetched}", file=sys.stderr)
        elif args.compact:
            # 重複列を統合した出力
            compact_header = [
                "uid",
                "Accession",
                "Archive",
                "Center",
                "CenterID",
                "LocalID",
                "Name",
                "Title",
                "Organism_Name",
                "Project_Data_Type",
                "Project_MethodType",
                "Submitter_Organization",
                "Registration_Date",
                "Description",
                "Access",
            ]
            print("\t".join(compact_header), file=out_fp)

            def sanitize(text: str) -> str:
                return (text or "").replace("\t", " ").replace("\n", " ").strip()

            while fetched < target:
                n = min(args.batch, target - fetched)
                docs = esummary(session, webenv, query_key, retstart, n)
                if not docs:
                    break
                uids = [str(d.get("uid") or d.get("Id") or "") for d in docs]

                # EFetch を小分割取得
                efetch_map: Dict[str, Dict[str, str]] = {}
                for i in range(0, len(uids), args.efetch_chunk):
                    sub_ids = [u for u in uids[i:i + args.efetch_chunk] if u]
                    if not sub_ids:
                        continue
                    url = f"{BASE}/efetch.fcgi"
                    params = {
                        "db": DB,
                        "retmode": "xml",
                        "id": ",".join(sub_ids),
                    }
                    if api_key:
                        params["api_key"] = api_key
                    if email:
                        params["email"] = email
                    if tool:
                        params["tool"] = tool
                    r = session.get(url, params=params, timeout=120)
                    r.raise_for_status()
                    root = ET.fromstring(r.text)
                    for ds in root.findall(".//DocumentSummary"):
                        uid = sanitize(ds.get("uid", ""))
                        arch = ds.find(".//Project/ProjectID/ArchiveID")
                        accession = sanitize(arch.get("accession")) if arch is not None else ""
                        archive = sanitize(arch.get("archive")) if arch is not None else ""
                        cent = ds.find(".//Project/ProjectID/CenterID")
                        center = sanitize(cent.get("center")) if cent is not None else ""
                        center_id = sanitize(cent.get("id")) if cent is not None else ""
                        local_id = sanitize(cent.text or "") if cent is not None else ""
                        name = sanitize((ds.findtext(".//Project/ProjectDescr/Name") or ""))
                        title = sanitize((ds.findtext(".//Project/ProjectDescr/Title") or ""))
                        desc = sanitize((ds.findtext(".//Project/ProjectDescr/Description") or ""))
                        access = sanitize((ds.findtext(".//Submission/Description/Access") or ""))
                        efetch_map[uid] = {
                            "Accession": accession,
                            "Archive": archive,
                            "Center": center,
                            "CenterID": center_id,
                            "LocalID": local_id,
                            "Name": name,
                            "Title": title,
                            "Description": desc,
                            "Access": access,
                        }
                    time.sleep(args.sleep)

                # 行出力（重複統合）
                for d in docs:
                    uid_val = sanitize(str(d.get("uid") or d.get("Id") or ""))
                    acc_doc = sanitize(d.get("Project_Acc") or d.get("project_acc") or "")
                    title_doc = sanitize(d.get("Project_Title") or d.get("project_title") or d.get("Project_Name") or "")
                    org_doc = sanitize(d.get("Organism_Name") or d.get("organism_name") or d.get("Organism_Label") or "")
                    dtype_doc = sanitize(d.get("Project_Data_Type") or d.get("project_data_type") or "")
                    mtype_doc = sanitize(d.get("Project_MethodType") or d.get("project_methodtype") or "")
                    submit_doc = sanitize(d.get("Submitter_Organization") or d.get("submitter_organization") or "")
                    rdate_doc = sanitize(d.get("Registration_Date") or d.get("registration_date") or "")
                    pdesc_doc = sanitize(d.get("Project_Description") or "")

                    ef = efetch_map.get(uid_val, {})
                    accession_final = ef.get("Accession", "") or acc_doc
                    title_final = title_doc or ef.get("Title", "")
                    desc_final = ef.get("Description", "") or pdesc_doc

                    row = [
                        uid_val,
                        accession_final,
                        ef.get("Archive", ""),
                        ef.get("Center", ""),
                        ef.get("CenterID", ""),
                        ef.get("LocalID", ""),
                        ef.get("Name", ""),
                        title_final,
                        org_doc,
                        dtype_doc,
                        mtype_doc,
                        submit_doc,
                        rdate_doc,
                        desc_final,
                        ef.get("Access", ""),
                    ]
                    print("\t".join(row), file=out_fp)

                got = len(docs)
                fetched += got
                retstart += got
                time.sleep(args.sleep)

            print(f"# Fetched(Compact): {fetched}", file=sys.stderr)
        elif args.with_efetch:
            # ref_table 互換のヘッダ
            efetch_header = [
                "uid",
                "Accession",
                "Archive",
                "Center",
                "CenterID",
                "LocalID",
                "Name",
                "Title",
                "Description",
                "Access",
            ]
            print("\t".join(efetch_header), file=out_fp)

            def sanitize(text: str) -> str:
                return (text or "").replace("\t", " ").replace("\n", " ").strip()

            while fetched < target:
                n = min(args.batch, target - fetched)
                # ESummary で uid 群を得る
                docs = esummary(session, webenv, query_key, retstart, n)
                if not docs:
                    break
                uids = []
                for d in docs:
                    uids.append(str(d.get("uid") or d.get("Id") or ""))

                # EFetch(XML) で詳細を取得（小分割）
                for i in range(0, len(uids), args.efetch_chunk):
                    sub_ids = [u for u in uids[i:i + args.efetch_chunk] if u]
                    if not sub_ids:
                        continue
                    url = f"{BASE}/efetch.fcgi"
                    params = {
                        "db": DB,
                        "retmode": "xml",
                        "id": ",".join(sub_ids),
                    }
                    if api_key:
                        params["api_key"] = api_key
                    if email:
                        params["email"] = email
                    if tool:
                        params["tool"] = tool

                    r = session.get(url, params=params, timeout=120)
                    r.raise_for_status()
                    root = ET.fromstring(r.text)

                    for ds in root.findall(".//DocumentSummary"):
                        uid = sanitize(ds.get("uid", ""))
                        arch = ds.find(".//Project/ProjectID/ArchiveID")
                        accession = sanitize(arch.get("accession")) if arch is not None else ""
                        archive = sanitize(arch.get("archive")) if arch is not None else ""

                        cent = ds.find(".//Project/ProjectID/CenterID")
                        center = sanitize(cent.get("center")) if cent is not None else ""
                        center_id = sanitize(cent.get("id")) if cent is not None else ""
                        local_id = sanitize(cent.text or "") if cent is not None else ""

                        name = sanitize((ds.findtext(".//Project/ProjectDescr/Name") or ""))
                        title = sanitize((ds.findtext(".//Project/ProjectDescr/Title") or ""))
                        desc = sanitize((ds.findtext(".//Project/ProjectDescr/Description") or ""))
                        access = sanitize((ds.findtext(".//Submission/Description/Access") or ""))
                        reg_date_xml = sanitize(ds.findtext(".//Registration_Date") or "")
                        sub_org_xml  = sanitize(ds.findtext(".//Submitter_Organization") or "")

                        row = [uid, accession, archive, center, center_id, local_id, name, title, desc, access]
                        print("\t".join(row), file=out_fp)

                    time.sleep(args.sleep)

                got = len(docs)
                fetched += got
                retstart += got
                time.sleep(args.sleep)

            print(f"# Fetched(EFetch): {fetched}", file=sys.stderr)
        else:
            # 既存のDocSumベースの出力
            print("\t".join(OUTPUT_FIELDS), file=out_fp)

            while fetched < target:
                n = min(args.batch, target - fetched)
                docs = esummary(session, webenv, query_key, retstart, n)
                if not docs:
                    break
                for d in docs:
                    print("\t".join(extract_row(d)), file=out_fp)
                got = len(docs)
                fetched += got
                retstart += got
                # レートマナー
                time.sleep(args.sleep)

            print(f"# Fetched: {fetched}", file=sys.stderr)
    finally:
        if out_fp is not sys.stdout:
            out_fp.close()


if __name__ == "__main__":
    main()
