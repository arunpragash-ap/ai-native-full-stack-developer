"""Dashboard KPIs, reports and playground (docs/metrics.md sections 5-6)."""

import pytest
from sqlalchemy import select

from app.models import Dataset, EvalJob, Evaluation, OrgSettings
from app.seed.scenarios import SCENARIOS
from app.services import datasets as ds
from app.services import jobs, regression
from tests.conftest import add_scenario

QM, REVIEWER, AGENT = "qm@acme.example", "reviewer@acme.example", "agent@acme.example"
SCEN = ["compliant_refund", "refund_window_violation", "missing_evidence", "identity_violation"]


@pytest.fixture
def evaluated(db, sf, queue, orgs):
    """Org A: 4 conversations with one production evaluation each (strict mock)."""
    org = orgs["a"]
    settings = db.get(OrgSettings, org["org"].id)
    settings.review_sample_rate = 0.0  # deterministic pending-review count
    out = {}
    for name in SCEN:
        conv = add_scenario(db, org["org"].id, name)
        job, _ = jobs.create_job(db, org["org"].id, conv.id, org["configs"]["strict"].id)
        out[name] = (conv, job)
    db.commit()
    jobs.run_until_idle(sf, queue)
    db.expire_all()
    evs = {n: db.execute(select(Evaluation).where(Evaluation.job_id == j.id)).scalar_one() for n, (_, j) in out.items()}
    return {"org": org, "evs": evs}


