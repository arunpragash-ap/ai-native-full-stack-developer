import uuid
from enum import StrEnum

from sqlalchemy import Boolean, Float, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin


class Role(StrEnum):
    SUPER_ADMIN = "super_admin"
    ORG_ADMIN = "org_admin"
    QUALITY_MANAGER = "quality_manager"
    REVIEWER = "reviewer"
    AGENT = "agent"


DEFAULT_GATE_THRESHOLDS = {
    "violation_recall_min": 0.90,
    "missed_violations_max": 0,
    "violation_recall_drop_max": 0.05,
    "label_accuracy_min": 0.85,
    "score_mae_max": 10.0,
    "failed_items_max": 0,
}


class Organization(IdMixin, TimestampMixin, Base):
    __tablename__ = "organizations"
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)


class OrgSettings(Base):
    __tablename__ = "org_settings"
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    # Changed ONLY by PromotionService.promote()
    production_config_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_configs.id", use_alter=True, name="fk_org_settings_production_config"), nullable=True
    )
    gate_dataset_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dataset_revisions.id", use_alter=True, name="fk_org_settings_gate_dataset"), nullable=True
    )
    gate_thresholds: Mapped[dict] = mapped_column(JSONB, default=lambda: dict(DEFAULT_GATE_THRESHOLDS))
    review_sample_rate: Mapped[float] = mapped_column(Float, default=0.1)


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), index=True, nullable=True
    )
    email: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(32))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class AuditLog(IdMixin, TimestampMixin, Base):
    __tablename__ = "audit_log"
    org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True, nullable=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(100))
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
