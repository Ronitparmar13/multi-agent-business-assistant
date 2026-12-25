"""Dataset schema, validation, and cross-split similarity audit utilities."""

from __future__ import annotations

import collections
import difflib
import hashlib
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.sales_agent.schemas import normalize_whitespace

FIELDS: tuple[str, ...] = (
    "contact_name",
    "contact_email",
    "contact_phone",
    "company",
    "interest",
    "budget",
    "timeline",
)

EXPECTED_TOTAL_CASES = 110
EXPECTED_SPLIT_COUNTS: dict[str, int] = {
    "development": 88,
    "holdout": 22,
}
EXPECTED_CATEGORY_TOTALS: dict[str, int] = {
    "basic_extraction": 20,
    "conditional_hypothetical_quoted": 20,
    "incomplete_information": 15,
    "negation": 15,
    "entity_correction_ambiguity": 15,
    "unresolved_values": 10,
    "evidence_formatting": 10,
    "irrelevant_queries": 5,
}
EXPECTED_SPLIT_CATEGORY_COUNTS: dict[str, dict[str, int]] = {
    "development": {
        "basic_extraction": 16,
        "conditional_hypothetical_quoted": 16,
        "incomplete_information": 12,
        "negation": 12,
        "entity_correction_ambiguity": 12,
        "unresolved_values": 8,
        "evidence_formatting": 8,
        "irrelevant_queries": 4,
    },
    "holdout": {
        "basic_extraction": 4,
        "conditional_hypothetical_quoted": 4,
        "incomplete_information": 3,
        "negation": 3,
        "entity_correction_ambiguity": 3,
        "unresolved_values": 2,
        "evidence_formatting": 2,
        "irrelevant_queries": 1,
    },
}

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    schema_version: str
    dataset_version: str
    category: str
    split: Literal["development", "holdout"]
    query: str = Field(min_length=1)
    expected_fields: dict[str, str | None]
    expected_missing_fields: list[str]
    forbidden_values: dict[str, list[str]]
    evidence_expectations: dict[str, str]
    expected_completeness_score: float
    expected_completeness_breakdown: dict[str, float]
    validator_probes: list[dict[str, Any]]


def normalize_query(query: str) -> str:
    """Normalize whitespace and case for duplicate/similarity comparisons."""
    return normalize_whitespace(query).casefold()


