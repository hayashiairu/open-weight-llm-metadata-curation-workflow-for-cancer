"""Vote aggregation utilities for multi-run Step6 classification."""
from __future__ import annotations

import copy
import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from modules.classification_config import build_species_keys, build_treatment_keys


FlagCounts = Dict[int, int]


def _normalize_flag(value: Any) -> int:
    """Normalize various truthy representations to {0,1}."""
    if isinstance(value, bool):
        return 1 if value else 0
    try:
        iv = int(value)
        return 1 if iv == 1 else 0
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        txt = value.strip().lower()
        if txt in {"true", "yes", "y"}:
            return 1
        if txt in {"false", "no", "n"}:
            return 0
    return 0


def _count_votes(values: List[int]) -> FlagCounts:
    counts: FlagCounts = {0: 0, 1: 0}
    for val in values:
        counts[1 if val == 1 else 0] += 1
    return counts


def _resolve_majority(values: List[int]) -> Tuple[int, Optional[str]]:
    counts = _count_votes(values)
    if counts[1] > counts[0]:
        return 1, None
    if counts[0] > counts[1]:
        return 0, None
    # Tie -> prefer the last successful run value for determinism.
    return values[-1] if values else 0, "last_successful_run"


def _normalize_score(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    if num < 0.0:
        num = 0.0
    elif num > 1.0:
        num = 1.0
    return round(num, 6)


def _format_score(value: float) -> str:
    txt = f"{value:.6f}"
    txt = txt.rstrip('0').rstrip('.')
    return txt or "0"


def _count_score_votes(values: List[float]) -> Dict[float, int]:
    counts: Dict[float, int] = {}
    for val in values:
        counts[val] = counts.get(val, 0) + 1
    return counts


def _resolve_score_majority(values: List[float]) -> Tuple[Optional[float], Optional[str]]:
    counts = _count_score_votes(values)
    if not counts:
        return None, None
    best_value: Optional[float] = None
    best_count = -1
    for value, count in counts.items():
        if count > best_count:
            best_value = value
            best_count = count
    winners = [value for value, count in counts.items() if count == best_count]
    tie: Optional[str] = None
    if len(winners) > 1:
        tie = "last_successful_run"
        for value in reversed(values):
            if value in winners:
                best_value = value
                break
    return best_value, tie


def aggregate_votes(
    accession: str,
    payloads: List[Dict[str, Any]],
    classification: Optional[Dict[str, Any]],
    requested_runs: int,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Return majority-voted payload and summary metadata."""
    if not payloads:
        raise ValueError("No payloads supplied for voting")

    def _coerce_payload(obj: Any) -> Dict[str, Any]:
        if isinstance(obj, dict):
            return obj
        if isinstance(obj, list) and obj and isinstance(obj[0], dict):
            return obj[0]
        raise ValueError(f"Unsupported payload type for voting: {type(obj)}")

    payloads = [_coerce_payload(p) for p in payloads]

    classification = classification or {}
    base_payload = copy.deepcopy(payloads[-1])
    base_payload.setdefault("Accession", accession)

    summary: Dict[str, Any] = {
        "requested_runs": int(requested_runs),
        "counted_runs": len(payloads),
        "flags": {},
    }

    def _record_flag(label: str, values: List[int], assign: Callable[[int], None]) -> None:
        if not values:
            return
        winner, tie = _resolve_majority(values)
        assign(winner)
        entry = {
            "counts": {"0": values.count(0), "1": values.count(1)},
            "value": winner,
        }
        if tie:
            entry["tie_breaker"] = tie
        summary["flags"][label] = entry

    def _record_score(label: str, values: List[float], assign: Callable[[float], None]) -> None:
        if not values:
            return
        winner, tie = _resolve_score_majority(values)
        if winner is None:
            return
        assign(winner)
        counts = _count_score_votes(values)
        ordered_counts = {_format_score(val): counts[val] for val in sorted(counts)}
        entry = {
            "counts": ordered_counts,
            "value": winner,
        }
        if tie:
            entry["tie_breaker"] = tie
        summary["flags"][label] = entry

    # is_rnaseq flag
    rnaseq_values = [_normalize_flag(p.get("is_rnaseq", 0)) for p in payloads]

    def _assign_rnaseq(value: int) -> None:
        base_payload["is_rnaseq"] = value

    _record_flag("is_rnaseq", rnaseq_values, _assign_rnaseq)

    # Species flags (dynamic)
    species_pairs = build_species_keys(classification)
    species_flags: Dict[str, int] = {}

    for slug, legacy_key in species_pairs:
        values: List[int] = []
        for payload in payloads:
            flags = payload.get("species_flags")
            val: Any = None
            if isinstance(flags, dict) and slug in flags:
                val = flags.get(slug)
            elif legacy_key in payload:
                val = payload.get(legacy_key)
            values.append(_normalize_flag(val))

        def _assign_species(value: int, slug: str = slug, legacy_key: str = legacy_key) -> None:
            species_flags[slug] = value
            base_payload.setdefault("species_flags", {})
            if isinstance(base_payload["species_flags"], dict):
                base_payload["species_flags"][slug] = value
            base_payload[legacy_key] = value

        label = f"species.{slug}"
        _record_flag(label, values, _assign_species)

    # Treatment flags
    treatment_pairs = build_treatment_keys(classification)
    treatment_flags: Dict[str, int] = {}
    treatment_scores: Dict[str, float] = {}
    last_scores = base_payload.get("treatment_scores")
    if isinstance(last_scores, dict):
        for slug, val in last_scores.items():
            normalized = _normalize_score(val)
            if normalized is not None:
                treatment_scores[slug] = normalized

    for slug, legacy_key in treatment_pairs:
        values = []
        for payload in payloads:
            flags = payload.get("treatment_flags")
            val: Any = None
            if isinstance(flags, dict) and slug in flags:
                val = flags.get(slug)
            elif legacy_key in payload:
                val = payload.get(legacy_key)
            values.append(_normalize_flag(val))

        def _assign_treatment(value: int, slug: str = slug, legacy_key: str = legacy_key) -> None:
            treatment_flags[slug] = value
            base_payload.setdefault("treatment_flags", {})
            if isinstance(base_payload["treatment_flags"], dict):
                base_payload["treatment_flags"][slug] = value
            base_payload[legacy_key] = value

        label = f"treatment.{slug}"
        _record_flag(label, values, _assign_treatment)

        score_values: List[float] = []
        for payload in payloads:
            scores_block = payload.get("treatment_scores")
            score_val = None
            if isinstance(scores_block, dict) and slug in scores_block:
                score_val = scores_block.get(slug)
            normalized = _normalize_score(score_val)
            if normalized is not None:
                score_values.append(normalized)

        def _assign_score(value: float, slug: str = slug) -> None:
            treatment_scores[slug] = value

        label_score = f"treatment_score.{slug}"
        _record_score(label_score, score_values, _assign_score)

    base_payload["species_flags"] = species_flags
    base_payload["treatment_flags"] = treatment_flags
    base_payload["treatment_scores"] = treatment_scores

    return base_payload, summary


__all__ = ["aggregate_votes"]
