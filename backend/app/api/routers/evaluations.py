from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import serializers as S
from app.core.db import get_db
from app.core.errors import Invalid
from app.core.tenancy import TenantContext, require
from app.models import AiExecution, Conversation, EvalJob, Evaluation, OrgSettings
from app.repos import get_owned, scoped
from app.services import jobs as job_svc
from app.services import review as review_svc

router = APIRouter(prefix="/api", tags=["evaluations"])


class EvaluateIn(BaseModel):
    conversation_id: str
    config_id: str | None = None
    purpose: str = Field("production", pattern=r"^(production|consistency)$")


class BatchIn(BaseModel):
    conversation_ids: list[str] = Field(min_length=1, max_length=500)
    config_id: str | None = None


def _config_or_production(db: Session, ctx: TenantContext, config_id: str | None) -> str:
    if config_id:
        return config_id
    s = db.get(OrgSettings, ctx.org_id)
    if not s or not s.production_config_id:
        raise Invalid("No production configuration is set; pass config_id")
    return str(s.production_config_id)


@router.post("/evaluations")
def evaluate(body: EvaluateIn, idempotency_key: str | None = Header(None),
             ctx: TenantContext = Depends(require("evaluation:run")), db: Session = Depends(get_db)):
    cfg = _config_or_production(db, ctx, body.config_id)
    job, created = job_svc.create_job(db, ctx.org_id, body.conversation_id, cfg, purpose=body.purpose,
                                      idempotency_key=idempotency_key, created_by=ctx.user_id)
    db.commit()
    return JSONResponse(status_code=202 if created else 200, content=S.job(job))


@router.post("/evaluations/batch", status_code=202)
def evaluate_batch(body: BatchIn, ctx: TenantContext = Depends(require("evaluation:run")),
                   db: Session = Depends(get_db)):
    cfg = _config_or_production(db, ctx, body.config_id)
    created, skipped = [], []
    for cid in body.conversation_ids:
        try:
            job, _ = job_svc.create_job(db, ctx.org_id, cid, cfg, created_by=ctx.user_id)
            created.append(str(job.id))
        except Exception as exc:  # noqa: BLE001 - report per item, keep the batch going
            skipped.append({"conversation_id": cid, "reason": getattr(exc, "code", "error")})
    db.commit()
    return {"created": created, "skipped": skipped}


@router.get("/evaluations")
def list_evaluations(purpose: str = "production", label: str | None = None, reviewed: bool | None = None,
                     limit: int = Query(50, le=200), offset: int = 0,
                     ctx: TenantContext = Depends(require("evaluation:read")), db: Session = Depends(get_db)):
    from app.models import Review
    stmt = scoped(Evaluation, ctx).where(Evaluation.purpose == purpose)
    if label:
        stmt = stmt.where(Evaluation.compliance_label == label)
    has_review = select(Review.id).where(Review.evaluation_id == Evaluation.id).exists()
    if reviewed is True:
        stmt = stmt.where(has_review)
    elif reviewed is False:
        stmt = stmt.where(~has_review)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar()
    rows = db.execute(stmt.order_by(Evaluation.created_at.desc()).limit(limit).offset(offset)).scalars().all()
    convs = {c.id: c for c in db.execute(select(Conversation).where(
        Conversation.id.in_([e.conversation_id for e in rows]))).scalars().all()}
    return {"total": total, "items": [
        {"id": str(e.id), "conversation_id": str(e.conversation_id),
         "conversation_subject": convs[e.conversation_id].subject, "channel": convs[e.conversation_id].channel,
         "config_name": e.config_snapshot.get("config_name"), "overall_score": e.overall_score,
         "passed": e.passed, "compliance_label": e.compliance_label, "injection_flag": e.injection_flag,
         "reviewed": review_svc.latest_review(db, e.id) is not None, "created_at": S._dt(e.created_at)}
        for e in rows]}


@router.get("/evaluations/{evaluation_id}")
def get_evaluation(evaluation_id: str, ctx: TenantContext = Depends(require("evaluation:read")),
                   db: Session = Depends(get_db)):
    ev = get_owned(db, Evaluation, evaluation_id, ctx, what="Evaluation")
    out = S.evaluation(ev, review_svc.latest_review(db, ev.id))
    conv = db.get(Conversation, ev.conversation_id)
    out["conversation"] = S.conversation(conv, with_messages=True)
    return out


@router.post("/evaluations/{evaluation_id}/reviews", status_code=201)
def create_review(evaluation_id: str, body: dict, ctx: TenantContext = Depends(require("review:write")),
                  db: Session = Depends(get_db)):
    r = review_svc.create_review(db, ctx.org_id, ctx.user_id, evaluation_id, body)
    db.commit()
    ev = db.get(Evaluation, r.evaluation_id)
    return {"review": S.review_out(r),
            "ai_result": {"overall_score": ev.overall_score, "passed": ev.passed,
                          "compliance_label": ev.compliance_label},
            "human_result": {"overall_score": r.human_overall_score, "passed": r.human_passed,
                             "compliance_label": r.human_label}}


