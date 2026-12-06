"""Seed demo data: `python -m app.seed.main [--reset] [--no-s3]`.

Idempotent: if the demo organizations exist, nothing is created unless --reset is given.
All evaluations use the mock models, so seeding needs no AWS credentials and is reproducible.

What it creates:
- 3 organizations (retail, telecom, travel) with 7 users each plus the super admin (22 users)
- 8 knowledge base documents per organization (24)
- 100 conversations: Acme 40 (10 reference scenarios + 30 generated), Bolt 30, Cirrus 30
- per organization: 5 criteria configurations (4 published, 1 draft) and 3 prompt versions
  (2 published, 1 draft)
- 80 completed production evaluations, spread over the last four weeks for the trend charts
- human reviews (approvals, corrections, rejected findings)
- a frozen gate dataset per organization and one SIMULATED regression run that fails the gate
"""

import argparse
import logging
import random
from datetime import timedelta

from sqlalchemy import select, text

from app.ai.prompts import DEFAULT_TEMPLATES_V2
from app.core import aws
from app.core.config import get_settings
from app.core.db import Base, get_engine, session_factory, utcnow
from app.core.logging import configure_logging
from app.core.security import hash_password
from app.models import CriteriaSet, Dataset, Evaluation, Organization, Role, User
from app.seed.bootstrap import DEFAULT_CRITERIA, bootstrap_org, create_super_admin
from app.seed.generator import generate
from app.seed.scenarios import SCENARIOS, scenario_conversation
from app.services import config_service as cs
from app.services import datasets as ds
from app.services import ingestion, jobs, regression, review

log = logging.getLogger("app.seed")

PASSWORD = get_settings().seed_password  # "Passw0rd!" locally; a Secrets Manager value on AWS
# (name, slug, industry, generated conversations, how many of them get a production evaluation)
ORGS = [("Acme Retail Co", "acme", "retail", 30, 30), ("Bolt Telecom", "bolt", "telecom", 30, 20),
        ("Cirrus Travel", "cirrus", "travel", 30, 20)]
DAYS_OF_HISTORY = 28


def reset() -> None:
    engine = get_engine()
    names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


def _crit(**changes) -> list[dict]:
    """Default criteria with per-key overrides, e.g. _crit(policy_compliance={"weight": 5})."""
    return [{**c, **changes.get(c["key"], {})} for c in DEFAULT_CRITERIA]


def _extra_configs(db, org: dict) -> None:
    """Criteria configurations 2-5 and prompt versions 2-3 (bootstrap already created version 1 of each)."""
    oid = org["org"].id
    default_set = db.get(CriteriaSet, org["criteria_version"].criteria_set_id)
    cs.publish_criteria_version(db, cs.create_criteria_version(
        db, oid, default_set, _crit(policy_compliance={"weight": 4, "pass_threshold": 70}), 75))
    cs.create_criteria_version(  # stays a draft: shows the edit-then-publish flow
        db, oid, default_set, _crit(communication_quality={"weight": 2}), 75)

    audit = CriteriaSet(org_id=oid, name="Compliance audit",
                        description="Used for monthly compliance audits: policy and grounding are mandatory")
    cx = CriteriaSet(org_id=oid, name="Customer experience",
                     description="Tone and resolution weighted higher; policy compliance stays mandatory")
    db.add_all([audit, cx])
    db.flush()
    cs.publish_criteria_version(db, cs.create_criteria_version(db, oid, audit, _crit(
        policy_compliance={"weight": 5, "pass_threshold": 75},
        knowledge_grounding={"weight": 3, "mandatory": True, "is_compliance": True}), 75))
    cs.publish_criteria_version(db, cs.create_criteria_version(db, oid, cx, _crit(
        communication_quality={"weight": 3, "pass_threshold": 70},
        problem_resolution={"weight": 3, "pass_threshold": 60}), 70))

    v2 = dict(DEFAULT_TEMPLATES_V2)
    cs.publish_prompt(db, cs.create_prompt_version(db, oid, "qa-evaluator", v2,
                                                   "Calibrated scoring scale, stricter evidence rules"))
    v3 = dict(v2)
    v3["system"] += "\nFlag any promise of compensation that the policy does not explicitly allow."
    cs.create_prompt_version(db, oid, "qa-evaluator", v3, "Draft: compensation promises")


