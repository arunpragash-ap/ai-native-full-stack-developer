"""Try a prompt version (usually an unpublished draft) on one conversation before publishing it.

Runs as a `prompt_test` job: the base configuration supplies model, criteria and temperature, the
prompt under test replaces its prompt. Not production, so it never reaches dashboard KPIs, reports
or the review queue, and it never changes the production configuration.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Invalid
from app.models import Conversation, EvalJob, Evaluation, ModelConfig, OrgSettings, PromptVersion
from app.repos import get_owned
from app.services import jobs


def start(db: Session, org_id: uuid.UUID, prompt_id, conversation_id, base_config_id=None,
          user_id=None) -> EvalJob:
    prompt = get_owned(db, PromptVersion, prompt_id, org_id, what="Prompt version")
    conv = get_owned(db, Conversation, conversation_id, org_id, what="Conversation")
    if base_config_id:
        cfg = get_owned(db, ModelConfig, base_config_id, org_id, what="Model config")
    else:
        settings = db.get(OrgSettings, org_id)
        if not settings or not settings.production_config_id:
            raise Invalid("No production configuration is set; choose a base configuration")
        cfg = db.get(ModelConfig, settings.production_config_id)
    job, _ = jobs.create_job(db, org_id, conv.id, cfg.id, purpose="prompt_test", created_by=user_id,
                             prompt_override=prompt)
    return job


def list_tests(db: Session, org_id: uuid.UUID, prompt_id, limit: int = 20) -> list[dict]:
    prompt = get_owned(db, PromptVersion, prompt_id, org_id, what="Prompt version")
    rows = db.execute(
        select(EvalJob, Evaluation, Conversation.subject)
        .outerjoin(Evaluation, Evaluation.job_id == EvalJob.id)
        .join(Conversation, Conversation.id == EvalJob.conversation_id)
        .where(EvalJob.org_id == org_id, EvalJob.purpose == "prompt_test",
               EvalJob.execution_snapshot["prompt"]["id"].astext == str(prompt.id))
        .order_by(EvalJob.created_at.desc()).limit(limit)).all()
    return [{"job_id": str(j.id), "status": j.status, "error": j.last_error, "conversation_id": str(j.conversation_id),
             "conversation_subject": subject, "base_config": j.execution_snapshot["config_name"],
             "prompt_hash": j.execution_snapshot["prompt"]["hash"], "created_at": j.created_at.isoformat(),
             "evaluation": {"id": str(e.id), "overall_score": e.overall_score, "compliance_label": e.compliance_label,
                            "cost_usd": e.cost_usd, "latency_ms": e.latency_ms} if e else None}
            for j, e, subject in rows]