def dataset_sha256(path: str | Path) -> str:
    """Return the SHA-256 hex digest of the dataset file bytes."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_dataset(path: str | Path) -> list[EvalCase]:
    """Load and validate the 110-case dataset, splits, categories, and duplicates."""
    dataset_path = Path(path)
    cases = [
        EvalCase.model_validate_json(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    ids = [case.case_id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate case IDs")
    if len(cases) != EXPECTED_TOTAL_CASES:
        raise ValueError(
            f"Expected {EXPECTED_TOTAL_CASES} cases, got {len(cases)}"
        )

    split_counts = dict(collections.Counter(case.split for case in cases))
    if split_counts != EXPECTED_SPLIT_COUNTS:
        raise ValueError(
            f"Expected split counts {EXPECTED_SPLIT_COUNTS}, got {split_counts}"
        )

    category_counts = dict(collections.Counter(case.category for case in cases))
    if category_counts != EXPECTED_CATEGORY_TOTALS:
        raise ValueError(
            f"Expected category totals {EXPECTED_CATEGORY_TOTALS}, got {category_counts}"
        )

    for split, expected_by_cat in EXPECTED_SPLIT_CATEGORY_COUNTS.items():
        actual_by_cat = dict(
            collections.Counter(
                case.category for case in cases if case.split == split
            )
        )
        if actual_by_cat != expected_by_cat:
            raise ValueError(
                f"Expected {split} category counts {expected_by_cat}, got {actual_by_cat}"
            )

    seen: dict[str, tuple[str, str]] = {}
    for case in cases:
        normalized = normalize_query(case.query)
        previous = seen.get(normalized)
        if previous and previous[0] != case.split:
            raise ValueError(
                f"Duplicate normalized query across splits: {previous[1]} and {case.case_id}"
            )
        if previous is None:
            seen[normalized] = (case.split, case.case_id)

    return cases


def _word_tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text))


def _char_ngrams(text: str, n: int = 4) -> set[str]:
    if len(text) < n:
        return {text} if text else set()
    return {text[idx : idx + n] for idx in range(len(text) - n + 1)}


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 1.0
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def generate_similarity_report(
    cases: list[EvalCase],
    *,
    dataset_path: str | Path | None = None,
    sequence_threshold: float = 0.70,
    token_jaccard_threshold: float = 0.50,
    char_4gram_threshold: float = 0.40,
    top_k: int = 10,
) -> dict[str, Any]:
    """Compute a standard-library lexical near-copy report across splits.

    This inspects query text only; it never runs validator or model evaluation
    on the frozen holdout split.
    """
    dev_cases = [case for case in cases if case.split == "development"]
    holdout_cases = [case for case in cases if case.split == "holdout"]

    dev_index = [
        (
            case,
            norm := normalize_query(case.query),
            _word_tokens(norm),
            _char_ngrams(norm, 4),
        )
        for case in dev_cases
    ]

    # Normalized duplicate audit across and within splits.
    by_normalized: dict[str, list[EvalCase]] = collections.defaultdict(list)
    for case in cases:
        by_normalized[normalize_query(case.query)].append(case)

    cross_split_duplicates: list[dict[str, Any]] = []
    within_split_duplicates: dict[str, list[dict[str, Any]]] = {
        "development": [],
        "holdout": [],
    }
    for norm_query, group in sorted(by_normalized.items()):
        if len(group) <= 1:
            continue
        splits = {case.split for case in group}
        if len(splits) > 1:
            cross_split_duplicates.append(
                {
                    "normalized_query": norm_query,
                    "cases": [
                        {"case_id": case.case_id, "split": case.split}
                        for case in group
                    ],
                }
            )
        else:
            only_split = next(iter(splits))
            within_split_duplicates[only_split].append(
                {
                    "normalized_query": norm_query,
                    "case_ids": [case.case_id for case in group],
                    "count": len(group),
                }
            )

    all_pairs: list[dict[str, Any]] = []
    flagged_pairs: list[dict[str, Any]] = []
    per_holdout_max: list[dict[str, Any]] = []

    for h_case in holdout_cases:
        h_norm = normalize_query(h_case.query)
        h_tokens = _word_tokens(h_norm)
        h_chars = _char_ngrams(h_norm, 4)
        best_seq = (-1.0, "")
        best_tok = (-1.0, "")
        best_chr = (-1.0, "")

        for d_case, d_norm, d_tokens, d_chars in dev_index:
            seq_ratio = difflib.SequenceMatcher(None, h_norm, d_norm).ratio()
            tok_jac = _jaccard(h_tokens, d_tokens)
            chr_jac = _jaccard(h_chars, d_chars)

            if seq_ratio > best_seq[0]:
                best_seq = (seq_ratio, d_case.case_id)
            if tok_jac > best_tok[0]:
                best_tok = (tok_jac, d_case.case_id)
            if chr_jac > best_chr[0]:
                best_chr = (chr_jac, d_case.case_id)

            pair = {
                "holdout_case_id": h_case.case_id,
                "holdout_category": h_case.category,
                "development_case_id": d_case.case_id,
                "development_category": d_case.category,
                "sequence_ratio": round(seq_ratio, 4),
                "token_jaccard": round(tok_jac, 4),
                "char_4gram_jaccard": round(chr_jac, 4),
                "holdout_query": h_case.query,
                "development_query": d_case.query,
            }
            all_pairs.append(pair)
            if (
                seq_ratio >= sequence_threshold
                or tok_jac >= token_jaccard_threshold
                or chr_jac >= char_4gram_threshold
            ):
                flagged_pairs.append(pair)

        per_holdout_max.append(
            {
                "holdout_case_id": h_case.case_id,
                "holdout_category": h_case.category,
                "max_sequence_ratio": round(best_seq[0], 4),
                "closest_sequence_dev_case_id": best_seq[1],
                "max_token_jaccard": round(best_tok[0], 4),
                "closest_token_dev_case_id": best_tok[1],
                "max_char_4gram_jaccard": round(best_chr[0], 4),
                "closest_char_4gram_dev_case_id": best_chr[1],
            }
        )

    dataset_versions = sorted({case.dataset_version for case in cases})
    report: dict[str, Any] = {
        "track": "similarity",
        "dataset_version": dataset_versions[0] if len(dataset_versions) == 1 else dataset_versions,
        "dataset_hash": dataset_sha256(dataset_path) if dataset_path else None,
        "holdout_frozen": True,
        "holdout_evaluated": False,
        "total_cases": len(cases),
        "split_counts": dict(collections.Counter(case.split for case in cases)),
        "category_totals": dict(collections.Counter(case.category for case in cases)),
        "split_category_counts": {
            split: dict(
                collections.Counter(
                    case.category for case in cases if case.split == split
                )
            )
            for split in ("development", "holdout")
        },
        "method": "stdlib_lexical_similarity (difflib.SequenceMatcher, word token Jaccard, char 4-gram Jaccard)",
        "thresholds": {
            "sequence_ratio": sequence_threshold,
            "token_jaccard": token_jaccard_threshold,
            "char_4gram_jaccard": char_4gram_threshold,
        },
        "pairs_compared": len(all_pairs),
        "normalized_cross_split_duplicate_count": len(cross_split_duplicates),
        "normalized_cross_split_duplicates": cross_split_duplicates,
        "within_split_normalized_duplicate_group_counts": {
            split: len(groups) for split, groups in within_split_duplicates.items()
        },
        "within_split_normalized_duplicates": within_split_duplicates,
        "flagged_near_copy_count": len(flagged_pairs),
        "flagged_near_copies": sorted(
            flagged_pairs,
            key=lambda item: (
                -item["sequence_ratio"],
                -item["token_jaccard"],
                -item["char_4gram_jaccard"],
            ),
        ),
        "max_similarity_summary": {
            "max_sequence_ratio": max(
                (item["max_sequence_ratio"] for item in per_holdout_max), default=0.0
            ),
            "max_token_jaccard": max(
                (item["max_token_jaccard"] for item in per_holdout_max), default=0.0
            ),
            "max_char_4gram_jaccard": max(
                (item["max_char_4gram_jaccard"] for item in per_holdout_max), default=0.0
            ),
        },
        "per_holdout_max_similarity": per_holdout_max,
        "top_pairs_by_sequence_ratio": sorted(
            all_pairs, key=lambda item: -item["sequence_ratio"]
        )[:top_k],
        "top_pairs_by_token_jaccard": sorted(
            all_pairs, key=lambda item: -item["token_jaccard"]
        )[:top_k],
        "top_pairs_by_char_4gram_jaccard": sorted(
            all_pairs, key=lambda item: -item["char_4gram_jaccard"]
        )[:top_k],
        "human_review_required": True,
        "limitations": (
            "Automated normalized duplicate and lexical/character similarity checks "
            "cannot detect all paraphrases, shared semantic templates, or conceptual "
            "overlap. Semantic independence of the holdout split still requires human review."
        ),
    }
    return report
