"""Evaluation jobs. Postgres owns job state and the retry budget; SQS only carries {job_id}.

See docs/sequence-diagrams.md flows 4 and 5.
"""

import logging
import threading
import time
import uuid
from datetime import timedelta

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.ai.graph import Cancelled, PipelineDeps, PipelineFailed, run_pipeline
from app.core.config import get_settings
from app.core.db import utcnow
from app.core.errors import Conflict, Invalid
from app.models import (
    AiExecution,
    Claim,
    Conversation,
    CriterionScore,
    EvalJob,
    Evaluation,
    ModelConfig,
    PolicyFinding,
)
from app.models.evaluation import TERMINAL_JOB_STATUSES
from app.repos import get_owned
from app.services import knowledge
from app.services.config_service import build_execution_snapshot

log = logging.getLogger("app.jobs")
PURPOSES = {"production", "playground", "dataset", "consistency", "prompt_test"}


# ---------------- enqueue ----------------

def create_job(db: Session, org_id: uuid.UUID, conversation_id, config_id, *, purpose: str = "production",
               idempotency_key: str | None = None, created_by: uuid.UUID | None = None,
               regression_run_id: uuid.UUID | None = None, playground_run_id: uuid.UUID | None = None,
               prompt_override=None) -> tuple[EvalJob, bool]:
    """Returns (job, created). Same idempotency key -> same job. Identical active job -> 409."""
    if purpose not in PURPOSES:
        raise Invalid(f"purpose must be one of {sorted(PURPOSES)}")
    conv = get_owned(db, Conversation, conversation_id, org_id, what="Conversation")
    cfg = get_owned(db, ModelConfig, config_id, org_id, what="Model config")
    if idempotency_key:
        existing = db.execute(select(EvalJob).where(EvalJob.org_id == org_id,
                                                    EvalJob.idempotency_key == idempotency_key)).scalar_one_or_none()
        if existing:
            return existing, False
    job = EvalJob(org_id=org_id, purpose=purpose, conversation_id=conv.id, model_config_id=cfg.id,
                  regression_run_id=regression_run_id, playground_run_id=playground_run_id,
                  idempotency_key=idempotency_key, created_by=created_by, status="pending",
                  max_attempts=get_settings().job_max_attempts,
                  execution_snapshot=build_execution_snapshot(db, cfg, purpose=purpose,
                                                              prompt_override=prompt_override))
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
    except IntegrityError as exc:
        if "uq_job_active_duplicate" in str(exc.orig):
            raise Conflict("An identical evaluation is already pending or running",
                           code="duplicate_active_job") from exc
        if "uq_job_idempotency" in str(exc.orig):
            existing = db.execute(select(EvalJob).where(EvalJob.org_id == org_id,
                                                        EvalJob.idempotency_key == idempotency_key)).scalar_one()
            return existing, False
        raise
    return job, True


def cancel_job(db: Session, job: EvalJob) -> EvalJob:
    if job.status in TERMINAL_JOB_STATUSES:
        raise Conflict(f"Job is already {job.status}", code="job_terminal")
    if job.status in ("pending", "queued"):
        job.status = "cancelled"
        job.finished_at = utcnow()
    job.cancel_requested = True
    db.flush()
    return job


def retry_job(db: Session, job: EvalJob) -> EvalJob:
    if job.status not in ("failed", "cancelled"):
        raise Conflict("Only failed or cancelled jobs can be retried", code="job_not_retryable")
    _reset(job)
    db.flush()
    return job


def recover_failed(db: Session, org_id: uuid.UUID) -> int:
    jobs = db.execute(select(EvalJob).where(EvalJob.org_id == org_id, EvalJob.status == "failed")).scalars().all()
    for j in jobs:
        _reset(j)
    db.flush()
    return len(jobs)


def _reset(job: EvalJob) -> None:
    job.status = "pending"
    job.attempts = 0
    job.cancel_requested = False
    job.next_attempt_at = None
    job.lease_token = None
    job.lease_until = None
    job.finished_at = None


# ---------------- outbox dispatcher ----------------