def _balanced(convs: list, n: int) -> list:
    """Pick n conversations covering every expected label (4 violations, 4 compliant, the rest needs_review)."""
    want = {"violation": 4, "compliant": 4, "needs_review": n - 8}
    picked = []
    for label, k in want.items():
        picked += [c for c in convs if c.meta["expected_label"] == label][:k]
    return picked


def _backdate(db, org_ids: list) -> None:
    """Spread production activity over the last weeks so dashboards and trends have history."""
    params = {"orgs": org_ids}
    db.execute(text("""
        CREATE TEMP TABLE seed_shift ON COMMIT DROP AS
        SELECT j.id AS job_id, (c.created_at + interval '7 minutes') - j.created_at AS delta
        FROM eval_jobs j JOIN conversations c ON c.id = j.conversation_id
        WHERE j.purpose = 'production' AND j.org_id = ANY(:orgs)"""), params)
    db.execute(text("""UPDATE eval_jobs j SET created_at = j.created_at + s.delta,
        enqueued_at = j.enqueued_at + s.delta, started_at = j.started_at + s.delta,
        finished_at = j.finished_at + s.delta FROM seed_shift s WHERE j.id = s.job_id"""))
    db.execute(text("UPDATE evaluations e SET created_at = e.created_at + s.delta FROM seed_shift s "
                    "WHERE e.job_id = s.job_id"))
    db.execute(text("UPDATE ai_executions a SET created_at = a.created_at + s.delta FROM seed_shift s "
                    "WHERE a.job_id = s.job_id"))
    db.execute(text("""UPDATE reviews r SET created_at = LEAST(e.created_at + interval '1 day', now())
        FROM evaluations e WHERE e.id = r.evaluation_id AND r.org_id = ANY(:orgs)"""), params)


