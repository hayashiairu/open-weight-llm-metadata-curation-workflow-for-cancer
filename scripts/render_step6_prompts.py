#!/usr/bin/env python3
"""
Render Step6 prompts for all *_integrate.yaml files and save per-ID outputs.

Usage example:
  python scripts/render_step6_prompts.py \
    --input-root out/20251207_004210/shared/yaml_integrate \
    --output-dir out/20251207_004210/shared/prompts

Outputs:
  - <output-dir>/<ID>_prompt.txt       : 完全に展開された Step6 プロンプト本文
  - <output-dir>/json/<ID>_meta.json   : 生成メタ情報
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.classification_config import load_classification  # type: ignore
from modules.llm.prompt_config import get_prompts  # type: ignore
from modules.llm.prompt_template import create_prompt_from_yaml  # type: ignore


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Render Step6 prompts from *_integrate.yaml files.")
    p.add_argument("--input-root", required=True, help="*_integrate.yaml を含むディレクトリ（例: out/<ts>/shared/yaml_integrate）")
    p.add_argument(
        "--output-dir",
        default=None,
        help="出力先ディレクトリ（例: out/<ts>/shared/prompts）。未指定時は input-root の親に prompts を作成。",
    )
    p.add_argument("--config", default="config.yaml", help="分類定義を含む config.yaml のパス")
    p.add_argument("--prompts-config", default="config/prompts.yaml", help="prompt テンプレート YAML のパス")
    p.add_argument("--template-key", default="step6", help="使用するテンプレートキー（既定: step6）")
    p.add_argument("--ids", nargs="+", help="処理対象の BioProject ID を限定する（拡張子不要）")
    p.add_argument("--dry-run", action="store_true", help="ファイルを出力せず、対象IDと文字数のみ表示")
    return p.parse_args()


def load_classification_cfg(config_path: Path) -> Dict:
    cfg = yaml.safe_load(config_path.read_text()) or {}
    return load_classification(cfg.get("search", {}))


def resolve_output_dir(input_root: Path, output_dir: Path | None) -> Path:
    if output_dir:
        return output_dir
    return input_root.parent / "prompts"


def main() -> int:
    args = parse_args()
    input_root = Path(args.input_root).resolve()
    if not input_root.is_dir():
        print(f"[ERROR] input-root not found: {input_root}", file=sys.stderr)
        return 1

    output_dir = resolve_output_dir(input_root, Path(args.output_dir).resolve() if args.output_dir else None)
    json_dir = output_dir / "json"
    output_dir.mkdir(parents=True, exist_ok=True)
    json_dir.mkdir(parents=True, exist_ok=True)

    config_path = Path(args.config).resolve()
    prompts_path = Path(args.prompts_config).resolve()
    if not config_path.is_file():
        print(f"[ERROR] config.yaml not found: {config_path}", file=sys.stderr)
        return 1
    if not prompts_path.is_file():
        print(f"[ERROR] prompts config not found: {prompts_path}", file=sys.stderr)
        return 1

    # テンプレート読み込み（環境変数でなくパス優先のため一時的に上書き）
    prompts = get_prompts(args.template_key)
    template = prompts.get("template", "")
    system_prompt = prompts.get("system", "")

    classification = load_classification_cfg(config_path)

    targets: List[Path] = sorted(input_root.glob("*_integrate.yaml"))
    if args.ids:
        wanted = {pid.strip() for pid in args.ids}
        targets = [p for p in targets if p.stem.replace("_integrate", "") in wanted]

    if not targets:
        print("[WARN] No integrate YAML files found for rendering.")
        return 0

    success = 0
    for path in targets:
        data = yaml.safe_load(path.read_text()) or {}
        project = data.get("project") or {}
        samples = data.get("samples") or []
        bioproject = project.get("bioproject") or {}
        project_id = bioproject.get("accession") or project.get("project_id") or path.stem.replace("_integrate", "")

        try:
            prompt_text, meta = create_prompt_from_yaml(
                accession=str(bioproject.get("accession", project_id)),
                project=project,
                samples=samples,
                name=bioproject.get("name", project.get("study_title", "")),
                title=bioproject.get("title", project.get("study_title", "")),
                description_prefix="",
                caps={"max_samples": 0, "sample_field_chars": 0, "project_field_chars": 0, "project_desc_chars": 0},
                classification=classification,
                return_meta=True,
                template=template,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[ERROR] Failed to render {project_id}: {exc}", file=sys.stderr)
            continue

        meta_out = {
            "project_id": project_id,
            "source_yaml": str(path),
            "template_key": args.template_key,
            "template_path": str(prompts_path),
            "config_path": str(config_path),
            "output_prompt": str(output_dir / f"{project_id}_prompt.txt"),
            "system_prompt": system_prompt,
            "char_len": meta.get("char_len"),
            "orig_samples": meta.get("orig_samples"),
            "used_samples": meta.get("used_samples"),
            "was_truncated_samples": meta.get("was_truncated_samples"),
            "generated_at": datetime.utcnow().isoformat() + "Z",
        }

        if args.dry_run:
            print(f"[DRY] {project_id}: {len(prompt_text)} chars")
            continue

        (output_dir / f"{project_id}_prompt.txt").write_text(prompt_text, encoding="utf-8")
        (json_dir / f"{project_id}_meta.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=2), encoding="utf-8")
        success += 1

    print(f"[INFO] Rendered prompts: {success} / {len(targets)}")
    if args.dry_run:
        print("[INFO] (dry-run: files were not written)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