def dispatch_once(session_factory: sessionmaker, queue, limit: int = 50) -> int:
    with session_factory() as db:
        jobs = db.execute(
            select(EvalJob).where(EvalJob.status == "pending",
                                  (EvalJob.next_attempt_at.is_(None)) | (EvalJob.next_attempt_at <= utcnow()))
            .order_by(EvalJob.created_at).limit(limit).with_for_update(skip_locked=True)
        ).scalars().all()
        for job in jobs:
            queue.send(job.id)
            job.status = "queued"
            job.enqueued_at = utcnow()
        db.commit()
        return len(jobs)


# ---------------- worker ----------------

_CLAIM_SQL = text("""
UPDATE eval_jobs
SET status = 'running', lease_token = :token, lease_until = now() + make_interval(secs => :lease),
    attempts = attempts + 1, started_at = COALESCE(started_at, now())
WHERE id = :id AND cancel_requested = false
  AND (status IN ('pending', 'queued') OR (status = 'running' AND lease_until < now()))
RETURNING id
""")


def claim(db: Session, job_id: uuid.UUID) -> uuid.UUID | None:
    token = uuid.uuid4()
    row = db.execute(_CLAIM_SQL, {"token": token, "lease": get_settings().job_lease_seconds, "id": job_id}).first()
    db.commit()
    return token if row else None


def renew_lease(session_factory: sessionmaker, job_id: uuid.UUID, token: uuid.UUID) -> bool:
    with session_factory() as db:
        row = db.execute(text("UPDATE eval_jobs SET lease_until = now() + make_interval(secs => :lease) "
                              "WHERE id = :id AND lease_token = :token AND status = 'running' RETURNING id"),
                         {"lease": get_settings().job_lease_seconds, "id": job_id, "token": token}).first()
        db.commit()
        return row is not None


class _Heartbeat(threading.Thread):
    def __init__(self, session_factory, queue, msg, job_id, token):
        super().__init__(daemon=True)
        self.args_ = (session_factory, queue, msg, job_id, token)
        self.stop_event = threading.Event()

    def run(self):
        session_factory, queue, msg, job_id, token = self.args_
        interval = get_settings().job_heartbeat_seconds
        while not self.stop_event.wait(interval):
            if not renew_lease(session_factory, job_id, token):
                return
            if msg is not None:
                try:
                    queue.extend(msg.receipt, get_settings().job_lease_seconds)
                except Exception:  # noqa: BLE001 - visibility extension is best effort
                    log.warning("could not extend message visibility", extra={"job_id": str(job_id)})


def process_message(session_factory: sessionmaker, queue, msg) -> str:
    """Handle one queue message. Returns the outcome for logging/tests."""
    outcome = process_job(session_factory, msg.job_id, queue=queue, msg=msg)
    queue.delete(msg.receipt)  # DB decides retries; the dispatcher re-sends when a retry is due
    return outcome


