import json
import subprocess
from typing import Any, List, Optional, Tuple
from urllib.parse import urlparse
import urllib.error
import urllib.request
import shutil


def _is_auto(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() == "auto"
    return False


def _parse_model_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        if value.strip().lower() == "auto":
            return []
        parts = [p.strip() for p in value.split(",") if p.strip()]
        return parts
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value).strip()] if str(value).strip() else []


def _dedupe_keep_order(items: List[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return ordered


def _parse_models_from_lms_ps(payload: str) -> List[str]:
    if not payload:
        return []
    try:
        data = json.loads(payload)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    models: List[str] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type and item_type != "llm":
            continue
        identifier = item.get("identifier") or item.get("id") or item.get("model")
        if identifier:
            models.append(str(identifier).strip())
    return _dedupe_keep_order([m for m in models if m])


def _is_local_url(url: Optional[str]) -> bool:
    if not url or not isinstance(url, str):
        return False
    if "localhost" in url or "127.0.0.1" in url:
        return True
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return host in ("localhost", "127.0.0.1")
    except Exception:
        return False


def _models_endpoint(base_url: str) -> str:
    trimmed = base_url.rstrip("/")
    if trimmed.endswith("/v1"):
        return trimmed + "/models"
    return trimmed + "/v1/models"


def _parse_models_from_v1_models(base_url: Optional[str]) -> List[str]:
    if not base_url or not _is_local_url(base_url):
        return []
    url = _models_endpoint(base_url)
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            body = resp.read().decode("utf-8")
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError):
        return []
    try:
        data = json.loads(body) if body else None
    except Exception:
        return []
    entries: List[Any] = []
    if isinstance(data, dict):
        if isinstance(data.get("data"), list):
            entries = data.get("data") or []
    elif isinstance(data, list):
        entries = data
    models: List[str] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id") or item.get("model")
        if model_id:
            models.append(str(model_id).strip())
    return _dedupe_keep_order([m for m in models if m])


def detect_parallel_models(base_url: Optional[str], prefer_lms: bool = True) -> Tuple[List[str], str]:
    if prefer_lms and shutil.which("lms"):
        try:
            proc = subprocess.run(["lms", "ps", "--json"], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                models = _parse_models_from_lms_ps(proc.stdout)
                if models:
                    return models, "lms_ps"
        except Exception:
            pass
    models = _parse_models_from_v1_models(base_url)
    if models:
        return models, "v1_models"
    if not prefer_lms and shutil.which("lms"):
        try:
            proc = subprocess.run(["lms", "ps", "--json"], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                models = _parse_models_from_lms_ps(proc.stdout)
                if models:
                    return models, "lms_ps"
        except Exception:
            pass
    return [], "none"


def resolve_parallel_models(
    spec: Any,
    default_model: str,
    base_url: Optional[str],
    prefer_lms: bool = True,
) -> Tuple[List[str], str]:
    if _is_auto(spec):
        detected, source = detect_parallel_models(base_url, prefer_lms=prefer_lms)
        if detected:
            return detected, source
        return [default_model], "default"
    parsed = _parse_model_list(spec)
    if parsed:
        return _dedupe_keep_order(parsed), "config"
    return [default_model], "default"


def resolve_concurrency(spec: Any, model_count: int, max_spec: Any = None) -> int:
    if _is_auto(spec):
        value = model_count
    else:
        try:
            value = int(spec)
        except (TypeError, ValueError):
            value = 1
    value = max(1, value)
    try:
        max_val = int(max_spec)
    except (TypeError, ValueError):
        max_val = None
    if isinstance(max_val, int) and max_val > 0 and value > max_val:
        value = max_val
    return value


def is_auto(value: Any) -> bool:
    return _is_auto(value)
