"""Utilities for normalizing organism/category definitions from config.yaml."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Tuple


def _split_items(value: Iterable[str] | str | None) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = value.split(',')
    else:
        items = []
        for v in value:
            items.extend(str(v).split(','))
    return [item.strip() for item in items if item and item.strip()]


def _slugify(text: str, default: str = "item") -> str:
    txt = text.strip().lower()
    if not txt:
        txt = default
    txt = re.sub(r"[^a-z0-9]+", "_", txt)
    txt = txt.strip('_')
    return txt or default


def _unique_slug(base: str, used: set, default_prefix: str) -> str:
    slug = _slugify(base, default_prefix)
    if slug not in used:
        used.add(slug)
        return slug
    i = 2
    while True:
        candidate = f"{slug}_{i}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        i += 1


def load_classification(search_cfg: Dict) -> Dict[str, List[Dict]]:
    """Return normalized organisms/categories from search config."""
    keywords = (search_cfg or {}).get('keywords') or {}
    organisms_raw = keywords.get('Organism')
    organisms = []
    seen_org_slugs: set = set()
    for name in _split_items(organisms_raw):
        slug = _unique_slug(name, seen_org_slugs, 'organism')
        organisms.append({
            'name': name,
            'slug': slug,
        })

    categories: List[Dict] = []
    seen_cat_slugs: set = set()
    for key, raw in keywords.items():
        if key.lower().startswith('category'):
            synonyms = _split_items(raw)
            if not synonyms:
                continue
            label = synonyms[0]
            slug = _unique_slug(label, seen_cat_slugs, key.lower())
            categories.append({
                'key': key,
                'label': label,
                'slug': slug,
                'synonyms': synonyms,
            })
    return {
        'organisms': organisms,
        'categories': categories,
    }


def build_treatment_keys(classification: Dict[str, List[Dict]]) -> List[Tuple[str, str]]:
    """Return list of (slug, json_key) for treatment categories."""
    result: List[Tuple[str, str]] = []
    for cat in classification.get('categories', []):
        slug = cat['slug']
        result.append((slug, f"is_{slug}_treatment"))
    return result


def build_species_keys(classification: Dict[str, List[Dict]]) -> List[Tuple[str, str]]:
    """Return list of (slug, json_key) for species flags."""
    result: List[Tuple[str, str]] = []
    for org in classification.get('organisms', []):
        slug = org['slug']
        result.append((slug, f"is_{slug}_rnaseq"))
    return result


__all__ = ['load_classification', 'build_treatment_keys', 'build_species_keys']
