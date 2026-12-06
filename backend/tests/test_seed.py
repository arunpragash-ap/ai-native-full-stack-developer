"""The demo seeder meets the required minimums, is reproducible and does not duplicate data."""

from sqlalchemy import text

from app.seed import main as seed
from app.seed.generator import generate


def test_seed_counts_labels_and_idempotency(db):
    counts = seed.run(store_raw=False)
    assert counts["organizations"] >= 3
    assert counts["users"] >= 20
    assert counts["kb_documents"] >= 20
    assert counts["conversations"] >= 100
    assert counts["criteria_set_versions"] >= 5
    assert counts["prompt_versions"] >= 3
    assert counts["production_evaluations"] >= 30
    assert counts["reviews"] > 0

    # The strict mock agrees with every expected label except the dismissive-tone conversations: those are
    # Communication Standards violations, which its rules do not detect. The disagreement is kept visible
    # rather than tuning the mock. Accuracy credit still holds: the facts in them are correct.
    mismatches = db.execute(text("""
        SELECT coalesce(c.meta->>'kind', c.meta->>'scenario') AS kind, e.compliance_label,
               (SELECT cs.score FROM criterion_scores cs
                WHERE cs.evaluation_id = e.id AND cs.criterion_key = 'response_accuracy') AS accuracy
        FROM evaluations e JOIN conversations c ON c.id = e.conversation_id
        WHERE e.purpose = 'production' AND c.meta->>'expected_label' <> e.compliance_label""")).all()
    assert mismatches, "expected the strict mock to miss the dismissive-tone violations"
    assert {m.kind for m in mismatches} <= {"rude", "rude_dismissive"}
    assert all(m.compliance_label == "compliant" and m.accuracy >= 60 for m in mismatches)
    # One simulated regression run that the gate blocks.
    run = db.execute(text("SELECT status, gate_passed, is_simulated FROM regression_runs")).one()
    assert tuple(run) == ("completed", False, True)
    # Production history is spread over several days for the trend charts.
    days = db.execute(text("SELECT count(DISTINCT created_at::date) FROM evaluations "
                           "WHERE purpose = 'production'")).scalar_one()
    assert days >= 7
    # Every org has a gate dataset.
    assert db.execute(text("SELECT count(*) FROM org_settings WHERE gate_dataset_revision_id IS NOT NULL")
                      ).scalar_one() == 3

    assert seed.run(store_raw=False) == {"skipped": True}
    assert db.execute(text("SELECT count(*) FROM conversations")).scalar_one() == counts["conversations"]


def test_generator_is_deterministic():
    a = generate("telecom", "bolt", 30, ["agent@bolt.example"])
    b = generate("telecom", "bolt", 30, ["agent@bolt.example"])
    assert a == b and len(a) == 30
    assert {c["meta"]["kind"] for c in a} >= {"compliant", "wrong_info", "violation", "missing", "injection"}
