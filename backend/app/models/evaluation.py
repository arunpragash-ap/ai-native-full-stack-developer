import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, TimestampMixin

ACTIVE_JOB_STATUSES = ("pending", "queued", "running")
TERMINAL_JOB_STATUSES = ("succeeded", "failed", "cancelled")


class EvalJob(IdMixin, TimestampMixin, Base):
    """Postgres owns job state and the retry budget. SQS only carries {job_id} as a wake-up signal."""

    __tablename__ = "eval_jobs"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(16))  # production | playground | dataset | consistency
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("conversations.id"))
    model_config_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("model_configs.id"))
    regression_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    playground_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    execution_snapshot: Mapped[dict] = mapped_column(JSONB)  # resolved before queuing, never changed
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    enqueued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "idempotency_key", name="uq_job_idempotency"),
        Index(
            "uq_job_active_duplicate",
            "org_id",
            "conversation_id",
            "model_config_id",
            "purpose",
            "regression_run_id",
            "playground_run_id",
            unique=True,
            postgresql_where=text("status IN ('pending','queued','running')"),
            postgresql_nulls_not_distinct=True,
        ),
    )


class Evaluation(IdMixin, TimestampMixin, Base):
    """AI result. Never modified by human review."""

    __tablename__ = "evaluations"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), index=True)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("eval_jobs.id"), unique=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id"), index=True
    )
    model_config_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("model_configs.id"))
    purpose: Mapped[str] = mapped_column(String(16), index=True)
    config_snapshot: Mapped[dict] = mapped_column(JSONB)
    overall_score: Mapped[float] = mapped_column(Float)
    passed: Mapped[bool] = mapped_column(Boolean)
    compliance_label: Mapped[str] = mapped_column(String(16))  # compliant | needs_review | violation
    complaint_category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    injection_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    validation_warnings: Mapped[list] = mapped_column(JSONB, default=list)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    used_fallback: Mapped[bool] = mapped_column(Boolean, default=False)

    criterion_scores: Mapped[list["CriterionScore"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )
    claims: Mapped[list["Claim"]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    findings: Mapped[list["PolicyFinding"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class CriterionScore(IdMixin, Base):
    __tablename__ = "criterion_scores"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evaluations.id", ondelete="CASCADE"), index=True
    )
    criterion_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    criterion_key: Mapped[str] = mapped_column(String(64))
    score: Mapped[float] = mapped_column(Float)
    # The model's own score before scoring.cap_compliance_scores lowered it. Equal to score when not capped;
    # NULL on rows written before this column existed. Human review recomputes the cap from it.
    model_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    passed: Mapped[bool] = mapped_column(Boolean)
    explanation: Mapped[str] = mapped_column(Text)
    evidence_status: Mapped[str] = mapped_column(String(16))  # supported | insufficient
    message_ids: Mapped[list] = mapped_column(JSONB, default=list)
    citations: Mapped[list] = mapped_column(JSONB, default=list)  # [{chunk_id, document_id, title, quote}]


class Claim(IdMixin, Base):
    __tablename__ = "claims"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evaluations.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    verdict: Mapped[str] = mapped_column(String(24))
    explanation: Mapped[str] = mapped_column(Text)
    message_ids: Mapped[list] = mapped_column(JSONB, default=list)
    citations: Mapped[list] = mapped_column(JSONB, default=list)


class PolicyFinding(IdMixin, Base):
    __tablename__ = "policy_findings"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evaluations.id", ondelete="CASCADE"), index=True
    )
    policy_ref: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(8))  # low | medium | high
    confidence: Mapped[float] = mapped_column(Float)
    evidence_status: Mapped[str] = mapped_column(String(16))
    message_ids: Mapped[list] = mapped_column(JSONB, default=list)
    citations: Mapped[list] = mapped_column(JSONB, default=list)


class AiExecution(IdMixin, TimestampMixin, Base):
    __tablename__ = "ai_executions"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("eval_jobs.id"), index=True)
    execution_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)  # one per job attempt
    attempt: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(16))
    model_id: Mapped[str] = mapped_column(String(200))
    prompt_version: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(16))  # ok | error
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
