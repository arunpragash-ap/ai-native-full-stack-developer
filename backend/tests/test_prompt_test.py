"""Testing a draft prompt on a conversation before publishing it (prompt_test jobs)."""

from sqlalchemy import select

from app.ai.prompts import DEFAULT_TEMPLATES_V1
from app.core import aws
from app.core.config import get_settings
from app.models import EvalJob, Evaluation, OrgSettings, PromptVersion
from app.services import jobs
from tests.conftest import add_scenario

ADMIN, QM, REVIEWER = "admin@acme.example", "qm@acme.example", "reviewer@acme.example"


def _draft(client, auth, marker="Draft rule: cite the policy section."):
    t = {**DEFAULT_TEMPLATES_V1, "system": DEFAULT_TEMPLATES_V1["system"] + "\n" + marker}
    r = client.post("/api/prompts", headers=auth(ADMIN), json={"name": "qa-evaluator", "templates": t})
    assert r.status_code == 201 and r.json()["status"] == "draft"
    return r.json()


def test_draft_prompt_runs_without_touching_production(db, sf, queue, orgs, client, auth):
    org = orgs["a"]
    conv = add_scenario(db, org["org"].id, "refund_window_violation")
    db.commit()
    before = client.get("/api/dashboard", headers=auth(QM)).json()
    draft = _draft(client, auth)

    r = client.post(f"/api/prompts/{draft['id']}/test", headers=auth(ADMIN), json={"conversation_id": str(conv.id)})
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    assert r.json()["purpose"] == "prompt_test"
    jobs.run_until_idle(sf, queue)

    job = db.get(EvalJob, job_id)
    db.refresh(job)
    assert job.status == "succeeded"
    snap = job.execution_snapshot
    assert snap["prompt"]["id"] == draft["id"] and snap["prompt"]["status"] == "draft"
    assert "Draft rule: cite the policy section." in snap["prompt"]["templates"]["system"]
    assert snap["config_id"] == str(org["configs"]["strict"].id)  # production config supplied model + criteria
    assert snap["config_hash"] != org["configs"]["strict"].config_hash  # different effective config
    ev = db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).scalar_one()
    assert ev.purpose == "prompt_test" and ev.compliance_label == "violation"

    # Inspectable: evaluation detail, trace and the prompt's test history
    detail = client.get(f"/api/evaluations/{ev.id}", headers=auth(ADMIN)).json()
    assert detail["purpose"] == "prompt_test" and detail["config"]["prompt"]["version"] == draft["version"]
    assert client.get(f"/api/executions/{job_id}", headers=auth(ADMIN)).json()["stages"]
    tests = client.get(f"/api/prompts/{draft['id']}/tests", headers=auth(ADMIN)).json()["items"]
    assert len(tests) == 1 and tests[0]["evaluation"]["compliance_label"] == "violation"

    # Not production: no KPI, report or review-queue change; production pointer untouched; still a draft
    after = client.get("/api/dashboard", headers=auth(QM)).json()
    assert after == before
    assert client.get("/api/evaluations", headers=auth(QM)).json()["total"] == 0
    db.expire_all()
    assert db.get(OrgSettings, org["org"].id).production_config_id == org["configs"]["strict"].id
    assert db.get(PromptVersion, draft["id"]).status == "draft"


def test_editing_draft_after_test_keeps_test_result_reproducible(db, sf, queue, orgs, client, auth):
    conv = add_scenario(db, orgs["a"]["org"].id, "compliant_refund")
    db.commit()
    draft = _draft(client, auth, "First wording.")
    job_id = client.post(f"/api/prompts/{draft['id']}/test", headers=auth(ADMIN),
                         json={"conversation_id": str(conv.id)}).json()["id"]
    edited = {**DEFAULT_TEMPLATES_V1, "system": "Second wording."}
    assert client.put(f"/api/prompts/{draft['id']}", headers=auth(ADMIN),
                      json={"name": "qa-evaluator", "templates": edited}).status_code == 200
    jobs.run_until_idle(sf, queue)
    snap = db.get(EvalJob, job_id).execution_snapshot
    assert "First wording." in snap["prompt"]["templates"]["system"]
    assert snap["prompt"]["hash"] == draft["content_hash"]


def test_prompt_test_with_explicit_base_config(db, sf, queue, orgs, client, auth):
    org = orgs["a"]
    conv = add_scenario(db, org["org"].id, "refund_window_violation")
    db.commit()
    draft = _draft(client, auth)
    r = client.post(f"/api/prompts/{draft['id']}/test", headers=auth(ADMIN),
                    json={"conversation_id": str(conv.id), "base_config_id": str(org["configs"]["lenient"].id)})
    assert r.status_code == 202
    jobs.run_until_idle(sf, queue)
    ev = db.execute(select(Evaluation).where(Evaluation.job_id == r.json()["id"])).scalar_one()
    assert ev.compliance_label == "compliant"  # the lenient base model, with the draft prompt


def test_prompt_test_permissions_and_isolation(db, orgs, client, auth):
    a, b = orgs["a"], orgs["b"]
    conv_a = add_scenario(db, a["org"].id, "compliant_refund")
    conv_b = add_scenario(db, b["org"].id, "compliant_refund")
    db.commit()
    draft = _draft(client, auth)
    url = f"/api/prompts/{draft['id']}/test"
    assert client.post(url, headers=auth(REVIEWER), json={"conversation_id": str(conv_a.id)}).status_code == 403
    assert client.post(url, headers=auth(QM), json={"conversation_id": str(conv_a.id)}).status_code == 403
    assert client.post(url, headers=auth(ADMIN), json={"conversation_id": str(conv_b.id)}).status_code == 404
    assert client.post(url, headers=auth(ADMIN), json={"conversation_id": str(conv_a.id),
                                                       "base_config_id": str(b["configs"]["strict"].id)}).status_code == 404
    assert client.post(f"/api/prompts/{b['prompt'].id}/test", headers=auth(ADMIN),
                       json={"conversation_id": str(conv_a.id)}).status_code == 404
    assert client.get(f"/api/prompts/{b['prompt'].id}/tests", headers=auth(ADMIN)).status_code == 404


def test_download_link_uses_public_endpoint(monkeypatch):
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://localstack:4566")
    monkeypatch.setenv("S3_PUBLIC_ENDPOINT_URL", "http://localhost:4566")
    get_settings.cache_clear()
    aws.reset_clients()
    try:
        url = aws.presigned_get("org/x/kb/doc.md")
        assert url.startswith("http://localhost:4566/"), url
    finally:
        monkeypatch.undo()  # restore the test environment before rebuilding cached settings and clients
        get_settings.cache_clear()
        aws.reset_clients()
