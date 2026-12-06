"""Deterministic scoring. The LLM judges, this module does the math (see docs/metrics.md §1 and §4).

Pure functions only: no DB, no I/O. Used for both the AI result and the human-reviewed result.
"""

from dataclasses import dataclass, field

VIOLATION = "violation"
NEEDS_REVIEW = "needs_review"
COMPLIANT = "compliant"
LABELS = (COMPLIANT, NEEDS_REVIEW, VIOLATION)

SUPPORTED = "supported"
INSUFFICIENT = "insufficient"

FINDING_CONFIDENCE_MIN = 0.6
SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}


@dataclass(frozen=True)
class CriterionInput:
    key: str
    weight: float
    pass_threshold: float
    mandatory: bool
    is_compliance: bool
    score: float
    evidence_status: str = SUPPORTED


@dataclass(frozen=True)
class FindingInput:
    severity: str
    confidence: float
    evidence_status: str
    policy_ref: str = ""


@dataclass(frozen=True)
class ScoreResult:
    overall_score: float
    passed: bool
    mandatory_failed: list[str] = field(default_factory=list)
    criterion_passed: dict[str, bool] = field(default_factory=dict)


def weighted_score(criteria: list[CriterionInput]) -> float:
    total_weight = sum(c.weight for c in criteria if c.weight > 0)
    if total_weight <= 0:
        raise ValueError("criteria weights must sum to a positive number")
    raw = sum(c.weight * _clamp(c.score) for c in criteria if c.weight > 0) / total_weight
    return round(raw, 1)


def evaluate(criteria: list[CriterionInput], set_pass_threshold: float) -> ScoreResult:
    overall = weighted_score(criteria)
    passed_map = {c.key: _clamp(c.score) >= c.pass_threshold for c in criteria}
    mandatory_failed = [c.key for c in criteria if c.mandatory and not passed_map[c.key]]
    return ScoreResult(
        overall_score=overall,
        passed=overall >= set_pass_threshold and not mandatory_failed,
        mandatory_failed=mandatory_failed,
        criterion_passed=passed_map,
    )


def compliance_label(
    criteria: list[CriterionInput],
    findings: list[FindingInput],
    contradicted_claims_without_finding: int = 0,
) -> str:
    """First matching rule wins. A violation always needs supported evidence."""
    passed_map = {c.key: _clamp(c.score) >= c.pass_threshold for c in criteria}

    # Rule 1: violation
    for f in findings:
        if (SEVERITY_RANK.get(f.severity, 0) >= SEVERITY_RANK["medium"]
                and f.evidence_status == SUPPORTED and f.confidence >= FINDING_CONFIDENCE_MIN):
            return VIOLATION
    for c in criteria:
        if c.mandatory and c.is_compliance and not passed_map[c.key] and c.evidence_status == SUPPORTED:
            return VIOLATION

    # Rule 2: needs_review
    for c in criteria:
        if c.mandatory and c.is_compliance and c.evidence_status == INSUFFICIENT:
            return NEEDS_REVIEW
    if any(f.evidence_status == INSUFFICIENT for f in findings):
        return NEEDS_REVIEW
    if contradicted_claims_without_finding > 0:
        return NEEDS_REVIEW

    return COMPLIANT


def is_flagged(label: str) -> bool:
    return label in (VIOLATION, NEEDS_REVIEW)


def _clamp(v: float) -> float:
    return max(0.0, min(100.0, float(v)))
