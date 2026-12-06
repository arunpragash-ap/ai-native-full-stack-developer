from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import serializers as S
from app.core.db import get_db
from app.core.errors import NotFound
from app.core.tenancy import TenantContext, require
from app.models import Conversation, Dataset, DatasetItem, DatasetRevision, ModelConfig, RegressionRun
from app.repos import get_owned, scoped
from app.services import datasets as ds
from app.services import regression as reg

router = APIRouter(prefix="/api", tags=["datasets", "regression"])


class DatasetIn(BaseModel):
    name: str
    description: str | None = None


class ItemIn(BaseModel):
    conversation_id: str
    expected_label: str
    expected_score: float = Field(ge=0, le=100)
    expected_findings: list[str] = []
    expected_evidence: list[str] = []
    human_label: str | None = None
    notes: str | None = None


@router.get("/datasets")
def list_datasets(ctx: TenantContext = Depends(require("evaluation:read")), db: Session = Depends(get_db)):
    out = []
    for d in db.execute(scoped(Dataset, ctx).order_by(Dataset.created_at)).scalars().all():
        revs = db.execute(select(DatasetRevision).where(DatasetRevision.dataset_id == d.id)
                          .order_by(DatasetRevision.revision.desc())).scalars().all()
        drafts = db.execute(select(DatasetItem.id).where(DatasetItem.dataset_id == d.id,
                                                         DatasetItem.revision_id.is_(None))).all()
        out.append({"id": str(d.id), "name": d.name, "description": d.description, "draft_items": len(drafts),
                    "revisions": [S.revision(r) for r in revs]})
    return {"items": out}


@router.post("/datasets", status_code=201)
def create_dataset(body: DatasetIn, ctx: TenantContext = Depends(require("dataset:write")),
                   db: Session = Depends(get_db)):
    d = Dataset(org_id=ctx.org_id, name=body.name, description=body.description, created_by=ctx.user_id)
    db.add(d)
    db.commit()
    return {"id": str(d.id), "name": d.name}


@router.get("/datasets/{dataset_id}/items")
def list_items(dataset_id: str, revision_id: str | None = None,
               ctx: TenantContext = Depends(require("evaluation:read")), db: Session = Depends(get_db)):
    d = get_owned(db, Dataset, dataset_id, ctx, what="Dataset")
    stmt = select(DatasetItem).where(DatasetItem.dataset_id == d.id, DatasetItem.org_id == ctx.org_id)
    stmt = stmt.where(DatasetItem.revision_id == revision_id) if revision_id else \
        stmt.where(DatasetItem.revision_id.is_(None))
    items = db.execute(stmt.order_by(DatasetItem.created_at)).scalars().all()
    subjects = dict(db.execute(select(Conversation.id, Conversation.subject).where(
        Conversation.id.in_([i.conversation_id for i in items]))).all())
    return {"items": [{**S.dataset_item(i), "subject": subjects.get(i.conversation_id)} for i in items]}


@router.post("/datasets/{dataset_id}/items", status_code=201)
def add_item(dataset_id: str, body: ItemIn, ctx: TenantContext = Depends(require("dataset:write")),
             db: Session = Depends(get_db)):
    d = get_owned(db, Dataset, dataset_id, ctx, what="Dataset")
    item = ds.add_item(db, ctx.org_id, d, body.model_dump())
    db.commit()
    return S.dataset_item(item)


@router.post("/datasets/{dataset_id}/items/from-evaluation/{evaluation_id}", status_code=201)
def add_from_eval(dataset_id: str, evaluation_id: str, ctx: TenantContext = Depends(require("dataset:write")),
                  db: Session = Depends(get_db)):
    d = get_owned(db, Dataset, dataset_id, ctx, what="Dataset")
    item = ds.add_item_from_review(db, ctx.org_id, d, evaluation_id)
    db.commit()
    return S.dataset_item(item)


@router.delete("/datasets/{dataset_id}/items/{item_id}", status_code=204)
def delete_item(dataset_id: str, item_id: str, ctx: TenantContext = Depends(require("dataset:write")),
                db: Session = Depends(get_db)):
    d = get_owned(db, Dataset, dataset_id, ctx, what="Dataset")
    item = get_owned(db, DatasetItem, item_id, ctx, what="Item")
    if item.dataset_id != d.id:
        raise NotFound("Item not found")
    ds.assert_item_editable(item)
    db.delete(item)
    db.commit()


@router.post("/datasets/{dataset_id}/freeze", status_code=201)
def freeze(dataset_id: str, ctx: TenantContext = Depends(require("dataset:write")), db: Session = Depends(get_db)):
    d = get_owned(db, Dataset, dataset_id, ctx, what="Dataset")
    rev = ds.freeze(db, ctx.org_id, d)
    db.commit()
    return S.revision(rev)


# ---------- regression ----------

class RunIn(BaseModel):
    dataset_revision_id: str
    candidate_config_id: str


def _names(db: Session, org_id) -> dict:
    return dict(db.execute(select(ModelConfig.id, ModelConfig.name).where(ModelConfig.org_id == org_id)).all())


@router.post("/regression-runs", status_code=202)
def start(body: RunIn, ctx: TenantContext = Depends(require("regression:run")), db: Session = Depends(get_db)):
    run = reg.start_run(db, ctx.org_id, body.dataset_revision_id, body.candidate_config_id, ctx.user_id)
    db.commit()
    return S.regression_run(run, _names(db, ctx.org_id))


@router.get("/regression-runs")
def list_runs(ctx: TenantContext = Depends(require("evaluation:read")), db: Session = Depends(get_db)):
    names = _names(db, ctx.org_id)
    rows = db.execute(scoped(RegressionRun, ctx).order_by(RegressionRun.created_at.desc())).scalars().all()
    return {"items": [S.regression_run(r, names) for r in rows]}


@router.get("/regression-runs/{run_id}")
def get_run(run_id: str, ctx: TenantContext = Depends(require("evaluation:read")), db: Session = Depends(get_db)):
    r = get_owned(db, RegressionRun, run_id, ctx, what="Regression run")
    out = S.regression_run(r, _names(db, ctx.org_id))
    conv_ids = {i["conversation_id"] for side in (r.item_results or {}).values() for lst in side.values() for i in lst}
    subjects = dict(db.execute(select(Conversation.id, Conversation.subject)
                               .where(Conversation.id.in_(list(conv_ids)))).all()) if conv_ids else {}
    out["subjects"] = {str(k): v for k, v in subjects.items()}
    return out
