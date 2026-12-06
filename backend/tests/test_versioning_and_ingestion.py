import json

import pytest

from app.ai.prompts import DEFAULT_TEMPLATES_V1
from app.core.errors import Conflict
from app.models import CriteriaSet
from app.services import config_service as cs
from app.services import ingestion
from app.services.config_service import current_config_hash

ADMIN = "admin@acme.example"


# ---------- prompt versioning ----------

def test_prompt_publish_is_immutable_and_versions_increment(orgs, client, auth):
    h = auth(ADMIN)
    v2 = client.post("/api/prompts", headers=h, json={"name": "qa-evaluator", "templates": DEFAULT_TEMPLATES_V1,
                                                      "notes": "v2"}).json()
    assert v2["version"] == 2 and v2["status"] == "draft"
    edited = {**DEFAULT_TEMPLATES_V1, "system": DEFAULT_TEMPLATES_V1["system"] + "\nBe concise."}
    r = client.put(f"/api/prompts/{v2['id']}", headers=h, json={"name": "qa-evaluator", "templates": edited})
    assert r.status_code == 200 and r.json()["content_hash"] != v2["content_hash"]
    assert client.post(f"/api/prompts/{v2['id']}/publish", headers=h).status_code == 200
    r = client.put(f"/api/prompts/{v2['id']}", headers=h, json={"name": "qa-evaluator", "templates": edited})
    assert r.status_code == 409


def test_prompt_template_validation(orgs, client, auth):
    r = client.post("/api/prompts", headers=auth(ADMIN), json={"name": "bad", "templates": {"system": "{% if %}"}})
    assert r.status_code == 422


def test_historical_evaluation_keeps_prompt_and_model(db, sf, queue, orgs):
    from sqlalchemy import select

    from app.models import Evaluation
    from app.services import jobs
    from tests.conftest import add_scenario
    org = orgs["a"]
    conv = add_scenario(db, org["org"].id, "compliant_refund")
    job, _ = jobs.create_job(db, org["org"].id, conv.id, org["configs"]["strict"].id)
    db.commit()
    jobs.run_until_idle(sf, queue)
    cs.create_prompt_version(db, org["org"].id, "qa-evaluator", {**DEFAULT_TEMPLATES_V1, "system": "changed"})
    db.commit()
    ev = db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).scalar_one()
    assert ev.config_snapshot["prompt"]["version"] == 1
    assert ev.config_snapshot["prompt"]["hash"] == org["prompt"].content_hash
    assert ev.config_snapshot["model"]["model_id"] == "strict"
    assert ev.config_snapshot["criteria"]["version"] == 1


# ---------- criteria versioning ----------

def test_criteria_published_version_is_immutable(db, orgs):
    v1 = orgs["a"]["criteria_version"]
    with pytest.raises(Conflict):
        cs.update_draft_criteria(db, v1, [], 70)


def test_new_criteria_version_changes_config_hash(db, orgs):
    org = orgs["a"]
    cset = db.get(CriteriaSet, org["criteria_version"].criteria_set_id)
    items = [{**c, "weight": c["weight"] * 2} for c in
             [{k: getattr(x, k) for k in ("key", "name", "description", "weight", "pass_threshold", "mandatory",
                                           "is_compliance")} for x in org["criteria_version"].criteria]]
    v2 = cs.publish_criteria_version(db, cs.create_criteria_version(db, org["org"].id, cset, items, 70))
    assert v2.version == 2 and v2.content_hash != org["criteria_version"].content_hash
    cfg2 = cs.create_model_config(db, org["org"].id, "strict v2 criteria", org["models"]["mock-strict"].id,
                                  org["prompt"].id, v2.id)
    assert cfg2.config_hash != org["configs"]["strict"].config_hash
    assert current_config_hash(db, org["configs"]["strict"]) == org["configs"]["strict"].config_hash


