from datetime import UTC

from app.models import (
    Conversation,
    CriteriaSetVersion,
    DatasetItem,
    DatasetRevision,
    EvalJob,
    Evaluation,
    KbDocument,
    LlmModel,
    ModelConfig,
    PromptVersion,
    RegressionRun,
    Review,
)


def _s(v):
    return str(v) if v is not None else None


def _dt(v):
    return v.astimezone(UTC).isoformat() if v else None


def conversation(c: Conversation, with_messages: bool = False) -> dict:
    d = {"id": str(c.id), "external_id": c.external_id, "channel": c.channel, "subject": c.subject,
         "agent_user_id": _s(c.agent_user_id), "agent_name": c.agent_name, "source_format": c.source_format,
         "started_at": _dt(c.started_at), "created_at": _dt(c.created_at), "message_count": len(c.messages)}
    if with_messages:
        d["messages"] = [{"id": str(m.id), "seq": m.seq, "speaker_role": m.speaker_role,
                          "speaker_name": m.speaker_name, "ts": _dt(m.ts), "text": m.text} for m in c.messages]
    return d


def kb_document(d: KbDocument, chunk_count: int | None = None) -> dict:
    return {"id": str(d.id), "title": d.title, "category": d.category, "status": d.status,
            "created_at": _dt(d.created_at), "chunk_count": chunk_count}


def criteria_version(v: CriteriaSetVersion) -> dict:
    return {"id": str(v.id), "criteria_set_id": str(v.criteria_set_id), "version": v.version, "status": v.status,
            "pass_threshold": v.pass_threshold, "content_hash": v.content_hash, "published_at": _dt(v.published_at),
            "criteria": [{"id": str(c.id), "key": c.key, "name": c.name, "description": c.description,
                          "weight": c.weight, "pass_threshold": c.pass_threshold, "mandatory": c.mandatory,
                          "is_compliance": c.is_compliance} for c in v.criteria]}


def prompt(p: PromptVersion, with_templates: bool = True) -> dict:
    d = {"id": str(p.id), "name": p.name, "version": p.version, "status": p.status, "notes": p.notes,
         "content_hash": p.content_hash, "published_at": _dt(p.published_at), "created_at": _dt(p.created_at)}
    if with_templates:
        d["templates"] = p.templates
    return d


def llm_model(m: LlmModel) -> dict:
    return {"id": str(m.id), "key": m.key, "display_name": m.display_name, "provider": m.provider,
            "model_id": m.model_id, "input_price_per_1k": m.input_price_per_1k,
            "output_price_per_1k": m.output_price_per_1k, "max_tokens": m.max_tokens, "timeout_s": m.timeout_s,
            "supports_tools": m.supports_tools, "fallback_model_key": m.fallback_model_key, "enabled": m.enabled}


def model_config(c: ModelConfig, production_id=None, model: LlmModel | None = None,
                 prompt_v: PromptVersion | None = None, crit: CriteriaSetVersion | None = None) -> dict:
    d = {"id": str(c.id), "name": c.name, "llm_model_id": str(c.llm_model_id),
         "prompt_version_id": str(c.prompt_version_id), "criteria_set_version_id": str(c.criteria_set_version_id),
         "temperature": c.temperature, "allow_fallback": c.allow_fallback, "config_hash": c.config_hash,
         "is_production": production_id == c.id, "created_at": _dt(c.created_at)}
    if model:
        d["model"] = {"key": model.key, "display_name": model.display_name, "provider": model.provider,
                      "model_id": model.model_id}
    if prompt_v:
        d["prompt"] = {"name": prompt_v.name, "version": prompt_v.version}
    if crit:
        d["criteria_version"] = crit.version
    return d


def job(j: EvalJob) -> dict:
    snap = j.execution_snapshot or {}
    return {"id": str(j.id), "purpose": j.purpose, "status": j.status, "conversation_id": str(j.conversation_id),
            "model_config_id": str(j.model_config_id), "config_name": snap.get("config_name"),
            "model_id": snap.get("model", {}).get("model_id"), "attempts": j.attempts,
            "max_attempts": j.max_attempts, "cancel_requested": j.cancel_requested, "last_error": j.last_error,
            "error_kind": j.error_kind, "regression_run_id": _s(j.regression_run_id),
            "playground_run_id": _s(j.playground_run_id), "created_at": _dt(j.created_at),
            "started_at": _dt(j.started_at), "finished_at": _dt(j.finished_at),
            "next_attempt_at": _dt(j.next_attempt_at)}


