from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.tenancy import TenantContext, require
from app.services import playground as svc

router = APIRouter(prefix="/api/playground", tags=["playground"])


class RunIn(BaseModel):
    conversation_id: str
    config_ids: list[str] = Field(min_length=2, max_length=4)


@router.post("/runs", status_code=202)
def create_run(body: RunIn, ctx: TenantContext = Depends(require("playground:run")), db: Session = Depends(get_db)):
    run = svc.create_run(db, ctx.org_id, body.conversation_id, body.config_ids, ctx.user_id)
    db.commit()
    return svc.get_run(db, ctx.org_id, run.id)


@router.get("/runs")
def list_runs(ctx: TenantContext = Depends(require("playground:run")), db: Session = Depends(get_db)):
    return {"items": svc.list_runs(db, ctx.org_id)}


@router.get("/runs/{run_id}")
def get_run(run_id: str, ctx: TenantContext = Depends(require("playground:run")), db: Session = Depends(get_db)):
    return svc.get_run(db, ctx.org_id, run_id)
