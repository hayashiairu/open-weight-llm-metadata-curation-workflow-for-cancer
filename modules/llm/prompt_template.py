from typing import List, Dict, Tuple, Optional
import os

from modules.llm.prompt_config import DEFAULT_PROMPTS

def _truncate(text: str, max_chars: int) -> str:
    if not isinstance(text, str):
        text = str(text)
    if max_chars <= 0:
        return text
    return text if len(text) <= max_chars else (text[: max_chars - 3] + "...")

def _format_list(items: List[str]) -> str:
    if not items:
        return ''
    if len(items) == 1:
        return items[0]
    return ', '.join(items)


DEFAULT_TEMPLATE = DEFAULT_PROMPTS.get("step6", {}).get("template", "")


def create_prompt_from_yaml(
    accession: str,
    project: Dict,
    samples: List[Dict],
    name: str = "",
    title: str = "",
    description_prefix: str = "",
    caps: Optional[Dict[str, int]] = None,
    classification: Optional[Dict[str, List[Dict]]] = None,
    return_meta: bool = False,
    template: Optional[str] = None,
) -> Tuple[str, Dict] | str:
    """Create LLM prompt from YAML blocks with optional size caps.

    caps keys (all optional):
      - max_samples: int (0 or <0 means unlimited)
      - sample_field_chars: int (0 or <0 means no truncation on sample fields)
      - project_field_chars: int (0 or <0 means no truncation on project fields)
      - project_desc_chars: int (0 or <0 means no truncation on description)

    If caps is None, fall back to env-based defaults for a conservative cap.
    If return_meta=True, return (prompt, meta_dict).
    """
    # Include all samples by default. Set LLM_MAX_SAMPLES to a positive integer
    # when an explicit cap is needed for a model with a smaller context window.
    env_max_samples = int(os.environ.get("LLM_MAX_SAMPLES", "0") or 0)
    env_field_chars = int(os.environ.get("LLM_MAX_FIELD_CHARS", "300") or 300)
    env_desc_chars = int(os.environ.get("LLM_MAX_DESCRIPTION_CHARS", "800") or 800)

    max_samples = env_max_samples
    sample_field_chars = env_field_chars
    project_field_chars = env_field_chars
    project_desc_chars = env_desc_chars
    if caps is not None:
        max_samples = int(caps.get("max_samples", max_samples))
        sample_field_chars = int(caps.get("sample_field_chars", sample_field_chars))
        project_field_chars = int(caps.get("project_field_chars", project_field_chars))
        project_desc_chars = int(caps.get("project_desc_chars", project_desc_chars))

    def trunc_proj(v: str) -> str:
        return v if project_field_chars <= 0 else _truncate(v, project_field_chars)

    def trunc_samp(v: str) -> str:
        return v if sample_field_chars <= 0 else _truncate(v, sample_field_chars)
    pid = project.get("project_id") or accession
    proj_lines = []
    if pid: proj_lines.append(f"Project ID: {trunc_proj(pid)}")
    for k, label in [
        ("study_accession", "Study accession"),
        ("study_title", "Study title"),
        ("center_name", "Center"),
        ("instrument", "Instrument"),
        ("library_layout", "Library layout"),
        ("library_selection", "Library selection"),
    ]:
        v = project.get(k)
        if v: proj_lines.append(f"{label}: {trunc_proj(v)}")
    biop = project.get("bioproject", {}) or {}
    if biop:
        bio_parts = []
        for k,label in [("organism","organism"),("method_type","method_type"),("data_type","data_type"),("submitter_organization","submitter"),("registration_date","registration_date")]:
            v = biop.get(k)
            if v: bio_parts.append(f"{label}={trunc_proj(v)}")
        if bio_parts:
            proj_lines.append("BioProject: " + "; ".join(bio_parts))

    detail_lines: List[str] = []
    sel_samples = (samples or [])[: max_samples if max_samples > 0 else None]
    truncated_note = ""
    if max_samples > 0 and len(samples or []) > max_samples:
        truncated_note = f"(truncated to first {max_samples} of {len(samples)})"
    for i, s in enumerate(sel_samples, 1):
        parts = [f"{i}. key={s.get('key', '')}"]
        for k in ["species", "strategy", "title", "alias", "desc", "runs_summary"]:
            v = s.get(k)
            if v:
                parts.append(f"{k}={trunc_samp(v)}")
        clinical_attributes = s.get("clinical_attributes") or {}
        if isinstance(clinical_attributes, dict):
            for attribute_name, attribute_value in clinical_attributes.items():
                if attribute_value not in (None, ""):
                    parts.append(
                        "clinical."
                        f"{trunc_samp(str(attribute_name))}="
                        f"{trunc_samp(str(attribute_value))}"
                    )
        tags = s.get("tags") or []
        if tags:
            parts.append("tags=[" + ", ".join(trunc_samp(str(t)) for t in tags) + "]")
        ex = s.get("extra") or {}
        for ek in ("dev_stage", "cultivar", "ecotype"):
            ev = ex.get(ek)
            if ev:
                parts.append(f"{ek}={trunc_samp(ev)}")
        detail_lines.append(" ".join(parts))

    final_name = name or (project.get("study_title") or pid or "")
    final_title = title or (project.get("study_title") or "")
    # 説明には BioProject の description を優先的に含め、その他のプロジェクト属性も併記
    desc_parts: List[str] = []
    if description_prefix:
        desc_parts.append(description_prefix)
    biop_desc = biop.get("description")
    if biop_desc:
        desc_parts.append(trunc_proj(biop_desc))
    desc_parts.extend(proj_lines)
    description_full = "\n".join([p for p in desc_parts if p])
    description = description_full if project_desc_chars <= 0 else _truncate(description_full, project_desc_chars)

    classification = classification or {}
    organisms = classification.get('organisms', []) or []
    categories = classification.get('categories', []) or []

    species_lines: List[str] = []
    if organisms:
        for org in organisms:
            slug = org.get('slug') or ''
            name_text = org.get('name') or slug
            species_lines.append(
                f"- species_flags.{slug} (0 or 1) -> set to 1 if `is_rnaseq` is 1 AND any sample species matches '{name_text}' (case-insensitive)."
            )
    treatment_lines: List[str] = []
    if categories:
        for idx, cat in enumerate(categories, start=1):
            slug = cat.get('slug') or ''
            synonyms = cat.get('synonyms') or []
            syn_text = _format_list(synonyms)
            treatment_lines.append(
                f"- treatment_flags.{slug} (0 or 1) / treatment_scores.{slug} (0.00-1.00) -> category_terms{idx} = [{syn_text}]; use explicit evidence with paired controls; apply the Step 3C probability scale and keep flag/score consistent (>=0.50 -> flag=1, <=0.49 -> flag=0)."
            )

    json_outline_lines = [
        '{',
        '  "Accession": "...",',
        '  "is_rnaseq": 0|1,',
    ]
    if organisms:
        json_outline_lines.append('  "species_flags": {')
        for org in organisms:
            slug = org.get('slug') or ''
            json_outline_lines.append(f'    "{slug}": 0|1,')
        if json_outline_lines[-1].endswith(','):
            json_outline_lines[-1] = json_outline_lines[-1].rstrip(',')
        json_outline_lines.append('  },')
    else:
        json_outline_lines.append('  "species_flags": {},')
    if categories:
        json_outline_lines.append('  "treatment_flags": {')
        for cat in categories:
            slug = cat.get('slug') or ''
            json_outline_lines.append(f'    "{slug}": 0|1,')
        if json_outline_lines[-1].endswith(','):
            json_outline_lines[-1] = json_outline_lines[-1].rstrip(',')
        json_outline_lines.append('  },')
    else:
        json_outline_lines.append('  "treatment_flags": {},')
    if categories:
        json_outline_lines.append('  "treatment_scores": {')
        for cat in categories:
            slug = cat.get('slug') or ''
            json_outline_lines.append(f'    "{slug}": 0.00-1.00,')
        if json_outline_lines[-1].endswith(','):
            json_outline_lines[-1] = json_outline_lines[-1].rstrip(',')
        json_outline_lines.append('  },')
    else:
        json_outline_lines.append('  "treatment_scores": {},')
    if categories:
        json_outline_lines.append('  "eligibility_assessments": {')
        for cat_idx, cat in enumerate(categories):
            slug = cat.get('slug') or ''
            json_outline_lines.extend([
                f'    "{slug}": {{',
                '      "condition1_primary_material": {"status": "PASS|UNKNOWN|FAIL", "evidence": "..."},',
                '      "condition2_no_nonsurgical_treatment": {"status": "PASS|UNKNOWN|FAIL", "evidence": "..."},',
                '      "condition3_tumor_and_normal": {"status": "PASS|UNKNOWN|FAIL", "evidence": "..."},',
                '      "condition4_same_patient_pair": {"status": "PASS|UNKNOWN|FAIL", "evidence": "..."},',
                '      "tumor_sample_id": "sample key or empty string",',
                '      "normal_sample_id": "sample key or empty string",',
                '      "patient_id": "explicit patient ID or empty string",',
                '      "pairing_evidence": "short explicit evidence or empty string",',
                '      "decision": "ACCEPTED|REVIEW|REJECTED"',
                '    }' + (',' if cat_idx < len(categories) - 1 else ''),
            ])
        json_outline_lines.append('  }')
    else:
        json_outline_lines.append('  "eligibility_assessments": {}')
    json_outline_lines.append('}')
    json_outline = "\n".join(json_outline_lines)

    samples_detail = "\n".join(detail_lines) if detail_lines else "(no samples)"
    species_rules = "\n".join(species_lines) if species_lines else "- (no additional species flags)"
    treatment_rules = "\n".join(treatment_lines) if treatment_lines else "- (no treatment categories defined)"

    context = {
        "accession": accession,
        "final_name": final_name,
        "final_title": final_title,
        "description": description,
        "truncated_note": truncated_note,
        "samples_detail": samples_detail,
        "species_rules": species_rules,
        "treatment_rules": treatment_rules,
        "json_outline": json_outline,
    }

    prompt_template = template or DEFAULT_TEMPLATE
    prompt = prompt_template.format(**context)
    if return_meta:
        meta = {
            "char_len": len(prompt),
            "orig_samples": len(samples or []),
            "used_samples": len(sel_samples or []),
            "was_truncated_samples": int((max_samples > 0 and len(samples or []) > max_samples) or (sample_field_chars > 0)),
            "max_samples": max_samples,
            "sample_field_chars": sample_field_chars,
            "project_field_chars": project_field_chars,
            "project_desc_chars": project_desc_chars,
        }
        return prompt, meta
    return prompt