def evaluation(e: Evaluation, review: Review | None = None) -> dict:
    snap = e.config_snapshot
    d = {
        "id": str(e.id), "job_id": str(e.job_id), "conversation_id": str(e.conversation_id),
        "model_config_id": str(e.model_config_id), "purpose": e.purpose,
        "config": {"name": snap.get("config_name"), "hash": snap.get("config_hash"),
                   "model": snap.get("model"), "prompt": {k: snap["prompt"][k] for k in ("name", "version", "hash")},
                   "criteria_version": snap["criteria"]["version"], "pass_threshold": snap["criteria"]["pass_threshold"]},
        "overall_score": e.overall_score, "passed": e.passed, "compliance_label": e.compliance_label,
        "complaint_category": e.complaint_category, "summary": e.summary, "injection_flag": e.injection_flag,
        "validation_warnings": e.validation_warnings, "input_tokens": e.input_tokens,
        "output_tokens": e.output_tokens, "cost_usd": e.cost_usd, "latency_ms": e.latency_ms,
        "used_fallback": e.used_fallback, "created_at": _dt(e.created_at),
        "criterion_scores": [
            {"id": str(s.id), "criterion_id": str(s.criterion_id), "criterion_key": s.criterion_key,
             "name": next((c["name"] for c in snap["criteria"]["criteria"] if c["key"] == s.criterion_key), s.criterion_key),
             "weight": next((c["weight"] for c in snap["criteria"]["criteria"] if c["key"] == s.criterion_key), None),
             "mandatory": next((c["mandatory"] for c in snap["criteria"]["criteria"] if c["key"] == s.criterion_key), False),
             "score": s.score, "model_score": s.model_score, "passed": s.passed, "explanation": s.explanation,
             "evidence_status": s.evidence_status, "message_ids": s.message_ids, "citations": s.citations}
            for s in e.criterion_scores],
        "claims": [{"id": str(c.id), "text": c.text, "verdict": c.verdict, "explanation": c.explanation,
                    "message_ids": c.message_ids, "citations": c.citations} for c in e.claims],
        "findings": [{"id": str(f.id), "policy_ref": f.policy_ref, "title": f.title, "description": f.description,
                      "severity": f.severity, "confidence": f.confidence, "evidence_status": f.evidence_status,
                      "message_ids": f.message_ids, "citations": f.citations} for f in e.findings],
    }
    d["review"] = review_out(review) if review else None
    return d


def review_out(r: Review) -> dict:
    return {"id": str(r.id), "reviewer_id": str(r.reviewer_id), "decision": r.decision, "feedback": r.feedback,
            "human_overall_score": r.human_overall_score, "human_passed": r.human_passed,
            "human_label": r.human_label, "created_at": _dt(r.created_at),
            "overrides": [{"criterion_score_id": str(o.criterion_score_id), "criterion_key": o.criterion_key,
                           "score": o.human_score, "comment": o.comment} for o in r.overrides],
            "item_decisions": [{"item_type": d.item_type, "item_id": str(d.item_id), "decision": d.decision,
                                "comment": d.comment} for d in r.item_decisions]}


def dataset_item(i: DatasetItem) -> dict:
    return {"id": str(i.id), "conversation_id": str(i.conversation_id), "revision_id": _s(i.revision_id),
            "expected_label": i.expected_label, "expected_score": i.expected_score,
            "expected_findings": i.expected_findings, "expected_evidence": i.expected_evidence,
            "human_label": i.human_label, "notes": i.notes}


def revision(r: DatasetRevision) -> dict:
    return {"id": str(r.id), "dataset_id": str(r.dataset_id), "revision": r.revision, "item_count": r.item_count,
            "violation_count": r.violation_count, "compliant_count": r.compliant_count,
            "created_at": _dt(r.created_at)}


def regression_run(r: RegressionRun, names: dict | None = None) -> dict:
    names = names or {}
    return {"id": str(r.id), "status": r.status, "dataset_revision_id": str(r.dataset_revision_id),
            "candidate_config_id": str(r.candidate_config_id),
            "candidate_name": names.get(r.candidate_config_id),
            "baseline_config_id": str(r.baseline_config_id), "baseline_name": names.get(r.baseline_config_id),
            "thresholds": r.thresholds, "metrics": r.metrics, "item_results": r.item_results,
            "gate_passed": r.gate_passed, "gate_reasons": r.gate_reasons, "is_simulated": r.is_simulated,
            "created_at": _dt(r.created_at), "completed_at": _dt(r.completed_at)}
