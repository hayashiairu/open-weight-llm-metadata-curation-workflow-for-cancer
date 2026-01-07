#!/usr/bin/env python3
import os
import sys
import glob
import yaml
import json
import time
import subprocess
import argparse
import shutil
import threading
import queue
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Any, Optional, List

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from modules.env_utils import load_dotenv_if_present
load_dotenv_if_present(ROOT)

from modules.llm.llm_client import LLMClient  # type: ignore
from modules.classification_config import load_classification  # type: ignore
from modules.llm.prompt_config import get_prompts
from modules.llm.model_config import load_model_entries, select_model_entry, slugify_model_name
from modules.llm.json_to_tsv import convert  # type: ignore
from modules.llm.vote import aggregate_votes
from modules.llm.parallel_config import resolve_parallel_models, resolve_concurrency, is_auto

ALLOWED_REASONING_EFFORTS = {'low', 'medium', 'high'}


def _as_sequence(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, str):
        if ',' in value:
            return [part for part in value.split(',')]
        return [value]
    return [value]


def _normalize_reasoning_efforts(config_value, env_value):
    raw_items = _as_sequence(env_value if env_value is not None else config_value)
    efforts = []
    for item in raw_items:
        if item is None:
            continue
        s = str(item).strip().lower()
        if not s:
            continue
        efforts.append(s)
    if not efforts:
        efforts.append('medium')
    invalid = [e for e in efforts if e not in ALLOWED_REASONING_EFFORTS]
    if invalid:
        raise SystemExit(f"Invalid llm.reasoning.effort value(s): {invalid}. Allowed: {sorted(ALLOWED_REASONING_EFFORTS)}")
    unique = []
    seen = set()
    for e in efforts:
        if e not in seen:
            seen.add(e)
            unique.append(e)
    return unique


def _resolve_enabled_value(config_value, env_value):
    if env_value is not None:
        return str(env_value).strip().lower() not in ('0', 'false', 'no', 'off')
    if isinstance(config_value, bool):
        return config_value
    return None


def _resolve_vote_runs(config_value):
    env_override = os.environ.get('WF_STEP6_RUNS') or os.environ.get('LLM_VOTE_RUNS')
    candidate = env_override if env_override is not None else config_value
    try:
        runs = int(candidate)
    except (TypeError, ValueError):
        runs = 1
    return max(1, runs)


def _resolve_vote_mode(config_value):
    env_override = os.environ.get('WF_STEP6_VOTE_MODE') or os.environ.get('LLM_VOTE_MODE')
    mode = env_override if env_override is not None else config_value
    if not isinstance(mode, str):
        mode = 'sequential'
    mode = mode.strip().lower()
    if mode not in ('sequential', 'interleave'):
        mode = 'sequential'
    return mode




