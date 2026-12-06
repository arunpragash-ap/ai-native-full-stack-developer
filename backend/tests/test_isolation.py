"""Cross-organization isolation: reads, writes, nested IDs, retrieval, downloads, worker scope."""

from sqlalchemy import select

from app.models import Evaluation
from app.services import jobs, knowledge
from tests.conftest import add_scenario

A_ADMIN, A_QM, A_REVIEWER = "admin@acme.example", "qm@acme.example", "reviewer@acme.example"


def _evaluated(db, sf, queue, org, scenario="refund_window_violation"):
    conv = add_scenario(db, org["org"].id, scenario)
    job, _ = jobs.create_job(db, org["org"].id, conv.id, org["configs"]["strict"].id)
    db.commit()
    jobs.run_until_idle(sf, queue)
    return conv, db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).scalar_one()


def test_cross_org_reads_return_404(db, sf, queue, orgs, client, auth):
    conv_b, ev_b = _evaluated(db, sf, queue, orgs["b"])
    h = auth(A_ADMIN)
    for url in (f"/api/conversations/{conv_b.id}", f"/api/evaluations/{ev_b.id}", f"/api/jobs/{ev_b.job_id}",
                f"/api/executions/{ev_b.job_id}", f"/api/kb/documents/{orgs['b']['docs'][0].id}"):
        assert client.get(url, headers=h).status_code == 404, url


def test_lists_only_show_own_org(db, sf, queue, orgs, client, auth):
    _evaluated(db, sf, queue, orgs["a"])
    _evaluated(db, sf, queue, orgs["b"])
    h = auth(A_ADMIN)
    convs = client.get("/api/conversations", headers=h).json()["items"]
    assert len(convs) == 1
    titles = {d["title"] for d in client.get("/api/kb/documents", headers=h).json()["items"]}
    assert "Contract and Cancellation Policy" not in titles  # org B (telecom) document


def test_cross_org_writes_rejected(db, sf, queue, orgs, client, auth):
    conv_b, ev_b = _evaluated(db, sf, queue, orgs["b"])
    h = auth(A_ADMIN)
    # Evaluate org B's conversation with org A's config
    r = client.post("/api/evaluations", headers=h, json={"conversation_id": str(conv_b.id)})
    assert r.status_code == 404
    # Review org B's evaluation
    r = client.post(f"/api/evaluations/{ev_b.id}/reviews", headers=h, json={"decision": "approved"})
    assert r.status_code == 404
    # Cancel org B's job
    assert client.post(f"/api/jobs/{ev_b.job_id}/cancel", headers=h).status_code == 404
    # Promote org B's config
    r = client.post(f"/api/model-configs/{orgs['b']['configs']['lenient'].id}/promote", headers=h)
    assert r.status_code == 404


def test_nested_ids_from_other_org_rejected(db, sf, queue, orgs, client, auth):
    conv_b, ev_b = _evaluated(db, sf, queue, orgs["b"])
    _, ev_a = _evaluated(db, sf, queue, orgs["a"])
    h = auth(A_QM)
    # Org A evaluation with org B config
    conv_a = add_scenario(db, orgs["a"]["org"].id, "compliant_refund")
    db.commit()
    r = client.post("/api/evaluations", headers=h,
                    json={"conversation_id": str(conv_a.id), "config_id": str(orgs["b"]["configs"]["strict"].id)})
    assert r.status_code == 404
    # Org A dataset item pointing at org B conversation
    ds_id = client.post("/api/datasets", headers=h, json={"name": "x"}).json()["id"]
    r = client.post(f"/api/datasets/{ds_id}/items", headers=h,
                    json={"conversation_id": str(conv_b.id), "expected_label": "compliant", "expected_score": 80})
    assert r.status_code == 404
    # Review of org A evaluation that overrides a criterion score belonging to org B's evaluation
    r = client.post(f"/api/evaluations/{ev_a.id}/reviews", headers=h, json={
        "decision": "corrected", "overrides": [{"criterion_score_id": str(ev_b.criterion_scores[0].id), "score": 10}]})
    assert r.status_code == 422
    # Model config built from org B prompt
    r = client.post("/api/model-configs", headers=auth(A_ADMIN), json={
        "name": "mixed", "llm_model_id": str(orgs["a"]["models"]["mock-strict"].id),
        "prompt_version_id": str(orgs["b"]["prompt"].id),
        "criteria_set_version_id": str(orgs["a"]["criteria_version"].id)})
    assert r.status_code == 404


