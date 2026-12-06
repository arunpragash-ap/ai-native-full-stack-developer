import pytest

from app.ai.scoring import (
    COMPLIANT,
    NEEDS_REVIEW,
    VIOLATION,
    CriterionInput,
    FindingInput,
    compliance_label,
    evaluate,
    weighted_score,
)


def c(key, score, weight=1.0, threshold=60, mandatory=False, compliance=False, evidence="supported"):
    return CriterionInput(key=key, weight=weight, pass_threshold=threshold, mandatory=mandatory,
                          is_compliance=compliance, score=score, evidence_status=evidence)


def test_weighted_mean():
    assert weighted_score([c("a", 80, 3), c("b", 40, 1)]) == 70.0


def test_scores_are_clamped():
    assert weighted_score([c("a", 150), c("b", -20)]) == 50.0


def test_zero_weights_rejected():
    with pytest.raises(ValueError):
        weighted_score([c("a", 50, 0)])


def test_mandatory_failure_fails_even_with_high_overall():
    res = evaluate([c("a", 100, 5), c("compliance", 40, 1, mandatory=True)], set_pass_threshold=70)
    assert res.overall_score > 70
    assert not res.passed
    assert res.mandatory_failed == ["compliance"]


def test_pass_when_all_good():
    assert evaluate([c("a", 90), c("b", 80, mandatory=True)], 70).passed


def test_same_input_same_output():
    crits = [c("a", 73, 2.5), c("b", 61, 1.5), c("c", 99, 1)]
    assert {evaluate(crits, 70) == evaluate(crits, 70) for _ in range(20)} == {True}


@pytest.mark.parametrize("findings,criteria,contradicted,expected", [
    ([], [c("p", 90, mandatory=True, compliance=True)], 0, COMPLIANT),
    ([FindingInput("high", 0.9, "supported")], [c("p", 90, mandatory=True, compliance=True)], 0, VIOLATION),
    ([FindingInput("low", 0.9, "supported")], [c("p", 90, mandatory=True, compliance=True)], 0, COMPLIANT),
    ([FindingInput("high", 0.4, "supported")], [c("p", 90, mandatory=True, compliance=True)], 0, COMPLIANT),
    ([FindingInput("high", 0.9, "insufficient")], [c("p", 90, mandatory=True, compliance=True)], 0, NEEDS_REVIEW),
    ([], [c("p", 20, mandatory=True, compliance=True)], 0, VIOLATION),
    # Mandatory check failing ONLY for lack of evidence is needs_review, never violation.
    ([], [c("p", 20, mandatory=True, compliance=True, evidence="insufficient")], 0, NEEDS_REVIEW),
    ([], [c("p", 95, mandatory=True, compliance=True, evidence="insufficient")], 0, NEEDS_REVIEW),
    ([], [c("p", 90, mandatory=True, compliance=True)], 1, NEEDS_REVIEW),
    # Violation wins over needs_review
    ([FindingInput("medium", 0.7, "supported"), FindingInput("high", 0.9, "insufficient")],
     [c("p", 90, mandatory=True, compliance=True)], 0, VIOLATION),
])
def test_compliance_label_rules(findings, criteria, contradicted, expected):
    assert compliance_label(criteria, findings, contradicted) == expected
