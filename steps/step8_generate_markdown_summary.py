#!/usr/bin/env python3
import os
import sys
import glob
import json
import time
import yaml
import threading
import queue
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Any, List, Optional

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)

from modules.llm.llm_client import LLMClient  # type: ignore
from modules.llm.prompt_template_step10 import create_prompt_for_step10  # type: ignore
from modules.llm.md_utils import normalize_llm_table  # type: ignore
from modules.classification_config import load_classification  # type: ignore
from modules.llm.prompt_config import get_prompts
from modules.llm.model_config import load_model_entries, select_model_entry
from modules.llm.parallel_config import resolve_parallel_models, resolve_concurrency, is_auto


def load_yaml(path: str) -> Dict[str, Any]:
    with open(path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f) or {}




def main():
    with open(os.path.join(ROOT, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    out_base = os.environ.get('WF_OUT_BASE') or ROOT

    classification = load_classification(cfg.get('search') or {})
    categories = classification.get('categories', [])
    if not categories:
        print('[INFO] No categories defined; skipping Step8 markdown generation.')
        return

    log_dir = os.path.join(out_base, 'logs')
    os.makedirs(log_dir, exist_ok=True)
    err_log_path = os.path.join(log_dir, 'step8_errors.log')

    llm_cfg = (cfg.get('llm') or {})
    model_entries = load_model_entries(llm_cfg)
    requested_model_name = os.environ.get('WF_MODEL_NAME')
    model_entry = select_model_entry(model_entries, requested_model_name)
    if not model_entry:
        raise SystemExit("No LLM model configuration available.")
    if requested_model_name and model_entry.get('name') != requested_model_name:
        raise SystemExit(f"Requested model '{requested_model_name}' is not defined in config.llm.models.")

    reasoning_cfg = model_entry.get('reasoning') or {}
    env_reasoning_effort = os.environ.get('WF_REASONING_EFFORTS') or os.environ.get('LLM_REASONING_EFFORT')
    if isinstance(env_reasoning_effort, str) and ',' in env_reasoning_effort:
        env_reasoning_effort = env_reasoning_effort.split(',', 1)[0].strip()
    env_reasoning_enabled = os.environ.get('LLM_REASONING_ENABLED')

    def _resolve_effort(value):
        if isinstance(value, str):
            return value
        if isinstance(value, (list, tuple)):
            if env_reasoning_effort:
                return env_reasoning_effort
            for item in value:
                if isinstance(item, str) and item.strip():
                    return item
            return None
        return env_reasoning_effort

    def _resolve_enabled(value):
        if isinstance(value, bool):
            return value
        if env_reasoning_enabled is not None:
            return env_reasoning_enabled.strip().lower() not in ('0', 'false', 'no', 'off')
        return None

    resolved_effort = _resolve_effort(reasoning_cfg.get('effort'))
    resolved_enabled = _resolve_enabled(reasoning_cfg.get('enabled'))
    disable_reasoning_patterns = []
    raw_disable = reasoning_cfg.get('disable_for')
    if isinstance(raw_disable, str):
        disable_reasoning_patterns = [raw_disable.strip()] if raw_disable.strip() else []
    elif isinstance(raw_disable, (list, tuple)):
        disable_reasoning_patterns = [str(x).strip() for x in raw_disable if str(x).strip()]

    allow_reasoning_patterns = []
    raw_allow = reasoning_cfg.get('allowed_for')
    if isinstance(raw_allow, str):
        allow_reasoning_patterns = [raw_allow.strip()] if raw_allow.strip() else []
    elif isinstance(raw_allow, (list, tuple)):
        allow_reasoning_patterns = [str(x).strip() for x in raw_allow if str(x).strip()]
    model_name = model_entry.get('name')
    model_provider = (model_entry.get('provider') or 'local').strip().lower()
    # Ensure per-model provider is honored even if LLM_PROVIDER is set in .env
    os.environ['LLM_PROVIDER'] = model_provider
    parallel_env_concurrency = os.environ.get('WF_STEP8_CONCURRENCY') or os.environ.get('LLM_CONCURRENCY')
    parallel_env_models = os.environ.get('WF_STEP8_PARALLEL_MODELS') or os.environ.get('LLM_PARALLEL_MODELS')
    parallel_env_max = os.environ.get('WF_STEP8_CONCURRENCY_MAX') or os.environ.get('LLM_CONCURRENCY_MAX')
    concurrency_spec = parallel_env_concurrency if parallel_env_concurrency is not None else llm_cfg.get('concurrency')
    models_spec = parallel_env_models if parallel_env_models is not None else llm_cfg.get('parallel_models')
    max_spec = parallel_env_max if parallel_env_max is not None else llm_cfg.get('concurrency_max')
    if model_provider != 'local' and is_auto(models_spec):
        parallel_models, models_source = [model_name], "default"
    else:
        parallel_models, models_source = resolve_parallel_models(
            models_spec,
            model_name,
            base_url=model_entry.get('base_url'),
            prefer_lms=(model_provider == 'local'),
        )
    parallel_concurrency = resolve_concurrency(concurrency_spec, len(parallel_models), max_spec=max_spec)
    parallel_worker_count = min(parallel_concurrency, len(parallel_models))
    parallel_enabled = parallel_worker_count > 1
    parallel_auto_models = is_auto(models_spec)
    parallel_auto_concurrency = is_auto(concurrency_spec)
    max_output_tokens = model_entry.get('max_output_tokens')
    try:
        max_output_tokens_val = int(max_output_tokens) if max_output_tokens is not None else None
    except (TypeError, ValueError):
        max_output_tokens_val = None
    def _build_client(model_override: Optional[str] = None) -> LLMClient:
        return LLMClient(
            base_url=model_entry.get('base_url'),
            model=model_override or model_name,
            temperature=float(model_entry.get('temperature', 0.0) or 0.0),
            max_tokens=int(model_entry.get('max_tokens', 0) or 0),
            max_output_tokens=max_output_tokens_val,
            reasoning_effort=resolved_effort,
            reasoning_enabled=resolved_enabled,
            disable_reasoning_patterns=disable_reasoning_patterns,
            allow_reasoning_patterns=allow_reasoning_patterns,
            provider=model_entry.get('provider', 'local'),
            api_key_env=model_entry.get('api_key_env'),
            organization=model_entry.get('organization'),
            project=model_entry.get('project'),
        )

    base_model_id = parallel_models[0] if parallel_models else model_name
    base_client = _build_client(base_model_id)
    io_lock = threading.Lock()
    prompt_cfg = get_prompts("step8")
    base_prompt_text = prompt_cfg.get("template", "")
    if not base_prompt_text.strip():
        raise SystemExit("step8 prompt template not configured")
    system_prompt_text = prompt_cfg.get("system", "").strip() or None
    if system_prompt_text is None:
        raise SystemExit("step8 system prompt not configured")
    print(f"[INFO] Step8 generate markdown using model '{model_name}' (base={out_base})")
    if parallel_auto_models:
        if models_source in ("lms_ps", "v1_models"):
            print(f"[INFO] Step8 auto-detected parallel models via {models_source}: {','.join(parallel_models)}")
        else:
            print(f"[WARN] Step8 auto-detect parallel models failed; fallback to '{parallel_models[0]}'")
    if parallel_auto_concurrency:
        print(f"[INFO] Step8 auto concurrency resolved to {parallel_concurrency}")
    if parallel_concurrency > len(parallel_models):
        print(f"[INFO] Step8 concurrency capped to model count {len(parallel_models)}")
    if parallel_enabled:
        active_models = parallel_models[:parallel_worker_count]
        print(f"[INFO] Step8 parallel enabled: workers={parallel_worker_count}, models={','.join(active_models)}")
    elif len(parallel_models) > 1:
        print(f"[INFO] Step8 parallel models specified but workers=1; using '{parallel_models[0]}' only")
    elif parallel_concurrency > 1:
        print("[INFO] Step8 parallel disabled: only one model available")

    # Append JSONL parameter log when changed
    try:
        params_now = {
            'ts': int(time.time()),
            'base_url': base_client.base_url,
            'model': getattr(base_client, 'effective_model', base_client.model),
            'temperature': base_client.temperature,
            'max_tokens': base_client.max_tokens,
            'reasoning': {'enabled': base_client.reasoning_enabled, 'effort': base_client.reasoning_effort},
        }
        params_log = os.path.join(log_dir, 'step8_llm_params.jsonl')
        last_line = None
        if os.path.exists(params_log):
            with open(params_log, 'r', encoding='utf-8') as rf:
                for last_line in rf:
                    pass
        last_payload = None
        if last_line:
            try:
                last_payload = json.loads(last_line.strip())
            except Exception:
                last_payload = None
        def _without_ts(d):
            x = dict(d)
            x.pop('ts', None)
            return x
        if _without_ts(params_now) != _without_ts(last_payload or {}):
            with open(params_log, 'a', encoding='utf-8') as af:
                af.write(json.dumps(params_now, ensure_ascii=False) + "\n")
    except Exception:
        pass

    for cat in categories:
        slug = cat.get('slug') or 'category'
        label = cat.get('label') or slug
        source_dir = os.path.join(out_base, slug)
        if not os.path.exists(source_dir):
            print(f"[INFO] Category '{label}' has no directory {source_dir}; skipping.")
            continue
        md_dir = os.path.join(out_base, f'{slug}_md')
        os.makedirs(md_dir, exist_ok=True)

        yaml_paths = sorted(glob.glob(os.path.join(source_dir, '*_integrate.yaml')))
        if not yaml_paths:
            print(f"[INFO] Category '{label}' has no YAML files; skipping.")
            continue

        def _process_yaml(ypath: str, client_obj: LLMClient) -> None:
            proj_id = os.path.basename(ypath).replace('_integrate.yaml', '')
            out_md = os.path.join(md_dir, f"{proj_id}.step8.md")
            if os.path.exists(out_md):
                return
            try:
                d = load_yaml(ypath)
                project = d.get('project', {}) or {}
                samples: List[Dict[str, Any]] = d.get('samples', []) or []
                system_msg, user_msg, _meta = create_prompt_for_step10(
                    base_prompt_text,
                    project,
                    samples,
                    system_prompt=system_prompt_text,
                )
                md = client_obj.call_freeform(system_msg=system_msg, user_msg=user_msg)
                text = normalize_llm_table(md)
                with open(out_md, 'w', encoding='utf-8') as wf:
                    wf.write(text)
                print(f"wrote: {out_md} (category={label})")
                time.sleep(0.2)
            except Exception as e:
                with io_lock:
                    try:
                        with open(err_log_path, 'a', encoding='utf-8') as ef:
                            ef.write(f"{proj_id}\t{slug}\t{e}\n")
                    except Exception:
                        pass

        if parallel_enabled:
            active_models = (parallel_models or [model_name])[:parallel_worker_count]
            task_queue: "queue.Queue[str]" = queue.Queue()
            for ypath in yaml_paths:
                task_queue.put(ypath)

            def _worker(model_id: str) -> None:
                client_obj = _build_client(model_id)
                while True:
                    try:
                        ypath = task_queue.get_nowait()
                    except queue.Empty:
                        return
                    try:
                        _process_yaml(ypath, client_obj)
                    finally:
                        task_queue.task_done()

            with ThreadPoolExecutor(max_workers=parallel_worker_count) as executor:
                futures = [executor.submit(_worker, model_id) for model_id in active_models]
                for future in as_completed(futures):
                    future.result()
        else:
            client_obj = base_client
            for ypath in yaml_paths:
                _process_yaml(ypath, client_obj)


if __name__ == '__main__':
    main()
