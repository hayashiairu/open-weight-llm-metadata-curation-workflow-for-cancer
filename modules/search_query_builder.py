"""Utility functions to build BioProject / GSE search terms from keyword categories."""
from __future__ import annotations

from typing import Dict, Iterable, List, Tuple

BIOPROJECT_FIXED_CLAUSE = '("transcriptome gene expression"[Filter] AND "material transcriptome"[Filter] AND "method sequencing"[Filter])'
GSE_FIXED_CLAUSE = '"Expression profiling by high throughput sequencing"[Filter]'

try:
    from .classification_config import load_classification
except ImportError:  # pragma: no cover - fallback when running standalone
    from modules.classification_config import load_classification  # type: ignore


def _split_keywords(value: Iterable[str] | str | None) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = value.split(',')
    else:
        items = []
        for v in value:
            items.extend(str(v).split(','))
    return [item.strip() for item in items if item and item.strip()]


def _quote(term: str, suffix: str) -> str:
    escaped = term.replace('"', '\\"')
    return f'"{escaped}"[{suffix}]'


def _join_with_or(parts: List[str]) -> str:
    if not parts:
        return ''
    if len(parts) == 1:
        return parts[0]
    return '(' + ' OR '.join(parts) + ')'


def build_queries(search_cfg: Dict) -> Tuple[str, str]:
    search_cfg = search_cfg or {}
    classification = load_classification(search_cfg)
    keywords = search_cfg.get('keywords') or {}
    if not keywords:
        fallback_bp = (search_cfg.get('bioproject_term') or '').strip()
        fallback_gse = (search_cfg.get('gse_term') or '').strip()
        return fallback_bp, fallback_gse

    organisms = classification.get('organisms', [])
    organism_bp = _join_with_or([_quote(org['name'], 'Organism') for org in organisms])
    organism_gse = _join_with_or([_quote(org['name'], 'porgn') for org in organisms])

    category_terms: List[str] = []
    for cat in classification.get('categories', []):
        synonyms = cat.get('synonyms', [])
        clause = _join_with_or([_quote(word, 'All Fields') for word in synonyms])
        if clause:
            category_terms.append(clause)

    categories_clause = _join_with_or(category_terms)

    bp_parts: List[str] = []
    if organism_bp:
        bp_parts.append(organism_bp)
    bp_parts.append(BIOPROJECT_FIXED_CLAUSE)
    if categories_clause:
        bp_parts.append(categories_clause)
    bioproject_term = ' AND '.join(part if part.startswith('(') else f'({part})' for part in bp_parts)

    gse_parts: List[str] = [GSE_FIXED_CLAUSE]
    if organism_gse:
        gse_parts.append(organism_gse)
    if categories_clause:
        gse_parts.append(categories_clause)
    gse_term = ' AND '.join(part if part.startswith('(') else f'({part})' for part in gse_parts)

    return bioproject_term, gse_term


def format_preview(bioproject_term: str, gse_term: str) -> str:
    lines = [
        '[BioProject term]',
        bioproject_term,
        '',
        '[GSE term]',
        gse_term,
    ]
    return '\n'.join(lines)


def write_query_files(out_dir: str, bioproject_term: str, gse_term: str) -> None:
    import os

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, 'bioproject_term.txt'), 'w', encoding='utf-8') as fp:
        fp.write(bioproject_term + '\n')
    with open(os.path.join(out_dir, 'gse_term.txt'), 'w', encoding='utf-8') as fp:
        fp.write(gse_term + '\n')