def load_yaml(path: str) -> Dict[str, Any]:
    with open(path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def _load_id_set(ids_arg: Optional[str], ids_file: Optional[str]) -> Optional[set]:
    """Build a set of accession IDs from CLI args; return None when no filter."""
    ids = set()
    if ids_arg:
        for part in ids_arg.split(','):
            p = part.strip()
            if p:
                ids.add(p)
    if ids_file:
        try:
            with open(ids_file, 'r', encoding='utf-8') as fh:
                for line in fh:
                    s = line.strip()
                    if s:
                        ids.add(s)
        except FileNotFoundError:
            pass
    return ids or None


def _is_metal_http400_error(msg: str) -> bool:
    if not msg:
        return False
    t = str(msg)
    keywords = [
        'HTTP 400',
        'Metal error',
        'kIOGPUCommandBufferCallbackError',
        'Address Fault',
        'SubmissionsIgnored',
    ]
    return any(k in t for k in keywords)


def _restart_lmstudio_same_model(port: int, gpu: str, ctxlen: int, log_path: str) -> bool:
    ts0 = time.time()
    def _log(line: str):
        try:
            with open(log_path, 'a', encoding='utf-8') as lf:
                lf.write(line + "\n")
        except Exception:
            pass

    try:
        ps = subprocess.run(['lms', 'ps', '--json'], capture_output=True, text=True)
        if ps.returncode != 0:
            _log(f"[restart] lms ps failed: {ps.stderr.strip()}")
            return False
        import json as _json
        js = _json.loads(ps.stdout or '{}')
        models = (js.get('models') or []) if isinstance(js, dict) else []
        if not models:
            _log("[restart] no loaded model detected")
            return False
        m0 = models[0]
        identifier = m0.get('identifier') or ''
        path = m0.get('path') or ''
        if not identifier or not path:
            _log("[restart] missing identifier/path in lms ps output")
            return False

        _log(f"[restart] unloading/stopping current server (model={identifier})")
        subprocess.run(['lms', 'unload', '--all'], check=False)
        subprocess.run(['lms', 'server', 'stop'], check=False)
        time.sleep(1.0)

        _log(f"[restart] starting server on port {port}")
        sp = subprocess.run(['lms', 'server', 'start', '--port', str(port), '--cors'], capture_output=True, text=True)
        if sp.returncode != 0:
            _log(f"[restart] server start failed: {sp.stderr.strip()}")
            return False
        time.sleep(1.5)

        _log(f"[restart] loading model '{path}' as '{identifier}' (gpu={gpu}, ctx={ctxlen})")
        lp = subprocess.run(['lms', 'load', path, '--identifier', identifier, f'--gpu={gpu}', '--context-length', str(ctxlen)], capture_output=True, text=True)
        if lp.returncode != 0:
            _log(f"[restart] model load failed: {lp.stderr.strip()}")
            return False
        time.sleep(1.0)

        dt = int((time.time() - ts0) * 1000)
        _log(f"[restart] done in {dt} ms")
        return True
    except Exception as e:
        _log(f"[restart] exception: {e}")
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--force', action='store_true', help='Overwrite existing JSON outputs (disable resume)')
    parser.add_argument('--ids', help='Comma-separated accession IDs to process (others are skipped)')
    parser.add_argument('--ids-file', help='File path containing accession IDs (one per line) to process')
    args = parser.parse_args()
    with open(os.path.join(ROOT, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)
    paths = cfg['paths']
    out_dir_config = paths.get('out_dir', './out')
    if os.path.isabs(out_dir_config):
        default_out_base = os.path.abspath(out_dir_config)
    else:
        default_out_base = os.path.abspath(os.path.join(ROOT, out_dir_config))

    env_out_base = os.environ.get('WF_OUT_BASE')

    llm_cfg = (cfg.get('llm') or {})
    vote_runs = _resolve_vote_runs(llm_cfg.get('vote_runs', 1))
    vote_mode = _resolve_vote_mode(llm_cfg.get('vote_mode', 'sequential'))
    model_entries = load_model_entries(llm_cfg)
    requested_model_name = os.environ.get('WF_MODEL_NAME')
    model_entry = select_model_entry(model_entries, requested_model_name)
    if not model_entry:
        raise SystemExit("No LLM model configuration available.")

    model_name = model_entry.get('name')
    model_provider = (model_entry.get('provider') or 'local').strip().lower()
    # Ensure per-model provider is honored even if LLM_PROVIDER is set in .env
    os.environ['LLM_PROVIDER'] = model_provider
    model_slug = model_entry.get('slug') or slugify_model_name(model_name)
    parallel_env_concurrency = os.environ.get('WF_STEP6_CONCURRENCY') or os.environ.get('LLM_CONCURRENCY')
    parallel_env_models = os.environ.get('WF_STEP6_PARALLEL_MODELS') or os.environ.get('LLM_PARALLEL_MODELS')
    parallel_env_max = os.environ.get('WF_STEP6_CONCURRENCY_MAX') or os.environ.get('LLM_CONCURRENCY_MAX')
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

    base_out_root = os.path.abspath(env_out_base or default_out_base)
    base_out_name = os.path.basename(base_out_root)
    if base_out_name != model_slug:
        data_out_base = os.path.join(base_out_root, model_slug)
    else:
        data_out_base = base_out_root
    os.makedirs(data_out_base, exist_ok=True)
    # Step6 単体実行時でも LLMClient がモデル別ディレクトリ配下にログを出力できるようにする
    os.environ['WF_OUT_BASE'] = data_out_base
    reasoning_cfg = model_entry.get('reasoning') or {}
    env_reasoning_raw = os.environ.get('WF_REASONING_EFFORTS')
    env_reasoning_override: Any = None
    if env_reasoning_raw:
        env_reasoning_override = [part.strip().lower() for part in env_reasoning_raw.split(',') if part.strip()]
    elif os.environ.get('LLM_REASONING_EFFORT'):
        env_reasoning_override = os.environ.get('LLM_REASONING_EFFORT').strip().lower()
    env_reasoning_enabled = os.environ.get('LLM_REASONING_ENABLED')

    efforts = _normalize_reasoning_efforts(reasoning_cfg.get('effort'), env_reasoning_override)
    env_forced_effort = False
    if isinstance(env_reasoning_override, str):
        env_forced_effort = True
    elif isinstance(env_reasoning_override, list):
        env_forced_effort = (len(env_reasoning_override) == 1)
    resolved_enabled = _resolve_enabled_value(reasoning_cfg.get('enabled'), env_reasoning_enabled)
    disable_reasoning_patterns = [str(x).strip() for x in _as_sequence(reasoning_cfg.get('disable_for')) if str(x).strip()]
    allow_reasoning_patterns = [str(x).strip() for x in _as_sequence(reasoning_cfg.get('allowed_for')) if str(x).strip()]
    classification = load_classification(cfg.get('search') or {})

    multi_mode = (len(efforts) > 1) and not env_forced_effort
    primary_effort = efforts[0]
    maintain_canonical_outputs = not multi_mode
    canonical_json_dir: Optional[str] = None
    if maintain_canonical_outputs:
        canonical_json_dir = os.path.join(data_out_base, 'json')
        os.makedirs(canonical_json_dir, exist_ok=True)
    base_log_dir = os.path.join(data_out_base, 'logs')
    os.makedirs(base_log_dir, exist_ok=True)
    global_metrics_path = os.path.join(base_log_dir, 'step6_reasoning_metrics.tsv')
    metrics_header = "Accession\tEffort\tStatus\tElapsedSeconds\tInputTokens\tOutputTokens\tReasoningTokens\tTotalTokens\tResponseID\n"
    vote_summary_path = os.path.join(base_log_dir, 'step6_vote_summary.tsv')
    vote_summary_header = "Accession\tEffort\tRequestedRuns\tCompletedRuns\tFlagsJSON\n"
    if multi_mode:
        print(f"[INFO] Step6 classify (model={model_name}, slug={model_slug}) will run for efforts: {', '.join(efforts)} (base={data_out_base})")
    else:
        print(f"[INFO] Step6 classify requested reasoning effort '{efforts[0]}' (model={model_name}, slug={model_slug}, base={data_out_base})")
    print(f"[INFO] Step6 vote mode='{vote_mode}' with {vote_runs} run(s) per project")
    if parallel_auto_models:
        if models_source in ("lms_ps", "v1_models"):
            print(f"[INFO] Step6 auto-detected parallel models via {models_source}: {','.join(parallel_models)}")
        else:
            print(f"[WARN] Step6 auto-detect parallel models failed; fallback to '{parallel_models[0]}'")
    if parallel_auto_concurrency:
        print(f"[INFO] Step6 auto concurrency resolved to {parallel_concurrency}")
    if parallel_concurrency > len(parallel_models):
        print(f"[INFO] Step6 concurrency capped to model count {len(parallel_models)}")
    if parallel_enabled:
        active_models = parallel_models[:parallel_worker_count]
        print(f"[INFO] Step6 parallel enabled: workers={parallel_worker_count}, models={','.join(active_models)}")
    elif len(parallel_models) > 1:
        print(f"[INFO] Step6 parallel models specified but workers=1; using '{parallel_models[0]}' only")
    elif parallel_concurrency > 1:
        print("[INFO] Step6 parallel disabled: only one model available")

    final_model_name: Optional[str] = None
    final_model_slug: Optional[str] = None
    active_efforts: List[str] = []
    target_ids = _load_id_set(args.ids, args.ids_file)
    if target_ids is not None:
        print(f"[INFO] Filtering to {len(target_ids)} accession(s) specified via --ids/--ids-file")

    def run_single_effort(effort: str, planned_out_base: str) -> bool:
        nonlocal final_model_name, final_model_slug
        prompt_cfg = get_prompts("step6")
        if not prompt_cfg.get("template", "").strip():
            raise SystemExit("step6 prompt template not configured")
        if not prompt_cfg.get("system", "").strip():
            raise SystemExit("step6 system prompt not configured")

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
                reasoning_effort=effort,
                reasoning_enabled=resolved_enabled,
                classification=classification,
                disable_reasoning_patterns=disable_reasoning_patterns,
                allow_reasoning_patterns=allow_reasoning_patterns,
                provider=model_entry.get('provider', 'local'),
                api_key_env=model_entry.get('api_key_env'),
                organization=model_entry.get('organization'),
                project=model_entry.get('project'),
            )

        base_model_id = parallel_models[0] if parallel_models else model_name
        base_client = _build_client(base_model_id)

        effective_model_name = getattr(base_client, 'effective_model', model_name)
        effective_model_slug = slugify_model_name(effective_model_name)
        if final_model_name is None:
            final_model_name = effective_model_name
        if final_model_slug is None:
            final_model_slug = effective_model_slug
        if effective_model_name != model_name:
            print(f"[INFO] Step6 detected effective model '{effective_model_name}' (configured='{model_name}')")

        reasoning_active = bool(base_client.reasoning_enabled and base_client.reasoning_effort)
        effort_label = effort if reasoning_active else 'null'
        if reasoning_active:
            target_base = planned_out_base
        else:
            target_base = data_out_base

        os.makedirs(target_base, exist_ok=True)
        out_json_dir = os.path.join(target_base, 'json')
        os.makedirs(out_json_dir, exist_ok=True)

        log_dir = os.path.join(target_base, 'logs')
        os.makedirs(log_dir, exist_ok=True)
        err_log_path = os.path.join(log_dir, 'step6_errors.log')
        failed_ids_path = os.path.join(log_dir, 'step6_failed_ids.txt')
        restart_log_path = os.path.join(log_dir, 'step6_restart.log')
        params_log = os.path.join(log_dir, 'step6_llm_params.jsonl')
        effort_metrics_path = os.path.join(log_dir, 'step6_reasoning_metrics.tsv')
        existing_failed_ids = set()
        try:
            if os.path.exists(failed_ids_path):
                with open(failed_ids_path, 'r', encoding='utf-8') as ff:
                    for line in ff:
                        s = line.strip()
                        if s:
                            existing_failed_ids.add(s)
        except Exception:
            pass

        succeeded_ids = set()
        missing_target_ids = set()

        auto_restart = (os.environ.get('LLM_AUTO_RESTART', '1') != '0')
        restart_min_interval = int(os.environ.get('LLM_RESTART_MIN_INTERVAL_SEC', '600') or 600)
        last_restart_ts = 0.0
        has_lms = bool(shutil.which('lms'))

        # Append JSONL log only when parameters changed since last run
        try:
            params_now = {
                'ts': int(time.time()),
                'base_url': base_client.base_url,
                'model': getattr(base_client, 'effective_model', base_client.model),
                'temperature': base_client.temperature,
                'max_tokens': base_client.max_tokens,
                'reasoning': {'enabled': base_client.reasoning_enabled, 'effort': base_client.reasoning_effort},
            }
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

        resume_cfg = bool((cfg.get('run') or {}).get('resume_llm', True))

        yaml_dir_candidates = []
        yaml_dir_local = os.path.join(target_base, 'yaml_integrate')
        yaml_dir_candidates.append(yaml_dir_local)

        shared_base = os.environ.get('WF_SHARED_BASE')
        if not shared_base:
            shared_candidate = os.path.join(data_out_base, 'shared')
            if os.path.isdir(shared_candidate):
                shared_base = shared_candidate
        if shared_base:
            yaml_dir_candidates.append(os.path.join(shared_base, 'yaml_integrate'))

        yaml_dir_candidates.append(os.path.join(data_out_base, 'yaml_integrate'))
        yaml_dir_candidates.append(os.path.join(data_out_base, 'shared', 'yaml_integrate'))
        parent_shared_dir = os.path.join(os.path.dirname(data_out_base), 'shared', 'yaml_integrate')
        yaml_dir_candidates.append(parent_shared_dir)

        search_yaml_dir = None
        for candidate in yaml_dir_candidates:
            if candidate and os.path.isdir(candidate):
                search_yaml_dir = candidate
                break

        if not search_yaml_dir:
            search_yaml_dir = yaml_dir_candidates[0]

        yaml_paths = sorted(glob.glob(os.path.join(search_yaml_dir, '*.yaml'))) if search_yaml_dir else []
        if not yaml_paths:
            print(f"[WARN] No YAML files found for model '{model_name}' (effort={effort_label}); skipping Step6.")
            active_efforts.append(effort if reasoning_active else 'default')
            return reasoning_active

        if reasoning_active:
            print(f"[INFO] Step6 effort='{effort_label}' writing outputs under {target_base}")
        else:
            print(f"[INFO] Step6 reasoning disabled (effort='{effort_label}') writing outputs under {target_base}")

        io_lock = threading.Lock()
        restart_lock = threading.Lock()

        def append_metrics(acc: str, status: str, elapsed: Optional[float], usage: Optional[Dict[str, Any]], response_id: Optional[str], reasoning_active_flag: bool):
            input_tokens = ""
            output_tokens = ""
            total_tokens = ""
            reasoning_tokens = ""
            effort_label = effort if reasoning_active_flag else 'null'
            if isinstance(usage, dict):
                val = usage.get('input_tokens')
                if val is not None:
                    input_tokens = str(val)
                val = usage.get('output_tokens')
                if val is not None:
                    output_tokens = str(val)
                val = usage.get('total_tokens')
                if val is not None:
                    total_tokens = str(val)
                details = usage.get('output_tokens_details')
                if isinstance(details, dict):
                    val = details.get('reasoning_tokens')
                    if val is not None:
                        reasoning_tokens = str(val)
            elapsed_str = f"{elapsed:.3f}" if isinstance(elapsed, (float, int)) else ""
            resp_id = response_id or ""
            line = "\t".join([acc, effort_label, status, elapsed_str, input_tokens, output_tokens, reasoning_tokens, total_tokens, resp_id])

            def _write(path: str):
                new_file = not os.path.exists(path)
                with open(path, 'a', encoding='utf-8') as fh:
                    if new_file:
                        fh.write(metrics_header)
                    fh.write(line + "\n")

            with io_lock:
                _write(global_metrics_path)
                if os.path.abspath(effort_metrics_path) != os.path.abspath(global_metrics_path):
                    _write(effort_metrics_path)

        def append_vote_summary(acc: str, effort_label: str, summary: Optional[Dict[str, Any]]):
            if not summary:
                return
            flags_json = json.dumps(summary.get('flags', {}), ensure_ascii=False, sort_keys=True)
            line = "\t".join([
                acc,
                effort_label,
                str(summary.get('requested_runs', '')),
                str(summary.get('counted_runs', '')),
                flags_json,
            ])

            def _write(path: str):
                new_file = not os.path.exists(path)
                with open(path, 'a', encoding='utf-8') as fh:
                    if new_file:
                        fh.write(vote_summary_header)
                    fh.write(line + "\n")

            with io_lock:
                _write(vote_summary_path)

        runs_base_dir = os.path.join(target_base, 'json_runs')
        os.makedirs(runs_base_dir, exist_ok=True)

        project_states: List[Dict[str, Any]] = []
        seen_accs = set()

        for ypath in yaml_paths:
            d = load_yaml(ypath)
            proj = d.get('project', {}) or {}
            samples = d.get('samples', []) or []
            acc = proj.get('project_id', '') or os.path.basename(ypath).replace('.yaml', '')
            name = proj.get('study_title', '') or acc
            title = name
            desc_prefix = ''

            if target_ids is not None and acc not in target_ids:
                continue

            out_path = os.path.join(out_json_dir, f"{acc}.json")
            if os.path.exists(out_path) and not args.__dict__.get('force', False) and resume_cfg:
                seen_accs.add(acc)
                succeeded_ids.add(acc)
                continue

            run_dir = os.path.join(runs_base_dir, acc)
            if os.path.isdir(run_dir):
                shutil.rmtree(run_dir)
            os.makedirs(run_dir, exist_ok=True)

            seen_accs.add(acc)
            project_states.append({
                'acc': acc,
                'project_block': proj,
                'samples_block': samples,
                'name': name,
                'title': title,
                'desc_prefix': desc_prefix,
                'out_path': out_path,
                'run_dir': run_dir,
                'payloads': [],
                'failure_logged': False,
                'attempts': 0,
            })

        if target_ids is not None:
            missing = sorted(target_ids - seen_accs)
            if missing:
                missing_target_ids.update(missing)
                print(f"[WARN] Step6 filter: the following IDs were not found in YAMLs: {', '.join(missing)}")

        def _attempt_project(state: Dict[str, Any], client_obj: LLMClient):
            t0 = time.time()
            try:
                res_local = client_obj.analyze_project(
                    accession=state['acc'],
                    project_block=state['project_block'],
                    samples_block=state['samples_block'],
                    name=state['name'],
                    title=state['title'],
                    desc_prefix=state['desc_prefix'],
                    system_prompt=prompt_cfg.get("system"),
                    prompt_template=prompt_cfg.get("template"),
                )
                elapsed_local = time.time() - t0
                usage_local = client_obj.last_usage
                response_id_local = client_obj.last_response_id
                return True, res_local, elapsed_local, usage_local, response_id_local, None
            except Exception as exc:
                elapsed_local = time.time() - t0
                usage_local = client_obj.last_usage
                response_id_local = client_obj.last_response_id
                return False, None, elapsed_local, usage_local, response_id_local, exc

        def _record_failure(state: Dict[str, Any], run_number: int, msg: str, elapsed: Optional[float], usage: Optional[Dict[str, Any]], response_id: Optional[str]):
            append_metrics(state['acc'], 'error', elapsed, usage, response_id, reasoning_active)
            with io_lock:
                try:
                    with open(err_log_path, 'a', encoding='utf-8') as ef:
                        ef.write(f"{state['acc']}\trun={run_number}\t{msg}\n")
                except Exception:
                    pass
            state['failure_logged'] = True
            print(f"[ERROR] step6 classify run {run_number}/{vote_runs} failed for {state['acc']} (effort={effort_label}): {msg}", file=sys.stderr)

        def _handle_success(state: Dict[str, Any], run_number: int, payload: Dict[str, Any], elapsed: float, usage: Optional[Dict[str, Any]], response_id: Optional[str]):
            run_path = os.path.join(state['run_dir'], f"run_{run_number:02d}.json")
            with open(run_path, 'w', encoding='utf-8') as rf:
                json.dump(payload, rf, ensure_ascii=False, indent=2)
            state['payloads'].append(payload)
            append_metrics(state['acc'], 'success', elapsed, usage, response_id, reasoning_active)
            print(f"[INFO] Step6 run {run_number}/{vote_runs} succeeded for {state['acc']} (effort={effort_label})")
            time.sleep(0.2)

        def _execute_run(state: Dict[str, Any], client_obj: LLMClient):
            nonlocal last_restart_ts
            if state['attempts'] >= vote_runs:
                return
            run_number = state['attempts'] + 1
            success, res, elapsed, usage, response_id, err = _attempt_project(state, client_obj)
            if success:
                _handle_success(state, run_number, res, elapsed, usage, response_id)
                state['attempts'] += 1
                return

            msg = str(err)
            now = time.time()
            if auto_restart and has_lms and _is_metal_http400_error(msg):
                with restart_lock:
                    now = time.time()
                    if (now - last_restart_ts) >= restart_min_interval:
                        port = int(os.environ.get('PORT', '1234') or 1234)
                        gpu = os.environ.get('GPU', 'auto')
                        ctxlen = int(os.environ.get('CTXLEN', '4096') or 4096)
                        if _restart_lmstudio_same_model(port=port, gpu=gpu, ctxlen=ctxlen, log_path=restart_log_path):
                            last_restart_ts = now
                            success2, res2, elapsed2, usage2, response_id2, err2 = _attempt_project(state, client_obj)
                            if success2:
                                _handle_success(state, run_number, res2, elapsed2, usage2, response_id2)
                                state['attempts'] += 1
                                return
                            msg = str(err2)
                            elapsed = elapsed2
                            usage = usage2
                            response_id = response_id2
            elif auto_restart and not has_lms and _is_metal_http400_error(msg):
                with io_lock:
                    try:
                        with open(restart_log_path, 'a', encoding='utf-8') as lf:
                            lf.write('[restart] lms not found; skip auto-restart.\n')
                    except Exception:
                        pass

            _record_failure(state, run_number, msg, elapsed, usage, response_id)
            state['attempts'] += 1

        if project_states:
            if parallel_enabled:
                if vote_mode == 'interleave':
                    print("[WARN] Step6 parallel mode uses per-project sequential runs; vote_mode='interleave' is not honored.")
                active_models = (parallel_models or [model_name])[:parallel_worker_count]
                task_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue()
                for state in project_states:
                    task_queue.put(state)

                def _worker(model_id: str):
                    client_obj = _build_client(model_id)
                    while True:
                        try:
                            state = task_queue.get_nowait()
                        except queue.Empty:
                            return
                        try:
                            while state['attempts'] < vote_runs:
                                _execute_run(state, client_obj)
                        finally:
                            task_queue.task_done()

                with ThreadPoolExecutor(max_workers=parallel_worker_count) as executor:
                    futures = [executor.submit(_worker, model_id) for model_id in active_models]
                    for future in as_completed(futures):
                        future.result()
            else:
                client_obj = base_client
                if vote_mode == 'interleave':
                    while True:
                        pending = [state for state in project_states if state['attempts'] < vote_runs]
                        if not pending:
                            break
                        for state in pending:
                            _execute_run(state, client_obj)
                else:
                    for state in project_states:
                        while state['attempts'] < vote_runs:
                            _execute_run(state, client_obj)

        failed_accs = []
        for state in project_states:
            if not state['payloads']:
                failed_accs.append(state['acc'])
                if not state['failure_logged']:
                    print(f"[ERROR] Step6 failed for {state['acc']} (effort={effort_label}); no successful runs recorded.", file=sys.stderr)
                continue
            succeeded_ids.add(state['acc'])

            final_payload, summary = aggregate_votes(
                accession=state['acc'],
                payloads=state['payloads'],
                classification=classification,
                requested_runs=vote_runs,
            )
            meta = final_payload.get('meta')
            if not isinstance(meta, dict):
                meta = {}
            meta['vote_summary'] = summary
            final_payload['meta'] = meta

            with open(state['out_path'], 'w', encoding='utf-8') as wf:
                json.dump(final_payload, wf, ensure_ascii=False, indent=2)
            if canonical_json_dir and (effort == primary_effort or not reasoning_active):
                canonical_path = os.path.join(canonical_json_dir, f"{state['acc']}.json")
                if os.path.abspath(state['out_path']) != os.path.abspath(canonical_path):
                    try:
                        shutil.copy2(state['out_path'], canonical_path)
                    except Exception:
                        pass

            append_vote_summary(state['acc'], effort_label, summary)
            print(f"wrote: {state['out_path']} (runs={len(state['payloads'])}/{vote_runs})")

        # Update failed_ids file to reflect current run (deduplicated; empty when no failures)
        failure_ids = set(failed_accs) | set(missing_target_ids)
        new_failed_ids = (existing_failed_ids - succeeded_ids) | failure_ids
        try:
            with open(failed_ids_path, 'w', encoding='utf-8') as ff:
                for acc in sorted(new_failed_ids):
                    ff.write(f"{acc}\n")
        except Exception:
            pass

        active_efforts.append(effort if reasoning_active else 'default')
        return reasoning_active

    for effort in efforts:
        effort_out_base = os.path.join(data_out_base, f"reasoning_{effort}")
        reasoning_active = run_single_effort(effort, effort_out_base)
        if not reasoning_active:
            break

    final_name = final_model_name or model_name
    final_slug = final_model_slug or model_slug
    active_efforts = active_efforts or efforts[:1]
    if not any(eff == 'default' for eff in active_efforts):
        active_efforts = [eff for eff in active_efforts if eff in efforts] or efforts[:1]

    if any(eff == 'default' for eff in active_efforts):
        if canonical_json_dir is None:
            canonical_json_dir = os.path.join(data_out_base, 'json')
        maintain_canonical_outputs = True

    model_info = {
        "configured_name": model_name,
        "configured_slug": model_slug,
        "effective_name": final_name,
        "effective_slug": final_slug,
        "active_efforts": active_efforts,
        "primary_effort": active_efforts[0] if active_efforts else primary_effort,
        "has_canonical_outputs": maintain_canonical_outputs and canonical_json_dir is not None,
        "parallel": {
            "enabled": parallel_enabled,
            "concurrency": parallel_concurrency,
            "worker_count": parallel_worker_count,
            "models": parallel_models,
            "models_source": models_source,
        },
    }
    try:
        info_path = os.path.join(base_log_dir, 'model_info.json')
        with open(info_path, 'w', encoding='utf-8') as mf:
            json.dump(model_info, mf, ensure_ascii=False, indent=2)
        print(f"[INFO] Step6 stored model info at {info_path}")
    except Exception as e:
        print(f"[WARN] Failed to write model info: {e}")

    def _convert_json_to_tsv(base_path: str, efforts_list: List[str], include_canonical: bool) -> None:
        canonical_json = os.path.join(base_path, 'json')
        canonical_tsv = os.path.join(base_path, 'tsv')
        if include_canonical:
            if os.path.isdir(canonical_json):
                try:
                    os.makedirs(canonical_tsv, exist_ok=True)
                    convert(canonical_json, os.path.join(canonical_tsv, 'bioproject_analysis_results_all.tsv'), classification=classification)
                    print(f"[INFO] Step6 TSV conversion wrote {canonical_tsv}/bioproject_analysis_results_all.tsv")
                except SystemExit:
                    print(f"[WARN] Step6 TSV conversion skipped; no JSON in {canonical_json}")
            else:
                print(f"[WARN] Step6 TSV conversion missing canonical JSON dir: {canonical_json}")
        elif os.path.isdir(canonical_json):
            # remove stale canonical directory when multi-effort outputs are active
            try:
                shutil.rmtree(canonical_json)
                print(f"[INFO] Step6 removed canonical JSON directory: {canonical_json}")
            except Exception as exc:
                print(f"[WARN] Step6 failed to remove canonical JSON directory {canonical_json}: {exc}")
        if not include_canonical and os.path.isdir(canonical_tsv):
            try:
                shutil.rmtree(canonical_tsv)
                print(f"[INFO] Step6 removed canonical TSV directory: {canonical_tsv}")
            except Exception as exc:
                print(f"[WARN] Step6 failed to remove canonical TSV directory {canonical_tsv}: {exc}")

        for eff in efforts_list:
            if eff == 'default':
                effort_base = base_path
            else:
                effort_base = os.path.join(base_path, f"reasoning_{eff}")
            if not os.path.isdir(effort_base):
                print(f"[WARN] Step6 TSV conversion skipping absent effort dir: {effort_base}")
                continue
            json_dir = os.path.join(effort_base, 'json')
            if not os.path.isdir(json_dir):
                print(f"[WARN] Step6 TSV conversion skipping effort={eff}; json dir missing: {json_dir}")
                continue
            tsv_dir = os.path.join(effort_base, 'tsv')
            os.makedirs(tsv_dir, exist_ok=True)
            try:
                convert(json_dir, os.path.join(tsv_dir, 'bioproject_analysis_results_all.tsv'), classification=classification)
                print(f"[INFO] Step6 TSV conversion wrote {tsv_dir}/bioproject_analysis_results_all.tsv (effort={eff})")
            except SystemExit:
                print(f"[WARN] Step6 TSV conversion skipped effort={eff}; no JSON in {json_dir}")

    _convert_json_to_tsv(data_out_base, active_efforts, maintain_canonical_outputs and canonical_json_dir is not None)

    orchestrated_run = os.environ.get('WF_RUN_ALL') == '1'
    if final_slug != model_slug and not orchestrated_run:
        parent_dir = os.path.dirname(data_out_base) or ROOT
        target_base = os.path.join(parent_dir, final_slug)
        if os.path.abspath(target_base) != os.path.abspath(data_out_base):
            if os.path.exists(target_base):
                print(f"[WARN] Step6 rename skipped; target directory already exists: {target_base}")
            else:
                try:
                    shutil.move(data_out_base, target_base)
                    os.environ['WF_OUT_BASE'] = target_base
                    print(f"[INFO] Step6 renamed output directory to {target_base}")
                except Exception as ex:
                    print(f"[WARN] Step6 failed to rename output directory: {ex}")


if __name__ == '__main__':
    main()
