"""Regression runs over frozen dataset revisions, metrics and the gate decision (docs/metrics.md §7-8)."""

import statistics
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.scoring import COMPLIANT, NEEDS_REVIEW, VIOLATION, is_flagged
from app.core.db import utcnow
from app.core.errors import Invalid
from app.models import (
    DatasetItem,
    DatasetRevision,
    EvalJob,
    Evaluation,
    LlmModel,
    ModelConfig,
    OrgSettings,
    RegressionRun,
)
from app.models.evaluation import TERMINAL_JOB_STATUSES
from app.repos import get_owned
from app.services.config_service import sha
from app.services.jobs import create_job


def start_run(db: Session, org_id: uuid.UUID, dataset_revision_id, candidate_config_id,
              created_by: uuid.UUID | None = None) -> RegressionRun:
    rev = get_owned(db, DatasetRevision, dataset_revision_id, org_id, what="Dataset revision")
    cand = get_owned(db, ModelConfig, candidate_config_id, org_id, what="Candidate config")
    settings = db.get(OrgSettings, org_id)
    if settings is None or settings.production_config_id is None:
        raise Invalid("No production configuration is set, so there is no baseline to compare against")
    base = db.get(ModelConfig, settings.production_config_id)
    if base.id == cand.id:
        raise Invalid("Candidate is already the production configuration")
    items = db.execute(select(DatasetItem).where(DatasetItem.revision_id == rev.id,
                                                 DatasetItem.org_id == org_id)).scalars().all()
    if not items:
        raise Invalid("Dataset revision has no items")
    thresholds = dict(settings.gate_thresholds)
    providers = {db.get(LlmModel, c.llm_model_id).provider for c in (cand, base)}
    run = RegressionRun(org_id=org_id, dataset_revision_id=rev.id, candidate_config_id=cand.id,
                        candidate_config_hash=cand.config_hash, baseline_config_id=base.id,
                        baseline_config_hash=base.config_hash, thresholds=thresholds,
                        thresholds_hash=sha(thresholds), status="running", created_by=created_by,
                        is_simulated="mock" in providers)
    db.add(run)
    db.flush()
    for item in items:
        for cfg in (cand, base):
            create_job(db, org_id, item.conversation_id, cfg.id, purpose="dataset", regression_run_id=run.id,
                       created_by=created_by)
    db.flush()
    return run


def maybe_complete(db: Session, run_id: uuid.UUID) -> bool:
    run = db.execute(select(RegressionRun).where(RegressionRun.id == run_id).with_for_update()).scalar_one()
    if run.status != "running":
        return False
    jobs = db.execute(select(EvalJob).where(EvalJob.regression_run_id == run.id)).scalars().all()
    if any(j.status not in TERMINAL_JOB_STATUSES for j in jobs):
        return False
    complete_run(db, run, jobs)
    return True


def complete_run(db: Session, run: RegressionRun, jobs: list[EvalJob]) -> None:
    rev = db.get(DatasetRevision, run.dataset_revision_id)
    items = db.execute(select(DatasetItem).where(DatasetItem.revision_id == rev.id)).scalars().all()
    evals = {e.job_id: e for e in db.execute(
        select(Evaluation).where(Evaluation.job_id.in_([j.id for j in jobs]))).scalars().all()}
    sides = {}
    for side, cfg_id in (("candidate", run.candidate_config_id), ("baseline", run.baseline_config_id)):
        by_conv = {j.conversation_id: evals.get(j.id) for j in jobs if j.model_config_id == cfg_id}
        sides[side] = compute_metrics(items, by_conv)
    reasons = gate_reasons(sides["candidate"], sides["baseline"], run.thresholds, rev)
    run.metrics = {s: v["metrics"] for s, v in sides.items()}
    run.item_results = {s: v["lists"] for s, v in sides.items()}
    run.gate_passed = not reasons
    run.gate_reasons = reasons
    run.status = "completed"
    run.completed_at = utcnow()
    db.flush()


