"""Criteria sets, prompt versions, model registry, model configs, promotion and gate settings."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import serializers as S
from app.core.db import get_db
from app.core.tenancy import TenantContext, require
from app.models import CriteriaSet, CriteriaSetVersion, LlmModel, ModelConfig, OrgSettings, PromptVersion
from app.repos import get_owned, scoped
from app.services import config_service as cs
from app.services import datasets as ds
from app.services import prompt_test
from app.services.promotion import promote

router = APIRouter(prefix="/api", tags=["configuration"])


class CriterionIn(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_]{2,64}$")
    name: str
    description: str
    weight: float = Field(gt=0)
    pass_threshold: float = Field(ge=0, le=100)
    mandatory: bool = False
    is_compliance: bool = False


class CriteriaVersionIn(BaseModel):
    pass_threshold: float = Field(70, ge=0, le=100)
    criteria: list[CriterionIn]


class CriteriaSetIn(CriteriaVersionIn):
    name: str
    description: str | None = None


# ---------- criteria ----------

@router.get("/criteria-sets")
def list_criteria_sets(ctx: TenantContext = Depends(require("config:read")), db: Session = Depends(get_db)):
    sets = db.execute(scoped(CriteriaSet, ctx).order_by(CriteriaSet.created_at)).scalars().all()
    out = []
    for s in sets:
        versions = db.execute(select(CriteriaSetVersion).where(CriteriaSetVersion.criteria_set_id == s.id)
                              .order_by(CriteriaSetVersion.version.desc())).scalars().all()
        out.append({"id": str(s.id), "name": s.name, "description": s.description,
                    "versions": [S.criteria_version(v) for v in versions]})
    return {"items": out}


@router.post("/criteria-sets", status_code=201)
def create_criteria_set(body: CriteriaSetIn, ctx: TenantContext = Depends(require("config:write")),
                        db: Session = Depends(get_db)):
    s = CriteriaSet(org_id=ctx.org_id, name=body.name, description=body.description)
    db.add(s)
    db.flush()
    v = cs.create_criteria_version(db, ctx.org_id, s, [c.model_dump() for c in body.criteria], body.pass_threshold)
    db.commit()
    return S.criteria_version(v)


@router.post("/criteria-sets/{set_id}/versions", status_code=201)
def new_criteria_version(set_id: str, body: CriteriaVersionIn, ctx: TenantContext = Depends(require("config:write")),
                         db: Session = Depends(get_db)):
    s = get_owned(db, CriteriaSet, set_id, ctx, what="Criteria set")
    v = cs.create_criteria_version(db, ctx.org_id, s, [c.model_dump() for c in body.criteria], body.pass_threshold)
    db.commit()
    return S.criteria_version(v)


@router.put("/criteria-versions/{version_id}")
def edit_criteria_version(version_id: str, body: CriteriaVersionIn,
                          ctx: TenantContext = Depends(require("config:write")), db: Session = Depends(get_db)):
    v = get_owned(db, CriteriaSetVersion, version_id, ctx, what="Criteria version")
    cs.update_draft_criteria(db, v, [c.model_dump() for c in body.criteria], body.pass_threshold)
    db.commit()
    return S.criteria_version(v)


@router.post("/criteria-versions/{version_id}/publish")
def publish_criteria(version_id: str, ctx: TenantContext = Depends(require("config:write")),
                     db: Session = Depends(get_db)):
    v = get_owned(db, CriteriaSetVersion, version_id, ctx, what="Criteria version")
    cs.publish_criteria_version(db, v)
    db.commit()
    return S.criteria_version(v)


# ---------- prompts ----------

class PromptIn(BaseModel):
    name: str
    templates: dict[str, str]
    notes: str | None = None


@router.get("/prompts")
def list_prompts(ctx: TenantContext = Depends(require("config:read")), db: Session = Depends(get_db)):
    rows = db.execute(scoped(PromptVersion, ctx).order_by(PromptVersion.name, PromptVersion.version.desc())
                      ).scalars().all()
    return {"items": [S.prompt(p, with_templates=False) for p in rows]}


@router.get("/prompts/{prompt_id}")
def get_prompt(prompt_id: str, ctx: TenantContext = Depends(require("config:read")), db: Session = Depends(get_db)):
    return S.prompt(get_owned(db, PromptVersion, prompt_id, ctx, what="Prompt version"))


@router.post("/prompts", status_code=201)
def create_prompt(body: PromptIn, ctx: TenantContext = Depends(require("config:write")), db: Session = Depends(get_db)):
    p = cs.create_prompt_version(db, ctx.org_id, body.name, body.templates, body.notes)
    db.commit()
    return S.prompt(p)


@router.put("/prompts/{prompt_id}")
def edit_prompt(prompt_id: str, body: PromptIn, ctx: TenantContext = Depends(require("config:write")),
                db: Session = Depends(get_db)):
    p = get_owned(db, PromptVersion, prompt_id, ctx, what="Prompt version")
    cs.update_draft_prompt(db, p, body.templates, body.notes)
    db.commit()
    return S.prompt(p)


@router.post("/prompts/{prompt_id}/publish")
def publish_prompt(prompt_id: str, ctx: TenantContext = Depends(require("config:write")),
                   db: Session = Depends(get_db)):
    p = get_owned(db, PromptVersion, prompt_id, ctx, what="Prompt version")
    cs.publish_prompt(db, p)
    db.commit()
    return S.prompt(p)


class PromptTestIn(BaseModel):
    conversation_id: str
    base_config_id: str | None = None


@router.post("/prompts/{prompt_id}/test", status_code=202)
def test_prompt(prompt_id: str, body: PromptTestIn, ctx: TenantContext = Depends(require("config:write")),
                db: Session = Depends(get_db)):
    """Run this prompt version (draft or published) on one conversation. Result is a prompt_test evaluation."""
    job = prompt_test.start(db, ctx.org_id, prompt_id, body.conversation_id, body.base_config_id, ctx.user_id)
    db.commit()
    return S.job(job)


@router.get("/prompts/{prompt_id}/tests")
def list_prompt_tests(prompt_id: str, ctx: TenantContext = Depends(require("config:read")),
                      db: Session = Depends(get_db)):
    return {"items": prompt_test.list_tests(db, ctx.org_id, prompt_id)}


# ---------- model registry ----------

class ModelIn(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9._-]{2,80}$")
    display_name: str
    provider: str = Field(pattern=r"^(bedrock|ollama|mock)$")
    model_id: str
    input_price_per_1k: float = Field(0, ge=0)
    output_price_per_1k: float = Field(0, ge=0)
    max_tokens: int = Field(2048, gt=0, le=16000)
    timeout_s: int = Field(60, gt=0, le=600)
    supports_tools: bool = True
    fallback_model_key: str | None = None


@router.get("/models")
def list_models(ctx: TenantContext = Depends(require("config:read")), db: Session = Depends(get_db)):
    rows = db.execute(scoped(LlmModel, ctx).order_by(LlmModel.key, LlmModel.created_at)).scalars().all()
    return {"items": [S.llm_model(m) for m in rows]}


@router.post("/models", status_code=201)
def create_model(body: ModelIn, ctx: TenantContext = Depends(require("config:write")), db: Session = Depends(get_db)):
    m = LlmModel(org_id=ctx.org_id, enabled=True, **body.model_dump())
    db.add(m)
    db.commit()
    return S.llm_model(m)


@router.put("/models/{model_id}")
def edit_model(model_id: str, body: ModelIn, ctx: TenantContext = Depends(require("config:write")),
               db: Session = Depends(get_db)):
    m = get_owned(db, LlmModel, model_id, ctx, what="Model")
    out = cs.update_model(db, m, body.model_dump(exclude={"key"}))
    db.commit()
    return S.llm_model(out)


# ---------- model configs ----------

class ModelConfigIn(BaseModel):
    name: str
    llm_model_id: str
    prompt_version_id: str
    criteria_set_version_id: str
    temperature: float = Field(0.0, ge=0, le=1)
    allow_fallback: bool = False


@router.get("/model-configs")
def list_configs(ctx: TenantContext = Depends(require("config:read")), db: Session = Depends(get_db)):
    settings = db.get(OrgSettings, ctx.org_id)
    prod = settings.production_config_id if settings else None
    rows = db.execute(scoped(ModelConfig, ctx).where(ModelConfig.archived.is_(False))
                      .order_by(ModelConfig.created_at)).scalars().all()
    return {"production_config_id": str(prod) if prod else None,
            "items": [S.model_config(c, prod, db.get(LlmModel, c.llm_model_id), db.get(PromptVersion, c.prompt_version_id),
                                     db.get(CriteriaSetVersion, c.criteria_set_version_id)) for c in rows]}


@router.post("/model-configs", status_code=201)
def create_config(body: ModelConfigIn, ctx: TenantContext = Depends(require("config:write")),
                  db: Session = Depends(get_db)):
    c = cs.create_model_config(db, ctx.org_id, body.name, body.llm_model_id, body.prompt_version_id,
                               body.criteria_set_version_id, body.temperature, body.allow_fallback)
    db.commit()
    return S.model_config(c)


@router.post("/model-configs/{config_id}/promote")
def promote_config(config_id: str, ctx: TenantContext = Depends(require("config:promote")),
                   db: Session = Depends(get_db)):
    result = promote(db, ctx.org_id, config_id, ctx.user_id)
    db.commit()
    return result


# ---------- gate settings ----------

class GateSettingsIn(BaseModel):
    gate_dataset_revision_id: str | None = None
    gate_thresholds: dict[str, float] | None = None


@router.get("/settings/gate")
def get_gate(ctx: TenantContext = Depends(require("config:read")), db: Session = Depends(get_db)):
    s = db.get(OrgSettings, ctx.org_id)
    return {"gate_dataset_revision_id": str(s.gate_dataset_revision_id) if s.gate_dataset_revision_id else None,
            "gate_thresholds": s.gate_thresholds,
            "production_config_id": str(s.production_config_id) if s.production_config_id else None}


@router.put("/settings/gate")
def put_gate(body: GateSettingsIn, ctx: TenantContext = Depends(require("config:write")),
             db: Session = Depends(get_db)):
    s = db.get(OrgSettings, ctx.org_id)
    if body.gate_dataset_revision_id:
        ds.set_gate_dataset(db, ctx.org_id, body.gate_dataset_revision_id)
    if body.gate_thresholds:
        merged = dict(s.gate_thresholds)
        merged.update({k: v for k, v in body.gate_thresholds.items() if k in merged})
        s.gate_thresholds = merged
    db.commit()
    return get_gate(ctx, db)
