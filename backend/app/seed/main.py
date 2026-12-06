"""Seed demo data: `python -m app.seed.main [--reset]`.

Idempotent: if the demo organizations exist, nothing is created unless --reset is given.
"""

import argparse
import logging

from sqlalchemy import select, text

from app.core import aws
from app.core.config import get_settings
from app.core.db import Base, get_engine, session_factory
from app.core.logging import configure_logging
from app.models import Dataset, Organization
from app.seed.bootstrap import bootstrap_org, create_super_admin
from app.seed.scenarios import SCENARIOS, scenario_conversation
from app.services import datasets as ds
from app.services import ingestion, jobs

log = logging.getLogger("app.seed")

ORGS = [("Acme Retail Co", "acme", "retail"), ("Bolt Telecom", "bolt", "telecom"),
        ("Cirrus Travel", "cirrus", "travel")]


def reset() -> None:
    engine = get_engine()
    names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


def run(store_raw: bool = True) -> dict:
    sf = session_factory()
    with sf() as db:
        if db.execute(select(Organization).where(Organization.slug == "acme")).first():
            log.info("demo data already present; use --reset to recreate")
            return {"skipped": True}
        if store_raw:
            aws.ensure_bucket()
        create_super_admin(db)
        orgs = {slug: bootstrap_org(db, name, slug, industry, store_raw=store_raw) for name, slug, industry in ORGS}
        db.commit()

        acme = orgs["acme"]
        oid = acme["org"].id
        agents = ["agent@acme.example", "agent2@acme.example"]
        convs = {}
        for i, name in enumerate(SCENARIOS):
            convs[name] = ingestion.store_conversation(db, oid, scenario_conversation(name, agents[i % 2]),
                                                       "seed", None, [])
        db.flush()
        dataset = Dataset(org_id=oid, name="Compliance gate set", description="Labelled reference conversations")
        db.add(dataset)
        db.flush()
        for name, s in SCENARIOS.items():
            ds.add_item(db, oid, dataset, {"conversation_id": convs[name].id, "expected_label": s["expected_label"],
                                           "expected_score": s["expected_score"],
                                           "expected_findings": s["expected_findings"]})
        rev = ds.freeze(db, oid, dataset)
        ds.set_gate_dataset(db, oid, rev.id)
        for c in convs.values():
            jobs.create_job(db, oid, c.id, acme["configs"]["strict"].id)
        db.commit()

    queue = aws.MemoryQueue()  # seed evaluations synchronously, independent of the running worker
    jobs.run_until_idle(sf, queue)
    log.info("seed complete")
    return {"orgs": len(ORGS)}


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