# ---------- jobs ----------

@router.get("/jobs")
def list_jobs(status: str | None = None, purpose: str | None = None, limit: int = Query(50, le=200),
              ctx: TenantContext = Depends(require("evaluation:read")), db: Session = Depends(get_db)):
    stmt = scoped(EvalJob, ctx)
    if status:
        stmt = stmt.where(EvalJob.status == status)
    if purpose:
        stmt = stmt.where(EvalJob.purpose == purpose)
    rows = db.execute(stmt.order_by(EvalJob.created_at.desc()).limit(limit)).scalars().all()
    return {"items": [S.job(j) for j in rows]}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, ctx: TenantContext = Depends(require("evaluation:read")), db: Session = Depends(get_db)):
    j = get_owned(db, EvalJob, job_id, ctx, what="Job")
    d = S.job(j)
    ev = db.execute(select(Evaluation.id).where(Evaluation.job_id == j.id)).scalar()
    d["evaluation_id"] = str(ev) if ev else None
    return d


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: str, ctx: TenantContext = Depends(require("evaluation:run")), db: Session = Depends(get_db)):
    j = get_owned(db, EvalJob, job_id, ctx, what="Job", for_update=True)
    job_svc.cancel_job(db, j)
    db.commit()
    return S.job(j)


@router.post("/jobs/{job_id}/retry")
def retry(job_id: str, ctx: TenantContext = Depends(require("evaluation:run")), db: Session = Depends(get_db)):
    j = get_owned(db, EvalJob, job_id, ctx, what="Job", for_update=True)
    job_svc.retry_job(db, j)
    db.commit()
    return S.job(j)


@router.post("/jobs/recover")
def recover(ctx: TenantContext = Depends(require("evaluation:run")), db: Session = Depends(get_db)):
    n = job_svc.recover_failed(db, ctx.org_id)
    db.commit()
    return {"recovered": n}


# ---------- execution traces (all purposes, incl. playground and regression) ----------

@router.get("/executions")
def list_executions(purpose: str | None = None, limit: int = Query(50, le=200),
                    ctx: TenantContext = Depends(require("evaluation:read")), db: Session = Depends(get_db)):
    stmt = scoped(EvalJob, ctx).where(EvalJob.status.in_(("succeeded", "failed", "cancelled", "running")))
    if purpose:
        stmt = stmt.where(EvalJob.purpose == purpose)
    jobs = db.execute(stmt.order_by(EvalJob.created_at.desc()).limit(limit)).scalars().all()
    agg = {r.job_id: r for r in db.execute(
        select(AiExecution.job_id, func.count().label("calls"), func.sum(AiExecution.input_tokens).label("in_t"),
               func.sum(AiExecution.output_tokens).label("out_t"), func.sum(AiExecution.cost_usd).label("cost"),
               func.sum(AiExecution.latency_ms).label("lat"),
               func.count().filter(AiExecution.status == "error").label("errors"))
        .where(AiExecution.job_id.in_([j.id for j in jobs])).group_by(AiExecution.job_id)).all()}
    out = []
    for j in jobs:
        a = agg.get(j.id)
        out.append({**S.job(j), "llm_calls": a.calls if a else 0, "input_tokens": int(a.in_t or 0) if a else 0,
                    "output_tokens": int(a.out_t or 0) if a else 0, "cost_usd": float(a.cost or 0) if a else 0.0,
                    "llm_latency_ms": int(a.lat or 0) if a else 0, "errors": a.errors if a else 0})
    return {"items": out}


@router.get("/executions/{job_id}")
def get_execution(job_id: str, ctx: TenantContext = Depends(require("evaluation:read")),
                  db: Session = Depends(get_db)):
    j = get_owned(db, EvalJob, job_id, ctx, what="Job")
    rows = db.execute(select(AiExecution).where(AiExecution.job_id == j.id, AiExecution.org_id == ctx.org_id)
                      .order_by(AiExecution.created_at)).scalars().all()
    snap = j.execution_snapshot
    return {"job": S.job(j),
            "snapshot": {"config_name": snap["config_name"], "config_hash": snap["config_hash"],
                         "model": snap["model"], "fallback_model": snap.get("fallback_model"),
                         "prompt": {k: snap["prompt"][k] for k in ("name", "version", "hash")},
                         "criteria_version": snap["criteria"]["version"], "temperature": snap["temperature"]},
            "stages": [{"execution_id": str(r.execution_id), "attempt": r.attempt, "stage": r.stage,
                        "provider": r.provider, "model_id": r.model_id, "prompt_version": r.prompt_version,
                        "status": r.status, "latency_ms": r.latency_ms, "input_tokens": r.input_tokens,
                        "output_tokens": r.output_tokens, "cost_usd": r.cost_usd, "error": r.error,
                        "detail": r.detail, "created_at": S._dt(r.created_at)} for r in rows]}