def process_job(session_factory: sessionmaker, job_id: uuid.UUID, *, queue=None, msg=None,
                token: uuid.UUID | None = None) -> str:
    with session_factory() as db:
        token = token or claim(db, job_id)
        if token is None:
            return "skipped"
        job = db.get(EvalJob, job_id)
        org_id, snapshot, attempt = job.org_id, job.execution_snapshot, job.attempts
        conv = db.execute(select(Conversation).where(Conversation.id == job.conversation_id,
                                                     Conversation.org_id == org_id)).scalar_one()
        conversation = {"id": str(conv.id), "channel": conv.channel,
                        "messages": [{"id": str(m.id), "speaker_role": m.speaker_role,
                                      "speaker_name": m.speaker_name, "text": m.text} for m in conv.messages]}

    execution_id = uuid.uuid4()

    def search(q: str, k: int) -> list[dict]:
        with session_factory() as s:
            return knowledge.search(s, org_id, q, k)  # org comes from the persisted job, never the message

    def is_cancelled() -> bool:
        with session_factory() as s:
            return bool(s.execute(select(EvalJob.cancel_requested).where(EvalJob.id == job_id)).scalar())

    def trace(row: dict) -> None:
        with session_factory() as s:
            s.add(AiExecution(org_id=org_id, job_id=job_id, execution_id=execution_id, attempt=attempt,
                              prompt_version=f"{snapshot['prompt']['name']} v{snapshot['prompt']['version']}",
                              **{k: row.get(k) for k in ("stage", "provider", "model_id", "status", "error")},
                              latency_ms=row.get("latency_ms", 0), input_tokens=row.get("input_tokens", 0),
                              output_tokens=row.get("output_tokens", 0), cost_usd=row.get("cost_usd", 0.0),
                              detail=row.get("detail", {})))
            s.commit()

    deps = PipelineDeps(search=search, is_cancelled=is_cancelled, trace=trace,
                        min_retrieval_score=get_settings().retrieval_min_score)
    hb = _Heartbeat(session_factory, queue, msg, job_id, token)
    hb.start()
    t0 = time.perf_counter()
    try:
        state = run_pipeline(deps, snapshot, conversation)
        wall_ms = int((time.perf_counter() - t0) * 1000)
        return _finalize_success(session_factory, job_id, token, state, wall_ms)
    except Cancelled:
        return _finalize_cancelled(session_factory, job_id, token)
    except PipelineFailed as exc:
        return _finalize_failure(session_factory, job_id, token, str(exc), exc.kind, exc.transient)
    except Exception as exc:  # noqa: BLE001 - unexpected errors are retried within the budget
        log.exception("pipeline crashed", extra={"job_id": str(job_id)})
        return _finalize_failure(session_factory, job_id, token, f"{type(exc).__name__}: {exc}", "crash", True)
    finally:
        hb.stop_event.set()


def _finalize_success(session_factory, job_id, token, state: dict, wall_ms: int) -> str:
    with session_factory() as db:
        row = db.execute(text("UPDATE eval_jobs SET status='succeeded', finished_at=now(), lease_token=NULL, "
                              "last_error=NULL, error_kind=NULL "
                              "WHERE id=:id AND lease_token=:t AND cancel_requested=false RETURNING id"),
                         {"id": job_id, "t": token}).first()
        if row is None:
            db.rollback()
            return _finalize_cancelled(session_factory, job_id, token) or "lost_lease"
        job = db.get(EvalJob, job_id)
        snap = job.execution_snapshot
        res = state["result"]
        usage = state["usage"]
        ev = Evaluation(org_id=job.org_id, job_id=job.id, conversation_id=job.conversation_id,
                        model_config_id=job.model_config_id, purpose=job.purpose, config_snapshot=snap,
                        overall_score=res["overall_score"], passed=res["passed"],
                        compliance_label=res["compliance_label"],
                        complaint_category=state.get("complaint_category"), summary=state.get("summary"),
                        injection_flag=state.get("injection_flag", False),
                        validation_warnings=state.get("warnings", []), input_tokens=usage["input_tokens"],
                        output_tokens=usage["output_tokens"], cost_usd=usage["cost_usd"], latency_ms=wall_ms,
                        used_fallback=usage["used_fallback"])
        for s in state["scores"]:
            ev.criterion_scores.append(CriterionScore(
                org_id=job.org_id, criterion_id=uuid.UUID(s["criterion_id"]), criterion_key=s["criterion_key"],
                score=s["score"], model_score=s.get("model_score", s["score"]), passed=s["passed"],
                explanation=s["explanation"],
                evidence_status=s["evidence_status"], message_ids=s["message_ids"],
                citations=_strip(s["citations"])))
        for c, v in zip(state["claims"], state["verdicts"], strict=False):
            ev.claims.append(Claim(org_id=job.org_id, text=c["text"], verdict=v["verdict"],
                                   explanation=v["explanation"], message_ids=c["message_ids"],
                                   citations=_strip(v["citations"])))
        for f in state["findings"]:
            ev.findings.append(PolicyFinding(org_id=job.org_id, **{**f, "citations": _strip(f["citations"])}))
        db.add(ev)
        db.commit()
        run_id = job.regression_run_id
    _after_terminal(session_factory, run_id)
    return "succeeded"


