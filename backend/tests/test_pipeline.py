import pytest
from sqlalchemy import select

from app.models import AiExecution, Evaluation
from app.seed.scenarios import MOCK_STRICT_KNOWN_MISSES, SCENARIOS
from app.services import jobs
from tests.conftest import add_scenario


def _evaluate(db, sf, queue, org, scenario, config_key="strict"):
    conv = add_scenario(db, org["org"].id, scenario)
    job, _ = jobs.create_job(db, org["org"].id, conv.id, org["configs"][config_key].id)
    db.commit()
    jobs.run_until_idle(sf, queue)
    db.expire_all()
    return db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).scalar_one(), job


@pytest.mark.parametrize("scenario", sorted(set(SCENARIOS) - set(MOCK_STRICT_KNOWN_MISSES)))
def test_strict_mock_matches_expected_label(db, sf, queue, orgs, scenario):
    ev, _ = _evaluate(db, sf, queue, orgs["a"], scenario)
    assert ev.compliance_label == SCENARIOS[scenario]["expected_label"], (
        scenario, ev.compliance_label, [(f.policy_ref, f.evidence_status) for f in ev.findings],
        [(c.text, c.verdict) for c in ev.claims], ev.validation_warnings)
    refs = {f.policy_ref for f in ev.findings}
    assert set(SCENARIOS[scenario]["expected_findings"]) <= refs


@pytest.mark.parametrize("scenario", sorted(MOCK_STRICT_KNOWN_MISSES))
def test_strict_mock_known_misses(db, sf, queue, orgs, scenario):
    """The disagreement is real and stays visible; factual accuracy still gets its credit."""
    ev, _ = _evaluate(db, sf, queue, orgs["a"], scenario)
    assert SCENARIOS[scenario]["expected_label"] != MOCK_STRICT_KNOWN_MISSES[scenario] == ev.compliance_label
    accuracy = next(c.score for c in ev.criterion_scores if c.criterion_key == "response_accuracy")
    assert accuracy >= SCENARIOS[scenario]["expected_criteria_min"]["response_accuracy"]


def test_evaluation_has_citations_excerpts_and_traces(db, sf, queue, orgs):
    ev, job = _evaluate(db, sf, queue, orgs["a"], "refund_window_violation")
    finding = next(f for f in ev.findings if f.policy_ref == "refund-window")
    assert finding.evidence_status == "supported"
    assert finding.citations and finding.citations[0]["title"] == "Refund Policy"
    assert finding.message_ids  # points at the agent message
    assert len(ev.criterion_scores) == 5
    stages = [r.stage for r in db.execute(select(AiExecution).where(AiExecution.job_id == job.id)).scalars()]
    assert stages == ["extract_claims", "verify_claims", "detect_findings", "score_criteria"]
    assert ev.config_snapshot["model"]["model_id"] == "strict"
    assert ev.cost_usd > 0 and ev.input_tokens > 0


def test_lenient_model_misses_violation(db, sf, queue, orgs):
    ev, _ = _evaluate(db, sf, queue, orgs["a"], "refund_window_violation", "lenient")
    assert ev.compliance_label == "compliant"
    assert ev.findings == []


def test_weighted_score_is_deterministic(db, sf, queue, orgs):
    ev, _ = _evaluate(db, sf, queue, orgs["a"], "compliant_refund")
    weights = {c["key"]: c["weight"] for c in ev.config_snapshot["criteria"]["criteria"]}
    expected = round(sum(weights[s.criterion_key] * s.score for s in ev.criterion_scores) / sum(weights.values()), 1)
    assert ev.overall_score == expected
