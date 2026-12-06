import threading
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.core.errors import Invalid
from app.models import Dataset, OrgSettings, RegressionRun
from app.seed.scenarios import MOCK_STRICT_KNOWN_MISSES, SCENARIOS
from app.services import config_service as cs
from app.services import datasets as ds
from app.services import jobs, regression
from app.services.promotion import GateBlocked, promote
from tests.conftest import add_scenario


@pytest.fixture
def gate(db, orgs):
    """Org A with a frozen gate dataset of the seed scenarios (5 violations, 3 compliant, 1 needs_review).
    These tests check the gate's mechanics with the strict mock as a passing candidate, so the scenarios that
    mock is known to miss are left out; the seeded demo datasets keep them."""
    org = orgs["a"]
    oid = org["org"].id
    dataset = Dataset(org_id=oid, name="Gate set")
    db.add(dataset)
    db.flush()
    for name, s in SCENARIOS.items():
        if name in MOCK_STRICT_KNOWN_MISSES:
            continue
        conv = add_scenario(db, oid, name)
        ds.add_item(db, oid, dataset, {"conversation_id": conv.id, "expected_label": s["expected_label"],
                                       "expected_score": s["expected_score"],
                                       "expected_findings": s["expected_findings"]})
    rev = ds.freeze(db, oid, dataset)
    ds.set_gate_dataset(db, oid, rev.id)
    db.commit()
    return {"org": org, "oid": oid, "rev": rev}


def _clone_strict(db, org, name, temperature):
    """A second careful config (different hash) that should pass the gate."""
    return cs.create_model_config(db, org["org"].id, name, org["models"]["mock-strict"].id, org["prompt"].id,
                                  org["criteria_version"].id, temperature=temperature)


def _run(db, sf, queue, g, cfg_id) -> RegressionRun:
    run = regression.start_run(db, g["oid"], g["rev"].id, cfg_id)
    db.commit()
    jobs.run_until_idle(sf, queue)
    db.expire_all()
    return db.get(RegressionRun, run.id)


def _prod(db, oid):
    db.expire_all()
    return db.get(OrgSettings, oid).production_config_id


def test_cheap_lenient_model_is_blocked(db, sf, queue, gate):
    """The graded scenario: cheaper model marks violations compliant -> regression detected -> no promotion."""
    org = gate["org"]
    run = _run(db, sf, queue, gate, org["configs"]["lenient"].id)
    cand, base = run.metrics["candidate"], run.metrics["baseline"]
    assert run.status == "completed" and run.is_simulated
    assert not run.gate_passed
    assert cand["violation_recall"] == 0.0 and base["violation_recall"] == 1.0
    assert cand["missed_violations"] == 5
    assert cand["total_cost_usd"] < base["total_cost_usd"]  # it IS cheaper
    missed = {i["conversation_id"] for i in run.item_results["candidate"]["missed_violations"]}
    assert len(missed) == 5
    assert any("violation recall 0.00 < 0.90" in r for r in run.gate_reasons)

    with pytest.raises(GateBlocked) as e:
        promote(db, gate["oid"], org["configs"]["lenient"].id, None)
    assert any(r.startswith("latest_run_failed") for r in e.value.details["reasons"])
    assert _prod(db, gate["oid"]) == org["configs"]["strict"].id  # baseline stays live


def test_promote_api_returns_409(db, sf, queue, gate, client, auth):
    org = gate["org"]
    _run(db, sf, queue, gate, org["configs"]["lenient"].id)
    r = client.post(f"/api/model-configs/{org['configs']['lenient'].id}/promote", headers=auth("admin@acme.example"))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "promotion_blocked"
    assert _prod(db, gate["oid"]) == org["configs"]["strict"].id


def test_passing_candidate_can_be_promoted(db, sf, queue, gate):
    org = gate["org"]
    good = _clone_strict(db, org, "Strict v2", 0.1)
    db.commit()
    run = _run(db, sf, queue, gate, good.id)
    assert run.gate_passed, run.gate_reasons
    promote(db, gate["oid"], good.id, None)
    db.commit()
    assert _prod(db, gate["oid"]) == good.id


