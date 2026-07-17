import os
import json
import pandas as pd
from typing import List, Dict, Any, Optional

try:
    from modules.classification_config import build_species_keys, build_treatment_keys
    from modules.llm.vote import ELIGIBILITY_CONDITION_KEYS, derive_eligibility_decision
except ImportError:  # pragma: no cover
    from modules.classification_config import build_species_keys, build_treatment_keys  # type: ignore
    from modules.llm.vote import ELIGIBILITY_CONDITION_KEYS, derive_eligibility_decision  # type: ignore


def convert(json_dir: str, output_file: str, classification: Optional[Dict[str, Any]] = None) -> None:
    files = []
    for f in sorted(os.listdir(json_dir)):
        if f.endswith('.json'):
            files.append(os.path.join(json_dir, f))
    rows: List[Dict[str, Any]] = []
    for f in files:
        with open(f, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        if isinstance(data, list):
            rows.extend(data)
        elif isinstance(data, dict):
            rows.append(data)
        else:
            # skip unknown type
            continue
    if not rows:
        raise SystemExit('No JSON data found')
    # normalize and order
    classification = classification or {}
    species_pairs = build_species_keys(classification)
    treatment_pairs = build_treatment_keys(classification)

    dynamic_mode = bool(species_pairs or treatment_pairs)

    out: List[Dict[str, Any]] = []
    for r in rows:
        base = {
            'Accession': str(r.get('Accession', '')),
            'is_rnaseq': int(r.get('is_rnaseq', 0)),
        }

        if dynamic_mode:
            species_flags = r.get('species_flags') or {}
            if not species_flags:
                # fallback to old-style keys
                for slug, old_key in species_pairs:
                    if old_key in r:
                        species_flags[slug] = int(r.get(old_key, 0))
            for slug, old_key in species_pairs:
                base[f'species.{slug}'] = 1 if int(species_flags.get(slug, 0)) == 1 else 0

            treatment_flags = r.get('treatment_flags') or {}
            if not treatment_flags:
                for slug, old_key in treatment_pairs:
                    if old_key in r:
                        treatment_flags[slug] = int(r.get(old_key, 0))
            for slug, old_key in treatment_pairs:
                val = int(treatment_flags.get(slug, 0))
                base[f'treatment.{slug}'] = 1 if val == 1 else 0

            treatment_scores = r.get('treatment_scores') or {}
            if not isinstance(treatment_scores, dict):
                treatment_scores = {}
            for slug, _ in treatment_pairs:
                score_raw = treatment_scores.get(slug)
                score_val: Optional[float]
                try:
                    score_val = float(score_raw)
                except (TypeError, ValueError):
                    score_val = None
                if score_val is not None:
                    if score_val < 0.0:
                        score_val = 0.0
                    elif score_val > 1.0:
                        score_val = 1.0
                base[f'treatment_prob.{slug}'] = score_val

            assessments = r.get('eligibility_assessments') or {}
            if not isinstance(assessments, dict):
                assessments = {}
            for slug, _ in treatment_pairs:
                assessment = assessments.get(slug)
                if not isinstance(assessment, dict):
                    assessment = {}
                for index, condition_key in enumerate(ELIGIBILITY_CONDITION_KEYS, start=1):
                    condition = assessment.get(condition_key)
                    if not isinstance(condition, dict):
                        condition = {}
                    base[f'eligibility.{slug}.condition{index}_status'] = str(
                        condition.get('status') or ''
                    )
                    base[f'eligibility.{slug}.condition{index}_evidence'] = str(
                        condition.get('evidence') or ''
                    )
                base[f'eligibility.{slug}.tumor_sample_id'] = str(
                    assessment.get('tumor_sample_id') or ''
                )
                base[f'eligibility.{slug}.normal_sample_id'] = str(
                    assessment.get('normal_sample_id') or ''
                )
                base[f'eligibility.{slug}.patient_id'] = str(
                    assessment.get('patient_id') or ''
                )
                base[f'eligibility.{slug}.pairing_evidence'] = str(
                    assessment.get('pairing_evidence') or ''
                )
                base[f'eligibility.{slug}.decision'] = (
                    derive_eligibility_decision(assessment)
                    or str(assessment.get('decision') or '')
                )
        else:
            # Legacy columns
            base.update({
                'is_arabidopsis_rnaseq': int(r.get('is_arabidopsis_rnaseq', 0)),
                'is_aba_treatment': int(r.get('is_aba_treatment', 2)),
                'is_salt_treatment': int(r.get('is_salt_treatment', 2)),
                'is_drought_treatment': int(r.get('is_drought_treatment', 2)),
                'is_osmotic_treatment': int(r.get('is_osmotic_treatment', 2)),
                'is_low_temperature_treatment': int(r.get('is_low_temperature_treatment', 2)),
                'is_high_temperature_treatment': int(r.get('is_high_temperature_treatment', 2)),
            })

        out.append(base)

    df = pd.DataFrame(out)
    df = df.sort_values('Accession')
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    df.to_csv(output_file, sep='\t', index=False, encoding='utf-8')
