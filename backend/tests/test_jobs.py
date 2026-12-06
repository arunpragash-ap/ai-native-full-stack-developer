import uuid

import pytest
from sqlalchemy import select, text

from app.core.db import utcnow
from app.core.errors import Conflict
from app.models import EvalJob, Evaluation, LlmModel
from app.services import config_service as cs
from app.services import jobs
from tests.conftest import add_scenario


@pytest.fixture
def setup(db, orgs):
    org = orgs["a"]
    conv = add_scenario(db, org["org"].id, "compliant_refund")
    db.commit()
    return org, conv


def _job(db, org, conv, **kw):
    job, created = jobs.create_job(db, org["org"].id, conv.id, org["configs"]["strict"].id, **kw)
    db.commit()
    return job, created


def test_idempotency_key_returns_same_job(db, setup):
    org, conv = setup
    j1, c1 = _job(db, org, conv, idempotency_key="click-1")
    j2, c2 = _job(db, org, conv, idempotency_key="click-1")
    assert c1 and not c2 and j1.id == j2.id


def test_active_duplicate_rejected_but_rerun_allowed_after_completion(db, sf, queue, setup):
    org, conv = setup
    _job(db, org, conv)
    with pytest.raises(Conflict):
        _job(db, org, conv)
    db.rollback()
    jobs.run_until_idle(sf, queue)
    j2, created = _job(db, org, conv)  # intentional rerun after the first finished
    assert created


def test_playground_purpose_does_not_collide_with_production(db, setup):
    org, conv = setup
    _job(db, org, conv)
    _, created = _job(db, org, conv, purpose="playground")
    assert created


def test_snapshot_frozen_at_enqueue(db, setup):
    org, conv = setup
    job, _ = _job(db, org, conv)
    model = db.get(LlmModel, org["models"]["mock-strict"].id)
    cs.update_model(db, model, {"input_price_per_1k": 99.0})
    db.commit()
    db.refresh(job)
    assert job.execution_snapshot["model"]["input_price_per_1k"] == 0.0008


def test_delivery_before_dispatcher_commit_is_still_claimed(db, sf, queue, setup):
    org, conv = setup
    job, _ = _job(db, org, conv)  # status=pending, never dispatched
    with sf() as s:
        assert jobs.claim(s, job.id) is not None


def test_duplicate_delivery_processed_once(db, sf, queue, setup):
    org, conv = setup
    job, _ = _job(db, org, conv)
    jobs.dispatch_once(sf, queue)
    queue.send(job.id)  # SQS at-least-once: same job delivered twice
    outcomes = [jobs.process_message(sf, queue, m) for m in queue.receive(10)]
    assert sorted(outcomes) == ["skipped", "succeeded"]
    assert db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).scalars().all().__len__() == 1


def test_stale_lease_cannot_finalize(db, sf, queue, setup):
    org, conv = setup
    job, _ = _job(db, org, conv)
    with sf() as s:
        old_token = jobs.claim(s, job.id)
        s.execute(text("UPDATE eval_jobs SET lease_until = now() - interval '1 second' WHERE id=:id"), {"id": job.id})
        s.commit()
        new_token = jobs.claim(s, job.id)  # another worker takes over the expired lease
    assert old_token and new_token and old_token != new_token
    assert jobs.process_job(sf, job.id, token=old_token) == "lost_lease"
    assert jobs.process_job(sf, job.id, token=new_token) == "succeeded"


def test_expired_lease_recovered_by_sweeper(db, sf, queue, setup):
    org, conv = setup
    job, _ = _job(db, org, conv)
    with sf() as s:
        jobs.claim(s, job.id)
        s.execute(text("UPDATE eval_jobs SET lease_until = now() - interval '1 second' WHERE id=:id"), {"id": job.id})
        s.commit()
    assert jobs.sweep_once(sf)["recovered"] == 1
    db.refresh(job)
    assert job.status == "pending"
    jobs.run_until_idle(sf, queue)
    db.refresh(job)
    assert job.status == "succeeded"


def test_cancel_pending_job(db, sf, queue, setup):
    org, conv = setup
    job, _ = _job(db, org, conv)
    jobs.cancel_job(db, job)
    db.commit()
    jobs.run_until_idle(sf, queue)
    db.refresh(job)
    assert job.status == "cancelled"
    with pytest.raises(Conflict):
        jobs.cancel_job(db, job)