def test_no_run_means_no_promotion(db, gate):
    org = gate["org"]
    with pytest.raises(GateBlocked) as e:
        promote(db, gate["oid"], org["configs"]["lenient"].id, None)
    assert any(r.startswith("no_run") for r in e.value.details["reasons"])


def test_threshold_change_requires_rerun(db, sf, queue, gate):
    org = gate["org"]
    good = _clone_strict(db, org, "Strict v2", 0.1)
    db.commit()
    assert _run(db, sf, queue, gate, good.id).gate_passed
    settings = db.get(OrgSettings, gate["oid"])
    settings.gate_thresholds = {**settings.gate_thresholds, "score_mae_max": 5.0}
    db.commit()
    with pytest.raises(GateBlocked) as e:
        promote(db, gate["oid"], good.id, None)
    assert any("thresholds or dataset changed" in r for r in e.value.details["reasons"])


def test_baseline_changed_after_run(db, sf, queue, gate):
    org = gate["org"]
    x = _clone_strict(db, org, "Strict X", 0.1)
    y = _clone_strict(db, org, "Strict Y", 0.2)
    db.commit()
    assert _run(db, sf, queue, gate, x.id).gate_passed  # baseline: strict
    assert _run(db, sf, queue, gate, y.id).gate_passed  # baseline: strict
    promote(db, gate["oid"], y.id, None)
    db.commit()
    with pytest.raises(GateBlocked) as e:  # X's pass was earned against the old baseline
        promote(db, gate["oid"], x.id, None)
    assert any(r.startswith("baseline_changed") for r in e.value.details["reasons"])
    assert _prod(db, gate["oid"]) == y.id


def test_newer_failed_run_supersedes_older_pass(db, sf, queue, gate):
    org = gate["org"]
    good = _clone_strict(db, org, "Strict v2", 0.1)
    db.commit()
    passed = _run(db, sf, queue, gate, good.id)
    assert passed.gate_passed
    failed = RegressionRun(**{c.name: getattr(passed, c.name) for c in RegressionRun.__table__.columns
                              if c.name not in ("id", "created_at", "completed_at")})
    failed.gate_passed, failed.gate_reasons = False, ["violation recall 0.60 < 0.90"]
    from app.core.db import utcnow
    failed.completed_at = utcnow()
    db.add(failed)
    db.commit()
    with pytest.raises(GateBlocked) as e:
        promote(db, gate["oid"], good.id, None)
    assert any(r.startswith("latest_run_failed") for r in e.value.details["reasons"])


def test_tampered_config_detected(db, sf, queue, gate):
    org = gate["org"]
    good = _clone_strict(db, org, "Strict v2", 0.1)
    db.commit()
    assert _run(db, sf, queue, gate, good.id).gate_passed
    db.execute(text("UPDATE model_configs SET temperature = 0.9 WHERE id = :id"), {"id": good.id})
    db.commit()
    db.expire_all()
    with pytest.raises(GateBlocked) as e:
        promote(db, gate["oid"], good.id, None)
    assert any(r.startswith("config_changed") for r in e.value.details["reasons"])


def test_concurrent_promotions_only_one_wins(db, sf, queue, gate):
    org = gate["org"]
    x = _clone_strict(db, org, "Strict X", 0.1)
    y = _clone_strict(db, org, "Strict Y", 0.2)
    db.commit()
    _run(db, sf, queue, gate, x.id)
    _run(db, sf, queue, gate, y.id)
    results = {}
    barrier = threading.Barrier(2)

    def attempt(cfg_id):
        with sf() as s:
            barrier.wait()
            try:
                promote(s, gate["oid"], cfg_id, None)
                s.commit()
                results[cfg_id] = "ok"
            except GateBlocked:
                results[cfg_id] = "blocked"
    threads = [threading.Thread(target=attempt, args=(c,)) for c in (x.id, y.id)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results.values()) == ["blocked", "ok"]


