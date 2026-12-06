"""Dashboard KPIs and reports (definitions: docs/metrics.md sections 5 and 6).

Scope rule: only purpose='production' evaluations and jobs. Where a conversation has several
production evaluations, "latest" means the most recent succeeded one.
All queries are org-scoped and parameterized; filters are optional.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Invalid
from app.models import OrgSettings, RegressionRun

COMPLAINT_CATEGORIES = ["refund", "delivery", "billing", "account_access", "product_defect", "cancellation", "other"]


@dataclass
class Filters:
    org_id: uuid.UUID
    date_from: date | None = None
    date_to: date | None = None
    channel: str | None = None
    config_id: uuid.UUID | None = None
    criterion: str | None = None

    def params(self) -> dict:
        return {
            "org": self.org_id,
            "dfrom": datetime.combine(self.date_from, time.min) if self.date_from else None,
            "dto": datetime.combine(self.date_to + timedelta(days=1), time.min) if self.date_to else None,
            "channel": self.channel,
            "cfg": self.config_id,
            "criterion": self.criterion,
        }


# Production evaluations in scope (every one, not only latest) with filters applied.
PROD_EVALS = """
prod_evals AS (
  SELECT e.* FROM evaluations e JOIN conversations c ON c.id = e.conversation_id
  WHERE e.org_id = :org AND e.purpose = 'production'
    AND (CAST(:dfrom AS timestamptz) IS NULL OR e.created_at >= :dfrom)
    AND (CAST(:dto AS timestamptz) IS NULL OR e.created_at < :dto)
    AND (CAST(:channel AS text) IS NULL OR c.channel = :channel)
    AND (CAST(:cfg AS uuid) IS NULL OR e.model_config_id = :cfg)
)"""
LATEST = """
latest AS (
  SELECT DISTINCT ON (conversation_id) * FROM prod_evals ORDER BY conversation_id, created_at DESC
)"""
LATEST_REVIEW = """
latest_review AS (
  SELECT DISTINCT ON (r.evaluation_id) r.* FROM reviews r
  WHERE r.org_id = :org ORDER BY r.evaluation_id, r.created_at DESC
)"""
PROD_JOBS = """
prod_jobs AS (
  SELECT j.* FROM eval_jobs j JOIN conversations c ON c.id = j.conversation_id
  WHERE j.org_id = :org AND j.purpose = 'production'
    AND (CAST(:dfrom AS timestamptz) IS NULL OR j.created_at >= :dfrom)
    AND (CAST(:dto AS timestamptz) IS NULL OR j.created_at < :dto)
    AND (CAST(:channel AS text) IS NULL OR c.channel = :channel)
    AND (CAST(:cfg AS uuid) IS NULL OR j.model_config_id = :cfg)
)"""


def _with(*ctes: str) -> str:
    return "WITH " + ",".join(ctes) + "\n"


def _one(db: Session, sql: str, p: dict) -> dict:
    return dict(db.execute(text(sql), p).mappings().one())


def _all(db: Session, sql: str, p: dict) -> list[dict]:
    return [dict(r) for r in db.execute(text(sql), p).mappings().all()]


def _f(v, d=1):
    return round(float(v), d) if v is not None else None


def dashboard(db: Session, f: Filters) -> dict:
    p = f.params()
    settings = db.get(OrgSettings, f.org_id)
    p["sample_rate"] = settings.review_sample_rate if settings else 0.0

    convs = _one(db, """
        SELECT count(*) AS total FROM conversations c
        WHERE c.org_id = :org
          AND (CAST(:dfrom AS timestamptz) IS NULL OR c.created_at >= :dfrom)
          AND (CAST(:dto AS timestamptz) IS NULL OR c.created_at < :dto)
          AND (CAST(:channel AS text) IS NULL OR c.channel = :channel)""", p)

    core = _one(db, _with(PROD_EVALS, LATEST, LATEST_REVIEW) + """
        SELECT
          (SELECT count(*) FROM latest) AS evaluated,
          (SELECT round(avg(overall_score)::numeric, 1) FROM latest) AS avg_score,
          (SELECT count(*) FROM latest WHERE compliance_label = 'violation') AS violations,
          (SELECT count(*) FROM latest WHERE compliance_label = 'needs_review') AS needs_review,
          (SELECT count(*) FROM latest l WHERE NOT EXISTS (SELECT 1 FROM latest_review r WHERE r.evaluation_id = l.id)
             AND (l.compliance_label IN ('violation', 'needs_review')
                  OR (abs(hashtext(l.id::text)) % 1000) < :sample_rate * 1000)) AS pending_reviews,
          (SELECT count(*) FROM prod_evals e WHERE EXISTS (SELECT 1 FROM latest_review r WHERE r.evaluation_id = e.id))
             AS human_reviewed""", p)

    acc = _one(db, _with(PROD_EVALS, LATEST_REVIEW) + """
        SELECT count(*) AS n,
               avg(CASE WHEN e.compliance_label = r.human_label THEN 1.0 ELSE 0.0 END) AS label_agreement,
               avg(abs(e.overall_score - r.human_overall_score)) AS score_mae
        FROM prod_evals e JOIN latest_review r ON r.evaluation_id = e.id""", p)
    approval = _one(db, _with(PROD_EVALS, LATEST_REVIEW) + """
        SELECT count(*) FILTER (WHERE d.decision = 'confirm') AS confirmed,
               count(*) FILTER (WHERE d.decision = 'reject') AS rejected
        FROM prod_evals e JOIN latest_review r ON r.evaluation_id = e.id
        JOIN review_item_decisions d ON d.review_id = r.id""", p)
    decided = approval["confirmed"] + approval["rejected"]

    usage = _one(db, _with(PROD_JOBS) + """
        SELECT coalesce(sum(x.input_tokens), 0) AS input_tokens, coalesce(sum(x.output_tokens), 0) AS output_tokens,
               coalesce(sum(x.cost_usd), 0) AS cost_usd
        FROM ai_executions x JOIN prod_jobs j ON j.id = x.job_id""", p)
    latency = _one(db, _with(PROD_JOBS) + """
        SELECT avg(extract(epoch FROM (j.finished_at - j.started_at)) * 1000) AS job_ms,
               avg(l.llm_ms) AS llm_ms
        FROM prod_jobs j
        LEFT JOIN (SELECT job_id, sum(latency_ms) AS llm_ms FROM ai_executions WHERE org_id = :org GROUP BY job_id) l
          ON l.job_id = j.id
        WHERE j.status = 'succeeded' AND j.started_at IS NOT NULL AND j.finished_at IS NOT NULL""", p)

    prod_run = None
    if settings and settings.production_config_id:
        r = db.query(RegressionRun).filter(
            RegressionRun.org_id == f.org_id, RegressionRun.candidate_config_id == settings.production_config_id,
            RegressionRun.status == "completed").order_by(RegressionRun.completed_at.desc()).first()
        if r and r.metrics.get("candidate"):
            m = r.metrics["candidate"]
            prod_run = {"run_id": str(r.id), "label_accuracy": m.get("label_accuracy"),
                        "violation_recall": m.get("violation_recall"), "is_simulated": r.is_simulated}

    return {
        "total_conversations": convs["total"],
        "evaluated_conversations": core["evaluated"],
        "pending_reviews": core["pending_reviews"],
        "average_quality_score": _f(core["avg_score"]),
        "potential_violations": {"violation": core["violations"], "needs_review": core["needs_review"],
                                 "total": core["violations"] + core["needs_review"]},
        "human_reviewed": core["human_reviewed"],
        "ai_accuracy": {"reviewed": acc["n"], "label_agreement": _f(acc["label_agreement"], 3),
                        "score_mae": _f(acc["score_mae"]),
                        "finding_approval_rate": round(approval["confirmed"] / decided, 3) if decided else None,
                        "production_config_regression": prod_run},
        "tokens": {"input": int(usage["input_tokens"]), "output": int(usage["output_tokens"]),
                   "total": int(usage["input_tokens"]) + int(usage["output_tokens"])},
        "estimated_cost_usd": round(float(usage["cost_usd"]), 4),
        "avg_latency_ms": {"job": _f(latency["job_ms"], 0), "llm": _f(latency["llm_ms"], 0)},
    }


# ---------------- reports ----------------

def quality_trends(db: Session, f: Filters, bucket: str = "day") -> list[dict]:
    if bucket not in ("day", "week"):
        raise Invalid("bucket must be day or week")
    p = {**f.params(), "bucket": bucket}
    rows = _all(db, _with(PROD_EVALS) + """
        SELECT date_trunc(:bucket, created_at) AS period, count(*) AS evaluations,
               round(avg(overall_score)::numeric, 1) AS avg_score,
               avg(CASE WHEN passed THEN 1.0 ELSE 0.0 END) AS pass_rate,
               count(*) FILTER (WHERE compliance_label = 'violation') AS violations
        FROM prod_evals GROUP BY 1 ORDER BY 1""", p)
    return [{"period": r["period"].date().isoformat(), "evaluations": r["evaluations"],
             "avg_score": _f(r["avg_score"]), "pass_rate": _f(r["pass_rate"], 3), "violations": r["violations"]}
            for r in rows]


def recurring_complaints(db: Session, f: Filters) -> list[dict]:
    rows = {r["category"]: r["n"] for r in _all(db, _with(PROD_EVALS, LATEST) + """
        SELECT coalesce(complaint_category, 'other') AS category, count(*) AS n FROM latest GROUP BY 1""", f.params())}
    total = sum(rows.values())
    return sorted(({"category": c, "count": rows.get(c, 0), "share": round(rows.get(c, 0) / total, 3) if total else 0}
                   for c in COMPLAINT_CATEGORIES), key=lambda r: -r["count"])


def compliance_issues(db: Session, f: Filters) -> dict:
    p = f.params()
    findings = _all(db, _with(PROD_EVALS, LATEST) + """
        SELECT pf.policy_ref, max(pf.title) AS title, pf.severity, count(*) AS count,
               count(DISTINCT pf.evaluation_id) AS conversations,
               count(*) FILTER (WHERE pf.evidence_status = 'supported') AS supported
        FROM policy_findings pf JOIN latest l ON l.id = pf.evaluation_id
        GROUP BY pf.policy_ref, pf.severity ORDER BY count(*) DESC""", p)
    criteria = _all(db, _with(PROD_EVALS, LATEST) + """
        SELECT cs.criterion_key, count(*) AS evaluated,
               avg(CASE WHEN cs.passed THEN 0.0 ELSE 1.0 END) AS failure_rate,
               round(avg(cs.score)::numeric, 1) AS avg_score
        FROM criterion_scores cs JOIN latest l ON l.id = cs.evaluation_id
        WHERE CAST(:criterion AS text) IS NULL OR cs.criterion_key = :criterion
        GROUP BY cs.criterion_key ORDER BY failure_rate DESC""", p)
    for c in criteria:
        c["failure_rate"], c["avg_score"] = _f(c["failure_rate"], 3), _f(c["avg_score"])
    return {"findings": findings, "criteria": criteria}


def review_disagreement(db: Session, f: Filters) -> dict:
    p = f.params()
    per_criterion = _all(db, _with(PROD_EVALS, LATEST_REVIEW) + """
        SELECT cs.criterion_key, count(*) AS reviewed,
               count(o.id) AS overridden,
               avg(abs(cs.score - coalesce(o.human_score, cs.score))) AS mean_abs_diff
        FROM prod_evals e JOIN latest_review r ON r.evaluation_id = e.id
        JOIN criterion_scores cs ON cs.evaluation_id = e.id
        LEFT JOIN review_criterion_overrides o ON o.review_id = r.id AND o.criterion_score_id = cs.id
        WHERE CAST(:criterion AS text) IS NULL OR cs.criterion_key = :criterion
        GROUP BY cs.criterion_key ORDER BY count(o.id) DESC""", p)
    for c in per_criterion:
        c["override_rate"] = round(c["overridden"] / c["reviewed"], 3) if c["reviewed"] else None
        c["mean_abs_diff"] = _f(c["mean_abs_diff"])
    items = _all(db, _with(PROD_EVALS, LATEST_REVIEW) + """
        SELECT d.item_type, count(*) FILTER (WHERE d.decision = 'reject') AS rejected, count(*) AS decided
        FROM prod_evals e JOIN latest_review r ON r.evaluation_id = e.id
        JOIN review_item_decisions d ON d.review_id = r.id GROUP BY d.item_type""", p)
    for i in items:
        i["rejection_rate"] = round(i["rejected"] / i["decided"], 3) if i["decided"] else None
    matrix = _all(db, _with(PROD_EVALS, LATEST_REVIEW) + """
        SELECT e.compliance_label AS ai_label, r.human_label, count(*) AS count
        FROM prod_evals e JOIN latest_review r ON r.evaluation_id = e.id GROUP BY 1, 2 ORDER BY 1, 2""", p)
    return {"criteria": per_criterion, "items": items, "label_matrix": matrix}


def ai_costs(db: Session, f: Filters) -> dict:
    p = f.params()
    by_day = _all(db, _with(PROD_JOBS) + """
        SELECT date_trunc('day', x.created_at) AS day, x.model_id,
               j.execution_snapshot->>'config_name' AS config_name,
               sum(x.input_tokens + x.output_tokens) AS tokens, sum(x.cost_usd) AS cost_usd, count(*) AS calls
        FROM ai_executions x JOIN prod_jobs j ON j.id = x.job_id
        GROUP BY 1, 2, 3 ORDER BY 1, 2""", p)
    for r in by_day:
        r["day"], r["cost_usd"], r["tokens"] = r["day"].date().isoformat(), round(float(r["cost_usd"]), 5), int(r["tokens"])
    per_eval = _one(db, _with(PROD_EVALS) + """
        SELECT count(*) AS evaluations, coalesce(sum(cost_usd), 0) AS cost, avg(cost_usd) AS cost_per_eval
        FROM prod_evals""", p)
    return {"by_day": by_day, "evaluations": per_eval["evaluations"],
            "total_cost_usd": round(float(per_eval["cost"]), 5),
            "cost_per_evaluation_usd": _f(per_eval["cost_per_eval"], 6)}


def model_performance(db: Session, f: Filters) -> list[dict]:
    p = f.params()
    rows = _all(db, _with(PROD_JOBS, LATEST_REVIEW) + """
        SELECT j.model_config_id AS config_id, max(j.execution_snapshot->>'config_name') AS config_name,
               max(j.execution_snapshot->'model'->>'model_id') AS model_id,
               count(*) FILTER (WHERE j.status IN ('succeeded', 'failed')) AS finished,
               count(*) FILTER (WHERE j.status = 'failed') AS failed,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM (j.finished_at - j.started_at)) * 1000)
                 FILTER (WHERE j.status = 'succeeded') AS p50_ms,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM (j.finished_at - j.started_at)) * 1000)
                 FILTER (WHERE j.status = 'succeeded') AS p95_ms,
               avg(e.cost_usd) AS cost_per_eval,
               avg(CASE WHEN r.id IS NULL THEN NULL WHEN r.human_label = e.compliance_label THEN 1.0 ELSE 0.0 END)
                 AS human_agreement,
               count(r.id) AS reviewed
        FROM prod_jobs j
        LEFT JOIN evaluations e ON e.job_id = j.id
        LEFT JOIN latest_review r ON r.evaluation_id = e.id
        GROUP BY j.model_config_id""", p)
    out = []
    for r in rows:
        run = db.query(RegressionRun).filter(
            RegressionRun.org_id == f.org_id, RegressionRun.candidate_config_id == r["config_id"],
            RegressionRun.status == "completed").order_by(RegressionRun.completed_at.desc()).first()
        m = (run.metrics or {}).get("candidate", {}) if run else {}
        out.append({
            "config_id": str(r["config_id"]), "config_name": r["config_name"], "model_id": r["model_id"],
            "jobs_finished": r["finished"],
            "failure_rate": round(r["failed"] / r["finished"], 3) if r["finished"] else None,
            "latency_p50_ms": _f(r["p50_ms"], 0), "latency_p95_ms": _f(r["p95_ms"], 0),
            "cost_per_eval_usd": _f(r["cost_per_eval"], 6),
            "human_agreement": _f(r["human_agreement"], 3), "reviewed": r["reviewed"],
            "latest_regression": {"run_id": str(run.id), "gate_passed": run.gate_passed,
                                  "violation_recall": m.get("violation_recall"),
                                  "label_accuracy": m.get("label_accuracy"),
                                  "is_simulated": run.is_simulated} if run else None,
        })
    return out
