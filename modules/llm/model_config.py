import os
import re
from typing import Any, Dict, List, Optional


def _expand_env_like(value: Optional[str]) -> Optional[str]:
    if not isinstance(value, str):
        return value
    v = value.strip()
    if v.startswith("${") and v.endswith("}") and ":-" in v:
        inner = v[2:-1]
        var, default = inner.split(":-", 1)
        return os.environ.get(var, default)
    return os.path.expandvars(v)


def slugify_model_name(name: str) -> str:
    # Allow hyphen/underscore to preserve common model naming while normalizing others.
    slug = re.sub(r'[^0-9a-zA-Z_-]+', '_', str(name)).strip('_').lower()
    return slug or "model"


def _merge_reasoning(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base or {})
    for key, value in (override or {}).items():
        merged[key] = value
    return merged


def load_model_entries(llm_cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    base_url = _expand_env_like(llm_cfg.get("base_url"))
    temperature = llm_cfg.get("temperature", 0.0)
    max_tokens = llm_cfg.get("max_tokens", 0)
    max_output_tokens = llm_cfg.get("max_output_tokens", None)
    base_reasoning = llm_cfg.get("reasoning") or {}
    default_provider = (_expand_env_like(llm_cfg.get("provider")) or "local").strip().lower() or "local"
    default_api_key_env = _expand_env_like(llm_cfg.get("api_key_env"))
    default_org = _expand_env_like(llm_cfg.get("organization"))
    default_project = _expand_env_like(llm_cfg.get("project"))

    entries: List[Dict[str, Any]] = []
    models_cfg = llm_cfg.get("models") or []
    if isinstance(models_cfg, dict):
        models_cfg = [models_cfg]

    for item in models_cfg:
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        name = _expand_env_like(item.get("name") or item.get("model"))
        if not name:
            continue
        provider = _expand_env_like(item.get("provider")) or default_provider
        resolved_provider = str(provider).strip().lower() or "local"
        provider_base = _expand_env_like(item.get("base_url"))
        if resolved_provider != "local" and provider_base is None:
            # 非ローカル provider では親の base_url を自動継承しない
            provider_base = None

        entry = {
            "name": str(name),
            "slug": slugify_model_name(str(name)),
            "provider": resolved_provider,
            "base_url": provider_base if provider_base is not None else (base_url if resolved_provider == "local" else None),
            "temperature": item.get("temperature", temperature),
            "max_tokens": item.get("max_tokens", max_tokens),
            "max_output_tokens": item.get("max_output_tokens", max_output_tokens),
            "reasoning": _merge_reasoning(base_reasoning, item.get("reasoning") or {}),
            "api_key_env": _expand_env_like(item.get("api_key_env")) or default_api_key_env,
            "organization": _expand_env_like(item.get("organization")) or default_org,
            "project": _expand_env_like(item.get("project")) or default_project,
        }
        entries.append(entry)

    if not entries:
        default_name = _expand_env_like(llm_cfg.get("model")) or os.environ.get("LLM_MODEL") or "local-model"
        default_provider = default_provider or "local"
        entries.append(
            {
                "name": str(default_name),
                "slug": slugify_model_name(str(default_name)),
                "provider": default_provider,
                "base_url": base_url,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "max_output_tokens": max_output_tokens,
                "reasoning": dict(base_reasoning),
                "api_key_env": default_api_key_env,
                "organization": default_org,
                "project": default_project,
            }
        )

    return entries


def select_model_entry(entries: List[Dict[str, Any]], target_name: Optional[str]) -> Optional[Dict[str, Any]]:
    if not entries:
        return None
    if target_name:
        for entry in entries:
            if entry.get("name") == target_name:
                return entry
        clone = dict(entries[0])
        clone["name"] = target_name
        clone["slug"] = slugify_model_name(target_name)
        return clone
    return entries[0]
