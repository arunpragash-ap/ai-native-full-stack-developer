"""Org-scoped data access. Every tenant-owned read goes through these helpers."""

import uuid
from typing import TypeVar

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.core.tenancy import TenantContext

T = TypeVar("T")


def _as_uuid(value) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def get_owned(db: Session, model: type[T], obj_id, ctx: TenantContext | uuid.UUID, *, what: str | None = None,
              for_update: bool = False) -> T:
    """Load a row only if it belongs to the caller's org. Cross-org and missing both raise 404."""
    org_id = ctx.org_id if isinstance(ctx, TenantContext) else ctx
    oid = _as_uuid(obj_id)
    if oid is None:
        raise NotFound(f"{what or model.__name__} not found")
    stmt = select(model).where(model.id == oid, model.org_id == org_id)
    if for_update:
        stmt = stmt.with_for_update()
    row = db.execute(stmt).scalar_one_or_none()
    if row is None:
        raise NotFound(f"{what or model.__name__} not found")
    return row


def scoped(model: type[T], ctx: TenantContext | uuid.UUID) -> Select:
    org_id = ctx.org_id if isinstance(ctx, TenantContext) else ctx
    return select(model).where(model.org_id == org_id)
