"""The ONLY code path that changes org_settings.production_config_id (docs/metrics.md §8)."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, Conflict
from app.models import AuditLog, ModelConfig, OrgSettings, RegressionRun
from app.repos import get_owned
from app.services.config_service import current_config_hash, sha


class GateBlocked(AppError):
    status_code = 409
    code = "promotion_blocked"


def promote(db: Session, org_id: uuid.UUID, config_id, user_id: uuid.UUID | None) -> dict:
    settings = db.execute(select(OrgSettings).where(OrgSettings.org_id == org_id).with_for_update()).scalar_one()
    cfg = get_owned(db, ModelConfig, config_id, org_id, what="Model config")
    if settings.production_config_id == cfg.id:
        raise Conflict("Configuration is already in production", code="already_production")

    reasons: list[str] = []
    if current_config_hash(db, cfg) != cfg.config_hash:
        reasons.append("config_changed: the configuration no longer matches its recorded hash")
    if settings.gate_dataset_revision_id is None:
        reasons.append("no_gate_dataset: set a gate dataset revision before promoting")
    thresholds_hash = sha(dict(settings.gate_thresholds))
    run = None
    if settings.gate_dataset_revision_id is not None:
        run = db.execute(
            select(RegressionRun).where(
                RegressionRun.org_id == org_id,
                RegressionRun.candidate_config_id == cfg.id,
                RegressionRun.candidate_config_hash == cfg.config_hash,
                RegressionRun.dataset_revision_id == settings.gate_dataset_revision_id,
                RegressionRun.thresholds_hash == thresholds_hash,
                RegressionRun.status == "completed",
            ).order_by(RegressionRun.completed_at.desc(), RegressionRun.created_at.desc()).limit(1)
        ).scalar_one_or_none()
        if run is None:
            older = db.execute(select(RegressionRun.id).where(
                RegressionRun.org_id == org_id, RegressionRun.candidate_config_id == cfg.id,
                RegressionRun.status == "completed")).first()
            reasons.append("no_run: no completed regression run for this config on the current gate dataset "
                           "and thresholds" + (" (thresholds or dataset changed since the last run)" if older else ""))
        else:
            if not run.gate_passed:
                reasons.append("latest_run_failed: " + "; ".join(run.gate_reasons))
            prod = db.get(ModelConfig, settings.production_config_id) if settings.production_config_id else None
            if prod is not None and (run.baseline_config_id != prod.id
                                     or run.baseline_config_hash != prod.config_hash):
                reasons.append("baseline_changed: the run compared against a configuration that is no longer "
                               "in production; re-run against the current baseline")

    if reasons:
        db.rollback()
        raise GateBlocked("Promotion blocked by the regression gate",
                          details={"reasons": reasons, "regression_run_id": str(run.id) if run else None,
                                   "production_config_id": str(settings.production_config_id)
                                   if settings.production_config_id else None})

    previous = settings.production_config_id
    settings.production_config_id = cfg.id
    db.add(AuditLog(org_id=org_id, user_id=user_id, action="promote_config",
                    details={"from": str(previous) if previous else None, "to": str(cfg.id),
                             "regression_run_id": str(run.id)}))
    db.flush()
    return {"production_config_id": str(cfg.id), "previous": str(previous) if previous else None,
            "regression_run_id": str(run.id)}
