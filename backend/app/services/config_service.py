"""Versioned configuration: criteria sets, prompt versions, model registry and immutable model configs."""

import hashlib
import json
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.prompts import STAGES
from app.core.db import utcnow
from app.core.errors import Conflict, Invalid
from app.models import CriteriaSet, CriteriaSetVersion, Criterion, LlmModel, ModelConfig, PromptVersion
from app.repos import get_owned


def sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


# ---------- criteria ----------

def criteria_payload(version: CriteriaSetVersion) -> dict:
    return {
        "pass_threshold": version.pass_threshold,
        "criteria": [
            {"id": str(c.id), "key": c.key, "name": c.name, "description": c.description, "weight": c.weight,
             "pass_threshold": c.pass_threshold, "mandatory": c.mandatory, "is_compliance": c.is_compliance}
            for c in version.criteria
        ],
    }


def _criteria_content(items: list[dict], pass_threshold: float) -> dict:
    return {"pass_threshold": pass_threshold,
            "criteria": [{k: c[k] for k in ("key", "name", "description", "weight", "pass_threshold",
                                             "mandatory", "is_compliance")} for c in items]}


def validate_criteria(items: list[dict]) -> None:
    if not items:
        raise Invalid("At least one criterion is required")
    keys = [c["key"] for c in items]
    if len(keys) != len(set(keys)):
        raise Invalid("Criterion keys must be unique")
    if sum(float(c["weight"]) for c in items) <= 0:
        raise Invalid("Weights must sum to a positive number")


def create_criteria_version(db: Session, org_id: uuid.UUID, criteria_set: CriteriaSet, items: list[dict],
                            pass_threshold: float) -> CriteriaSetVersion:
    """Always creates a new DRAFT version. Published versions are never modified."""
    validate_criteria(items)
    last = db.execute(select(func.max(CriteriaSetVersion.version))
                      .where(CriteriaSetVersion.criteria_set_id == criteria_set.id)).scalar() or 0
    v = CriteriaSetVersion(org_id=org_id, criteria_set_id=criteria_set.id, version=last + 1, status="draft",
                           pass_threshold=pass_threshold,
                           content_hash=sha(_criteria_content(items, pass_threshold)))
    for i, c in enumerate(items):
        v.criteria.append(Criterion(org_id=org_id, position=i, key=c["key"], name=c["name"],
                                    description=c["description"], weight=float(c["weight"]),
                                    pass_threshold=float(c["pass_threshold"]), mandatory=bool(c["mandatory"]),
                                    is_compliance=bool(c["is_compliance"])))
    db.add(v)
    db.flush()
    return v


def update_draft_criteria(db: Session, version: CriteriaSetVersion, items: list[dict], pass_threshold: float):
    if version.status != "draft":
        raise Conflict("Published criteria versions are immutable. Create a new version.", code="immutable")
    validate_criteria(items)
    version.criteria.clear()
    db.flush()
    for i, c in enumerate(items):
        version.criteria.append(Criterion(org_id=version.org_id, position=i, key=c["key"], name=c["name"],
                                          description=c["description"], weight=float(c["weight"]),
                                          pass_threshold=float(c["pass_threshold"]),
                                          mandatory=bool(c["mandatory"]), is_compliance=bool(c["is_compliance"])))
    version.pass_threshold = pass_threshold
    version.content_hash = sha(_criteria_content(items, pass_threshold))
    db.flush()
    return version


def publish_criteria_version(db: Session, version: CriteriaSetVersion) -> CriteriaSetVersion:
    if version.status == "published":
        raise Conflict("Already published", code="immutable")
    version.status = "published"
    version.published_at = utcnow()
    db.flush()
    return version


# ---------- prompts ----------

def validate_templates(templates: dict) -> None:
    missing = [k for k in ("system", *STAGES) if not templates.get(k)]
    if missing:
        raise Invalid(f"Missing prompt templates: {missing}")
    from jinja2 import Environment, TemplateSyntaxError
    for k, t in templates.items():
        try:
            Environment().parse(t)
        except TemplateSyntaxError as exc:
            raise Invalid(f"Template {k!r} has a syntax error: {exc}") from exc


def create_prompt_version(db: Session, org_id: uuid.UUID, name: str, templates: dict,
                          notes: str | None = None) -> PromptVersion:
    validate_templates(templates)
    last = db.execute(select(func.max(PromptVersion.version))
                      .where(PromptVersion.org_id == org_id, PromptVersion.name == name)).scalar() or 0
    p = PromptVersion(org_id=org_id, name=name, version=last + 1, status="draft", templates=templates,
                      notes=notes, content_hash=sha(templates))
    db.add(p)
    db.flush()
    return p


def update_draft_prompt(db: Session, prompt: PromptVersion, templates: dict, notes: str | None):
    if prompt.status != "draft":
        raise Conflict("Published prompt versions are immutable. Create a new version.", code="immutable")
    validate_templates(templates)
    prompt.templates = templates
    prompt.notes = notes
    prompt.content_hash = sha(templates)
    db.flush()
    return prompt


def publish_prompt(db: Session, prompt: PromptVersion) -> PromptVersion:
    if prompt.status == "published":
        raise Conflict("Already published", code="immutable")
    prompt.status = "published"
    prompt.published_at = utcnow()
    db.flush()
    return prompt


# ---------- model registry ----------

MODEL_FIELDS = ("display_name", "provider", "model_id", "input_price_per_1k", "output_price_per_1k",
                "max_tokens", "timeout_s", "supports_tools", "fallback_model_key")