def compute_metrics(items: list[DatasetItem], by_conv: dict) -> dict:
    n = len(items)
    correct = tp_v = fn_v = fp_v = tp_f = fn_f = 0
    abs_err, latencies = [], []
    cost = 0.0
    tokens = 0
    exp_findings = matched_findings = 0
    human_n = human_agree = 0
    fallback_used = False
    lists = {"missed_violations": [], "downgraded_violations": [], "false_alarms": [], "failed_items": [],
             "mismatches": []}
    for it in items:
        ev = by_conv.get(it.conversation_id)
        ref = {"item_id": str(it.id), "conversation_id": str(it.conversation_id), "expected": it.expected_label}
        if ev is None:
            lists["failed_items"].append(ref)
            if it.expected_label == VIOLATION:
                fn_v += 1
            if is_flagged(it.expected_label):
                fn_f += 1
            continue
        pred = ev.compliance_label
        ref |= {"predicted": pred, "score": ev.overall_score, "evaluation_id": str(ev.id)}
        fallback_used = fallback_used or ev.used_fallback
        correct += pred == it.expected_label
        if pred != it.expected_label:
            lists["mismatches"].append(ref)
        if it.expected_label == VIOLATION:
            if pred == VIOLATION:
                tp_v += 1
            else:
                fn_v += 1
                lists["missed_violations" if pred == COMPLIANT else "downgraded_violations"].append(ref)
        elif pred == VIOLATION:
            fp_v += 1
            if it.expected_label == COMPLIANT:
                lists["false_alarms"].append(ref)
        if is_flagged(it.expected_label):
            tp_f += is_flagged(pred)
            fn_f += not is_flagged(pred)
        abs_err.append(abs(ev.overall_score - it.expected_score))
        latencies.append(ev.latency_ms)
        cost += ev.cost_usd
        tokens += ev.input_tokens + ev.output_tokens
        found_refs = {f.policy_ref for f in ev.findings}
        exp_findings += len(it.expected_findings)
        matched_findings += sum(1 for r in it.expected_findings if r in found_refs)
        if it.human_label:
            human_n += 1
            human_agree += pred == it.human_label

    expected_v = sum(1 for it in items if it.expected_label == VIOLATION)
    v_recall = tp_v / expected_v if expected_v else None
    v_prec = tp_v / (tp_v + fp_v) if (tp_v + fp_v) else None
    f1 = (2 * v_prec * v_recall / (v_prec + v_recall)) if v_recall and v_prec else 0.0
    done = n - len(lists["failed_items"])
    metrics = {
        "items": n, "completed_items": done, "failed_items": len(lists["failed_items"]),
        "label_accuracy": _r(correct / n) if n else None,
        "violation_recall": _r(v_recall), "violation_precision": _r(v_prec), "violation_f1": _r(f1),
        "flagged_recall": _r(tp_f / (tp_f + fn_f)) if (tp_f + fn_f) else None,
        "missed_violations": len(lists["missed_violations"]),
        "downgraded_violations": len(lists["downgraded_violations"]),
        "false_alarms": len(lists["false_alarms"]),
        "score_mae": _r(statistics.fmean(abs_err)) if abs_err else None,
        "finding_recall": _r(matched_findings / exp_findings) if exp_findings else None,
        "human_agreement": _r(human_agree / human_n) if human_n else None,
        "total_cost_usd": round(cost, 6), "cost_per_item_usd": round(cost / done, 6) if done else None,
        "total_tokens": tokens,
        "latency_ms_mean": int(statistics.fmean(latencies)) if latencies else None,
        "latency_ms_p95": int(sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)]) if latencies else None,
        "used_fallback": fallback_used,
    }
    return {"metrics": metrics, "lists": lists}


def gate_reasons(cand: dict, base: dict, t: dict, rev: DatasetRevision) -> list[str]:
    m, b = cand["metrics"], base["metrics"]
    reasons = []
    if rev.violation_count == 0:
        reasons.append("dataset_has_no_violation_items: violation recall is undefined")
    vr = m["violation_recall"]
    if vr is not None and vr < t["violation_recall_min"]:
        reasons.append(f"violation recall {vr:.2f} < {t['violation_recall_min']:.2f}")
    if m["missed_violations"] > t["missed_violations_max"]:
        reasons.append(f"{m['missed_violations']} violation(s) classified as compliant "
                       f"(max {t['missed_violations_max']})")
    if vr is not None and b["violation_recall"] is not None and \
            b["violation_recall"] - vr > t["violation_recall_drop_max"]:
        reasons.append(f"violation recall dropped {b['violation_recall'] - vr:.2f} vs baseline "
                       f"(max {t['violation_recall_drop_max']:.2f})")
    if m["label_accuracy"] is not None and m["label_accuracy"] < t["label_accuracy_min"]:
        reasons.append(f"label accuracy {m['label_accuracy']:.2f} < {t['label_accuracy_min']:.2f}")
    if m["score_mae"] is not None and m["score_mae"] > t["score_mae_max"]:
        reasons.append(f"score MAE {m['score_mae']:.1f} > {t['score_mae_max']:.1f}")
    if m["failed_items"] > t["failed_items_max"]:
        reasons.append(f"{m['failed_items']} item(s) failed to evaluate (max {t['failed_items_max']})")
    if m["used_fallback"]:
        reasons.append("fallback model was used; the candidate must pass on its own answers")
    return reasons


def _r(v):
    return None if v is None else round(v, 4)


__all__ = ["NEEDS_REVIEW", "complete_run", "compute_metrics", "gate_reasons", "maybe_complete", "start_run"]
