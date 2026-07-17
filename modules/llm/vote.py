"""Vote aggregation utilities for multi-run Step6 classification."""
from __future__ import annotations

import copy
import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from modules.classification_config import build_species_keys, build_treatment_keys


FlagCounts = Dict[int, int]

ELIGIBILITY_CONDITION_KEYS = (
    "condition1_primary_material",
    "condition2_no_nonsurgical_treatment",
    "condition3_tumor_and_normal",
    "condition4_same_patient_pair",
)
ELIGIBILITY_STATUSES = ("PASS", "UNKNOWN", "FAIL")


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


def _normalize_eligibility_status(value: Any) -> str:
    status = str(value or "").strip().upper()
    return status if status in ELIGIBILITY_STATUSES else "UNKNOWN"


def _resolve_status_majority(values: List[str]) -> Tuple[str, Optional[str]]:
    normalized = [_normalize_eligibility_status(value) for value in values]
    counts = {status: normalized.count(status) for status in ELIGIBILITY_STATUSES}
    best_count = max(counts.values()) if counts else 0
    winners = [status for status, count in counts.items() if count == best_count]
    if len(winners) == 1:
        return winners[0], None
    for value in reversed(normalized):
        if value in winners:
            return value, "last_successful_run"
    return "UNKNOWN", "last_successful_run"


def derive_eligibility_decision(assessment: Any) -> Optional[str]:
    """Derive the three-way decision from four conditions and pair identifiers.

    A missing/invalid assessment returns None so callers can retain compatibility
    with legacy Step6 JSON. Complete PASS statuses without auditable sample/pair
    fields are routed to REVIEW instead of being silently accepted.
    """
    if not isinstance(assessment, dict):
        return None
    statuses: List[str] = []
    for key in ELIGIBILITY_CONDITION_KEYS:
        block = assessment.get(key)
        if not isinstance(block, dict):
            statuses.append("UNKNOWN")
        else:
            statuses.append(_normalize_eligibility_status(block.get("status")))
    if "FAIL" in statuses:
        return "REJECTED"
    if any(status != "PASS" for status in statuses):
        return "REVIEW"
    required_pair_fields = (
        str(assessment.get("tumor_sample_id") or "").strip(),
        str(assessment.get("normal_sample_id") or "").strip(),
        str(assessment.get("pairing_evidence") or "").strip(),
    )
    return "ACCEPTED" if all(required_pair_fields) else "REVIEW"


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
        "eligibility": {},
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

    # Structured eligibility assessments. Legacy payloads without this block
    # continue to use the treatment flag/score aggregation above.
    eligibility_assessments: Dict[str, Dict[str, Any]] = {}
    for slug, legacy_key in treatment_pairs:
        assessments: List[Dict[str, Any]] = []
        for payload in payloads:
            block = payload.get("eligibility_assessments")
            assessment = block.get(slug) if isinstance(block, dict) else None
            if isinstance(assessment, dict):
                assessments.append(assessment)
        if not assessments:
            continue

        result: Dict[str, Any] = {}
        winning_statuses: Dict[str, str] = {}
        condition_summary: Dict[str, Any] = {}
        for condition_key in ELIGIBILITY_CONDITION_KEYS:
            values = []
            for assessment in assessments:
                condition = assessment.get(condition_key)
                status = condition.get("status") if isinstance(condition, dict) else None
                values.append(_normalize_eligibility_status(status))
            winner, tie = _resolve_status_majority(values)
            winning_statuses[condition_key] = winner

            evidence = ""
            for assessment in reversed(assessments):
                condition = assessment.get(condition_key)
                if not isinstance(condition, dict):
                    continue
                if _normalize_eligibility_status(condition.get("status")) != winner:
                    continue
                evidence = str(condition.get("evidence") or "").strip()
                if evidence:
                    break
            result[condition_key] = {"status": winner, "evidence": evidence}
            entry: Dict[str, Any] = {
                "counts": {status: values.count(status) for status in ELIGIBILITY_STATUSES},
                "value": winner,
            }
            if tie:
                entry["tie_breaker"] = tie
            condition_summary[condition_key] = entry

        # Select one coherent representative run for sample/patient evidence:
        # prefer the latest run matching the most winning condition statuses.
        def _match_count(item: Tuple[int, Dict[str, Any]]) -> Tuple[int, int]:
            index, assessment = item
            count = 0
            for condition_key, winner in winning_statuses.items():
                condition = assessment.get(condition_key)
                status = condition.get("status") if isinstance(condition, dict) else None
                if _normalize_eligibility_status(status) == winner:
                    count += 1
            return count, index

        _, representative = max(enumerate(assessments), key=_match_count)
        for field in ("tumor_sample_id", "normal_sample_id", "patient_id", "pairing_evidence"):
            result[field] = str(representative.get(field) or "").strip()

        decision = derive_eligibility_decision(result) or "REVIEW"
        result["decision"] = decision
        eligibility_assessments[slug] = result

        derived_flag = 1 if decision == "ACCEPTED" else 0
        derived_score = {"ACCEPTED": 0.95, "REVIEW": 0.40, "REJECTED": 0.05}[decision]
        treatment_flags[slug] = derived_flag
        treatment_scores[slug] = derived_score
        base_payload[legacy_key] = derived_flag
        condition_summary["decision"] = decision
        condition_summary["representative_run"] = assessments.index(representative) + 1
        summary["eligibility"][slug] = condition_summary

    base_payload["species_flags"] = species_flags
    base_payload["treatment_flags"] = treatment_flags
    base_payload["treatment_scores"] = treatment_scores
    if eligibility_assessments:
        base_payload["eligibility_assessments"] = eligibility_assessments

    return base_payload, summary


__all__ = [
    "ELIGIBILITY_CONDITION_KEYS",
    "aggregate_votes",
    "derive_eligibility_decision",
]
