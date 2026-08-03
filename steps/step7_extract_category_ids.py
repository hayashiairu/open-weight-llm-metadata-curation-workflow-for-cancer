#!/usr/bin/env python3
import os
import sys
import json
import csv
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
from modules.llm.vote import derive_eligibility_decision  # type: ignore


def _resolve_integrated_yaml_path(
    proj_id: str,
    yaml_integrate_dir: str,
    shared_yaml_dir: Optional[str],
) -> Optional[str]:
    filename = f"{proj_id}_integrate.yaml"
    candidates = [os.path.join(yaml_integrate_dir, filename)]
    if shared_yaml_dir:
        candidates.append(os.path.join(shared_yaml_dir, filename))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def _strategy_kind(value: Any) -> str:
    """Classify an explicit sample strategy as RNA, non-RNA, or unknown."""
    text = str(value or '').strip()
    if not text:
        return 'unknown'
    normalized = ''.join(ch for ch in text.lower() if ch.isalnum())
    if 'rnaseq' in normalized or 'transcriptomesequencing' in normalized:
        return 'rna'
    return 'non_rna'


def _load_sample_strategies(path: str) -> Dict[str, str]:
    with open(path, 'r', encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    samples = data.get('samples') if isinstance(data, dict) else None
    if not isinstance(samples, list):
        return {}
    result: Dict[str, str] = {}
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        key = str(sample.get('key') or '').strip()
        if key:
            result[key] = str(sample.get('strategy') or '').strip()
    return result


def _validate_selected_pair_assays(
    assessment: Dict[str, Any],
    strategies: Dict[str, str],
) -> tuple[Optional[str], str, str, List[str]]:
    """Return an override decision when an accepted pair is not two RNA assays."""
    tumor_id = str(assessment.get('tumor_sample_id') or '').strip()
    normal_id = str(assessment.get('normal_sample_id') or '').strip()
    tumor_strategy = strategies.get(tumor_id, '')
    normal_strategy = strategies.get(normal_id, '')
    issues: List[str] = []

    statuses = (
        ('tumor', tumor_id, tumor_strategy, _strategy_kind(tumor_strategy)),
        ('normal', normal_id, normal_strategy, _strategy_kind(normal_strategy)),
    )
    if any(kind == 'non_rna' for _, _, _, kind in statuses):
        for role, _, strategy, kind in statuses:
            if kind == 'non_rna':
                issues.append(f'{role}_non_rnaseq:{strategy}')
        return 'REJECTED', tumor_strategy, normal_strategy, issues

    if any(kind == 'unknown' for _, _, _, kind in statuses):
        for role, sample_id, _, kind in statuses:
            if kind == 'unknown':
                reason = 'sample_not_found' if sample_id and sample_id not in strategies else 'strategy_missing'
                issues.append(f'{role}_{reason}')
        return 'REVIEW', tumor_strategy, normal_strategy, issues

    return None, tumor_strategy, normal_strategy, issues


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
    strategy_cache: Dict[str, Optional[Dict[str, str]]] = {}
    treatment_pairs = build_treatment_keys(classification)
    legacy_map = {slug: legacy_key for slug, legacy_key in treatment_pairs}
    validation_rows: List[Dict[str, Any]] = []

    for cat in categories:
        slug = cat.get('slug') or 'category'
        label = cat.get('label') or slug
        target_dir = os.path.join(out_base, slug)
        os.makedirs(target_dir, exist_ok=True)
        ids_path = os.path.join(target_dir, f'{slug}_ids.txt')
        accepted_ids_path = os.path.join(target_dir, f'{slug}_accepted_ids.txt')
        review_ids_path = os.path.join(target_dir, f'{slug}_review_ids.txt')
        rejected_ids_path = os.path.join(target_dir, f'{slug}_rejected_ids.txt')

        accepted: List[str] = []
        review: List[str] = []
        rejected: List[str] = []
        for proj_id, payload in payloads.items():
            try:
                is_rnaseq = int(payload.get('is_rnaseq', 0))
            except Exception:
                is_rnaseq = 0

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

            treatment_scores = payload.get('treatment_scores') or {}
            score = None
            if isinstance(treatment_scores, dict):
                try:
                    score = float(treatment_scores.get(slug))
                except (TypeError, ValueError):
                    score = None

            assessments = payload.get('eligibility_assessments') or {}
            assessment = assessments.get(slug) if isinstance(assessments, dict) else None
            structured_decision = derive_eligibility_decision(assessment)
            issues: List[str] = []

            if is_rnaseq != 1:
                final_decision = 'REJECTED'
                if structured_decision and structured_decision != final_decision:
                    issues.append('non_rnaseq_override')
            elif structured_decision:
                final_decision = structured_decision
                expected_flag = 1 if final_decision == 'ACCEPTED' else 0
                expected_score = {
                    'ACCEPTED': 0.95,
                    'REVIEW': 0.40,
                    'REJECTED': 0.05,
                }[final_decision]
                if val != expected_flag:
                    issues.append(f'flag_mismatch:{val}->{expected_flag}')
                if score is None or abs(score - expected_score) >= 1e-9:
                    issues.append(f'score_mismatch:{score}->{expected_score}')
                reported_decision = str(assessment.get('decision') or '').strip().upper()
                if reported_decision and reported_decision != final_decision:
                    issues.append(
                        f'decision_mismatch:{reported_decision}->{final_decision}'
                    )
            else:
                # Backward compatibility for Step6 JSON created before structured
                # eligibility assessments were introduced.
                if val == 1:
                    final_decision = 'ACCEPTED'
                elif score is not None and abs(score - 0.05) < 1e-9:
                    final_decision = 'REJECTED'
                else:
                    final_decision = 'REVIEW'

            tumor_strategy = ''
            normal_strategy = ''
            if final_decision == 'ACCEPTED' and isinstance(assessment, dict):
                if proj_id not in strategy_cache:
                    yaml_path = _resolve_integrated_yaml_path(
                        proj_id, yaml_integrate_dir, shared_yaml_dir
                    )
                    if yaml_path is None:
                        strategy_cache[proj_id] = None
                    else:
                        try:
                            strategy_cache[proj_id] = _load_sample_strategies(yaml_path)
                        except Exception:
                            strategy_cache[proj_id] = None
                strategies = strategy_cache.get(proj_id)
                if strategies is None:
                    final_decision = 'REVIEW'
                    issues.append('pair_assay_yaml_unavailable')
                else:
                    assay_decision, tumor_strategy, normal_strategy, assay_issues = (
                        _validate_selected_pair_assays(assessment, strategies)
                    )
                    issues.extend(assay_issues)
                    if assay_decision:
                        final_decision = assay_decision

            if final_decision == 'ACCEPTED':
                accepted.append(proj_id)
            elif final_decision == 'REJECTED':
                rejected.append(proj_id)
            else:
                review.append(proj_id)

            validation_rows.append({
                'Accession': proj_id,
                'Category': slug,
                'ValidationSource': 'structured' if structured_decision else 'legacy',
                'ReportedFlag': val,
                'ReportedScore': '' if score is None else score,
                'ReportedDecision': (
                    str(assessment.get('decision') or '')
                    if isinstance(assessment, dict) else ''
                ),
                'TumorStrategy': tumor_strategy,
                'NormalStrategy': normal_strategy,
                'ValidatedDecision': final_decision,
                'Issues': ';'.join(issues),
            })

        def _write_ids(path: str, ids: List[str]) -> None:
            with open(path, 'w', encoding='utf-8') as wf:
                for pid in sorted(ids):
                    wf.write(pid + '\n')

        # Preserve the legacy category IDs file as an alias of accepted IDs.
        _write_ids(ids_path, accepted)
        _write_ids(accepted_ids_path, accepted)
        _write_ids(review_ids_path, review)
        _write_ids(rejected_ids_path, rejected)

        copied = 0
        for pid in accepted:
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
        print(
            f"[INFO] category '{label}' ({slug}): "
            f"accepted={len(accepted)}, review={len(review)}, "
            f"rejected={len(rejected)}; copied accepted yaml={copied}"
        )

    logs_dir = os.path.join(out_base, 'logs')
    os.makedirs(logs_dir, exist_ok=True)
    validation_path = os.path.join(logs_dir, 'step7_eligibility_validation.tsv')
    with open(validation_path, 'w', encoding='utf-8', newline='') as f:
        columns = [
            'Accession', 'Category', 'ValidationSource', 'ReportedFlag',
            'ReportedScore', 'ReportedDecision', 'TumorStrategy',
            'NormalStrategy', 'ValidatedDecision', 'Issues',
        ]
        writer = csv.DictWriter(f, delimiter='\t', fieldnames=columns)
        writer.writeheader()
        writer.writerows(sorted(validation_rows, key=lambda row: (row['Category'], row['Accession'])))
    print(f"wrote: {validation_path} rows: {len(validation_rows)}")


if __name__ == '__main__':
    main()
