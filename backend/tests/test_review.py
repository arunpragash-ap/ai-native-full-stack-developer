from sqlalchemy import select

from app.models import CriterionScore, Evaluation, PolicyFinding
from app.services import jobs
from tests.conftest import add_scenario

REVIEWER = "reviewer@acme.example"


def _eval(db, sf, queue, org, scenario):
    conv = add_scenario(db, org["org"].id, scenario)
    job, _ = jobs.create_job(db, org["org"].id, conv.id, org["configs"]["strict"].id)
    db.commit()
    jobs.run_until_idle(sf, queue)
    return db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).scalar_one()


def test_review_preserves_ai_result(db, sf, queue, orgs, client, auth):
    ev = _eval(db, sf, queue, orgs["a"], "refund_window_violation")
    before = {s.id: s.score for s in ev.criterion_scores}
    finding = next(f for f in ev.findings if f.policy_ref == "refund-window")
    compliance = next(s for s in ev.criterion_scores if s.criterion_key == "policy_compliance")

    r = client.post(f"/api/evaluations/{ev.id}/reviews", headers=auth(REVIEWER), json={
        "decision": "corrected", "feedback": "Customer had a documented exception approved by a supervisor.",
        "overrides": [{"criterion_score_id": str(compliance.id), "score": 90, "comment": "Exception approved"}],
        "item_decisions": [{"item_type": "finding", "item_id": str(finding.id), "decision": "reject",
                            "comment": "Supervisor exception"}]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["ai_result"]["compliance_label"] == "violation"
    assert body["human_result"]["compliance_label"] == "compliant"
    assert body["human_result"]["overall_score"] > body["ai_result"]["overall_score"]

    db.expire_all()
    assert {s.id: s.score for s in db.execute(select(CriterionScore).where(
        CriterionScore.evaluation_id == ev.id)).scalars()} == before
    assert db.get(PolicyFinding, finding.id) is not None
    assert db.get(Evaluation, ev.id).compliance_label == "violation"

    detail = client.get(f"/api/evaluations/{ev.id}", headers=auth(REVIEWER)).json()
    assert detail["compliance_label"] == "violation"
    assert detail["review"]["human_label"] == "compliant"
    assert detail["review"]["feedback"].startswith("Customer had")


def test_human_score_uses_same_formula(db, sf, queue, orgs, client, auth):
    ev = _eval(db, sf, queue, orgs["a"], "compliant_refund")
    weights = {c["key"]: c["weight"] for c in ev.config_snapshot["criteria"]["criteria"]}
    overrides = {s.id: 50.0 for s in ev.criterion_scores}
    r = client.post(f"/api/evaluations/{ev.id}/reviews", headers=auth(REVIEWER), json={
        "decision": "corrected",
        "overrides": [{"criterion_score_id": str(k), "score": v} for k, v in overrides.items()]})
    assert r.json()["human_result"]["overall_score"] == round(50.0 * sum(weights.values()) / sum(weights.values()), 1)
    assert r.json()["human_result"]["passed"] is False


def test_review_validation(db, sf, queue, orgs, client, auth):
    ev = _eval(db, sf, queue, orgs["a"], "compliant_refund")
    h = auth(REVIEWER)
    assert client.post(f"/api/evaluations/{ev.id}/reviews", headers=h, json={"decision": "maybe"}).status_code == 422
    assert client.post(f"/api/evaluations/{ev.id}/reviews", headers=h, json={
        "decision": "corrected", "overrides": [{"criterion_score_id": str(ev.criterion_scores[0].id),
                                                "score": 140}]}).status_code == 422
    assert client.post(f"/api/evaluations/{ev.id}/reviews", headers=h, json={
        "decision": "approved", "item_decisions": [{"item_type": "claim", "item_id": str(ev.id),
                                                    "decision": "reject"}]}).status_code == 422


def test_reviewed_evaluation_becomes_dataset_item(db, sf, queue, orgs, client, auth):
    ev = _eval(db, sf, queue, orgs["a"], "identity_violation")
    h = auth(REVIEWER)
    client.post(f"/api/evaluations/{ev.id}/reviews", headers=h, json={"decision": "approved"})
    ds_id = client.post("/api/datasets", headers=h, json={"name": "From reviews"}).json()["id"]
    r = client.post(f"/api/datasets/{ds_id}/items/from-evaluation/{ev.id}", headers=h)
    assert r.status_code == 201
    assert r.json()["expected_label"] == "violation"
    assert "identity-verification" in r.json()["expected_findings"]
