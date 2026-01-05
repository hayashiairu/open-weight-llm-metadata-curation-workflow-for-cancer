#!/usr/bin/env python3
import os
import sys
import json
import shutil
import yaml
from typing import Dict, List, Any, Optional

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)

from modules.classification_config import load_classification, build_treatment_keys  # type: ignore


def _load_model_info(out_base: str) -> Dict[str, Any]:
    info_path = os.path.join(out_base, 'logs', 'model_info.json')
    if not os.path.exists(info_path):
        return {}
    try:
        with open(info_path, 'r', encoding='utf-8') as f:
            data = json.load(f) or {}
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _resolve_primary_json_dir(out_base: str) -> str:
    info = _load_model_info(out_base)
    has_canonical = bool(info.get('has_canonical_outputs'))
    active_efforts = info.get('active_efforts') or []
    primary_effort: Optional[str] = info.get('primary_effort')

    if has_canonical:
        return os.path.join(out_base, 'json')

    def _candidate_for_effort(eff: Optional[str]) -> Optional[str]:
        if not eff or eff == 'default':
            return None
        path = os.path.join(out_base, f"reasoning_{eff}", 'json')
        return path if os.path.isdir(path) else None

    candidate = _candidate_for_effort(primary_effort)
    if candidate:
        return candidate

    for eff in active_efforts:
        candidate = _candidate_for_effort(eff)
        if candidate:
            return candidate

    fallback = os.path.join(out_base, 'json')
    if not os.path.isdir(fallback):
        os.makedirs(fallback, exist_ok=True)
    return fallback


def _load_json_payloads(json_dir: str) -> Dict[str, Dict]:
    cache: Dict[str, Dict] = {}
    for fn in sorted(os.listdir(json_dir)):
        if not fn.endswith('.json'):
            continue
        path = os.path.join(json_dir, fn)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                cache[fn.replace('.json', '')] = data
        except Exception:
            continue
    return cache


def main():
    with open(os.path.join(ROOT, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    search_cfg = cfg.get('search') or {}
    classification = load_classification(search_cfg)
    categories = classification.get('categories', [])
    if not categories:
        print('[INFO] No categories defined in config.search.keywords; skipping category extraction.')
        return

    out_base = os.environ.get('WF_OUT_BASE') or ROOT
    json_dir = _resolve_primary_json_dir(out_base)
    if not os.path.isdir(json_dir):
        os.makedirs(json_dir, exist_ok=True)
    print(f"[INFO] Step7 loading JSON payloads from {json_dir}")
    yaml_integrate_dir = os.path.join(out_base, 'yaml_integrate')
    shared_base = os.environ.get('WF_SHARED_BASE')
    shared_yaml_dir = os.path.join(shared_base, 'yaml_integrate') if shared_base else None

    payloads = _load_json_payloads(json_dir)
    treatment_pairs = build_treatment_keys(classification)
    legacy_map = {slug: legacy_key for slug, legacy_key in treatment_pairs}

    for cat in categories:
        slug = cat.get('slug') or 'category'
        label = cat.get('label') or slug
        target_dir = os.path.join(out_base, slug)
        os.makedirs(target_dir, exist_ok=True)
        ids_path = os.path.join(target_dir, f'{slug}_ids.txt')

        selected: List[str] = []
        for proj_id, payload in payloads.items():
            try:
                is_rnaseq = int(payload.get('is_rnaseq', 0))
            except Exception:
                is_rnaseq = 0
            if is_rnaseq != 1:
                continue
            treatment_flags = payload.get('treatment_flags') or {}
            if not isinstance(treatment_flags, dict) or slug not in treatment_flags:
                legacy_key = legacy_map.get(slug)
                if legacy_key and legacy_key in payload:
                    try:
                        treatment_flags = {slug: int(payload.get(legacy_key, 0))}
                    except Exception:
                        treatment_flags = {slug: 0}
            try:
                val = int(treatment_flags.get(slug, 0))
            except Exception:
                val = 0
            if val == 1:
                selected.append(proj_id)

        with open(ids_path, 'w', encoding='utf-8') as wf:
            for pid in selected:
                wf.write(pid + '\n')

        copied = 0
        for pid in selected:
            src = os.path.join(yaml_integrate_dir, f"{pid}_integrate.yaml")
            if not os.path.exists(src) and shared_yaml_dir:
                candidate = os.path.join(shared_yaml_dir, f"{pid}_integrate.yaml")
                if os.path.exists(candidate):
                    src = candidate
            if os.path.exists(src):
                try:
                    dst = os.path.join(target_dir, os.path.basename(src))
                    shutil.copy2(src, dst)
                    copied += 1
                except Exception:
                    pass
        print(f"[INFO] category '{label}' ({slug}): wrote {ids_path} ({len(selected)} ids); copied yaml={copied}")


if __name__ == '__main__':
    main()
