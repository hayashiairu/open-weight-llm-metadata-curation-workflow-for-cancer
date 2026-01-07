#!/usr/bin/env python3
import os
import sys
import subprocess
import yaml
import time
import argparse
import json
import shutil
from typing import List, Dict

try:
    from dotenv import load_dotenv
except Exception:
    load_dotenv = None

from modules.search_query_builder import build_queries, format_preview, write_query_files
from modules.llm.model_config import load_model_entries, slugify_model_name

BASE = os.path.dirname(os.path.abspath(__file__))

ALLOWED_REASONING_EFFORTS = {'low', 'medium', 'high'}


def _normalize_reasoning_efforts(value, override=None) -> List[str]:
    """Return sanitized reasoning effort list (lowercase) or raise if invalid."""
    src = override if override is not None else value
    efforts: List[str] = []
    if isinstance(src, (list, tuple)):
        items = list(src)
    elif isinstance(src, str):
        if ',' in src:
            items = src.split(',')
        else:
            items = [src]
    elif src is None:
        items = ['medium']
    else:
        items = [str(src)]
    for item in items:
        if item is None:
            continue
        if isinstance(item, str):
            sanitized = item.strip().lower()
        else:
            sanitized = str(item).strip().lower()
        if not sanitized:
            continue
        efforts.append(sanitized)
    if not efforts:
        efforts.append('medium')
    invalid = [e for e in efforts if e not in ALLOWED_REASONING_EFFORTS]
    if invalid:
        raise SystemExit(f"Invalid llm.reasoning.effort value(s): {invalid}. Allowed: {sorted(ALLOWED_REASONING_EFFORTS)}")
    # keep original order but drop duplicates
    seen = set()
    unique: List[str] = []
    for e in efforts:
        if e not in seen:
            seen.add(e)
            unique.append(e)
    return unique

