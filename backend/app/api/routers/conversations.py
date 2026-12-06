from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import serializers as S
from app.core.db import get_db
from app.core.errors import NotFound
from app.core.tenancy import TenantContext, require
from app.models import Conversation, Evaluation, Review
from app.repos import get_owned, scoped
from app.services import ingestion

router = APIRouter(prefix="/api", tags=["conversations"])


@router.post("/conversations/import", status_code=201)
def import_conversations(file: UploadFile = File(...), format: str | None = Form(None),
                         ctx: TenantContext = Depends(require("conversation:write")),
                         db: Session = Depends(get_db)):
    result = ingestion.import_file(db, ctx.org_id, file.filename or "upload", file.file.read(), format)
    db.commit()
    return result


@router.get("/conversations")
def list_conversations(channel: str | None = None, agent_user_id: str | None = None, q: str | None = None,
                       limit: int = Query(50, le=200), offset: int = 0,
                       ctx: TenantContext = Depends(require("conversation:read")), db: Session = Depends(get_db)):
    stmt = scoped(Conversation, ctx)
    if channel:
        stmt = stmt.where(Conversation.channel == channel)
    if agent_user_id:
        stmt = stmt.where(Conversation.agent_user_id == agent_user_id)
    if q:
        stmt = stmt.where(Conversation.subject.ilike(f"%{q}%") | Conversation.external_id.ilike(f"%{q}%"))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar()
    rows = db.execute(stmt.order_by(Conversation.created_at.desc()).limit(limit).offset(offset)).scalars().all()
    latest = _latest_evals(db, ctx.org_id, [c.id for c in rows])
    items = []
    for c in rows:
        d = S.conversation(c)
        ev = latest.get(c.id)
        d["latest_evaluation"] = ({"id": str(ev.id), "overall_score": ev.overall_score,
                                   "compliance_label": ev.compliance_label, "passed": ev.passed} if ev else None)
        items.append(d)
    return {"total": total, "items": items}


def _latest_evals(db: Session, org_id, conv_ids, purpose: str = "production") -> dict:
    if not conv_ids:
        return {}
    rows = db.execute(select(Evaluation).where(Evaluation.org_id == org_id, Evaluation.purpose == purpose,
                                               Evaluation.conversation_id.in_(conv_ids))
                      .order_by(Evaluation.created_at)).scalars().all()
    return {e.conversation_id: e for e in rows}


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, ctx: TenantContext = Depends(require("conversation:read")),
                     db: Session = Depends(get_db)):
    c = get_owned(db, Conversation, conversation_id, ctx, what="Conversation")
    d = S.conversation(c, with_messages=True)
    evals = db.execute(select(Evaluation).where(Evaluation.conversation_id == c.id, Evaluation.org_id == ctx.org_id)
                       .order_by(Evaluation.created_at.desc())).scalars().all()
    d["evaluations"] = [{"id": str(e.id), "purpose": e.purpose, "config_name": e.config_snapshot.get("config_name"),
                         "overall_score": e.overall_score, "compliance_label": e.compliance_label,
                         "created_at": S._dt(e.created_at)} for e in evals]
    return d


# ---------- Support Agent self-service ----------

@router.get("/me/conversations")
def my_conversations(ctx: TenantContext = Depends(require("self:read")), db: Session = Depends(get_db)):
    rows = db.execute(scoped(Conversation, ctx).where(Conversation.agent_user_id == ctx.user_id)
                      .order_by(Conversation.created_at.desc())).scalars().all()
    out = []
    for c in rows:
        d = S.conversation(c)
        reviewed = db.execute(
            select(Evaluation.id).join(Review, Review.evaluation_id == Evaluation.id)
            .where(Evaluation.conversation_id == c.id, Evaluation.purpose == "production")
            .order_by(Evaluation.created_at.desc()).limit(1)).scalar()
        d["reviewed_evaluation_id"] = str(reviewed) if reviewed else None
        out.append(d)
    return {"items": out}


@router.get("/me/evaluations/{evaluation_id}")
def my_evaluation(evaluation_id: str, ctx: TenantContext = Depends(require("self:read")),
                  db: Session = Depends(get_db)):
    ev = get_owned(db, Evaluation, evaluation_id, ctx, what="Evaluation")
    conv = db.get(Conversation, ev.conversation_id)
    review = db.execute(select(Review).where(Review.evaluation_id == ev.id)
                        .order_by(Review.created_at.desc()).limit(1)).scalar_one_or_none()
    if conv.agent_user_id != ctx.user_id or review is None or ev.purpose != "production":
        raise NotFound("Evaluation not found")
    return {"conversation": S.conversation(conv, with_messages=True),
            "final": {"overall_score": review.human_overall_score, "passed": review.human_passed,
                      "compliance_label": review.human_label, "feedback": review.feedback,
                      "decision": review.decision},
            "criteria": [{"criterion_key": s.criterion_key,
                          "score": next((o.human_score for o in review.overrides if o.criterion_score_id == s.id),
                                        s.score),
                          "explanation": s.explanation} for s in ev.criterion_scores]}