def _review_some(db, org: dict, rng: random.Random, count: int) -> int:
    """Human reviews: approve most, correct a few scores, reject a finding the reviewer disagrees with."""
    oid = org["org"]
    evals = db.execute(select(Evaluation).where(Evaluation.org_id == oid, Evaluation.purpose == "production")
                       .order_by(Evaluation.created_at)).scalars().all()
    flagged = [e for e in evals if e.compliance_label != "compliant"]
    clean = [e for e in evals if e.compliance_label == "compliant"]
    picks = flagged[: count * 2 // 3] + clean[: count - min(len(flagged), count * 2 // 3)]
    for i, ev in enumerate(picks):
        reviewer_id = org["reviewers"][i % 2]
        payload: dict = {"decision": "approved", "feedback": "AI result matches my reading of the transcript."}
        if i % 4 == 1 and ev.criterion_scores:
            comm = next((s for s in ev.criterion_scores if s.criterion_key == "communication_quality"),
                        ev.criterion_scores[0])
            payload = {"decision": "corrected", "feedback": "Tone was better than the AI judged; adjusted the score.",
                       "overrides": [{"criterion_score_id": str(comm.id), "score": min(100, comm.score + 15),
                                      "comment": "Agent apologized and stayed professional."}]}
        elif i % 4 == 3 and ev.findings:
            f = ev.findings[0]
            payload = {"decision": "corrected",
                       "feedback": "The flagged issue is not a violation here; the supervisor had approved it.",
                       "item_decisions": [{"item_type": "finding", "item_id": str(f.id), "decision": "reject",
                                           "comment": "Supervisor approval is noted in the ticket."}]}
        elif rng.random() < 0.15:
            payload = {"decision": "rejected", "feedback": "Evaluation missed context; re-run after the KB update."}
        review.create_review(db, oid, reviewer_id, ev.id, payload)
    return len(picks)


def run(store_raw: bool = True) -> dict:
    sf = session_factory()
    rng = random.Random(7)
    now = utcnow()
    with sf() as db:
        if db.execute(select(Organization).where(Organization.slug == "acme")).first():
            log.info("demo data already present; use --reset to recreate")
            return {"skipped": True}
        if store_raw:
            aws.ensure_bucket()
        create_super_admin(db, PASSWORD)
        orgs = {}
        for name, slug, industry, _, _ in ORGS:
            org = bootstrap_org(db, name, slug, industry, PASSWORD, store_raw=store_raw)
            agent3 = User(org_id=org["org"].id, email=f"agent3@{slug}.example", name=f"Agent3 {name.split()[0]}",
                          password_hash=hash_password(PASSWORD), role=Role.AGENT)
            db.add(agent3)
            org["users"]["agent3"] = agent3
            _extra_configs(db, org)
            orgs[slug] = org
        db.commit()

        to_evaluate = []
        gate_items: dict[str, list] = {}
        for _name, slug, industry, n_generated, n_eval in ORGS:
            org = orgs[slug]
            oid = org["org"].id
            agents = [f"agent@{slug}.example", f"agent2@{slug}.example", f"agent3@{slug}.example"]
            convs = []
            if slug == "acme":  # the hand-written reference scenarios (also the core of the gate dataset)
                for i, scn in enumerate(SCENARIOS):
                    c = ingestion.store_conversation(db, oid, scenario_conversation(scn, agents[i % 3]),
                                                     "seed", None, [])
                    s = SCENARIOS[scn]
                    c.meta = {**c.meta, "expected_label": s["expected_label"],
                              "expected_findings": s["expected_findings"], "expected_score": s["expected_score"],
                              "expected_criteria_min": s.get("expected_criteria_min", {})}
                    convs.append(c)
            generated = [ingestion.store_conversation(db, oid, g, "seed", None, [])
                         for g in generate(industry, slug, n_generated, agents)]
            convs += generated
            db.flush()
            for c in convs:  # spread over the last weeks, during working hours
                age = timedelta(days=rng.randint(0, DAYS_OF_HISTORY), hours=rng.randint(0, 8),
                                minutes=rng.randint(0, 59))
                c.created_at = c.started_at = now - age
            evaluated = convs[: len(convs) - n_generated + n_eval]
            to_evaluate += [(oid, c.id, org["configs"]["strict"].id) for c in evaluated]
            # Gate dataset: Acme uses its 10 scenarios + 10 generated; the others 10 generated each.
            gate_items[slug] = (convs[:10] if slug == "acme" else []) + _balanced(generated, 10)
        db.flush()

        for slug, items in gate_items.items():
            oid = orgs[slug]["org"].id
            dataset = Dataset(org_id=oid, name="Compliance gate set",
                              description="Labelled reference conversations used by the promotion gate")
            db.add(dataset)
            db.flush()
            for c in items:
                ds.add_item(db, oid, dataset, {"conversation_id": c.id, "expected_label": c.meta["expected_label"],
                                               "expected_score": c.meta["expected_score"],
                                               "expected_findings": c.meta["expected_findings"]})
            ds.set_gate_dataset(db, oid, ds.freeze(db, oid, dataset).id)
        for oid, conv_id, cfg_id in to_evaluate:
            jobs.create_job(db, oid, conv_id, cfg_id)
        db.commit()
        # Plain ids for the later sessions (ORM objects from this session expire on commit).
        ids = {slug: {"org": o["org"].id, "reviewers": [o["users"]["reviewer"].id, o["users"]["reviewer2"].id],
                      "qm": o["users"]["qm"].id, "lenient": o["configs"]["lenient"].id} for slug, o in orgs.items()}

    queue = aws.MemoryQueue()  # evaluate synchronously, independent of any running worker
    jobs.run_until_idle(sf, queue, max_rounds=500)

    with sf() as db:
        reviewed = sum(_review_some(db, ids[slug], rng, n) for slug, n in (("acme", 12), ("bolt", 6), ("cirrus", 6)))
        _backdate(db, [i["org"] for i in ids.values()])
        # One SIMULATED regression: the cheap lenient mock misses violations, so the gate blocks it.
        acme = ids["acme"]
        rev_id = db.execute(text("SELECT gate_dataset_revision_id FROM org_settings WHERE org_id = :o"),
                            {"o": acme["org"]}).scalar_one()
        regression.start_run(db, acme["org"], rev_id, acme["lenient"], created_by=acme["qm"])
        db.commit()
    jobs.run_until_idle(sf, queue, max_rounds=200)

    with sf() as db:
        counts = {t: db.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in
                  ("organizations", "users", "kb_documents", "conversations", "criteria_set_versions",
                   "prompt_versions", "evaluations", "reviews", "regression_runs")}
        counts["production_evaluations"] = db.execute(text(
            "SELECT count(*) FROM evaluations WHERE purpose = 'production'")).scalar_one()
        counts["reviewed"] = reviewed
    log.info("seed complete: %s", counts)
    return counts


def main():
    configure_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--reset", action="store_true")
    p.add_argument("--no-s3", action="store_true", help="skip storing raw files in S3")
    args = p.parse_args()
    if args.reset:
        reset()
    _ = get_settings()
    print(run(store_raw=not args.no_s3))


if __name__ == "__main__":
    main()