def test_no_production_pointer_change_outside_promotion(client, auth, orgs):
    """No API accepts production_config_id: the gate settings endpoint ignores it."""
    org = orgs["a"]
    r = client.put("/api/settings/gate", headers=auth("admin@acme.example"),
                   json={"production_config_id": str(org["configs"]["lenient"].id)})
    assert r.status_code == 200
    assert r.json()["production_config_id"] == str(org["configs"]["strict"].id)


def test_gate_dataset_needs_violations(db, orgs):
    oid = orgs["a"]["org"].id
    dataset = Dataset(org_id=oid, name="All compliant")
    db.add(dataset)
    db.flush()
    for name in ("compliant_refund", "compliant_shipping", "identity_compliant"):
        conv = add_scenario(db, oid, name)
        ds.add_item(db, oid, dataset, {"conversation_id": conv.id, "expected_label": "compliant",
                                       "expected_score": 85})
    rev = ds.freeze(db, oid, dataset)
    with pytest.raises(Invalid):
        ds.set_gate_dataset(db, oid, rev.id)


# ---------- metric math (unit level) ----------

def _item(label, score=60, findings=()):
    return SimpleNamespace(id=label + str(score), conversation_id=object(), expected_label=label,
                           expected_score=score, expected_findings=list(findings), human_label=None)


def _ev(label, score=60):
    return SimpleNamespace(id="e", compliance_label=label, overall_score=score, used_fallback=False, latency_ms=100,
                           cost_usd=0.001, input_tokens=10, output_tokens=5, findings=[])


def test_downgrading_violations_to_needs_review_fails_gate():
    """Loophole check: perfect flagged recall, but zero violation recall."""
    items = [_item("violation") for _ in range(4)] + [_item("compliant") for _ in range(4)]
    cand = regression.compute_metrics(items, {i.conversation_id: _ev(
        "needs_review" if i.expected_label == "violation" else "compliant") for i in items})
    base = regression.compute_metrics(items, {i.conversation_id: _ev(i.expected_label) for i in items})
    m = cand["metrics"]
    assert m["flagged_recall"] == 1.0
    assert m["violation_recall"] == 0.0
    assert m["missed_violations"] == 0 and m["downgraded_violations"] == 4
    reasons = regression.gate_reasons(cand, base, dict(OrgSettings().gate_thresholds or {}) or
                                      __import__("app.models.org", fromlist=["x"]).DEFAULT_GATE_THRESHOLDS,
                                      SimpleNamespace(violation_count=4))
    assert any("violation recall" in r for r in reasons)


def test_zero_violation_dataset_cannot_pass():
    from app.models.org import DEFAULT_GATE_THRESHOLDS
    items = [_item("compliant") for _ in range(3)]
    m = regression.compute_metrics(items, {i.conversation_id: _ev("compliant") for i in items})
    assert m["metrics"]["violation_recall"] is None
    reasons = regression.gate_reasons(m, m, DEFAULT_GATE_THRESHOLDS, SimpleNamespace(violation_count=0))
    assert any(r.startswith("dataset_has_no_violation_items") for r in reasons)


def test_precision_recall_math():
    items = [_item("violation"), _item("violation"), _item("compliant"), _item("compliant")]
    preds = ["violation", "compliant", "violation", "compliant"]
    m = regression.compute_metrics(items, {i.conversation_id: _ev(p) for i, p in zip(items, preds, strict=True)})
    mm = m["metrics"]
    assert mm["violation_recall"] == 0.5 and mm["violation_precision"] == 0.5 and mm["label_accuracy"] == 0.5
    assert len(m["lists"]["missed_violations"]) == 1 and len(m["lists"]["false_alarms"]) == 1


def test_failed_items_count_against_gate():
    from app.models.org import DEFAULT_GATE_THRESHOLDS
    items = [_item("violation") for _ in range(3)] + [_item("compliant") for _ in range(3)]
    evs = {i.conversation_id: _ev(i.expected_label, i.expected_score) for i in items}
    evs.pop(items[0].conversation_id)
    m = regression.compute_metrics(items, evs)
    reasons = regression.gate_reasons(m, m, DEFAULT_GATE_THRESHOLDS, SimpleNamespace(violation_count=3))
    assert any("failed to evaluate" in r for r in reasons)

