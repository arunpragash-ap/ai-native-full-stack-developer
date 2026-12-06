"""Dashboard KPIs and the six reports. Production evaluations only (docs/metrics.md)."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import Invalid
from app.core.tenancy import TenantContext, require
from app.models import ModelConfig
from app.repos import get_owned
from app.services import metrics

router = APIRouter(prefix="/api", tags=["analytics"])


def filters(date_from: date | None = None, date_to: date | None = None,
            channel: Literal["phone", "email", "chat"] | None = None, config_id: str | None = None,
            criterion: str | None = Query(None, max_length=64),
            ctx: TenantContext = Depends(require("analytics:read")),
            db: Session = Depends(get_db)) -> metrics.Filters:
    if date_from and date_to and date_from > date_to:
        raise Invalid("date_from must be on or before date_to")
    cfg_id = get_owned(db, ModelConfig, config_id, ctx, what="Model config").id if config_id else None
    return metrics.Filters(org_id=ctx.org_id, date_from=date_from, date_to=date_to, channel=channel,
                           config_id=cfg_id, criterion=criterion or None)


@router.get("/dashboard")
def dashboard(f: metrics.Filters = Depends(filters), db: Session = Depends(get_db)):
    return metrics.dashboard(db, f)


@router.get("/reports/quality-trends")
def quality_trends(bucket: Literal["day", "week"] = "day", f: metrics.Filters = Depends(filters),
                   db: Session = Depends(get_db)):
    return {"items": metrics.quality_trends(db, f, bucket)}


@router.get("/reports/complaints")
def complaints(f: metrics.Filters = Depends(filters), db: Session = Depends(get_db)):
    return {"items": metrics.recurring_complaints(db, f)}


@router.get("/reports/compliance-issues")
def compliance_issues(f: metrics.Filters = Depends(filters), db: Session = Depends(get_db)):
    return metrics.compliance_issues(db, f)


@router.get("/reports/review-disagreement")
def review_disagreement(f: metrics.Filters = Depends(filters), db: Session = Depends(get_db)):
    return metrics.review_disagreement(db, f)


@router.get("/reports/ai-costs")
def ai_costs(f: metrics.Filters = Depends(filters), db: Session = Depends(get_db)):
    return metrics.ai_costs(db, f)


@router.get("/reports/model-performance")
def model_performance(f: metrics.Filters = Depends(filters), db: Session = Depends(get_db)):
    return {"items": metrics.model_performance(db, f)}
