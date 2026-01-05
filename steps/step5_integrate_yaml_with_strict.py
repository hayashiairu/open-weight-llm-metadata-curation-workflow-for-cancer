#!/usr/bin/env python3
import os
import sys
import csv
import yaml
from typing import Dict

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)

# Ensure we can import "modules.*" by adding the ROOT (parent of modules) to sys.path
from modules.utils.merge_strict import load_strict_compact, integrate_project_block  # type: ignore
from modules.utils.sanitize import sanitize_text  # type: ignore


def main():
    with open(os.path.join(ROOT, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    paths = cfg['paths']
    out_base = os.environ.get('WF_OUT_BASE') or ROOT
    compact_path = os.path.join(out_base, 'strict', 'compact.tsv')
    yaml_dir = os.path.join(out_base, 'yaml')
    # New integrate directory only
    integrate_dir = os.path.join(out_base, 'yaml_integrate')
    os.makedirs(integrate_dir, exist_ok=True)

    strict_map = load_strict_compact(compact_path) if os.path.exists(compact_path) else {}

    log_dir = os.path.join(out_base, 'logs')
    os.makedirs(log_dir, exist_ok=True)
    err_log = os.path.join(log_dir, 'yaml_load_errors.txt')

    for fn in sorted(os.listdir(yaml_dir)):
        if not fn.endswith('.yaml'):
            continue
        prj = fn.replace('.yaml', '')
        in_path = os.path.join(yaml_dir, fn)
        try:
            with open(in_path, 'r', encoding='utf-8') as f:
                raw = f.read()
            raw = sanitize_text(raw)
            d = yaml.safe_load(raw) or {}
        except Exception as e:
            with open(err_log, 'a', encoding='utf-8') as lf:
                lf.write(f"FAILED: {in_path}: {e}\n")
            continue
        project = d.get('project', {}) or {}
        # Normalize and compress repeated fields across samples
        try:
            samples = d.get('samples', []) or []
            # helpers
            def _norm(txt: str) -> str:
                try:
                    return " ".join((txt or "").split())
                except Exception:
                    return txt or ""

            # 1) lib_protocol: promote a common long value (whitespace-normalized), keep differing ones
            lib_values = [s.get('lib_protocol') for s in samples if s.get('lib_protocol')]
            if lib_values:
                # frequency map by normalized string
                freq = {}
                rep_map = {}
                for v in lib_values:
                    nv = _norm(v)
                    freq[nv] = freq.get(nv, 0) + 1
                    # remember a representative original string
                    if nv not in rep_map:
                        rep_map[nv] = v
                # pick most common
                common_norm, common_cnt = None, 0
                for k, c in freq.items():
                    if c > common_cnt:
                        common_norm, common_cnt = k, c
                # be more permissive for long protocol passages: >=3 occurrences or >=1/3 of samples
                if common_norm and (common_cnt >= 3 or common_cnt >= max(1, len(samples) // 3)):
                    if not project.get('lib_protocol'):
                        project['lib_protocol'] = rep_map.get(common_norm, common_norm)
                    # remove from samples where identical
                    for s in samples:
                        v = s.get('lib_protocol')
                        if v and _norm(v) == common_norm:
                            s.pop('lib_protocol', None)
                    d['samples'] = samples

                # If many samples carry long protocol texts, keep only project-level summary
                long_libs = [v for v in lib_values if isinstance(v, str) and len(_norm(v)) >= 180]
                if len(long_libs) >= 5:
                    # sort variants by frequency
                    variants_sorted = sorted(freq.items(), key=lambda kv: kv[1], reverse=True)
                    # ensure project-level summary exists
                    if not project.get('lib_protocol') and variants_sorted:
                        project['lib_protocol'] = rep_map.get(variants_sorted[0][0], variants_sorted[0][0])
                    # record up to 2 additional variants for reference
                    others = [rep_map.get(k, k) for k,_ in variants_sorted[1:3]]
                    if others:
                        project['lib_protocol_variants'] = others
                    # drop all per-sample lib_protocol to reduce size
                    for s in samples:
                        if s.get('lib_protocol'):
                            s.pop('lib_protocol', None)
                    d['samples'] = samples

            # 2) desc: lift common long description to project.sample_desc_common
            desc_values = [s.get('desc') for s in samples if s.get('desc')]
            if desc_values:
                freq = {}
                rep_map = {}
                for v in desc_values:
                    nv = _norm(v)
                    freq[nv] = freq.get(nv, 0) + 1
                    if nv not in rep_map:
                        rep_map[nv] = v
                common_norm, cnt = None, 0
                for k, c in freq.items():
                    if c > cnt:
                        common_norm, cnt = k, c
                # apply heuristic: majority and reasonably long text
                if common_norm and cnt >= max(3, len(samples) // 2) and len(rep_map.get(common_norm, '')) >= 120:
                    # set once; do not overwrite if already present
                    if not project.get('sample_desc_common'):
                        project['sample_desc_common'] = rep_map.get(common_norm, common_norm)
                    # remove redundant desc from samples matching the common text
                    for s in samples:
                        v = s.get('desc')
                        if v and _norm(v) == common_norm:
                            s.pop('desc', None)
                    d['samples'] = samples
                    # remove lib_protocol broadly when a common description exists (size reduction)
                    for s in samples:
                        if s.get('lib_protocol'):
                            s.pop('lib_protocol', None)
                    d['samples'] = samples
        except Exception:
            pass

        # 3) Cluster near-duplicate long descriptions and reference them via desc_ref
        try:
            samples = d.get('samples', []) or []
            # Collect candidates (long texts)
            cand = []
            for idx, s in enumerate(samples):
                desc = s.get('desc')
                if isinstance(desc, str) and len(desc) >= 160:
                    cand.append((idx, desc))

            def _toknorm(t: str) -> set:
                import re
                txt = " ".join((t or '').lower().split())
                txt = re.sub(r"[^a-z0-9\s]", " ", txt)
                txt = re.sub(r"\b\d+\b", " ", txt)
                toks = [w for w in txt.split() if len(w) >= 3]
                return set(toks)

            clusters = []  # list of dict: {rep_idx, rep_text, rep_tokens, members:[idx,...]}
            for idx, text in cand:
                toks = _toknorm(text)
                placed = False
                for c in clusters:
                    inter = len(toks & c['rep_tokens'])
                    uni = len(toks | c['rep_tokens']) or 1
                    j = inter / uni
                    # Similarity threshold: 0.90 Jaccard or strong containment by length
                    if j >= 0.90 or (inter >= 0.95 * len(c['rep_tokens'])):
                        c['members'].append(idx)
                        placed = True
                        # Optionally update representative to the shortest (for compactness)
                        if len(text) < len(c['rep_text']):
                            c['rep_idx'] = idx
                            c['rep_text'] = text
                            c['rep_tokens'] = toks
                        break
                if not placed:
                    clusters.append({
                        'rep_idx': idx,
                        'rep_text': text,
                        'rep_tokens': toks,
                        'members': [idx],
                    })

            # Keep only clusters shared by >= 2 samples
            clusters = [c for c in clusters if len(c['members']) >= 2]
            if clusters:
                # Build map id -> text
                desc_map = project.get('sample_desc_map') or {}
                # generate new ids avoiding collision
                used_ids = set(desc_map.keys()) if isinstance(desc_map, dict) else set()
                def _new_id(n):
                    i = 1
                    while True:
                        key = f"desc_{n}_{i}" if n is not None else f"desc_{i}"
                        if key not in used_ids:
                            used_ids.add(key)
                            return key
                        i += 1
                if not isinstance(desc_map, dict):
                    desc_map = {}
                # Assign ids and replace sample desc with references
                for ci, c in enumerate(clusters, start=1):
                    did = _new_id(None)
                    desc_map[did] = c['rep_text']
                    for sidx in c['members']:
                        samples[sidx]['desc_ref'] = did
                        # remove desc to reduce size
                        samples[sidx].pop('desc', None)
                project['sample_desc_map'] = desc_map
                d['samples'] = samples
        except Exception:
            pass
        # Second pass: if project.lib_protocol exists, drop identical per-sample copies (normalized)
        try:
            samples = d.get('samples', []) or []
            plp = project.get('lib_protocol')
            if plp:
                plp_norm = " ".join(str(plp).split())
                for s in samples:
                    v = s.get('lib_protocol')
                    if v and " ".join(str(v).split()) == plp_norm:
                        s.pop('lib_protocol', None)
                    # if desc is a long protocol and nearly identical to project-level lib_protocol, drop desc
                    dv = s.get('desc')
                    if dv:
                        def _norm_lower(t: str) -> str:
                            return " ".join(str(t or '').split()).lower()
                        dn = _norm_lower(dv)
                        pn = _norm_lower(plp)
                        # heuristics: contains and length ratio >= 0.8, and looks like a protocol text
                        looks_protocol = ('protocol' in dn)
                        if looks_protocol and ((pn in dn and len(pn) / max(1, len(dn)) >= 0.8) or (dn in pn and len(dn) / max(1, len(pn)) >= 0.8)):
                            s.pop('desc', None)
                d['samples'] = samples
        except Exception:
            pass
        # Match by Accession, fallback Project_Acc
        row = strict_map.get(prj) or strict_map.get(project.get('project_id',''))
        if row:
            project = integrate_project_block(project, row)
        d['project'] = project
        # write integrate filename with suffix
        out_path = os.path.join(integrate_dir, f"{prj}_integrate.yaml")
        with open(out_path, 'w', encoding='utf-8') as wf:
            yaml.safe_dump(d, wf, allow_unicode=True, sort_keys=False)
        print('integrated:', out_path)

if __name__ == '__main__':
    main()
