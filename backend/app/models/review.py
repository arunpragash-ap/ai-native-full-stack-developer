import uuid

from sqlalchemy import Float, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, IdMixin, TimestampMixin


class Review(IdMixin, TimestampMixin, Base):
    __tablename__ = "reviews"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evaluations.id"), index=True
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    decision: Mapped[str] = mapped_column(String(16))  # approved | rejected | corrected
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    human_overall_score: Mapped[float] = mapped_column(Float)
    human_passed: Mapped[bool]
    human_label: Mapped[str] = mapped_column(String(16))

    overrides: Mapped[list["ReviewCriterionOverride"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )
    item_decisions: Mapped[list["ReviewItemDecision"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )


class ReviewCriterionOverride(IdMixin, Base):
    __tablename__ = "review_criterion_overrides"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    review_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("reviews.id", ondelete="CASCADE"), index=True
    )
    criterion_score_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("criterion_scores.id"))
    criterion_key: Mapped[str] = mapped_column(String(64))
    human_score: Mapped[float] = mapped_column(Float)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)


class ReviewItemDecision(IdMixin, Base):
    __tablename__ = "review_item_decisions"
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    review_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("reviews.id", ondelete="CASCADE"), index=True
    )
    item_type: Mapped[str] = mapped_column(String(16))  # claim | finding
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    decision: Mapped[str] = mapped_column(String(16))  # confirm | reject
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
