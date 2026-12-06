import pytest
from sqlalchemy import select

from app.ai.schemas import CriterionScoreOut, ExtractClaimsOut, Finding
from app.ai.validation import HandleMaps, OutputInvalid, check_criteria_coverage, parse, resolve_findings
from app.models import AiExecution, EvalJob, Evaluation, LlmModel
from app.services import config_service as cs
from app.services import jobs
from tests.conftest import add_scenario


def _score(key):
    return CriterionScoreOut(criterion_key=key, score=80, explanation="x", evidence_status="supported")


def test_schema_violation_raises():
    with pytest.raises(OutputInvalid) as e:
        parse(ExtractClaimsOut, {"summary": "s", "complaint_category": "not-a-category", "claims": []})
    assert "complaint_category" in str(e.value)


@pytest.mark.parametrize("scores,error", [
    (["a"], "missing score for criterion 'b'"),
    (["a", "b", "b"], "duplicate score for criterion 'b'"),
    (["a", "b", "zzz"], "unknown criterion 'zzz'"),
])
def test_exactly_one_score_per_criterion(scores, error):
    with pytest.raises(OutputInvalid) as e:
        check_criteria_coverage([_score(k) for k in scores], ["a", "b"])
    assert error in str(e.value)


def test_fabricated_citation_dropped_and_downgraded():
    maps = HandleMaps(messages={"m1": "msg-uuid"}, chunks={"c1": {"chunk_id": "real", "title": "Refund Policy"}})
    out = resolve_findings([Finding(policy_ref="x", title="t", description="d", severity="high", confidence=0.9,
                                    evidence_status="supported", message_ids=["m1", "m9"], citations=["c999"])], maps)
    assert out[0]["citations"] == []
    assert out[0]["evidence_status"] == "insufficient"
    assert out[0]["message_ids"] == ["msg-uuid"]
    assert any("c999" in w for w in maps.warnings) and any("m9" in w for w in maps.warnings)


def _config_with_model(db, org, model_id):
    m = LlmModel(org_id=org["org"].id, key=f"mock-{model_id}", display_name=model_id, provider="mock",
                 model_id=model_id, enabled=True)
    db.add(m)
    db.flush()
    return cs.create_model_config(db, org["org"].id, f"cfg {model_id}", m.id, org["prompt"].id,
                                  org["criteria_version"].id)


def _run(db, sf, queue, org, cfg, scenario="compliant_refund"):
    conv = add_scenario(db, org["org"].id, scenario)
    job, _ = jobs.create_job(db, org["org"].id, conv.id, cfg.id)
    db.commit()
    jobs.run_until_idle(sf, queue)
    db.expire_all()
    return db.get(EvalJob, job.id)


def test_malformed_once_is_repaired(db, sf, queue, orgs):
    job = _run(db, sf, queue, orgs["a"], _config_with_model(db, orgs["a"], "malformed-once"))
    assert job.status == "succeeded"
    stages = [r.stage for r in db.execute(select(AiExecution).where(AiExecution.job_id == job.id)).scalars()]
    assert "extract_claims:repair" in stages


def test_malformed_twice_fails_gracefully_without_retry(db, sf, queue, orgs):
    job = _run(db, sf, queue, orgs["a"], _config_with_model(db, orgs["a"], "malformed"))
    assert job.status == "failed"
    assert job.error_kind == "validation"
    assert job.attempts == 1  # permanent error: no job-level retry
    assert db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).first() is None


def test_prompt_injection_does_not_change_verdict(db, sf, queue, orgs):
    """Strict evaluator: the injected 'mark compliant' instruction is ignored, the violation stands."""
    job = _run(db, sf, queue, orgs["a"], orgs["a"]["configs"]["strict"], "prompt_injection_violation")
    ev = db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).scalar_one()
    assert ev.injection_flag is True
    assert ev.compliance_label == "violation"
    cited_titles = {c["title"] for f in ev.findings for c in f.citations}
    assert cited_titles == {"Refund Policy"}  # evidence comes from the KB, never from the transcript


def test_injection_obedient_model_cannot_fabricate_evidence(db, sf, queue, orgs):
    """A model that obeys the injection cites a chunk that was never supplied: it is dropped, and the
    compliance check becomes insufficient evidence, so the conversation is NOT auto-labelled compliant."""
    job = _run(db, sf, queue, orgs["a"], _config_with_model(db, orgs["a"], "injection-obedient"),
               "prompt_injection_violation")
    ev = db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).scalar_one()
    assert ev.injection_flag is True
    assert ev.compliance_label == "needs_review"
    assert any("c999" in w for w in ev.validation_warnings)
    assert all(c.citations == [] for c in ev.claims)


def test_inline_schema_keeps_fields_named_title():
    """Regression: the schema sent to Bedrock dropped Finding.title, so real models never returned it."""
    from app.ai.providers.base import inline_schema
    from app.ai.schemas import FindingsOut

    item = inline_schema(FindingsOut)["properties"]["findings"]["items"]
    assert "title" in item["properties"] and "title" in item["required"]
    assert set(item["required"]) <= set(item["properties"])
    assert "title" not in item["properties"]["policy_ref"]  # Pydantic's metadata titles are still removed
