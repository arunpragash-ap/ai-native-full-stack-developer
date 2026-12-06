import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin


class Dataset(IdMixin, TimestampMixin, Base):
    __tablename__ = "datasets"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class DatasetRevision(IdMixin, TimestampMixin, Base):
    """Frozen, immutable snapshot of a dataset's items."""

    __tablename__ = "dataset_revisions"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("datasets.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    item_count: Mapped[int] = mapped_column(Integer)
    violation_count: Mapped[int] = mapped_column(Integer)
    compliant_count: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("dataset_id", "revision"),)


class DatasetItem(IdMixin, TimestampMixin, Base):
    """revision_id NULL = editable draft item. Non-null = frozen copy belonging to a revision."""

    __tablename__ = "dataset_items"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("datasets.id"), index=True)
    revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dataset_revisions.id"), index=True, nullable=True
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("conversations.id"))
    expected_label: Mapped[str] = mapped_column(String(16))
    expected_score: Mapped[float] = mapped_column(Float)
    expected_findings: Mapped[list] = mapped_column(JSONB, default=list)  # [policy_ref]
    expected_evidence: Mapped[list] = mapped_column(JSONB, default=list)  # [document title / chunk ref]
    human_label: Mapped[str | None] = mapped_column(String(16), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class RegressionRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "regression_runs"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), index=True)
    dataset_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("dataset_revisions.id"))
    candidate_config_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("model_configs.id"))
    candidate_config_hash: Mapped[str] = mapped_column(String(64))
    baseline_config_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("model_configs.id"))
    baseline_config_hash: Mapped[str] = mapped_column(String(64))
    thresholds: Mapped[dict] = mapped_column(JSONB)
    thresholds_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | completed | failed
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"candidate": {...}, "baseline": {...}}
    item_results: Mapped[dict] = mapped_column(JSONB, default=dict)
    gate_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    gate_reasons: Mapped[list] = mapped_column(JSONB, default=list)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class PlaygroundRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "playground_runs"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("conversations.id"))
    config_ids: Mapped[list] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