def run(cmd: list, cwd: str = None, env: dict = None, dry_run: bool = False):
    print("+", " ".join(cmd))
    if dry_run:
        return
    subprocess.check_call(cmd, cwd=cwd or BASE, env=env)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true', help='Only print planned commands without executing')
    parser.add_argument('--limit-projects', type=int, default=0, help='Limit number of projects for Step2 retrieve (0=all)')
    parser.add_argument('--preview-queries', action='store_true', help='Generate search queries and print them, but skip workflow execution')
    parser.add_argument('--step6-model', help='Override model used for Step6 classify (name from config.yaml llm.models)')
    parser.add_argument('--step8-model', help='Override model used for Step8 markdown generation (name from config.yaml llm.models)')
    args = parser.parse_args()

    dotenv_path = os.path.join(BASE, '.env')
    if os.path.exists(dotenv_path):
        if load_dotenv is None:
            print('[WARN] .env found but python-dotenv is not installed; skipping .env load')
        else:
            load_dotenv(dotenv_path, override=False)
    with open(os.path.join(BASE, 'config.yaml'), 'r') as f:
        cfg = yaml.safe_load(f)

    search_cfg = (cfg.get('search') or {})
    bioproject_term, gse_term = build_queries(search_cfg)

    llm_cfg = (cfg.get('llm') or {})
    model_entries = load_model_entries(llm_cfg)
    multi_models = len(model_entries) > 1

    # モデル名で参照しやすいようにマップ化
    name_to_entry = {entry.get('name'): entry for entry in model_entries if entry.get('name')}

    def _pick_model(name: str):
        entry = name_to_entry.get(name)
        if not entry:
            raise SystemExit(f"Model '{name}' not found in config.yaml llm.models")
        return entry

    def _is_local(entry: dict) -> bool:
        return (entry.get('provider') or '').strip().lower() == 'local'

    local_entries = [e for e in model_entries if _is_local(e)]

    step6_models = list(local_entries)
    if args.step6_model:
        step6_models = [_pick_model(args.step6_model)]
    if not step6_models:
        raise SystemExit("No local models found. Please set --step6-model explicitly.")

    step8_models = list(step6_models)
    if args.step8_model:
        step8_models = [_pick_model(args.step8_model)]

    if args.preview_queries:
        print(format_preview(bioproject_term, gse_term))
        print(f"[INFO] Models scheduled for Step6/Step8:")
        for entry in step6_models:
            if _is_local(entry):
                r_cfg = entry.get('reasoning') or {}
                efforts = _normalize_reasoning_efforts(r_cfg.get('effort'))
                print(f"  - Step6: {entry.get('name')} (slug={entry.get('slug')}, efforts={', '.join(efforts)})")
            else:
                print(f"  - Step6: {entry.get('name')} (slug={entry.get('slug')})")
        for entry in step8_models:
            if entry in step6_models:
                continue
            if _is_local(entry):
                r_cfg = entry.get('reasoning') or {}
                efforts = _normalize_reasoning_efforts(r_cfg.get('effort'))
                print(f"  - Step8: {entry.get('name')} (slug={entry.get('slug')}, efforts={', '.join(efforts)})")
            else:
                print(f"  - Step8: {entry.get('name')} (slug={entry.get('slug')})")
        return

    # Non-local confirmation (only when actual execution)
    nonlocal_step6 = [e for e in step6_models if not _is_local(e)]
    nonlocal_step8 = [e for e in step8_models if not _is_local(e)]
    if (nonlocal_step6 or nonlocal_step8) and not args.dry_run:
        print("[WARN] Non-local model(s) requested for execution.")
        if nonlocal_step6:
            print("  Step6:", ", ".join(e.get('name') for e in nonlocal_step6))
        if nonlocal_step8:
            print("  Step8:", ", ".join(e.get('name') for e in nonlocal_step8))
        ans = input("Proceed with non-local models? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            raise SystemExit("Aborted by user (non-local model execution not confirmed).")

    # Prepare timestamped output base (shared for all efforts; Step6+ handles per-effort subdirectories)
    ts = time.strftime('%Y%m%d_%H%M%S')
    base_out_dir = os.path.join(BASE, 'out', ts)
    os.makedirs(base_out_dir, exist_ok=True)
    shared_out_base = os.path.join(base_out_dir, 'shared')
    os.makedirs(shared_out_base, exist_ok=True)

    base_env = os.environ.copy()
    shared_env = base_env.copy()
    shared_env['WF_OUT_BASE'] = shared_out_base
    shared_env['WF_SHARED_BASE'] = shared_out_base
    if bioproject_term:
        shared_env['WF_BIOPROJECT_TERM'] = bioproject_term
        shared_env['BIOPROJECT_TERM'] = bioproject_term
    if gse_term:
        shared_env['WF_GSE_TERM'] = gse_term
        shared_env['GSE_TERM'] = gse_term
    if args.limit_projects and args.limit_projects > 0:
        shared_env['WF_LIMIT_PROJECTS'] = str(int(args.limit_projects))
        print(f"[INFO] Limiting Step2 retrieve to first {args.limit_projects} projects")

    print(f"[INFO] Using base output directory: {base_out_dir}")
    if multi_models:
        print(f"[INFO] Shared pre-processing output base: {shared_out_base}")

    queries_dir = os.path.join(shared_out_base, 'queries')
    if bioproject_term or gse_term:
        write_query_files(queries_dir, bioproject_term, gse_term)
        print(f"[INFO] Wrote generated search queries to {queries_dir}")

    # Step1: strict query (compact TSV)
    run([sys.executable, 'steps/step1_run_strict_query.py'], env=shared_env, dry_run=args.dry_run)

    # Step1a: probe GSE and map to BioProject (writes logs/*.tsv)
    try:
        run([sys.executable, 'steps/step1a_probe_gse.py'], env=shared_env, dry_run=args.dry_run)
    except subprocess.CalledProcessError:
        print('[WARN] step1a_probe_gse failed; continuing without GSE supplement')

    # Step1b: merge IDs from strict + GSE into strict/ids_merged.txt
    try:
        run([sys.executable, 'steps/step1b_merge_ids_from_gse.py'], env=shared_env, dry_run=args.dry_run)
    except subprocess.CalledProcessError:
        print('[WARN] step1b_merge_ids_from_gse failed; Step2 will fallback to strict/compact.tsv')

    # Step2: ENA/SRA retrieve (prefers strict/ids_merged.txt if present)
    run([sys.executable, 'steps/step2_retrieve.py'], env=shared_env, dry_run=args.dry_run)

    # Step3: summarize (optional, will not fail if missing)
    try:
        run([sys.executable, 'steps/step3_summarize.py'], env=shared_env, dry_run=args.dry_run)
    except subprocess.CalledProcessError:
        print("[WARN] step3 failed (optional)")

    # Step4: TSV -> YAML
    run([sys.executable, 'steps/step4_tsv_to_yaml.py'], env=shared_env, dry_run=args.dry_run)

    # Step5: Integrate YAML with strict metadata
    run([sys.executable, 'steps/step5_integrate_yaml_with_strict.py'], env=shared_env, dry_run=args.dry_run)

    # Step6 実行対象（重複なし保持）
    seen_names = set()
    step6_list: List[dict] = []
    for e in step6_models:
        name = e.get('name')
        if name in seen_names:
            continue
        seen_names.add(name)
        step6_list.append(e)

    # Step8 以降の実行対象（重複なし保持）
    seen_names_8 = set()
    step8_list: List[dict] = []
    for e in step8_models:
        name = e.get('name')
        if name in seen_names_8:
            continue
        seen_names_8.add(name)
        step8_list.append(e)

    # ループは Step6 対象のユニオンで回す（Step6有無・Step8有無で分岐）
    union_entries: List[dict] = []
    seen_union = set()
    for e in step6_list + step8_list:
        name = e.get('name')
        if name in seen_union:
            continue
        seen_union.add(name)
        union_entries.append(e)

    # Step8-only 実行時のソース Step6 を決定
    step8_only = [e for e in step8_list if e not in step6_list]
    step6_source = None
    if step8_only:
        if len(step6_list) == 1:
            step6_source = step6_list[0]
        else:
            raise SystemExit("Step8-only model specified. Please set a single --step6-model as the source.")

    def _resolve_primary_json_dir(out_base: str) -> str:
        info_path = os.path.join(out_base, 'logs', 'model_info.json')
        if os.path.exists(info_path):
            try:
                with open(info_path, 'r', encoding='utf-8') as f:
                    info = json.load(f) or {}
                if info.get('has_canonical_outputs'):
                    cand = os.path.join(out_base, 'json')
                    if os.path.isdir(cand):
                        return cand
                primary_effort = info.get('primary_effort')
                if primary_effort and primary_effort != 'default':
                    cand = os.path.join(out_base, f"reasoning_{primary_effort}", 'json')
                    if os.path.isdir(cand):
                        return cand
                for eff in info.get('active_efforts') or []:
                    if eff and eff != 'default':
                        cand = os.path.join(out_base, f"reasoning_{eff}", 'json')
                        if os.path.isdir(cand):
                            return cand
            except Exception:
                pass
        fallback = os.path.join(out_base, 'json')
        return fallback

    def _copy_json_dir(src_dir: str, dst_dir: str) -> int:
        if not os.path.isdir(src_dir):
            return 0
        os.makedirs(dst_dir, exist_ok=True)
        copied = 0
        for fn in os.listdir(src_dir):
            if not fn.endswith('.json'):
                continue
            src = os.path.join(src_dir, fn)
            dst = os.path.join(dst_dir, fn)
            try:
                shutil.copy2(src, dst)
                copied += 1
            except Exception:
                pass
        return copied

    model_out_paths: Dict[str, str] = {}

    for entry in union_entries:
        model_name = entry.get('name')
        model_slug = entry.get('slug') or slugify_model_name(model_name)
        reasoning_cfg = entry.get('reasoning') or {}
        efforts = _normalize_reasoning_efforts(reasoning_cfg.get('effort'))
        model_out_base = os.path.join(base_out_dir, model_slug)
        os.makedirs(model_out_base, exist_ok=True)

        env_model = base_env.copy()
        env_model['WF_OUT_BASE'] = model_out_base
        env_model['WF_SHARED_BASE'] = shared_out_base
        env_model['WF_MODEL_NAME'] = model_name
        env_model['WF_MODEL_SLUG'] = model_slug
        env_model['WF_REASONING_EFFORTS'] = ",".join(efforts)
        env_model['LLM_MODEL'] = model_name
        env_model['WF_RUN_ALL'] = '1'
        if entry.get('base_url'):
            env_model['LLM_BASE_URL'] = entry.get('base_url')
        if entry.get('temperature') is not None:
            env_model['LLM_TEMPERATURE'] = str(entry.get('temperature'))
        if entry.get('max_tokens') is not None:
            env_model['LLM_MAX_TOKENS'] = str(entry.get('max_tokens'))
        if reasoning_cfg.get('enabled') is not None:
            env_model['LLM_REASONING_ENABLED'] = '1' if bool(reasoning_cfg.get('enabled')) else '0'
        if bioproject_term:
            env_model['WF_BIOPROJECT_TERM'] = bioproject_term
            env_model['BIOPROJECT_TERM'] = bioproject_term
        if gse_term:
            env_model['WF_GSE_TERM'] = gse_term
            env_model['GSE_TERM'] = gse_term
        if args.limit_projects and args.limit_projects > 0:
            env_model['WF_LIMIT_PROJECTS'] = str(int(args.limit_projects))

        do_step6 = entry in step6_list
        do_step8 = entry in step8_list

        if do_step6:
            print(f"[INFO] === Executing Step6 classify for model '{model_name}' (slug={model_slug}) ===")
            run([sys.executable, 'steps/step6_classify.py'], env=env_model, dry_run=args.dry_run)

        info_path = os.path.join(model_out_base, 'logs', 'model_info.json')
        effective_name = model_name
        effective_slug = model_slug
        if os.path.exists(info_path):
            try:
                with open(info_path, 'r', encoding='utf-8') as inf:
                    info = json.load(inf) or {}
                effective_name = info.get('effective_name', effective_name)
                effective_slug = info.get('effective_slug', effective_slug)
            except Exception as e:
                print(f"[WARN] Failed to read model info {info_path}: {e}")

        if effective_slug != model_slug:
            new_out_base = os.path.join(base_out_dir, effective_slug)
            if os.path.exists(new_out_base):
                print(f"[WARN] Target directory {new_out_base} already exists; keeping original path {model_out_base}")
            else:
                try:
                    shutil.move(model_out_base, new_out_base)
                    print(f"[INFO] Renamed model output directory to {new_out_base}")
                    model_out_base = new_out_base
                except Exception as e:
                    print(f"[WARN] Failed to rename output directory: {e}")

        env_model['WF_OUT_BASE'] = model_out_base
        env_model['WF_MODEL_NAME'] = effective_name
        env_model['WF_MODEL_SLUG'] = effective_slug

        if do_step6:
            # keep track of Step6 outputs for optional Step8-only reuse
            model_out_paths[model_name] = model_out_base
            model_out_paths[effective_name] = model_out_base

        if do_step8:
            # Step8-only model: copy JSON from Step6 source if needed
            if not do_step6 and step6_source:
                source_name = step6_source.get('name')
                source_base = model_out_paths.get(source_name)
                if not source_base:
                    raise SystemExit(f"Step6 source '{source_name}' outputs not found; cannot run Step8-only model.")
                src_json = _resolve_primary_json_dir(source_base)
                dst_json = os.path.join(model_out_base, 'json')
                copied = _copy_json_dir(src_json, dst_json)
                if copied == 0:
                    raise SystemExit(f"Step8-only model '{model_name}' could not find JSON to copy from {src_json}.")
            run([sys.executable, 'steps/step7_extract_category_ids.py'], env=env_model, dry_run=args.dry_run)
            run([sys.executable, 'steps/step8_generate_markdown_summary.py'], env=env_model, dry_run=args.dry_run)
            run([sys.executable, 'steps/step9_convert_step8_md_to_tsv.py'], env=env_model, dry_run=args.dry_run)
            run([sys.executable, 'steps/step10_map_sample_to_runs.py'], env=env_model, dry_run=args.dry_run)
        else:
            if do_step6:
                print(f"[INFO] Skipping Step7-10 for model '{effective_name}' (not requested for Step8).")

if __name__ == '__main__':
    main()
