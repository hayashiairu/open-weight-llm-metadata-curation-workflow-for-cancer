import os
import json
import time
import logging
from typing import Dict, Any, Optional, List, Tuple
import requests
import subprocess
import shutil
from .prompt_template import create_prompt_from_yaml
from .prompt_config import DEFAULT_PROMPTS

try:
    from modules.classification_config import build_treatment_keys, build_species_keys
except ImportError:  # pragma: no cover
    from modules.classification_config import build_treatment_keys, build_species_keys  # type: ignore


def _to_dict(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    for attr in ("model_dump", "dict", "to_dict"):
        if hasattr(obj, attr):
            try:
                data = getattr(obj, attr)()
                if isinstance(data, dict):
                    return data
            except Exception:
                continue
    try:
        return json.loads(json.dumps(obj)) if not isinstance(obj, str) else json.loads(obj)
    except Exception:
        return {}


def _openai_normalize_model_name(model: str) -> str:
    return (model or "").split("/")[-1]


def _openai_supports_reasoning(model: str) -> bool:
    base = _openai_normalize_model_name(model)
    if "nano" in base:
        return False
    return base.startswith(("gpt-5", "o1", "o3", "o4"))


def _openai_supports_temperature(model: str) -> bool:
    return not _openai_supports_reasoning(model)


def _openai_supports_json_schema(model: str) -> bool:
    base = _openai_normalize_model_name(model)
    # gpt-3.5 系は Responses API の json_schema をサポートしない
    if base.startswith("gpt-3.5"):
        return False
    # 4o / 4.1 / 5.x / o* などはサポートあり
    return True


class LLMClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: int = 0,
        max_output_tokens: Optional[int] = None,
        reasoning_effort: Optional[str] = None,
        reasoning_enabled: Optional[bool] = None,
        classification: Optional[Dict[str, Any]] = None,
        disable_reasoning_patterns: Optional[List[str]] = None,
        allow_reasoning_patterns: Optional[List[str]] = None,
        provider: str = "local",
        api_key_env: Optional[str] = None,
        organization: Optional[str] = None,
        project: Optional[str] = None,
    ):
        # Expand ${ENV:-default} style placeholders if passed from config.yaml
        def _expand_env_like(value: Optional[str]) -> Optional[str]:
            if not isinstance(value, str):
                return value
            v = value.strip()
            if v.startswith("${") and v.endswith("}") and ":-" in v:
                inner = v[2:-1]
                var, default = inner.split(":-", 1)
                return os.environ.get(var, default)
            return v

        base_url = _expand_env_like(base_url)
        model = _expand_env_like(model)
        reasoning_effort = _expand_env_like(reasoning_effort)
        provider = _expand_env_like(provider) or "local"
        api_key_env = _expand_env_like(api_key_env)
        organization = _expand_env_like(organization)
        project = _expand_env_like(project)

        env_provider = (os.environ.get("LLM_PROVIDER") or "").strip().lower()
        provider_value = (provider or "").strip().lower()
        # Honor explicit non-local providers (openai/gemini) even if LLM_PROVIDER is set.
        if provider_value in ("openai", "gemini"):
            self.provider = provider_value
        elif env_provider:
            self.provider = env_provider
        else:
            self.provider = provider_value or "local"

        self.model = model or os.environ.get("LLM_MODEL") or os.environ.get("LMSTUDIO_MODEL") or "local-model"
        if self.provider == "local":
            resolved_base = base_url or os.environ.get("LLM_BASE_URL") or os.environ.get("LMSTUDIO_BASE_URL") or "http://127.0.0.1:1234"
        elif self.provider == "openai":
            resolved_base = base_url or os.environ.get("OPENAI_BASE_URL")
        elif self.provider == "gemini":
            # Gemini は base_url を必須としない。明示設定がなければ None とする。
            resolved_base = base_url or os.environ.get("GEMINI_BASE_URL") or None
        else:
            resolved_base = base_url
        self.base_url = resolved_base.rstrip("/") if isinstance(resolved_base, str) and resolved_base else resolved_base

        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_output_tokens = max_output_tokens if max_output_tokens is not None else max_tokens
        self.api_key_env = api_key_env
        self.organization = organization
        self.project = project
        self.logger = logging.getLogger(__name__)
        self.max_retries = 3
        self.base_delay = 1.0
        self.max_delay = 60.0
        self.backoff_factor = 2.0
        # reasoning effort (low/medium/high). default medium so it works out-of-the-box
        env_reasoning_effort = os.environ.get("LLM_REASONING_EFFORT")
        if reasoning_effort is None and env_reasoning_effort is None:
            self.reasoning_effort = "medium"
        else:
            self.reasoning_effort = reasoning_effort or env_reasoning_effort
        env_reasoning_enabled = os.environ.get("LLM_REASONING_ENABLED")
        reasoning_enabled_value: Optional[bool] = None
        if reasoning_enabled is not None:
            reasoning_enabled_value = bool(reasoning_enabled)
        if env_reasoning_enabled is not None:
            reasoning_enabled_value = env_reasoning_enabled.strip().lower() not in ("0", "false", "no", "off")
        if reasoning_enabled_value is None:
            reasoning_enabled_value = bool(self.reasoning_effort)
        self.reasoning_enabled = reasoning_enabled_value
        self._supports_reasoning = self.reasoning_enabled and bool(self.reasoning_effort)
        self.last_usage: Dict[str, Any] = {}
        self.last_response_id: Optional[str] = None
        self.last_reasoning_tokens: Optional[int] = None
        self.classification = classification or {}
        if self.provider == "openai" and not _openai_supports_reasoning(self.model):
            self._supports_reasoning = False
            self.reasoning_enabled = False
            self.reasoning_effort = None
        if self.provider == "gemini":
            self._supports_reasoning = False
            self.reasoning_enabled = False
            self.reasoning_effort = None

        self.effective_model = self._detect_effective_model()
        self._apply_reasoning_policy(
            allow_patterns=allow_reasoning_patterns or [],
            disable_patterns=disable_reasoning_patterns or [],
        )

    def _detect_effective_model(self) -> str:
        if self.provider in ("openai", "gemini"):
            return self.model
        # 1) explicit override
        override = os.environ.get("LLM_EFFECTIVE_MODEL")
        if override:
            return override.strip()
        # 2) lms ps --json
        try:
            if shutil.which("lms"):
                ps = subprocess.run(["lms", "ps", "--json"], capture_output=True, text=True, timeout=10)
                if ps.returncode == 0 and (ps.stdout or "").strip():
                    data = json.loads(ps.stdout)
                    models = []
                    if isinstance(data, dict):
                        models = data.get("models") or []
                    elif isinstance(data, list):
                        models = data
                    if models:
                        m0 = models[0] if isinstance(models[0], dict) else {}
                        identifier = (m0.get("identifier") or "").strip()
                        path = (m0.get("path") or "").strip()
                        if identifier:
                            return identifier
                        if path:
                            return os.path.basename(path.rstrip("/"))
        except Exception:
            pass
        # 3) GET /v1/models from base_url
        try:
            models_endpoint = f"{self.base_url}/v1/models"
            resp = requests.get(models_endpoint, timeout=5)
            resp.raise_for_status()
            data = resp.json()
            entries: List[Dict[str, Any]] = []
            if isinstance(data, dict):
                models_data = data.get("data")
                if isinstance(models_data, list):
                    entries = [m for m in models_data if isinstance(m, dict)]
            elif isinstance(data, list):
                entries = [m for m in data if isinstance(m, dict)]
            if entries:
                configured = (self.model or "").strip().lower()
                for entry in entries:
                    model_id = str(entry.get("id") or "").strip()
                    if model_id and model_id.lower() == configured:
                        return model_id
                first_id = str(entries[0].get("id") or "").strip()
                if first_id:
                    return first_id
        except Exception:
            pass
        # 4) fallback
        return self.model

    def _apply_reasoning_policy(self, allow_patterns: List[str], disable_patterns: List[str]) -> None:
        def _matches(pattern: str) -> bool:
            if not pattern:
                return False
            needle = pattern.lower()
            model_name = str(self.model or "").lower()
            effective_name = str(self.effective_model or "").lower()
            return needle in model_name or (needle in effective_name if effective_name else False)

        if allow_patterns:
            if not any(_matches(pat) for pat in allow_patterns):
                self.logger.info(
                    "Reasoning disabled for model '%s' because it is not in allowed list.",
                    self.model,
                )
                self.reasoning_enabled = False
                self._supports_reasoning = False
                self.reasoning_effort = None
                return

        for pat in disable_patterns:
            if _matches(pat):
                self.logger.info(
                    "Reasoning disabled for model '%s' due to pattern '%s'.",
                    self.model,
                    pat,
                )
                self.reasoning_enabled = False
                self._supports_reasoning = False
                self.reasoning_effort = None
                break

    def _exponential_backoff(self, attempt: int) -> float:
        delay = self.base_delay * (self.backoff_factor ** attempt)
        return min(delay, self.max_delay)

    def _build_json_schema(self) -> Dict[str, Any]:
        treatments = build_treatment_keys(self.classification)
        species = build_species_keys(self.classification)

        properties: Dict[str, Any] = {
            "Accession": {"type": "string"},
            "is_rnaseq": {"type": "integer", "enum": [0, 1]},
        }
        required: List[str] = ["Accession", "is_rnaseq"]

        if species:
            species_props = {slug: {"type": "integer", "enum": [0, 1]} for slug, _ in species}
            properties["species_flags"] = {
                "type": "object",
                "properties": species_props,
                "required": [slug for slug, _ in species],
                "additionalProperties": False,
            }
            required.append("species_flags")
        else:
            properties["species_flags"] = {
                "type": "object",
                "additionalProperties": False,
            }
            required.append("species_flags")

        if treatments:
            treatment_props = {slug: {"type": "integer", "enum": [0, 1]} for slug, _ in treatments}
            properties["treatment_flags"] = {
                "type": "object",
                "properties": treatment_props,
                "required": [slug for slug, _ in treatments],
                "additionalProperties": False,
            }
            score_props = {slug: {"type": "number", "minimum": 0.0, "maximum": 1.0} for slug, _ in treatments}
            properties["treatment_scores"] = {
                "type": "object",
                "properties": score_props,
                "required": [slug for slug, _ in treatments],
                "additionalProperties": False,
            }
            required.extend(["treatment_flags", "treatment_scores"])
        else:
            properties["treatment_flags"] = {
                "type": "object",
                "additionalProperties": False,
            }
            properties["treatment_scores"] = {
                "type": "object",
                "additionalProperties": False,
            }
            required.extend(["treatment_flags", "treatment_scores"])

        condition_schema = {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["PASS", "UNKNOWN", "FAIL"]},
                "evidence": {"type": "string"},
            },
            "required": ["status", "evidence"],
            "additionalProperties": False,
        }
        assessment_properties: Dict[str, Any] = {}
        for slug, _ in treatments:
            assessment_properties[slug] = {
                "type": "object",
                "properties": {
                    "condition1_primary_material": condition_schema,
                    "condition2_no_nonsurgical_treatment": condition_schema,
                    "condition3_tumor_and_normal": condition_schema,
                    "condition4_same_patient_pair": condition_schema,
                    "tumor_sample_id": {"type": "string"},
                    "normal_sample_id": {"type": "string"},
                    "patient_id": {"type": "string"},
                    "pairing_evidence": {"type": "string"},
                    "decision": {
                        "type": "string",
                        "enum": ["ACCEPTED", "REVIEW", "REJECTED"],
                    },
                },
                "required": [
                    "condition1_primary_material",
                    "condition2_no_nonsurgical_treatment",
                    "condition3_tumor_and_normal",
                    "condition4_same_patient_pair",
                    "tumor_sample_id",
                    "normal_sample_id",
                    "patient_id",
                    "pairing_evidence",
                    "decision",
                ],
                "additionalProperties": False,
            }
        properties["eligibility_assessments"] = {
            "type": "object",
            "properties": assessment_properties,
            "required": [slug for slug, _ in treatments],
            "additionalProperties": False,
        }
        required.append("eligibility_assessments")

        return {
            "name": "bioproject_dynamic_classification",
            "schema": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        }

    def _execute_request(self, url: str, headers: Dict[str, str], payload: Dict[str, Any]) -> Dict[str, Any]:
        base_payload = dict(payload)
        should_use_reasoning = self._supports_reasoning and bool(self.reasoning_effort) and self.reasoning_enabled
        if should_use_reasoning:
            base_with_reasoning = dict(base_payload)
            base_with_reasoning["reasoning"] = {"effort": self.reasoning_effort}
        else:
            base_with_reasoning = base_payload

        def _post(data: Dict[str, Any]) -> requests.Response:
            return requests.post(url, headers=headers, json=data, timeout=600)

        resp = _post(base_with_reasoning)
        if (
            should_use_reasoning
            and resp.status_code >= 400
            and self._looks_like_reasoning_error(resp)
        ):
            self.logger.warning("LLM endpoint rejected reasoning parameters; retrying without reasoning.")
            self._supports_reasoning = False
            self.reasoning_enabled = False
            resp = _post(base_payload)

        try:
            resp.raise_for_status()
        except Exception as e:
            snippet = self._short_error_snippet(resp)
            raise Exception(f"HTTP {resp.status_code} from LLM endpoint; body[0:500]={snippet}") from e
        data = resp.json()
        self.last_usage = data.get("usage") or {}
        self.last_response_id = data.get("id")
        output_details = self.last_usage.get("output_tokens_details") if isinstance(self.last_usage, dict) else None
        if isinstance(output_details, dict):
            self.last_reasoning_tokens = output_details.get("reasoning_tokens")
        else:
            self.last_reasoning_tokens = None
        return data

    def _looks_like_reasoning_error(self, resp: requests.Response) -> bool:
        snippet = ""
        try:
            data = resp.json()
            snippet = json.dumps(data)
        except Exception:
            try:
                snippet = resp.text or ""
            except Exception:
                snippet = ""
        lower = snippet.lower()
        if "reasoning" not in lower:
            return False
        keywords = ("unrecognized", "unknown", "unsupported", "not allowed", "invalid", "parameter")
        return any(k in lower for k in keywords)

    def _short_error_snippet(self, resp: requests.Response) -> str:
        try:
            text = resp.text or ""
            return text[:500]
        except Exception:
            return ""

    def _extract_text_from_response(self, data: Dict[str, Any]) -> str:
        texts: List[str] = []
        for item in data.get("output", []):
            if not isinstance(item, dict):
                continue
            if item.get("type") != "message":
                continue
            for content in item.get("content") or []:
                if not isinstance(content, dict):
                    continue
                ctype = content.get("type")
                if ctype in ("output_text", "text"):
                    texts.append(content.get("text", ""))
        return "\n".join([t for t in texts if t]).strip()

    def _normalize_json_payload(self, text: str) -> str:
        """Remove Markdown fences / BOM 等の装飾を取り除き純粋な JSON に整形する。"""
        if not text:
            return text
        t = text.strip()
        t = t.strip("\ufeff\u200b\u200c\u200d")

        def _strip_backticks(payload: str) -> str:
            result = payload
            while result.startswith("`"):
                result = result[1:].lstrip()
            while result.endswith("`"):
                result = result[:-1].rstrip()
            return result

        if t.startswith("```"):
            lines = t.splitlines()
            if lines:
                first = lines[0]
                if first.startswith("```"):
                    lines = lines[1:]
                while lines and lines[-1].strip().startswith("```"):
                    lines = lines[:-1]
                t = "\n".join(lines).strip()
        t = _strip_backticks(t)
        if t.lower().startswith("json"):
            candidate = t[4:].lstrip()
            if candidate.startswith("{") or candidate.startswith("["):
                t = candidate
        return _strip_backticks(t).strip()

    def _extract_first_json_block(self, text: str) -> Dict[str, Any]:
        """テキスト内から最初にデコード可能な JSON ブロックを抽出する。"""
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(text):
            if ch not in "{[":
                continue
            try:
                obj, _ = decoder.raw_decode(text[idx:])
                if isinstance(obj, (dict, list)):
                    return obj
            except json.JSONDecodeError:
                continue
        raise json.JSONDecodeError("No JSON object could be decoded", text, 0)

    def _parse_json_response(self, raw_text: str) -> Dict[str, Any]:
        if raw_text is None:
            raise ValueError("Empty response text from LLM.")
        text = raw_text.strip()
        if not text:
            raise ValueError("Empty response text from LLM.")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            normalized = self._normalize_json_payload(text)
            if normalized != text:
                try:
                    result = json.loads(normalized)
                    self.logger.debug("LLMClient normalized fenced JSON response.")
                    return result
                except json.JSONDecodeError:
                    try:
                        result = self._extract_first_json_block(normalized)
                        self.logger.debug("LLMClient extracted JSON block with prefix trimming.")
                        return result
                    except json.JSONDecodeError:
                        pass
            try:
                result = self._extract_first_json_block(text)
                self.logger.debug("LLMClient extracted JSON block without normalization.")
                return result
            except json.JSONDecodeError:
                pass
        raise exc

    def _call_local_responses(self, system_msg: str, user_msg: str, schema: Optional[Dict[str, Any]]) -> Tuple[str, Dict[str, Any]]:
        url = f"{self.base_url}/v1/responses"
        headers = {"Content-Type": "application/json"}
        payload: Dict[str, Any] = {
            "model": self.model,
            "instructions": system_msg,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": user_msg},
                    ],
                }
            ],
            "temperature": self.temperature,
        }
        if schema:
            payload["response_format"] = {"type": "json_schema", "json_schema": schema}
        max_tokens = self.max_output_tokens if isinstance(self.max_output_tokens, int) else self.max_tokens
        if isinstance(max_tokens, int) and max_tokens > 0:
            payload["max_output_tokens"] = max_tokens
        data = self._execute_request(url, headers, payload)
        return self._extract_text_from_response(data), data

    def _call_openai_responses(self, system_msg: str, user_msg: str, schema: Optional[Dict[str, Any]]) -> Tuple[str, Dict[str, Any]]:
        try:
            from dotenv import load_dotenv

            load_dotenv()
        except Exception:
            pass

        try:
            from openai import OpenAI
        except ImportError as exc:
            raise ImportError("Provider 'openai' requires the 'openai' package. Install via `uv pip install openai`.") from exc

        client_kwargs: Dict[str, Any] = {}
        if self.base_url:
            client_kwargs["base_url"] = self.base_url
        api_key_value = os.environ.get(self.api_key_env) if self.api_key_env else None
        if api_key_value:
            client_kwargs["api_key"] = api_key_value
        if self.organization:
            client_kwargs["organization"] = self.organization
        if self.project:
            client_kwargs["project"] = self.project

        client = OpenAI(**client_kwargs)

        input_blocks = [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": user_msg}],
            }
        ]
        kwargs: Dict[str, Any] = {
            "model": self.model,
            "input": input_blocks,
            "instructions": system_msg,
        }
        if schema:
            schema_name = None
            schema_body = None
            if isinstance(schema, dict):
                schema_name = schema.get("name")
                schema_body = schema.get("schema") or schema

            if _openai_supports_json_schema(self.model):
                text_format: Dict[str, Any] = {
                    "type": "json_schema",
                    "name": schema_name or "structured_output",
                    "schema": schema_body or schema,
                    "strict": True,
                }
            else:
                # gpt-3.5 系など schema 非対応モデルは JSON オブジェクトモードにフォールバック
                text_format = {
                    "type": "json_object",
                }

            kwargs["text"] = {"format": text_format}

        max_tokens = self.max_output_tokens if isinstance(self.max_output_tokens, int) else self.max_tokens
        if isinstance(max_tokens, int) and max_tokens > 0:
            kwargs["max_output_tokens"] = max_tokens

        use_reasoning = self.reasoning_enabled and self.reasoning_effort and _openai_supports_reasoning(self.model)
        if use_reasoning:
            kwargs["reasoning"] = {"effort": self.reasoning_effort}
        elif _openai_supports_temperature(self.model) and self.temperature is not None:
            kwargs["temperature"] = self.temperature

        resp = None
        last_err: Optional[Exception] = None
        for attempt in range(2):
            try:
                resp = client.responses.create(**kwargs)
                break
            except Exception as exc:  # pragma: no cover - network dependency
                last_err = exc
                if use_reasoning and attempt == 0:
                    self.logger.warning("OpenAI endpoint rejected reasoning; retrying without reasoning.")
                    kwargs.pop("reasoning", None)
                    self._supports_reasoning = False
                    self.reasoning_enabled = False
                    use_reasoning = False
                    continue
                raise

        if resp is None:
            raise last_err or RuntimeError("OpenAI response was not returned")

        self.last_response_id = getattr(resp, "id", None)
        usage_obj = getattr(resp, "usage", None)
        self.last_usage = _to_dict(usage_obj)
        output_details = self.last_usage.get("output_tokens_details") if isinstance(self.last_usage, dict) else None
        if isinstance(output_details, dict):
            self.last_reasoning_tokens = output_details.get("reasoning_tokens")
        else:
            self.last_reasoning_tokens = None

        text = getattr(resp, "output_text", None)
        if text is None:
            pieces = []
            for item in getattr(resp, "output", []) or []:
                if getattr(item, "type", None) != "message":
                    continue
                for content in getattr(item, "content", []) or []:
                    if getattr(content, "type", None) in ("output_text", "text"):
                        snippet = getattr(content, "text", None)
                        if snippet:
                            pieces.append(snippet)
            text = "\n".join(pieces)
        raw_data = _to_dict(resp)
        return text or "", raw_data

    def _call_gemini_responses(
        self,
        system_msg: str,
        user_msg: str,
        schema: Optional[Dict[str, Any]] = None,
        response_mime_type: Optional[str] = None,
    ) -> Tuple[str, Dict[str, Any]]:
        try:
            from dotenv import load_dotenv

            load_dotenv()
        except Exception:
            pass

        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise ImportError("Provider 'gemini' requires the 'google-genai' package. Install via `uv pip install google-genai`.") from exc

        client_kwargs: Dict[str, Any] = {}
        api_key_value = os.environ.get(self.api_key_env) if self.api_key_env else None
        if api_key_value is None:
            # Fallback to common env names used by google-genai
            api_key_value = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if api_key_value:
            client_kwargs["api_key"] = api_key_value

        # google-genai Client は base_url を直接受け取らない。必要な場合は http_options 経由で渡す。
        if self.base_url:
            try:
                client_kwargs["http_options"] = types.HttpOptions(base_url=self.base_url)
            except Exception:
                client_kwargs["http_options"] = {"base_url": self.base_url}

        client = genai.Client(**client_kwargs)

        cfg_dict: Dict[str, Any] = {"temperature": self.temperature}
        # Step6 など JSON スキーマを期待する場合だけ JSON を要求し、Step8 の freeform ではプレーンテキストを受け取る
        mime = response_mime_type
        if mime is None:
            mime = "application/json" if schema else "text/plain"
        cfg_dict["response_mime_type"] = mime
        max_tokens = self.max_output_tokens if isinstance(self.max_output_tokens, int) else self.max_tokens
        if isinstance(max_tokens, int) and max_tokens > 0:
            cfg_dict["max_output_tokens"] = max_tokens
        if str(self.model).startswith("gemini-3"):
            try:
                thinking_level = getattr(types, "ThinkingLevel", None)
                thinking_config_cls = getattr(types, "ThinkingConfig", None)
                if thinking_level and thinking_config_cls and hasattr(thinking_level, "HIGH"):
                    cfg_dict["thinking_config"] = thinking_config_cls(thinking_level=thinking_level.HIGH)
                else:
                    self.logger.warning("Gemini ThinkingConfig/ThinkingLevel not available; skipping thinking_config.")
            except Exception:
                self.logger.warning("Failed to set Gemini thinking_config; continuing without it.")
        config = types.GenerateContentConfig(**cfg_dict)

        prompt_text = f"{system_msg}\n\n{user_msg}" if system_msg else user_msg
        resp = client.models.generate_content(
            model=self.model,
            contents=prompt_text,
            config=config,
        )

        usage_meta = getattr(resp, "usage_metadata", None)
        self.last_usage = {}
        if usage_meta:
            usage_dict = _to_dict(usage_meta)
            self.last_usage = {
                "input_tokens": usage_dict.get("prompt_token_count"),
                "output_tokens": usage_dict.get("candidates_token_count"),
                "total_tokens": usage_dict.get("total_token_count"),
            }
        self.last_response_id = getattr(resp, "response_id", None) or getattr(resp, "id", None)
        self.last_reasoning_tokens = None

        text = getattr(resp, "text", None)
        if text is None:
            pieces: List[str] = []
            for cand in getattr(resp, "candidates", []) or []:
                content = getattr(cand, "content", None)
                if content is None:
                    continue
                for part in getattr(content, "parts", []) or []:
                    piece = getattr(part, "text", None)
                    if piece:
                        pieces.append(piece)
            text = "\n".join(pieces)
        raw_data = _to_dict(resp)
        return text or "", raw_data

    def _call_llm(self, system_msg: str, user_msg: str) -> Tuple[str, Dict[str, Any]]:
        schema = self._build_json_schema()
        if self.provider == "openai":
            return self._call_openai_responses(system_msg, user_msg, schema)
        if self.provider == "gemini":
            return self._call_gemini_responses(system_msg, user_msg, schema)
        return self._call_local_responses(system_msg, user_msg, schema)

    def _call_llm_with_schema(self, system_msg: str, user_msg: str, schema: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        if self.provider == "openai":
            return self._call_openai_responses(system_msg, user_msg, schema)
        if self.provider == "gemini":
            return self._call_gemini_responses(system_msg, user_msg, schema)
        return self._call_local_responses(system_msg, user_msg, schema)

    def call_freeform(self, system_msg: str, user_msg: str) -> str:
        """Call LLM for free-form (e.g., Markdown) responses without JSON schema constraints."""
        if self.provider == "openai":
            text, _raw = self._call_openai_responses(system_msg, user_msg, None)
            return text
        if self.provider == "gemini":
            text, _raw = self._call_gemini_responses(system_msg, user_msg, None, "text/plain")
            return text
        url = f"{self.base_url}/v1/responses"
        headers = {"Content-Type": "application/json"}
        payload: Dict[str, Any] = {
            "model": self.model,
            "instructions": system_msg,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": user_msg},
                    ],
                }
            ],
            "temperature": self.temperature,
        }
        max_tokens = self.max_output_tokens if isinstance(self.max_output_tokens, int) else self.max_tokens
        if isinstance(max_tokens, int) and max_tokens > 0:
            payload["max_output_tokens"] = max_tokens
        data = self._execute_request(url, headers, payload)
        return self._extract_text_from_response(data)

    def analyze_project(
        self,
        accession: str,
        project_block: Dict[str, Any],
        samples_block: List[Dict[str, Any]],
        name: str = "",
        title: str = "",
        desc_prefix: str = "",
        system_prompt: Optional[str] = None,
        prompt_template: Optional[str] = None,
    ) -> Dict[str, Any]:
        default_system_prompt = DEFAULT_PROMPTS.get("step6", {}).get(
            "system",
            "You are a helpful assistant that replies with JSON only. Do not include any extra text or markdown.",
        )
        effective_system_prompt = system_prompt or default_system_prompt

        # Prompt attempts: start unbounded (no truncation), then progressively constrain samples first
        env_max_samples = int(os.environ.get("LLM_MAX_SAMPLES", "80") or 80)
        env_field_chars = int(os.environ.get("LLM_MAX_FIELD_CHARS", "300") or 300)
        env_desc_chars = int(os.environ.get("LLM_MAX_DESCRIPTION_CHARS", "800") or 800)

        attempts_caps: List[Dict[str, int]] = [
            {"max_samples": -1, "sample_field_chars": -1, "project_field_chars": -1, "project_desc_chars": -1},
            {"max_samples": -1, "sample_field_chars": max(200, env_field_chars), "project_field_chars": -1, "project_desc_chars": -1},
            {"max_samples": max(200, env_max_samples), "sample_field_chars": max(200, env_field_chars), "project_field_chars": -1, "project_desc_chars": -1},
            {"max_samples": max(120, env_max_samples), "sample_field_chars": max(180, env_field_chars), "project_field_chars": max(600, env_field_chars), "project_desc_chars": max(1600, env_desc_chars)},
            {"max_samples": env_max_samples, "sample_field_chars": env_field_chars, "project_field_chars": env_field_chars, "project_desc_chars": env_desc_chars},
        ]

        # デフォルトではトリミングを行わず、初回(トリミングなし)のみで終了する。
        # 環境変数 LLM_ENABLE_TRIMMING=1 のときだけ段階的トリミングを有効化し、
        # さらに LLM_PROMPT_ATTEMPTS で段階数を制御できる（最小1、デフォルト5）。
        enable_trimming = os.environ.get("LLM_ENABLE_TRIMMING")
        trimming_on = bool(enable_trimming) and enable_trimming.strip().lower() not in ("0", "false", "no", "off")
        if not trimming_on:
            attempts_caps = attempts_caps[:1]
        else:
            max_attempts_env = os.environ.get("LLM_PROMPT_ATTEMPTS")
            if max_attempts_env:
                try:
                    max_attempts = max(1, int(max_attempts_env))
                    attempts_caps = attempts_caps[:max_attempts]
                except ValueError:
                    pass

        # Stats log
        out_base = os.environ.get("WF_OUT_BASE") or ""
        stats_path = os.path.join(out_base, "logs", "step6_prompt_stats.tsv") if out_base else None
        if stats_path:
            try:
                os.makedirs(os.path.dirname(stats_path), exist_ok=True)
                if not os.path.exists(stats_path):
                    with open(stats_path, "w", encoding="utf-8") as sf:
                        sf.write("Accession\tattempt\tsuccess\terror_snippet\tchar_len\tapprox_tokens\torig_samples\tused_samples\twas_truncated_samples\tmax_samples\tsample_field_chars\tproject_field_chars\tproject_desc_chars\ttime_ms\n")
            except Exception:
                pass

        def write_stats(attempt_idx: int, success: int, meta: Dict[str, Any], err_snip: str, elapsed_ms: int):
            if not stats_path:
                return
            try:
                with open(stats_path, "a", encoding="utf-8") as sf:
                    approx_tok = int((meta.get("char_len", 0) or 0) / 4)
                    sf.write(
                        f"{accession}\t{attempt_idx}\t{success}\t{err_snip}\t{meta.get('char_len',0)}\t{approx_tok}\t{meta.get('orig_samples',0)}\t{meta.get('used_samples',0)}\t{meta.get('was_truncated_samples',0)}\t{meta.get('max_samples','')}\t{meta.get('sample_field_chars','')}\t{meta.get('project_field_chars','')}\t{meta.get('project_desc_chars','')}\t{elapsed_ms}\n"
                    )
            except Exception:
                pass

        last_error: Optional[Exception] = None
        for idx, caps in enumerate(attempts_caps, start=1):
            try:
                prompt, meta = create_prompt_from_yaml(
                    accession=accession,
                    project=project_block,
                    samples=samples_block,
                    name=name,
                    title=title,
                    description_prefix=desc_prefix,
                    caps=caps,
                    classification=self.classification,
                    return_meta=True,
                    template=prompt_template,
                )  # type: ignore
            except Exception as e:
                # Should not happen; fallback
                last_error = e
                continue

            # inner retries per attempt
            for attempt in range(self.max_retries):
                t0 = time.time()
                try:
                    self.logger.info(f"Analyzing {accession} (attempt_caps {idx}/{len(attempts_caps)}; retry {attempt+1}/{self.max_retries})")
                    text, _raw = self._call_llm(effective_system_prompt, prompt)  # may raise
                    data = self._parse_json_response(text)
                    elapsed_ms = int((time.time() - t0) * 1000)
                    write_stats(idx, 1, meta, "", elapsed_ms)
                    return data
                except Exception as e:
                    last_error = e
                    elapsed_ms = int((time.time() - t0) * 1000)
                    err_snip = str(e)
                    if len(err_snip) > 200:
                        err_snip = err_snip[:200]
                    write_stats(idx, 0, meta, err_snip, elapsed_ms)
                    if attempt < self.max_retries - 1:
                        delay = self._exponential_backoff(attempt)
                        time.sleep(delay)
                        continue
                    else:
                        break  # move to next caps

        raise Exception(f"Failed after attempts: {last_error}")
