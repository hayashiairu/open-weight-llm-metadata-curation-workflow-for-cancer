from typing import Dict, List, Tuple, Optional
import os


def _truncate(text: str, max_chars: int) -> str:
    if text is None:
        return ""
    s = str(text)
    if max_chars <= 0:
        return s
    return s if len(s) <= max_chars else (s[: max_chars - 3] + "...")


def create_prompt_for_step10(base_prompt_text: str, project: Dict, samples: List[Dict], caps: Optional[Dict[str, int]] = None, system_prompt: Optional[str] = None) -> Tuple[str, Dict]:
    # Keep Step8 consistent with Step6: include all samples unless the caller
    # explicitly sets a positive LLM_MAX_SAMPLES limit.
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

    pid = project.get("project_id", "")
    header_lines = []
    header_lines.append(f"Project ID: {trunc_proj(pid)}")
    for k, label in [
        ("study_accession", "Study accession"),
        ("study_title", "Study title"),
        ("center_name", "Center"),
    ]:
        v = project.get(k)
        if v:
            header_lines.append(f"{label}: {trunc_proj(v)}")
    biop = project.get("bioproject", {}) or {}
    desc = trunc_proj(biop.get("description", "") or "")

    detail_lines = []
    sel_samples = (samples or [])[: max_samples if max_samples > 0 else None]
    common_desc = project.get("sample_desc_common") if isinstance(project, dict) else None
    desc_map = project.get("sample_desc_map") if isinstance(project, dict) else None
    for i, s in enumerate(sel_samples, 1):
        parts = [f"{i}. key={s.get('key','')}"]
        # species/title are per-sample。desc は無ければ共通化した説明を利用
        sp = s.get("species")
        if sp:
            parts.append(f"species={trunc_samp(sp)}")
        ti = s.get("title")
        if ti:
            parts.append(f"title={trunc_samp(ti)}")
        # prefer per-sample desc; else desc_ref -> project.sample_desc_map; else sample_desc_common
        de = s.get("desc")
        if not de and isinstance(desc_map, dict):
            ref = s.get('desc_ref')
            if ref and ref in desc_map:
                de = desc_map.get(ref)
        if not de:
            de = common_desc
        if de:
            parts.append(f"desc={trunc_samp(de)}")
        ex = s.get("extra") or {}
        for ek in ("dev_stage", "cultivar", "ecotype"):
            ev = ex.get(ek)
            if ev:
                parts.append(f"{ek}={trunc_samp(ev)}")
        detail_lines.append(" ".join(parts))

    system = system_prompt or "You are an expert bioinformatician. Return Markdown only."
    user = []
    user.append(base_prompt_text.strip())
    user.append("\n\nProject Information:\n" + "\n".join(header_lines))
    if desc:
        user.append("\nProject Description:\n" + desc)
    user.append("\nSamples:\n" + ("\n".join(detail_lines) if detail_lines else "(no samples)"))
    final_user = "".join(user)
    meta = {
        "char_len": len(final_user),
        "orig_samples": len(samples or []),
        "used_samples": len(sel_samples or []),
    }
    return system, final_user, meta  # type: ignore
