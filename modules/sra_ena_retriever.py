#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Get (near) exhaustive run-level metadata from BOTH ENA Portal API (read_run)
and NCBI SRA (E-utilities: RunInfo + ESummary), then unify them per run.

- Input: a text file of accessions (one per line) or a single accession
         (PRJNA/PRJEB/PRJDB, SRP/ERP/DRP, SRX/ERX/DRX, SRR/ERR/DRR, SRS/ERS/DRS, SAMN/SAMD/SAME).
- Output (per accession, to its own folder):
    - <ACC>_ena_read_run.tsv     (raw ENA rows, if any)
    - <ACC>_sra_runinfo.csv      (raw SRA RunInfo CSV, if any)
    - <ACC>_sra_esummary.json    (raw SRA ESummary JSON, if any)
    - <ACC>_combined.tsv         (union of ENA+SRA with standardized columns + source-prefixed columns)
"""

import argparse
import csv
import io
import json
import os
import sys
import time
from collections import OrderedDict, defaultdict
from typing import Dict, List, Tuple, Any, Optional

import requests

ENA_API = "https://www.ebi.ac.uk/ena/portal/api/search"
EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
TOOL_NAME = "sra-ena-retriever"

# ----------------------------- Utilities -----------------------------

def detect_kind(acc: str) -> str:
    """Return a rough kind of accession for query building."""
    acc = acc.strip().upper()
    if acc.startswith(("PRJNA", "PRJEB", "PRJDB")):
        return "PROJECT"     # (NCBI) BioProject; in ENA it's often secondary_study_accession
    if acc.startswith(("SRP", "ERP", "DRP")):
        return "STUDY"
    if acc.startswith(("SRX", "ERX", "DRX")):
        return "EXPERIMENT"
    if acc.startswith(("SRR", "ERR", "DRR")):
        return "RUN"
    if acc.startswith(("SRS", "ERS", "DRS", "SAMN", "SAMD", "SAME")):
        return "SAMPLE"
    return "UNKNOWN"

def build_ena_query(acc: str) -> str:
    """Make ENA 'read_run' query that hits primary & secondary fields where it makes sense."""
    kind = detect_kind(acc)
    if kind in ("PROJECT", "STUDY"):
        # PRJ* or SRP/ERP/DRP -> study (primary) or secondary_study_accession
        return f"(study_accession={acc} OR secondary_study_accession={acc})"
    if kind == "SAMPLE":
        return f"(sample_accession={acc} OR secondary_sample_accession={acc})"
    if kind == "EXPERIMENT":
        return f"(experiment_accession={acc})"
    if kind == "RUN":
        return f"(run_accession={acc})"
    # Fallback: try to match anything reasonable
    return f"(run_accession={acc} OR experiment_accession={acc} OR sample_accession={acc} OR study_accession={acc} OR secondary_study_accession={acc} OR secondary_sample_accession={acc})"

def build_sra_term(acc: str) -> str:
    """Make SRA E-utilities term using fielded search when possible."""
    kind = detect_kind(acc)
    if kind == "PROJECT":
        return f"{acc}[bioproject]"
    if kind == "STUDY":
        return f"{acc}[study_accession]"
    if kind == "EXPERIMENT":
        return f"{acc}[experiment_accession]"
    if kind == "RUN":
        return f"{acc}[run_accession]"
    if kind == "SAMPLE":
        return f"{acc}[biosample_accession]"
    return acc  # last resort

def req_get(url: str, params: Dict[str, Any], timeout: int = 120, stream: bool = False) -> requests.Response:
    r = requests.get(url, params=params, timeout=timeout, stream=stream)
    r.raise_for_status()
    return r

# ----------------------------- Fetchers -----------------------------

def fetch_ena_read_run(acc: str, fields: str = "all", timeout: int = 180) -> Tuple[List[Dict[str, str]], str]:
    """
    Query ENA read_run (TSV). Return (rows, raw_text).
    """
    q = build_ena_query(acc)
    params = {
        "result": "read_run",
        "format": "tsv",
        "fields": fields,
        "query": f"\"{q}\"",
    }
    resp = req_get(ENA_API, params, timeout=timeout)
    text = resp.text
    rows: List[Dict[str, str]] = []
    # ENA returns empty string or a header-only line if nothing found; guard it
    if text.strip():
        reader = csv.DictReader(io.StringIO(text), delimiter="\t")
        # If DictReader has no fieldnames (empty), return empty
        if reader.fieldnames:
            for row in reader:
                # skip possible empty lines
                if any(v.strip() for v in row.values() if isinstance(v, str)):
                    rows.append({k: (v if v is not None else "") for k, v in row.items()})
    return rows, text

def eutils_get(endpoint: str, params: Dict[str, Any], timeout: int = 180, stream: bool = False) -> requests.Response:
    return req_get(EUTILS_BASE + endpoint, params, timeout=timeout, stream=stream)

def sra_history_search(term: str, api_key: Optional[str], email: Optional[str]) -> Dict[str, Any]:
    params = {
        "db": "sra",
        "term": term,
        "usehistory": "y",
        "retmode": "json",
        "retmax": 0,
        "tool": TOOL_NAME,
    }
    if api_key:
        params["api_key"] = api_key
    if email:
        params["email"] = email
    r = eutils_get("esearch.fcgi", params=params)
    return r.json()

def fetch_sra_runinfo(webenv: str, query_key: str, api_key: Optional[str], email: Optional[str], timeout: int = 300) -> str:
    params = {"db": "sra", "WebEnv": webenv, "query_key": query_key, "rettype": "runinfo", "retmode": "text", "tool": TOOL_NAME}
    if api_key:
        params["api_key"] = api_key
    if email:
        params["email"] = email
    r = eutils_get("efetch.fcgi", params=params, timeout=timeout)
    return r.text

def fetch_sra_esummary(webenv: str, query_key: str, count: int, api_key: Optional[str], email: Optional[str],
                       step: int = 10000, delay: float = 0.0) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    retstart = 0
    while retstart < count:
        params = {
            "db": "sra",
            "WebEnv": webenv,
            "query_key": query_key,
            "retmode": "json",
            "retstart": retstart,
            "retmax": step,
            "tool": TOOL_NAME,
        }
        if api_key:
            params["api_key"] = api_key
        if email:
            params["email"] = email
        j = eutils_get("esummary.fcgi", params=params).json()
        res = j.get("result", {})
        for uid in res.get("uids", []):
            if uid in res:
                out.append(res[uid])
        retstart += step
        if delay > 0:
            time.sleep(delay)
    return out

# ----------------------------- Normalization -----------------------------

# Map source fields to standardized fields
MAP_ENA_TO_STD = {
    # identities
    "run_accession": "run_accession",
    "experiment_accession": "experiment_accession",
    "sample_accession": "sample_accession",
    "study_accession": "study_accession",
    "secondary_study_accession": "secondary_study_accession",
    "secondary_sample_accession": "secondary_sample_accession",
    "bioproject_accession": "bioproject_accession",  # present on many rows; else may be blank
    # library
    "library_layout": "library_layout",
    "library_strategy": "library_strategy",
    "library_source": "library_source",
    "library_selection": "library_selection",
    # instrument
    "instrument_platform": "instrument_platform",
    "instrument_model": "instrument_model",
    # counts
    "read_count": "read_count",
    "base_count": "base_count",
    # names
    "center_name": "center_name",
    "scientific_name": "scientific_name",
    "tax_id": "tax_id",
    # dates
    "first_public": "first_public",
    "last_updated": "last_updated",
    # download
    "fastq_ftp": "fastq_ftp",
    "fastq_http": "fastq_http",
    "fastq_md5": "fastq_md5",
    "fastq_bytes": "fastq_bytes",
    "sra_ftp": "sra_ftp",
    "sra_http": "sra_http",
}

MAP_SRA_TO_STD = {
    # identities
    "Run": "run_accession",
    "Experiment": "experiment_accession",
    "BioSample": "biosample_accession",
    "SRAStudy": "study_accession",
    "BioProject": "bioproject_accession",
    # library
    "LibraryLayout": "library_layout",
    "LibraryStrategy": "library_strategy",
    "LibrarySource": "library_source",
    "LibrarySelection": "library_selection",
    # instrument
    "Platform": "instrument_platform",
    "Model": "instrument_model",
    # counts
    "spots": "read_count",
    "bases": "base_count",
    # names/tax
    "ScientificName": "scientific_name",
    "TaxID": "tax_id",
    "CenterName": "center_name",
    # dates
    "ReleaseDate": "first_public",
    # download-ish
    "download_path": "sra_http",
    "size_MB": "sra_size_mb",
}

STD_FIELD_ORDER = [
    "run_accession",
    "experiment_accession",
    "sample_accession",
    "biosample_accession",
    "sample_name",
    "study_accession",
    "secondary_study_accession",
    "secondary_sample_accession",
    "bioproject_accession",
    "library_layout",
    "library_strategy",
    "library_source",
    "library_selection",
    "instrument_platform",
    "instrument_model",
    "read_count",
    "base_count",
    "center_name",
    "scientific_name",
    "tax_id",
    "first_public",
    "last_updated",
    "fastq_ftp",
    "fastq_http",
    "fastq_md5",
    "fastq_bytes",
    "sra_ftp",
    "sra_http",
    "sra_size_mb",
    "source_ena",
    "source_sra",
]

def parse_csv(text: str) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    if not text.strip():
        return rows
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return rows
    for row in reader:
        rows.append({k: (v if v is not None else "") for k, v in row.items()})
    return rows

def unify_rows(ena_rows: List[Dict[str, str]], sra_rows: List[Dict[str, str]]) -> Tuple[List[OrderedDict], List[str]]:
    """
    Return (combined_rows, header). Combine by run_accession, preferring ENA for
    file-related fields, and filling blanks with SRA values where ENA lacks them.
    Additionally include all original (unmapped) fields as 'ena.<col>' / 'sra.<col>'.
    """
    ena_by_run: Dict[str, Dict[str, str]] = {}
    for r in ena_rows:
        run_id = r.get("run_accession", "").strip()
        if run_id:
            ena_by_run[run_id] = r

    sra_by_run: Dict[str, Dict[str, str]] = {}
    for r in sra_rows:
        run_id = r.get("Run", "").strip()
        if run_id:
            sra_by_run[run_id] = r

    all_runs = sorted(set(ena_by_run) | set(sra_by_run))
    header_set = set(STD_FIELD_ORDER)  # base header
    combined: List[OrderedDict] = []

    for run in all_runs:
        row: Dict[str, Any] = {k: "" for k in STD_FIELD_ORDER}
        row["run_accession"] = run

        ena = ena_by_run.get(run, {})
        sra = sra_by_run.get(run, {})

        # 1) Fill standardized fields
        # ENA first
        for src_k, std_k in MAP_ENA_TO_STD.items():
            v = ena.get(src_k, "")
            if v and (not row.get(std_k)):
                row[std_k] = v

        # SRA next to fill gaps
        for src_k, std_k in MAP_SRA_TO_STD.items():
            v = sra.get(src_k, "")
            if v and (not row.get(std_k)):
                row[std_k] = v

        # Sample name (only SRA RunInfo has plain 'Sample' often)
        if not row.get("sample_name"):
            val = sra.get("Sample", "")
            if val:
                row["sample_name"] = val

        # Source flags
        row["source_ena"] = "1" if ena else "0"
        row["source_sra"] = "1" if sra else "0"

        # 2) Attach all remaining source columns with prefixes for traceability
        #    (skip fields already mapped above)
        mapped_ena_keys = set(MAP_ENA_TO_STD.keys())
        mapped_sra_keys = set(MAP_SRA_TO_STD.keys())

        for k, v in ena.items():
            if k not in mapped_ena_keys and v not in (None, ""):
                col = f"ena.{k}"
                row[col] = v
                header_set.add(col)

        for k, v in sra.items():
            if k not in mapped_sra_keys and v not in (None, ""):
                col = f"sra.{k}"
                row[col] = v
                header_set.add(col)

        combined.append(OrderedDict(row.items()))

    # Header: standard fields first, then the extra ena.* / sra.* columns (sorted)
    extra_cols = sorted([c for c in header_set if c not in STD_FIELD_ORDER])
    header = STD_FIELD_ORDER + extra_cols
    return combined, header

# ----------------------------- Main -----------------------------

def main():
    ap = argparse.ArgumentParser(
        description="Fetch ENA(read_run) + SRA(RunInfo/ESummary) metadata for accessions and unify them per run."
    )
    ap.add_argument("-i", "--input", required=True,
                    help="Text file with one accession per line, or a single accession.")
    ap.add_argument("-o", "--outdir", default="out", help="Base output directory (default: ./out)")
    ap.add_argument("--no-esummary", action="store_true", help="Skip SRA ESummary download")
    ap.add_argument("--ena-fields", default="all", help="ENA read_run 'fields' parameter (default: all)")
    ap.add_argument("--api-key", default=os.getenv("NCBI_API_KEY"), help="NCBI E-utilities API key (env NCBI_API_KEY)")
    ap.add_argument("--email", default=os.getenv("NCBI_EMAIL"), help="Contact email (env NCBI_EMAIL)")
    ap.add_argument("--delay", type=float, default=None,
                    help="Delay between E-utilities calls in seconds (default: 0.10 with key, 0.34 without)")
    args = ap.parse_args()

    base_out = os.path.abspath(args.outdir)
    os.makedirs(base_out, exist_ok=True)

    # Build accession list
    if os.path.isfile(args.input):
        with open(args.input, encoding="utf-8") as fh:
            ids = [ln.strip() for ln in fh if ln.strip() and not ln.strip().startswith("#")]
    else:
        ids = [args.input.strip()]

    # Default polite delay for E-utilities
    delay = args.delay if args.delay is not None else (0.10 if args.api_key else 0.34)

    for acc in ids:
        print(f"=== {acc}: fetching ENA & SRA metadata ===", file=sys.stderr)
        acc_dir = os.path.join(base_out, acc)
        os.makedirs(acc_dir, exist_ok=True)

        # ---------------- ENA ----------------
        ena_rows, ena_text = [], ""
        try:
            ena_rows, ena_text = fetch_ena_read_run(acc, fields=args.ena_fields)
            ena_path = os.path.join(acc_dir, f"{acc}_ena_read_run.tsv")
            if ena_text.strip():
                with open(ena_path, "w", encoding="utf-8") as f:
                    f.write(ena_text)
                print(f"[OK] ENA read_run -> {ena_path}", file=sys.stderr)
            else:
                print(f"[..] ENA: no rows", file=sys.stderr)
        except Exception as e:
            print(f"[WARN] ENA fetch failed: {e}", file=sys.stderr)

        # ---------------- SRA (E-utilities) ----------------
        runinfo_text, esummary_list = "", []
        try:
            term = build_sra_term(acc)
            es = sra_history_search(term, args.api_key, args.email)
            count = int(es["esearchresult"]["count"])
            if count > 0:
                webenv = es["esearchresult"]["webenv"]
                qk = es["esearchresult"]["querykey"]
                time.sleep(delay)

                # RunInfo CSV
                runinfo_text = fetch_sra_runinfo(webenv, qk, args.api_key, args.email)
                runinfo_path = os.path.join(acc_dir, f"{acc}_sra_runinfo.csv")
                if runinfo_text.strip():
                    with open(runinfo_path, "w", encoding="utf-8") as f:
                        f.write(runinfo_text)
                    print(f"[OK] SRA RunInfo -> {runinfo_path}", file=sys.stderr)
                else:
                    print(f"[..] SRA RunInfo: empty", file=sys.stderr)

                # ESummary JSON (optional)
                if not args.no_esummary:
                    esummary_list = fetch_sra_esummary(webenv, qk, count, args.api_key, args.email, delay=delay)
                    esum_path = os.path.join(acc_dir, f"{acc}_sra_esummary.json")
                    with open(esum_path, "w", encoding="utf-8") as f:
                        json.dump(esummary_list, f, ensure_ascii=False, indent=2)
                    print(f"[OK] SRA ESummary -> {esum_path}", file=sys.stderr)
            else:
                print(f"[..] SRA: no records for term='{term}'", file=sys.stderr)
        except Exception as e:
            print(f"[WARN] SRA fetch failed: {e}", file=sys.stderr)

        # ---------------- Unify -> combined.tsv ----------------
        try:
            sra_rows = parse_csv(runinfo_text) if runinfo_text else []
            combined_rows, header = unify_rows(ena_rows, sra_rows)
            comb_path = os.path.join(acc_dir, f"{acc}_combined.tsv")
            with open(comb_path, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, delimiter="\t")
                w.writerow(header)
                for r in combined_rows:
                    # ensure all header keys exist
                    row = [r.get(h, "") for h in header]
                    w.writerow(row)
            print(f"[OK] Unified table -> {comb_path}", file=sys.stderr)
        except Exception as e:
            print(f"[WARN] Unify failed: {e}", file=sys.stderr)

        print(f"=== {acc}: done ===", file=sys.stderr)


if __name__ == "__main__":
    main()
