#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BioProject 検索用クエリを外部化するモジュール。

環境変数 STRICT_QUERY_TERM が定義されていればそれを優先し、
未定義の場合は DEFAULT_TERM を TERM として公開します。
"""
import os


DEFAULT_TERM = r'''(("arabidopsis"[All Fields] OR "Arabidopsis thaliana"[Organism]) AND ("transcriptome gene expression"[Filter] AND "material transcriptome"[Filter] AND "method sequencing"[Filter])) AND (("abscisic acid"[All Fields] OR ABA[All Fields]) OR ("drought"[All Fields] OR "dehydration"[All Fields] OR "desiccation"[All Fields]) OR ("sodium chloride"[All Fields] OR "salt"[All Fields] OR ("sodium"[All Fields] AND "chloride"[All Fields]) OR "nacl"[All Fields]))'''

# 公開定数
TERM = os.environ.get("STRICT_QUERY_TERM", DEFAULT_TERM)