def _strip(cites: list[dict]) -> list[dict]:
    return [{k: v for k, v in c.items() if k != "handle"} for c in cites]


def _finalize_cancelled(session_factory, job_id, token) -> str | None:
    with session_factory() as db:
        row = db.execute(text("UPDATE eval_jobs SET status='cancelled', finished_at=now(), lease_token=NULL "
                              "WHERE id=:id AND lease_token=:t AND cancel_requested=true RETURNING regression_run_id"),
                         {"id": job_id, "t": token}).first()
        db.commit()
    if row:
        _after_terminal(session_factory, row[0])
        return "cancelled"
    return None


def _finalize_failure(session_factory, job_id, token, error: str, kind: str, transient: bool) -> str:
    delay = get_settings().job_retry_delay_s
    with session_factory() as db:
        job = db.execute(select(EvalJob).where(EvalJob.id == job_id, EvalJob.lease_token == token)
                         .with_for_update()).scalar_one_or_none()
        if job is None:
            return "lost_lease"
        job.last_error = error[:2000]
        job.error_kind = kind
        job.lease_token = None
        job.lease_until = None
        if transient and job.attempts < job.max_attempts and not job.cancel_requested:
            job.status = "pending"
            job.next_attempt_at = utcnow() + timedelta(seconds=float(delay) * job.attempts)
            outcome = "retry_scheduled"
        else:
            job.status = "cancelled" if job.cancel_requested else "failed"
            job.finished_at = utcnow()
            outcome = job.status
        run_id = job.regression_run_id
        db.commit()
    if outcome in ("failed", "cancelled"):
        _after_terminal(session_factory, run_id)
    return outcome


def _after_terminal(session_factory, regression_run_id) -> None:
    if regression_run_id is None:
        return
    from app.services import regression
    with session_factory() as db:
        regression.maybe_complete(db, regression_run_id)
        db.commit()


# ---------------- sweeper ----------------

def sweep_once(session_factory: sessionmaker, dlq=None) -> dict:
    """Recover jobs whose worker died (expired lease) and resolve poison messages from the DLQ."""
    recovered = failed = 0
    run_ids = set()
    with session_factory() as db:
        stale = db.execute(select(EvalJob).where(EvalJob.status == "running", EvalJob.lease_until < utcnow())
                           .with_for_update(skip_locked=True)).scalars().all()
        for job in stale:
            job.lease_token = None
            job.lease_until = None
            if job.attempts >= job.max_attempts:
                job.status, job.finished_at = "failed", utcnow()
                job.last_error, job.error_kind = "worker lease expired too many times", "lease_expired"
                failed += 1
                run_ids.add(job.regression_run_id)
            else:
                job.status, job.next_attempt_at = "pending", None
                recovered += 1
        db.commit()
    if dlq is not None:
        for m in dlq.receive(max_messages=10, wait_seconds=0):
            with session_factory() as db:
                job = db.get(EvalJob, m.job_id)
                if job and job.status not in TERMINAL_JOB_STATUSES:
                    job.status, job.finished_at = "failed", utcnow()
                    job.last_error, job.error_kind = "message moved to DLQ", "dlq"
                    job.lease_token = None
                    failed += 1
                    run_ids.add(job.regression_run_id)
                db.commit()
            dlq.delete(m.receipt)
    for rid in run_ids:
        _after_terminal(session_factory, rid)
    return {"recovered": recovered, "failed": failed}


def run_until_idle(session_factory: sessionmaker, queue, max_rounds: int = 50) -> None:
    """Synchronous drain used by tests, the seeder and single-process local runs."""
    for _ in range(max_rounds):
        dispatch_once(session_factory, queue)
        msgs = queue.receive(max_messages=10, wait_seconds=0)
        if not msgs:
            with session_factory() as db:
                due = db.execute(select(EvalJob.id).where(EvalJob.status == "pending",
                                                          (EvalJob.next_attempt_at.is_(None))
                                                          | (EvalJob.next_attempt_at <= utcnow())).limit(1)).first()
            if not due:
                return
            continue
        for m in msgs:
            process_message(session_factory, queue, m)