def test_configs_require_published_versions(db, orgs):
    from app.core.errors import Invalid
    org = orgs["a"]
    draft = cs.create_prompt_version(db, org["org"].id, "qa-evaluator", dict(DEFAULT_TEMPLATES_V1))
    with pytest.raises(Invalid):
        cs.create_model_config(db, org["org"].id, "x", org["models"]["mock-strict"].id, draft.id,
                               org["criteria_version"].id)


def test_editing_used_model_creates_new_registry_row(db, orgs):
    org = orgs["a"]
    m = org["models"]["mock-strict"]
    new = cs.update_model(db, m, {"input_price_per_1k": 1.0})
    assert new.id != m.id and not m.enabled and new.input_price_per_1k == 1.0
    assert current_config_hash(db, org["configs"]["strict"]) == org["configs"]["strict"].config_hash


# ---------- ingestion ----------

def test_import_json_csv_txt(db, orgs, client, auth):
    h = auth("qm@acme.example")
    j = {"conversations": [{"id": "J1", "channel": "email", "subject": "Hi", "agent_email": "agent@acme.example",
                            "messages": [{"role": "customer", "name": "Ann", "timestamp": "2026-03-01T10:00:00Z",
                                          "text": "Hello"},
                                         {"role": "agent", "name": "Sam", "timestamp": "2026-03-01T10:05:00Z",
                                          "text": "Hi Ann"}]}]}
    r = client.post("/api/conversations/import", headers=h,
                    files={"file": ("c.json", json.dumps(j).encode(), "application/json")})
    assert r.status_code == 201 and r.json()["imported"] == 1
    csv_body = ("conversation_id,channel,timestamp,speaker_role,speaker_name,text,agent_email\n"
                "C1,phone,2026-03-01 09:00,caller,Bob,My order is late,agent2@acme.example\n"
                "C1,phone,2026-03-01 09:01,agent,Kim,Let me check,agent2@acme.example\n"
                "C2,chat,,customer,,Hi,\n")
    r = client.post("/api/conversations/import", headers=h, files={"file": ("c.csv", csv_body.encode(), "text/csv")})
    assert r.json()["imported"] == 2
    txt = ("Conversation-ID: T1\nChannel: phone\nAgent: Kim <agent2@acme.example>\nSubject: Billing\n"
           "[2026-03-02 11:00] Customer (Lee): I was charged twice\n"
           "[2026-03-02 11:01] Agent (Kim): Sorry about that, I see the duplicate\n"
           "and I have refunded it.\n---\nChannel: chat\nCustomer: Hi\nAgent: Hello\n")
    r = client.post("/api/conversations/import", headers=h, files={"file": ("c.txt", txt.encode(), "text/plain")})
    assert r.json()["imported"] == 2
    t1 = next(c for c in client.get("/api/conversations?q=T1", headers=h).json()["items"])
    detail = client.get(f"/api/conversations/{t1['id']}", headers=h).json()
    assert detail["channel"] == "phone" and detail["agent_user_id"] is not None
    assert detail["messages"][0]["speaker_name"] == "Lee" and detail["messages"][0]["ts"].startswith("2026-03-02T11:00")
    assert detail["messages"][1]["text"].endswith("refunded it.")


def test_agent_from_other_org_is_not_assigned(db, orgs):
    data = json.dumps({"channel": "chat", "agent_email": "agent@bolt.example",
                       "messages": [{"role": "agent", "text": "hi"}]}).encode()
    res = ingestion.import_file(db, orgs["a"]["org"].id, "x.json", data, store_raw=False)
    assert res["warnings"] and "not found" in res["warnings"][0]


@pytest.mark.parametrize("fmt,data", [
    ("json", b"{not json"), ("csv", b"a,b\n1,2\n"), ("json", b'{"channel":"fax","messages":[{"role":"agent","text":"x"}]}'),
    ("json", b'{"channel":"chat","messages":[{"role":"wizard","text":"x"}]}'), ("json", b'{"channel":"chat","messages":[]}'),
])
def test_import_rejects_bad_input(db, orgs, fmt, data):
    from app.core.errors import Invalid
    with pytest.raises(Invalid):
        ingestion.import_file(db, orgs["a"]["org"].id, f"x.{fmt}", data, store_raw=False)