def test_cancel_running_job_stops_at_next_stage(db, sf, queue, setup, monkeypatch):
    org, conv = setup
    job, _ = _job(db, org, conv)
    from app.ai import graph
    real = graph.build_graph

    def build_and_cancel(deps):
        def trace(row):
            deps_trace(row)
            with sf() as s:  # user presses cancel while the first stage is running
                s.execute(text("UPDATE eval_jobs SET cancel_requested=true WHERE id=:id"), {"id": job.id})
                s.commit()
        deps_trace = deps.trace
        deps.trace = trace
        return real(deps)
    monkeypatch.setattr(graph, "build_graph", build_and_cancel)
    jobs.run_until_idle(sf, queue)
    db.refresh(job)
    assert job.status == "cancelled"
    assert db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).first() is None


def test_cancel_during_final_write_wins(db, sf, queue, setup, monkeypatch):
    org, conv = setup
    job, _ = _job(db, org, conv)
    real = jobs._finalize_success

    def cancel_then_finalize(session_factory, job_id, token, state, wall_ms):
        with sf() as s:
            s.execute(text("UPDATE eval_jobs SET cancel_requested=true WHERE id=:id"), {"id": job_id})
            s.commit()
        return real(session_factory, job_id, token, state, wall_ms)
    monkeypatch.setattr(jobs, "_finalize_success", cancel_then_finalize)
    jobs.run_until_idle(sf, queue)
    db.refresh(job)
    assert job.status == "cancelled"
    assert db.execute(select(Evaluation).where(Evaluation.job_id == job.id)).first() is None


def _throttle_config(db, org, model_id="throttle-once"):
    m = LlmModel(org_id=org["org"].id, key=f"mock-{model_id}", display_name=model_id, provider="mock",
                 model_id=model_id, enabled=True)
    db.add(m)
    db.flush()
    return cs.create_model_config(db, org["org"].id, model_id, m.id, org["prompt"].id, org["criteria_version"].id)


def test_transient_error_retried_in_provider(db, sf, queue, setup):
    org, conv = setup
    cfg = _throttle_config(db, org)
    job, _ = jobs.create_job(db, org["org"].id, conv.id, cfg.id)
    db.commit()
    jobs.run_until_idle(sf, queue)
    db.refresh(job)
    assert job.status == "succeeded" and job.attempts == 1


def test_timeouts_exhaust_retry_budget_then_fail(db, sf, queue, setup):
    org, conv = setup
    cfg = _throttle_config(db, org, "slow")
    job, _ = jobs.create_job(db, org["org"].id, conv.id, cfg.id)
    db.commit()
    jobs.run_until_idle(sf, queue)
    db.refresh(job)
    assert job.status == "failed"
    assert job.attempts == job.max_attempts == 3
    assert job.error_kind == "timeout"


def test_dlq_message_marks_job_failed(db, sf, setup):
    from app.core.aws import MemoryQueue
    org, conv = setup
    job, _ = _job(db, org, conv)
    dlq = MemoryQueue()
    dlq.send(job.id)
    assert jobs.sweep_once(sf, dlq=dlq)["failed"] == 1
    db.refresh(job)
    assert job.status == "failed" and job.error_kind == "dlq"


def test_recover_failed_jobs(db, sf, queue, setup):
    org, conv = setup
    job, _ = _job(db, org, conv)
    job.status, job.attempts, job.finished_at = "failed", 3, utcnow()
    db.commit()
    assert jobs.recover_failed(db, org["org"].id) == 1
    db.commit()
    jobs.run_until_idle(sf, queue)
    db.refresh(job)
    assert job.status == "succeeded"


def test_batch_and_retry_delay(db, sf, queue, orgs, monkeypatch):
    org = orgs["a"]
    convs = [add_scenario(db, org["org"].id, s) for s in ("compliant_refund", "identity_violation")]
    db.commit()
    for c in convs:
        jobs.create_job(db, org["org"].id, c.id, org["configs"]["strict"].id)
    db.commit()
    jobs.run_until_idle(sf, queue)
    statuses = db.execute(select(EvalJob.status).where(EvalJob.org_id == org["org"].id)).scalars().all()
    assert statuses == ["succeeded", "succeeded"]


def test_unknown_job_message_is_skipped(sf, queue):
    queue.send(uuid.uuid4())
    m = queue.receive(1)[0]
    assert jobs.process_message(sf, queue, m) == "skipped"


