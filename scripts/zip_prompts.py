#!/usr/bin/env python
"""プロンプト TXT を指定件数ごとに ZIP へまとめるスクリプト。

目的:
- 指定ディレクトリ内のテキストファイルをソートし、N 件ずつ ZIP に分割する。

前提:
- 入力ディレクトリに対象の .txt ファイルが存在していること。

入出力:
- 入力: --input-dir で与えるプロンプト格納ディレクトリ（既定: out/20251207_004210/shared/prompts）。
- 出力: --output-dir に ZIP を保存（既定: out/20251207_004210/shared/zip）。ファイル名は prompts_001.zip のように連番。

処理概要:
1. 入力ディレクトリの .txt ファイルを列挙し、ファイル名昇順にソート。
2. 指定件数 (--chunk-size) で分割。
3. 各グループを ZIP (deflated) にまとめ、アーカイブ内はベース名のみで格納。

使い方:
  python scripts/zip_prompts.py --input-dir out/20251207_004210/shared/prompts --output-dir out/20251207_004210/shared/zip --chunk-size 10
"""

from __future__ import annotations

import argparse
import os
import sys
import zipfile
from typing import Iterable, List


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='指定数ごとにプロンプトを ZIP にまとめるユーティリティ'
    )
    parser.add_argument(
        '--input-dir',
        default='out/20251207_004210/shared/prompts',
        help='入力となるプロンプトのディレクトリ',
    )
    parser.add_argument(
        '--output-dir',
        default='out/20251207_004210/shared/zip',
        help='ZIP を保存するディレクトリ (既存の場合は上書き)',
    )
    parser.add_argument(
        '--chunk-size',
        type=int,
        default=10,
        help='1 ZIP あたりに含めるファイル数 (正の整数)',
    )
    return parser.parse_args()


def collect_txt_files(input_dir: str) -> List[str]:
    """入力ディレクトリから .txt ファイルのみを昇順で返す。"""
    files = [
        name
        for name in os.listdir(input_dir)
        if name.lower().endswith('.txt') and os.path.isfile(os.path.join(input_dir, name))
    ]
    files.sort()
    return files


def chunk(items: List[str], size: int) -> Iterable[List[str]]:
    """リストを size 件ごとに分割する。"""
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


def write_zip_group(
    chunk_files: List[str],
    input_dir: str,
    output_dir: str,
    index: int,
) -> str:
    """1 グループ分を ZIP に書き出し、ZIP パスを返す。"""
    zip_name = f'prompts_{index:03d}.zip'
    zip_path = os.path.join(output_dir, zip_name)

    with zipfile.ZipFile(zip_path, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
        for file_name in chunk_files:
            full_path = os.path.join(input_dir, file_name)
            zf.write(full_path, arcname=file_name)

    return zip_path


def main() -> int:
    args = parse_args()

    if args.chunk_size <= 0:
        print('--chunk-size must be a positive integer.', file=sys.stderr)
        return 1

    if not os.path.isdir(args.input_dir):
        print(f'Input directory not found: {args.input_dir}', file=sys.stderr)
        return 1

    txt_files = collect_txt_files(args.input_dir)
    if not txt_files:
        print(f'No .txt files found in: {args.input_dir}', file=sys.stderr)
        return 1

    os.makedirs(args.output_dir, exist_ok=True)

    zip_paths = []
    for idx, group in enumerate(chunk(txt_files, args.chunk_size), start=1):
        zip_paths.append(write_zip_group(group, args.input_dir, args.output_dir, idx))

    print(f'Created {len(zip_paths)} ZIP files: {args.output_dir}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
