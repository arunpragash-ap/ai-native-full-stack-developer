"""Reference datasets: editable draft items, frozen immutable revisions, and the org's gate dataset."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.scoring import LABELS, VIOLATION
from app.core.errors import Conflict, Invalid
from app.models import Conversation, Dataset, DatasetItem, DatasetRevision, Evaluation, OrgSettings
from app.repos import get_owned
from app.services.review import latest_review

MIN_GATE_VIOLATIONS = 3
MIN_GATE_COMPLIANT = 3


def add_item(db: Session, org_id: uuid.UUID, dataset: Dataset, data: dict) -> DatasetItem:
    conv = get_owned(db, Conversation, data.get("conversation_id"), org_id, what="Conversation")
    label = data.get("expected_label")
    if label not in LABELS:
        raise Invalid(f"expected_label must be one of {list(LABELS)}")
    score = float(data.get("expected_score", 0))
    if not 0 <= score <= 100:
        raise Invalid("expected_score must be between 0 and 100")
    item = DatasetItem(org_id=org_id, dataset_id=dataset.id, revision_id=None, conversation_id=conv.id,
                       expected_label=label, expected_score=score,
                       expected_findings=list(data.get("expected_findings", [])),
                       expected_evidence=list(data.get("expected_evidence", [])),
                       human_label=data.get("human_label"), notes=data.get("notes"))
    db.add(item)
    db.flush()
    return item


def add_item_from_review(db: Session, org_id: uuid.UUID, dataset: Dataset, evaluation_id) -> DatasetItem:
    ev = get_owned(db, Evaluation, evaluation_id, org_id, what="Evaluation")
    review = latest_review(db, ev.id)
    if review is None:
        raise Invalid("Only human-reviewed evaluations can be added as reference items")
    rejected = {d.item_id for d in review.item_decisions if d.decision == "reject"}
    findings = sorted({f.policy_ref for f in ev.findings if f.id not in rejected})
    return add_item(db, org_id, dataset, {
        "conversation_id": ev.conversation_id, "expected_label": review.human_label,
        "expected_score": review.human_overall_score, "expected_findings": findings,
        "human_label": review.human_label, "notes": f"From reviewed evaluation {ev.id}"})


def freeze(db: Session, org_id: uuid.UUID, dataset: Dataset) -> DatasetRevision:
    drafts = db.execute(select(DatasetItem).where(DatasetItem.dataset_id == dataset.id,
                                                  DatasetItem.revision_id.is_(None))).scalars().all()
    if not drafts:
        raise Invalid("Dataset has no draft items to freeze")
    last = db.execute(select(func.max(DatasetRevision.revision))
                      .where(DatasetRevision.dataset_id == dataset.id)).scalar() or 0
    rev = DatasetRevision(org_id=org_id, dataset_id=dataset.id, revision=last + 1, item_count=len(drafts),
                          violation_count=sum(d.expected_label == VIOLATION for d in drafts),
                          compliant_count=sum(d.expected_label == "compliant" for d in drafts))
    db.add(rev)
    db.flush()
    for d in drafts:
        db.add(DatasetItem(org_id=org_id, dataset_id=dataset.id, revision_id=rev.id,
                           conversation_id=d.conversation_id, expected_label=d.expected_label,
                           expected_score=d.expected_score, expected_findings=list(d.expected_findings),
                           expected_evidence=list(d.expected_evidence), human_label=d.human_label, notes=d.notes))
    db.flush()
    return rev


def assert_item_editable(item: DatasetItem) -> None:
    if item.revision_id is not None:
        raise Conflict("Items in a frozen revision are immutable", code="immutable")


def set_gate_dataset(db: Session, org_id: uuid.UUID, revision_id) -> OrgSettings:
    rev = get_owned(db, DatasetRevision, revision_id, org_id, what="Dataset revision")
    if rev.violation_count < MIN_GATE_VIOLATIONS or rev.compliant_count < MIN_GATE_COMPLIANT:
        raise Invalid(f"A gate dataset needs at least {MIN_GATE_VIOLATIONS} expected violations and "
                      f"{MIN_GATE_COMPLIANT} expected compliant items")
    settings = db.get(OrgSettings, org_id)
    settings.gate_dataset_revision_id = rev.id
    db.flush()
    return settings
