"""Human review. AI rows are never modified; the human result is recomputed with the same scoring code."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import scoring
from app.core.errors import Invalid
from app.models import Evaluation, Review, ReviewCriterionOverride, ReviewItemDecision
from app.repos import get_owned

DECISIONS = {"approved", "rejected", "corrected"}


def human_result(ev: Evaluation, overrides: dict[uuid.UUID, float], rejected_findings: set[uuid.UUID],
                 rejected_claims: set[uuid.UUID]) -> dict:
    """Recompute the result from the model's raw scores, the reviewer's overrides and the findings the reviewer
    kept. The compliance cap is applied again here, so rejecting the finding that caused it removes the
    penalty; a human override is never capped."""
    crit_cfg = ev.config_snapshot["criteria"]
    by_key = {c["key"]: c for c in crit_cfg["criteria"]}
    inputs = []
    for cs in ev.criterion_scores:
        c = by_key[cs.criterion_key]
        raw = cs.model_score if cs.model_score is not None else cs.score
        inputs.append(scoring.CriterionInput(
            key=cs.criterion_key, weight=c["weight"], pass_threshold=c["pass_threshold"], mandatory=c["mandatory"],
            is_compliance=c["is_compliance"], score=overrides.get(cs.id, raw),
            # A human override is a human judgement: treat it as evidenced.
            evidence_status="supported" if cs.id in overrides else cs.evidence_status))
    findings = [scoring.FindingInput(severity=f.severity, confidence=f.confidence,
                                     evidence_status=f.evidence_status, policy_ref=f.policy_ref)
                for f in ev.findings if f.id not in rejected_findings]
    overridden = {cs.criterion_key for cs in ev.criterion_scores if cs.id in overrides}
    inputs, _ = scoring.cap_compliance_scores(inputs, findings, keep=overridden)
    res = scoring.evaluate(inputs, crit_cfg["pass_threshold"])
    kept_msgs = {m for f in ev.findings if f.id not in rejected_findings for m in f.message_ids}
    contradicted = sum(1 for c in ev.claims if c.verdict == "contradicted" and c.id not in rejected_claims
                       and not (set(c.message_ids) & kept_msgs))
    unverified = sum(1 for c in ev.claims if c.verdict == "insufficient_evidence" and c.id not in rejected_claims)
    label = scoring.compliance_label(inputs, findings, contradicted, unverified)
    return {"overall_score": res.overall_score, "passed": res.passed, "compliance_label": label}


def create_review(db: Session, org_id: uuid.UUID, reviewer_id: uuid.UUID, evaluation_id, payload: dict) -> Review:
    ev = get_owned(db, Evaluation, evaluation_id, org_id, what="Evaluation")
    decision = payload.get("decision")
    if decision not in DECISIONS:
        raise Invalid(f"decision must be one of {sorted(DECISIONS)}")

    score_ids = {cs.id: cs for cs in ev.criterion_scores}
    overrides: dict[uuid.UUID, float] = {}
    override_rows = []
    for o in payload.get("overrides", []):
        try:
            sid = uuid.UUID(str(o["criterion_score_id"]))
        except (KeyError, ValueError) as exc:
            raise Invalid("Each override needs a criterion_score_id") from exc
        if sid not in score_ids:
            raise Invalid("Override references a criterion score that is not part of this evaluation")
        human = float(o["score"])
        if not 0 <= human <= 100:
            raise Invalid("Scores must be between 0 and 100")
        overrides[sid] = human
        override_rows.append(ReviewCriterionOverride(org_id=org_id, criterion_score_id=sid,
                                                     criterion_key=score_ids[sid].criterion_key,
                                                     human_score=human, comment=o.get("comment")))

    claim_ids = {c.id for c in ev.claims}
    finding_ids = {f.id for f in ev.findings}
    rejected_claims, rejected_findings = set(), set()
    decision_rows = []
    for d in payload.get("item_decisions", []):
        item_type, dec = d.get("item_type"), d.get("decision")
        try:
            iid = uuid.UUID(str(d["item_id"]))
        except (KeyError, ValueError) as exc:
            raise Invalid("Each item decision needs an item_id") from exc
        valid = claim_ids if item_type == "claim" else finding_ids if item_type == "finding" else None
        if valid is None or iid not in valid:
            raise Invalid("Item decision references a claim or finding that is not part of this evaluation")
        if dec not in ("confirm", "reject"):
            raise Invalid("Item decision must be confirm or reject")
        if dec == "reject":
            (rejected_claims if item_type == "claim" else rejected_findings).add(iid)
        decision_rows.append(ReviewItemDecision(org_id=org_id, item_type=item_type, item_id=iid, decision=dec,
                                                comment=d.get("comment")))

    hr = human_result(ev, overrides, rejected_findings, rejected_claims)
    review = Review(org_id=org_id, evaluation_id=ev.id, reviewer_id=reviewer_id, decision=decision,
                    feedback=payload.get("feedback"), human_overall_score=hr["overall_score"],
                    human_passed=hr["passed"], human_label=hr["compliance_label"])
    review.overrides.extend(override_rows)
    review.item_decisions.extend(decision_rows)
    db.add(review)
    db.flush()
    return review


def latest_review(db: Session, evaluation_id: uuid.UUID) -> Review | None:
    return db.execute(select(Review).where(Review.evaluation_id == evaluation_id)
                      .order_by(Review.created_at.desc()).limit(1)).scalar_one_or_none()
