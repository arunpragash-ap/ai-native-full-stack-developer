"""Model comparison playground: one conversation, 2-4 configurations, results side by side.

Jobs run with purpose=playground, so they never touch dashboard KPIs, reports or the review queue.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Invalid
from app.models import Conversation, EvalJob, Evaluation, ModelConfig, PlaygroundRun
from app.repos import get_owned
from app.services import jobs

MIN_CONFIGS, MAX_CONFIGS = 2, 4


def create_run(db: Session, org_id: uuid.UUID, conversation_id, config_ids: list, user_id=None) -> PlaygroundRun:
    ids = list(dict.fromkeys(str(c) for c in config_ids))
    if not MIN_CONFIGS <= len(ids) <= MAX_CONFIGS:
        raise Invalid(f"Choose {MIN_CONFIGS} to {MAX_CONFIGS} different configurations")
    conv = get_owned(db, Conversation, conversation_id, org_id, what="Conversation")
    cfgs = [get_owned(db, ModelConfig, c, org_id, what="Model config") for c in ids]
    run = PlaygroundRun(org_id=org_id, conversation_id=conv.id, config_ids=[str(c.id) for c in cfgs],
                        created_by=user_id)
    db.add(run)
    db.flush()
    for c in cfgs:
        jobs.create_job(db, org_id, conv.id, c.id, purpose="playground", created_by=user_id,
                        playground_run_id=run.id)
    return run


def _side(job: EvalJob, ev: Evaluation | None) -> dict:
    snap = job.execution_snapshot
    out = {"job_id": str(job.id), "status": job.status, "error": job.last_error,
           "config_id": str(job.model_config_id), "config_name": snap.get("config_name"),
           "config_hash": snap.get("config_hash"), "model": snap.get("model", {}).get("display_name")
           or snap.get("model", {}).get("model_id"), "provider": snap.get("model", {}).get("provider"),
           "model_id": snap.get("model", {}).get("model_id"),
           "prompt_version": snap.get("prompt", {}).get("version"), "temperature": snap.get("temperature"),
           "evaluation": None}
    if ev:
        out["evaluation"] = {
            "id": str(ev.id), "overall_score": ev.overall_score, "passed": ev.passed,
            "compliance_label": ev.compliance_label, "summary": ev.summary,
            "input_tokens": ev.input_tokens, "output_tokens": ev.output_tokens, "cost_usd": ev.cost_usd,
            "latency_ms": ev.latency_ms, "used_fallback": ev.used_fallback,
            "criteria": {s.criterion_key: s.score for s in ev.criterion_scores},
            "claims": [{"text": c.text, "verdict": c.verdict} for c in ev.claims],
            "findings": [{"policy_ref": f.policy_ref, "title": f.title, "severity": f.severity,
                          "evidence_status": f.evidence_status} for f in ev.findings],
        }
    return out


def get_run(db: Session, org_id: uuid.UUID, run_id) -> dict:
    run = get_owned(db, PlaygroundRun, run_id, org_id, what="Playground run")
    job_rows = db.execute(select(EvalJob).where(EvalJob.playground_run_id == run.id, EvalJob.org_id == org_id)
                          ).scalars().all()
    evs = {e.job_id: e for e in db.execute(select(Evaluation).where(
        Evaluation.job_id.in_([j.id for j in job_rows]))).scalars().all()}
    order = {c: i for i, c in enumerate(run.config_ids)}
    sides = sorted((_side(j, evs.get(j.id)) for j in job_rows), key=lambda s: order.get(s["config_id"], 99))
    done = [s for s in sides if s["evaluation"]]
    keys = sorted({k for s in done for k in s["evaluation"]["criteria"]})
    criteria = [{"criterion_key": k, "scores": [s["evaluation"]["criteria"].get(k) if s["evaluation"] else None
                                                for s in sides]} for k in keys]
    for row in criteria:
        vals = [v for v in row["scores"] if v is not None]
        row["spread"] = round(max(vals) - min(vals), 1) if len(vals) > 1 else 0.0
    labels = {s["evaluation"]["compliance_label"] for s in done}
    conv = db.get(Conversation, run.conversation_id)
    return {"id": str(run.id), "conversation_id": str(run.conversation_id), "conversation_subject": conv.subject,
            "created_at": run.created_at.isoformat(),
            "complete": all(s["status"] in ("succeeded", "failed", "cancelled") for s in sides),
            "sides": sides, "criteria": criteria, "labels_agree": len(labels) <= 1}


def list_runs(db: Session, org_id: uuid.UUID, limit: int = 30) -> list[dict]:
    rows = db.execute(select(PlaygroundRun, Conversation.subject)
                      .join(Conversation, Conversation.id == PlaygroundRun.conversation_id)
                      .where(PlaygroundRun.org_id == org_id)
                      .order_by(PlaygroundRun.created_at.desc()).limit(limit)).all()
    names = dict(db.execute(select(ModelConfig.id, ModelConfig.name).where(ModelConfig.org_id == org_id)).all())
    return [{"id": str(r.id), "conversation_id": str(r.conversation_id), "conversation_subject": subj,
             "configs": [names.get(uuid.UUID(c), c) for c in r.config_ids], "created_at": r.created_at.isoformat()}
            for r, subj in rows]