def test_retrieval_never_returns_other_org_chunks(db, orgs):
    b_doc_ids = {str(d.id) for d in orgs["b"]["docs"]}
    for q in ("early termination fee contract", "roaming per day", "refund policy days"):
        hits = knowledge.search(db, orgs["a"]["org"].id, q, 10)
        assert hits and not ({h["document_id"] for h in hits} & b_doc_ids)


def test_presigned_download_requires_ownership(orgs, client, auth, db):
    from app.services import knowledge as k
    doc = k.ingest_document(db, orgs["b"]["org"].id, "Secret", "policy", "s.md", b"# A\nsecret text")
    db.commit()
    assert client.get(f"/api/kb/documents/{doc.id}/download", headers=auth(A_ADMIN)).status_code == 404
    r = client.get(f"/api/kb/documents/{doc.id}/download", headers=auth("admin@bolt.example"))
    assert r.status_code == 200 and "org/" + str(orgs["b"]["org"].id) in r.json()["url"]


def test_worker_retrieval_is_scoped_to_job_org(db, sf, queue, orgs):
    """Org A has no 'early termination' policy; an org A job must not cite org B's telecom documents."""
    conv, ev = _evaluated(db, sf, queue, orgs["a"], "compliant_refund")
    b_docs = {str(d.id) for d in orgs["b"]["docs"]}
    cited = {c["document_id"] for s in ev.criterion_scores for c in s.citations}
    cited |= {c["document_id"] for c in ev.claims for c in c.citations}
    assert cited and not (cited & b_docs)


def test_super_admin_needs_org_header_and_is_audited(orgs, client, auth, db):
    h = auth("superadmin@platform.example")
    assert client.get("/api/conversations", headers=h).status_code == 403
    hb = {**h, "X-Org-Id": str(orgs["b"]["org"].id)}
    assert client.get("/api/conversations", headers=hb).status_code == 200
    r = client.post("/api/datasets", headers=hb, json={"name": "audited"})
    assert r.status_code == 201
    from app.models import AuditLog
    assert db.execute(select(AuditLog).where(AuditLog.action == "super_admin_write")).first()


def test_agent_sees_only_own_reviewed_evaluations(db, sf, queue, orgs, client, auth):
    org = orgs["a"]
    from app.seed.scenarios import scenario_conversation
    from app.services import ingestion
    mine = ingestion.store_conversation(db, org["org"].id, scenario_conversation("compliant_refund",
                                                                                 "agent@acme.example"), "seed", None, [])
    other = ingestion.store_conversation(db, org["org"].id, scenario_conversation("identity_violation",
                                                                                  "agent2@acme.example"), "seed", None, [])
    db.commit()
    evs = {}
    for c in (mine, other):
        job, _ = jobs.create_job(db, org["org"].id, c.id, org["configs"]["strict"].id)
        db.commit()
        jobs.run_until_idle(sf, queue)
        evs[c.id] = db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).scalar_one()
    h = auth("agent@acme.example")
    items = client.get("/api/me/conversations", headers=h).json()["items"]
    assert [i["id"] for i in items] == [str(mine.id)]
    # Not reviewed yet: hidden
    assert client.get(f"/api/me/evaluations/{evs[mine.id].id}", headers=h).status_code == 404
    client.post(f"/api/evaluations/{evs[mine.id].id}/reviews", headers=auth(A_REVIEWER),
                json={"decision": "approved", "feedback": "Great job citing the policy."})
    r = client.get(f"/api/me/evaluations/{evs[mine.id].id}", headers=h)
    assert r.status_code == 200 and r.json()["final"]["feedback"] == "Great job citing the policy."
    # Colleague's evaluation, even if reviewed: 404
    client.post(f"/api/evaluations/{evs[other.id].id}/reviews", headers=auth(A_REVIEWER), json={"decision": "approved"})
    assert client.get(f"/api/me/evaluations/{evs[other.id].id}", headers=h).status_code == 404
    # Agents cannot use org-wide endpoints
    assert client.get("/api/conversations", headers=h).status_code == 403
    assert client.get("/api/kb/search?q=refund", headers=h).status_code == 403
