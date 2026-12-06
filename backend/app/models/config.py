import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, TimestampMixin


class CriteriaSet(IdMixin, TimestampMixin, Base):
    __tablename__ = "criteria_sets"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class CriteriaSetVersion(IdMixin, TimestampMixin, Base):
    """Published versions are immutable. Edits create a new draft version."""

    __tablename__ = "criteria_set_versions"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    criteria_set_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("criteria_sets.id"))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | published
    pass_threshold: Mapped[float] = mapped_column(Float, default=70.0)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    criteria: Mapped[list["Criterion"]] = relationship(
        order_by="Criterion.position", cascade="all, delete-orphan", lazy="selectin"
    )
    __table_args__ = (UniqueConstraint("criteria_set_id", "version"),)


class Criterion(IdMixin, Base):
    __tablename__ = "criteria"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    set_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("criteria_set_versions.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    pass_threshold: Mapped[float] = mapped_column(Float, default=60.0)
    mandatory: Mapped[bool] = mapped_column(Boolean, default=False)
    is_compliance: Mapped[bool] = mapped_column(Boolean, default=False)


class PromptVersion(IdMixin, TimestampMixin, Base):
    __tablename__ = "prompt_versions"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    # Jinja templates per pipeline stage: system, extract_claims, verify_claims, detect_findings, score_criteria
    templates: Mapped[dict] = mapped_column(JSONB)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (UniqueConstraint("org_id", "name", "version"),)


class LlmModel(IdMixin, TimestampMixin, Base):
    """Model registry row. Rows used by a config are never edited: edits create a new row."""

    __tablename__ = "llm_models"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), index=True)
    key: Mapped[str] = mapped_column(String(80))
    display_name: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(16))  # bedrock | ollama | mock
    model_id: Mapped[str] = mapped_column(String(200))
    input_price_per_1k: Mapped[float] = mapped_column(Float, default=0.0)
    output_price_per_1k: Mapped[float] = mapped_column(Float, default=0.0)
    max_tokens: Mapped[int] = mapped_column(Integer, default=2048)
    timeout_s: Mapped[int] = mapped_column(Integer, default=60)
    supports_tools: Mapped[bool] = mapped_column(Boolean, default=True)
    fallback_model_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class ModelConfig(IdMixin, TimestampMixin, Base):
    """Immutable evaluation configuration: model + prompt version + criteria version + temperature."""

    __tablename__ = "model_configs"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    llm_model_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("llm_models.id"))
    prompt_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("prompt_versions.id"))
    criteria_set_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("criteria_set_versions.id")
    )
    temperature: Mapped[float] = mapped_column(Float, default=0.0)
    allow_fallback: Mapped[bool] = mapped_column(Boolean, default=False)
    config_hash: Mapped[str] = mapped_column(String(64), index=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