def _dash(client, auth, **params):
    r = client.get("/api/dashboard", headers=auth(QM), params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_dashboard_kpis_match_hand_computed(db, evaluated, client, auth):
    evs = evaluated["evs"]
    d = _dash(client, auth)
    assert d["total_conversations"] == 4
    assert d["evaluated_conversations"] == 4
    labels = [e.compliance_label for e in evs.values()]
    assert d["potential_violations"] == {"violation": labels.count("violation"),
                                         "needs_review": labels.count("needs_review"),
                                         "total": labels.count("violation") + labels.count("needs_review")}
    assert d["pending_reviews"] == labels.count("violation") + labels.count("needs_review")
    # Postgres numeric rounds half-up (72.05 -> 72.1); Python's round() does not
    from decimal import ROUND_HALF_UP, Decimal
    mean = Decimal(str(sum(e.overall_score for e in evs.values()))) / 4
    assert d["average_quality_score"] == float(mean.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
    assert d["estimated_cost_usd"] == pytest.approx(sum(e.cost_usd for e in evs.values()), abs=1e-4)
    assert d["tokens"]["total"] == sum(e.input_tokens + e.output_tokens for e in evs.values())
    assert d["human_reviewed"] == 0 and d["ai_accuracy"]["label_agreement"] is None
    assert d["avg_latency_ms"]["job"] is not None
    assert d["avg_latency_ms"]["llm"] <= d["avg_latency_ms"]["job"] + 1  # LLM time is part of job time


def test_review_updates_accuracy_and_pending(db, evaluated, client, auth):
    evs = evaluated["evs"]
    v = evs["refund_window_violation"]
    finding = v.findings[0]
    client.post(f"/api/evaluations/{v.id}/reviews", headers=auth(REVIEWER), json={
        "decision": "corrected", "item_decisions": [{"item_type": "finding", "item_id": str(finding.id),
                                                     "decision": "reject"}],
        "overrides": [{"criterion_score_id": str(s.id), "score": 95} for s in v.criterion_scores]})
    client.post(f"/api/evaluations/{evs['compliant_refund'].id}/reviews", headers=auth(REVIEWER),
                json={"decision": "approved"})
    d = _dash(client, auth)
    assert d["human_reviewed"] == 2
    acc = d["ai_accuracy"]
    assert acc["reviewed"] == 2
    assert acc["label_agreement"] == 0.5  # one corrected to compliant, one approved
    assert acc["finding_approval_rate"] == 0.0
    before = _dash(client, auth)["pending_reviews"]
    assert before == sum(e.compliance_label != "compliant" for e in evs.values()) - 1

    rep = client.get("/api/reports/review-disagreement", headers=auth(QM)).json()
    assert {"ai_label": "violation", "human_label": "compliant", "count": 1} in rep["label_matrix"]
    assert next(i for i in rep["items"] if i["item_type"] == "finding")["rejection_rate"] == 1.0
    assert all(c["reviewed"] == 2 for c in rep["criteria"])


def test_playground_and_regression_do_not_change_kpis(db, sf, queue, evaluated, client, auth):
    org = evaluated["org"]
    before = _dash(client, auth)
    reports_before = {p: client.get(f"/api/reports/{p}", headers=auth(QM)).json()
                      for p in ("quality-trends", "complaints", "compliance-issues", "ai-costs", "model-performance")}
    conv_id = evaluated["evs"]["refund_window_violation"].conversation_id
    r = client.post("/api/playground/runs", headers=auth(QM), json={
        "conversation_id": str(conv_id),
        "config_ids": [str(org["configs"]["strict"].id), str(org["configs"]["lenient"].id)]})
    assert r.status_code == 202, r.text
    # regression run on a small gate dataset
    oid = org["org"].id
    dataset = Dataset(org_id=oid, name="g")
    db.add(dataset)
    db.flush()
    for name, s in SCENARIOS.items():
        c = add_scenario(db, oid, name)
        ds.add_item(db, oid, dataset, {"conversation_id": c.id, "expected_label": s["expected_label"],
                                       "expected_score": s["expected_score"]})
    rev = ds.freeze(db, oid, dataset)
    ds.set_gate_dataset(db, oid, rev.id)
    db.commit()
    regression.start_run(db, oid, rev.id, org["configs"]["lenient"].id)
    db.commit()
    jobs.run_until_idle(sf, queue)

    after = _dash(client, auth)
    # the dataset step imported 10 new conversations (not evaluated in production); nothing else may move
    assert after["total_conversations"] == before["total_conversations"] + len(SCENARIOS)
    for k in ("evaluated_conversations", "pending_reviews", "average_quality_score", "potential_violations",
              "human_reviewed", "tokens", "estimated_cost_usd"):
        assert after[k] == before[k], k
    for p, body in reports_before.items():
        assert client.get(f"/api/reports/{p}", headers=auth(QM)).json() == body, p

    # ...but the non-production traces are still inspectable
    pg = client.get("/api/executions?purpose=playground", headers=auth(QM)).json()["items"]
    assert len(pg) == 2 and all(j["llm_calls"] > 0 for j in pg)
    assert client.get(f"/api/executions/{pg[0]['id']}", headers=auth(QM)).status_code == 200
    assert len(client.get("/api/executions?purpose=dataset", headers=auth(QM)).json()["items"]) > 0


def test_playground_compares_side_by_side(db, sf, queue, orgs, client, auth):
    org = orgs["a"]
    conv = add_scenario(db, org["org"].id, "refund_window_violation")
    db.commit()
    h = auth(QM)
    run = client.post("/api/playground/runs", headers=h, json={
        "conversation_id": str(conv.id),
        "config_ids": [str(org["configs"]["strict"].id), str(org["configs"]["lenient"].id)]}).json()
    assert not run["complete"]
    jobs.run_until_idle(sf, queue)
    run = client.get(f"/api/playground/runs/{run['id']}", headers=h).json()
    assert run["complete"] and not run["labels_agree"]
    strict, lenient = (s["evaluation"] for s in run["sides"])
    assert strict["compliance_label"] == "violation" and lenient["compliance_label"] == "compliant"
    assert strict["cost_usd"] > lenient["cost_usd"]
    assert all(s["input_tokens"] > 0 and s["latency_ms"] >= 0 for s in (strict, lenient))
    assert any(c["spread"] > 0 for c in run["criteria"])
    assert client.get("/api/playground/runs", headers=h).json()["items"][0]["id"] == run["id"]
    # playground evaluations are not production
    assert db.execute(select(EvalJob.purpose).where(EvalJob.playground_run_id == run["id"])).scalars().all() == [
        "playground", "playground"]


def test_playground_validation_and_isolation(db, orgs, client, auth):
    a, b = orgs["a"], orgs["b"]
    conv = add_scenario(db, a["org"].id, "compliant_refund")
    db.commit()
    h = auth(QM)
    one = client.post("/api/playground/runs", headers=h, json={
        "conversation_id": str(conv.id), "config_ids": [str(a["configs"]["strict"].id)]})
    assert one.status_code == 422
    same = client.post("/api/playground/runs", headers=h, json={
        "conversation_id": str(conv.id), "config_ids": [str(a["configs"]["strict"].id)] * 2})
    assert same.status_code == 422
    foreign = client.post("/api/playground/runs", headers=h, json={
        "conversation_id": str(conv.id),
        "config_ids": [str(a["configs"]["strict"].id), str(b["configs"]["strict"].id)]})
    assert foreign.status_code == 404
    assert client.post("/api/playground/runs", headers=auth(AGENT), json={
        "conversation_id": str(conv.id),
        "config_ids": [str(a["configs"]["strict"].id), str(a["configs"]["lenient"].id)]}).status_code == 403


def test_reports_respect_filters_and_isolation(db, evaluated, orgs, client, auth):
    h = auth(QM)
    from app.models import Conversation
    phone = sum(db.get(Conversation, e.conversation_id).channel == "phone" for e in evaluated["evs"].values())
    assert _dash(client, auth, channel="phone")["evaluated_conversations"] == phone
    assert _dash(client, auth, date_from="2000-01-01", date_to="2000-01-02")["evaluated_conversations"] == 0
    assert client.get("/api/dashboard", headers=h, params={"date_from": "2026-02-02", "date_to": "2026-01-01"}
                      ).status_code == 422
    foreign_cfg = orgs["b"]["configs"]["strict"].id
    assert client.get("/api/dashboard", headers=h, params={"config_id": str(foreign_cfg)}).status_code == 404
    # org B sees none of org A's data
    assert client.get("/api/dashboard", headers=auth("qm@bolt.example")).json()["evaluated_conversations"] == 0
    trends = client.get("/api/reports/quality-trends", headers=h, params={"bucket": "week"}).json()["items"]
    assert sum(t["evaluations"] for t in trends) == 4
    comp = client.get("/api/reports/complaints", headers=h).json()["items"]
    assert sum(c["count"] for c in comp) == 4 and len(comp) == 7
    issues = client.get("/api/reports/compliance-issues", headers=h, params={"criterion": "policy_compliance"}).json()
    assert [c["criterion_key"] for c in issues["criteria"]] == ["policy_compliance"]
    assert any(f["policy_ref"] == "refund-window" for f in issues["findings"])
    perf = client.get("/api/reports/model-performance", headers=h).json()["items"]
    assert len(perf) == 1 and perf[0]["failure_rate"] == 0.0 and perf[0]["latency_p95_ms"] is not None
    costs = client.get("/api/reports/ai-costs", headers=h).json()
    assert costs["evaluations"] == 4 and costs["by_day"]
    assert client.get("/api/dashboard", headers=auth(AGENT)).status_code == 403