def model_spec_dict(m: LlmModel) -> dict:
    return {"key": m.key, "provider": m.provider, "model_id": m.model_id,
            "input_price_per_1k": m.input_price_per_1k, "output_price_per_1k": m.output_price_per_1k,
            "max_tokens": m.max_tokens, "timeout_s": m.timeout_s, "supports_tools": m.supports_tools}


def update_model(db: Session, model: LlmModel, changes: dict) -> LlmModel:
    """If any config uses this model, keep the row unchanged and create a replacement row."""
    in_use = db.execute(select(func.count()).select_from(ModelConfig)
                        .where(ModelConfig.llm_model_id == model.id)).scalar()
    if not in_use:
        for k, v in changes.items():
            if k in MODEL_FIELDS:
                setattr(model, k, v)
        db.flush()
        return model
    model.enabled = False
    data = {k: getattr(model, k) for k in MODEL_FIELDS}
    data.update({k: v for k, v in changes.items() if k in MODEL_FIELDS})
    new = LlmModel(org_id=model.org_id, key=model.key, enabled=True, **data)
    db.add(new)
    db.flush()
    return new


# ---------- model configs ----------

def config_effective(db: Session, cfg_parts: dict) -> dict:
    model: LlmModel = cfg_parts["model"]
    prompt: PromptVersion = cfg_parts["prompt"]
    crit: CriteriaSetVersion = cfg_parts["criteria"]
    return {"model": model_spec_dict(model), "prompt_hash": prompt.content_hash,
            "criteria_hash": crit.content_hash, "temperature": cfg_parts["temperature"],
            "allow_fallback": cfg_parts["allow_fallback"]}


def create_model_config(db: Session, org_id: uuid.UUID, name: str, llm_model_id, prompt_version_id,
                        criteria_set_version_id, temperature: float = 0.0, allow_fallback: bool = False
                        ) -> ModelConfig:
    model = get_owned(db, LlmModel, llm_model_id, org_id, what="Model")
    prompt = get_owned(db, PromptVersion, prompt_version_id, org_id, what="Prompt version")
    crit = get_owned(db, CriteriaSetVersion, criteria_set_version_id, org_id, what="Criteria version")
    if prompt.status != "published" or crit.status != "published":
        raise Invalid("Model configs can only use published prompt and criteria versions")
    if not model.enabled:
        raise Invalid("Model is disabled")
    eff = config_effective(db, {"model": model, "prompt": prompt, "criteria": crit,
                                "temperature": temperature, "allow_fallback": allow_fallback})
    cfg = ModelConfig(org_id=org_id, name=name, llm_model_id=model.id, prompt_version_id=prompt.id,
                      criteria_set_version_id=crit.id, temperature=temperature, allow_fallback=allow_fallback,
                      config_hash=sha(eff))
    db.add(cfg)
    db.flush()
    return cfg


def current_config_hash(db: Session, cfg: ModelConfig) -> str:
    """Recomputed from the referenced rows. Matches cfg.config_hash unless something was tampered with."""
    model = db.get(LlmModel, cfg.llm_model_id)
    prompt = db.get(PromptVersion, cfg.prompt_version_id)
    crit = db.get(CriteriaSetVersion, cfg.criteria_set_version_id)
    return sha(config_effective(db, {"model": model, "prompt": prompt, "criteria": crit,
                                     "temperature": cfg.temperature, "allow_fallback": cfg.allow_fallback}))


def build_execution_snapshot(db: Session, cfg: ModelConfig, *, purpose: str,
                             prompt_override: PromptVersion | None = None) -> dict:
    """Everything the worker needs, resolved BEFORE queuing. The worker never reads the live registry.

    prompt_override (prompt_test jobs only) swaps in another prompt version, usually an unpublished
    draft. Its templates are copied into the snapshot, so later draft edits do not change the result.
    """
    model = db.get(LlmModel, cfg.llm_model_id)
    prompt = prompt_override or db.get(PromptVersion, cfg.prompt_version_id)
    crit = db.get(CriteriaSetVersion, cfg.criteria_set_version_id)
    fallback = None
    # Fallback is never allowed for regression (dataset) jobs: a candidate must pass on its own answers.
    if cfg.allow_fallback and purpose != "dataset" and model.fallback_model_key:
        fb = db.execute(select(LlmModel).where(LlmModel.org_id == cfg.org_id,
                                               LlmModel.key == model.fallback_model_key,
                                               LlmModel.enabled.is_(True))).scalars().first()
        fallback = model_spec_dict(fb) if fb else None
    name, cfg_hash = cfg.name, cfg.config_hash
    if prompt_override is not None:
        name = f"{cfg.name} + {prompt.name} v{prompt.version} ({prompt.status})"
        cfg_hash = sha(config_effective(db, {"model": model, "prompt": prompt, "criteria": crit,
                                             "temperature": cfg.temperature, "allow_fallback": cfg.allow_fallback}))
    return {
        "config_id": str(cfg.id), "config_name": name, "config_hash": cfg_hash,
        "model": model_spec_dict(model), "fallback_model": fallback,
        "prompt": {"id": str(prompt.id), "name": prompt.name, "version": prompt.version,
                   "hash": prompt.content_hash, "status": prompt.status, "templates": dict(prompt.templates)},
        "criteria": {"version_id": str(crit.id), "version": crit.version, "hash": crit.content_hash,
                     **criteria_payload(crit)},
        "temperature": cfg.temperature,
        "purpose": purpose,
    }
