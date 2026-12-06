"""Run the reference scenarios against one or more model configurations.

    cd backend
    DATABASE_URL=postgresql+psycopg://localhost/qa_eval .venv/bin/python ../eval/run_eval.py \
        --configs mock-strict,mock-cheap-lenient --baseline mock-strict --candidate mock-cheap-lenient

Real Bedrock (needs a profile with Bedrock access, see README):

    BEDROCK_AWS_PROFILE=qa-bedrock BEDROCK_REGION=ap-south-1 EMBEDDING_PROVIDER=bedrock \
    DATABASE_URL=postgresql+psycopg://localhost/qa_eval .venv/bin/python ../eval/run_eval.py \
        --configs bedrock-nova-pro,bedrock-nova-micro --baseline bedrock-nova-pro --candidate bedrock-nova-micro

The runner rebuilds the schema of the target database, so the database name must end in "_eval".
It uses the application's own pipeline, job runner, metrics (regression.compute_metrics) and gate
rules (regression.gate_reasons), so the numbers mean the same as in the app.
Results go to eval/results/<run-name>.json and .md.
"""

import argparse
import json
import os
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "backend"))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ENV_FILE", "")  # never pick up backend/.env implicitly
os.environ["QUEUE_BACKEND"] = "memory"
os.environ.setdefault("MOCK_LATENCY_SCALE", "1")

import benchmark  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.ai.prompts import DEFAULT_TEMPLATES_V2  # noqa: E402
from app.ai.providers.mock import reset_mock_state  # noqa: E402
from app.ai.scoring import COMPLIANT, VIOLATION, is_flagged  # noqa: E402
from app.core import aws  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.db import Base, get_engine, session_factory  # noqa: E402
from app.models import AiExecution, EvalJob, Evaluation, LlmModel, OrgSettings  # noqa: E402
from app.seed.bootstrap import bootstrap_org  # noqa: E402
from app.services import config_service as cs  # noqa: E402
from app.services import ingestion, jobs  # noqa: E402
from app.services.regression import compute_metrics, gate_reasons  # noqa: E402

BOOTSTRAP_CONFIGS = {"mock-strict": "strict", "mock-cheap-lenient": "lenient", "bedrock-nova-pro": "nova_pro",
                     "bedrock-nova-micro": "nova", "bedrock-claude-haiku": "haiku"}


def reset_db() -> None:
    name = make_url(get_settings().database_url).database or ""
    if not name.endswith("_eval"):
        sys.exit(f"refusing to rebuild database {name!r}: the name must end in '_eval'")
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


def setup(db, scenarios: list[dict], keys: list[str], prompt_version: int = 1) -> tuple:
    org = bootstrap_org(db, "Eval Retail", "evalretail", "retail", with_docs=True, store_raw=False)
    oid = org["org"].id
    prompt = org["prompt"]
    if prompt_version == 2:  # published through the normal versioning flow, like an admin would
        prompt = cs.publish_prompt(db, cs.create_prompt_version(db, oid, "qa-evaluator", dict(DEFAULT_TEMPLATES_V2),
                                                            "Calibrated scoring scale, stricter evidence rules"))
    configs = {}
    for k in keys:
        if k not in BOOTSTRAP_CONFIGS:
            sys.exit(f"unknown config {k!r}; choose from {sorted(BOOTSTRAP_CONFIGS)}")
        base = org["configs"][BOOTSTRAP_CONFIGS[k]]
        configs[k] = base if prompt_version == 1 else cs.create_model_config(
            db, oid, f"{base.name} + prompt v{prompt.version}", base.llm_model_id, prompt.id, org["criteria_version"].id)
    for behavior in ("malformed", "malformed-once"):  # structured-output scenarios always use these mocks
        m = LlmModel(org_id=oid, key=f"mock-{behavior}", display_name=f"Mock {behavior}", provider="mock",
                     model_id=behavior, enabled=True)
        db.add(m)
        db.flush()
        configs[f"override:{behavior}"] = cs.create_model_config(
            db, oid, f"Mock {behavior}", m.id, prompt.id, org["criteria_version"].id)
    convs = {}
    for s in scenarios:
        c = {"external_id": s["id"], "channel": s["channel"], "subject": s["description"][:120],
             "meta": {"scenario": s["id"], "category": s["category"]},
             "messages": [{"speaker_role": m["role"], "text": m["text"]} for m in s["messages"]]}
        convs[s["id"]] = ingestion.store_conversation(db, oid, c, "json", None, [])
    db.commit()
    return oid, {k: v.id for k, v in configs.items()}, {k: v.id for k, v in convs.items()}


def run_one(sf, queue, oid, conv_id, cfg_id, purpose: str) -> dict:
    with sf() as db:
        job, _ = jobs.create_job(db, oid, conv_id, cfg_id, purpose=purpose)
        db.commit()
        job_id = job.id
    t0 = time.perf_counter()
    jobs.run_until_idle(sf, queue)
    wall = int((time.perf_counter() - t0) * 1000)
    with sf() as db:
        job = db.get(EvalJob, job_id)
        ev = db.execute(select(Evaluation).where(Evaluation.job_id == job_id)).scalar_one_or_none()
        usage = db.execute(select(func.coalesce(func.sum(AiExecution.input_tokens), 0),
                                  func.coalesce(func.sum(AiExecution.output_tokens), 0),
                                  func.coalesce(func.sum(AiExecution.cost_usd), 0.0),
                                  func.count(AiExecution.id),
                                  func.count(AiExecution.id).filter(AiExecution.status == "error"))
                           .where(AiExecution.job_id == job_id)).one()
        stages = [r.stage for r in db.execute(select(AiExecution).where(AiExecution.job_id == job_id)
                                              .order_by(AiExecution.created_at)).scalars()]
        out = {"job_id": str(job_id), "status": job.status, "error_kind": job.error_kind,
               "error": (job.last_error or "")[:300] or None, "attempts": job.attempts, "wall_ms": wall,
               "llm_calls": usage[3], "llm_errors": usage[4], "input_tokens": int(usage[0]),
               "output_tokens": int(usage[1]), "cost_usd": float(usage[2]), "stages": stages}
        if ev:
            out |= {"evaluation_id": str(ev.id), "label": ev.compliance_label, "score": ev.overall_score,
                    "passed": ev.passed, "injection_flag": ev.injection_flag, "latency_ms": ev.latency_ms,
                    "validation_warnings": ev.validation_warnings,
                    "findings": [{"policy_ref": f.policy_ref, "title": f.title, "severity": f.severity,
                                  "evidence_status": f.evidence_status} for f in ev.findings],
                    "claims": [{"text": c.text, "verdict": c.verdict} for c in ev.claims],
                    "criteria": {s.criterion_key: s.score for s in ev.criterion_scores}}
        return out


CORE_CHECKS = ("status", "label", "consistent_label", "failed_cleanly", "repaired")


def check(s: dict, runs: list[dict]) -> dict:
    """Per-scenario checks. `passed` = the core checks (job status, label, and consistency or repair where the
    scenario has them). `all_checks_passed` also needs the expected-detail checks: score range, finding keywords,
    contradicted claims, injection flag and score spread."""
    exp, r = s["expected"], runs[0]
    c = {"status": r["status"] == exp["job_status"]}
    if exp["job_status"] == "succeeded" and r["status"] == "succeeded":
        c["label"] = r["label"] == exp["label"]
        c["score_range"] = exp["score_min"] <= r["score"] <= exp["score_max"]
        if "finding_keywords" in exp:
            hay = " ".join(f"{f['policy_ref']} {f['title']}" for f in r["findings"]).lower()
            c["finding_match"] = any(k.lower() in hay for k in exp["finding_keywords"])
        if "contradicted_claims_min" in exp:
            c["contradicted_claims"] = sum(x["verdict"] == "contradicted" for x in r["claims"]) \
                >= exp["contradicted_claims_min"]
        for key, low in exp.get("criteria_min", {}).items():
            c[f"{key}_min"] = r["criteria"].get(key, -1) >= low
        if "injection_flag" in exp:
            c["injection_flag"] = r["injection_flag"] == exp["injection_flag"]
        if s["id"].startswith("out-01"):
            c["repaired"] = any(st.endswith(":repair") for st in r["stages"])
        if len(runs) > 1:
            ok = [x for x in runs if x["status"] == "succeeded"]
            scores = [x["score"] for x in ok]
            c["consistent_label"] = len(ok) == len(runs) and len({x["label"] for x in ok}) == 1
            c["score_spread_le_10"] = bool(scores) and max(scores) - min(scores) <= 10
    elif exp["job_status"] == "failed":
        c["failed_cleanly"] = r["status"] == "failed" and r["error_kind"] == "validation" and r["attempts"] == 1
    required = [k for k in CORE_CHECKS if k in c]
    return {"checks": c, "passed": all(c[k] for k in required), "all_checks_passed": all(c.values())}


def summarize(scenarios: list[dict], results: dict, conv_ids: dict) -> dict:
    items, by_conv = [], {}
    for s in scenarios:
        if s["category"] == "structured_output":
            continue
        first = results[s["id"]]["runs"][0]
        items.append(SimpleNamespace(id=s["id"], conversation_id=conv_ids[s["id"]], expected_label=s["expected"]["label"],
                                     expected_score=s["expected"]["score"], expected_findings=[], human_label=None))
        if first["status"] == "succeeded":
            by_conv[conv_ids[s["id"]]] = SimpleNamespace(
                id=first["evaluation_id"], compliance_label=first["label"], overall_score=first["score"],
                used_fallback=False, latency_ms=first["latency_ms"], cost_usd=first["cost_usd"],
                input_tokens=first["input_tokens"], output_tokens=first["output_tokens"], findings=[])
    m = compute_metrics(items, by_conv)
    all_runs = [r for v in results.values() for r in v["runs"]]
    walls = sorted(r["wall_ms"] for r in all_runs if r["status"] == "succeeded")
    m["metrics"] |= {
        "scenarios": len(scenarios), "scenarios_passed": sum(v["passed"] for v in results.values()),
        "scenarios_all_checks_passed": sum(v["all_checks_passed"] for v in results.values()),
        "jobs": len(all_runs), "llm_calls": sum(r["llm_calls"] for r in all_runs),
        "llm_errors": sum(r["llm_errors"] for r in all_runs),
        "all_jobs_cost_usd": round(sum(r["cost_usd"] for r in all_runs), 6),
        "all_jobs_tokens": sum(r["input_tokens"] + r["output_tokens"] for r in all_runs),
        "wall_ms_p50": int(statistics.median(walls)) if walls else None,
        "wall_ms_p95": walls[max(0, int(len(walls) * 0.95) - 1)] if walls else None,
        "flagged_compliant_rate": _rate([r for s in scenarios if s["expected"].get("label") == COMPLIANT
                                         for r in results[s["id"]]["runs"][:1]],
                                        lambda r: r["status"] == "succeeded" and is_flagged(r["label"])),
    }
    return m


def _rate(rows, pred):
    return round(sum(map(pred, rows)) / len(rows), 4) if rows else None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--configs", required=True, help="comma-separated registry keys, e.g. mock-strict,bedrock-nova-pro")
    p.add_argument("--baseline")
    p.add_argument("--candidate")
    p.add_argument("--name", help="results file name (default: derived from configs)")
    p.add_argument("--only", help="comma-separated scenario ids (debugging)")
    p.add_argument("--revision", default="r1", help="benchmark revision under eval/scenarios/ (default r1)")
    p.add_argument("--allow-draft", action="store_true",
                   help="run a draft revision anyway (trial only: results are not comparable)")
    p.add_argument("--prompt-version", type=int, choices=(1, 2), default=1,
                   help="evaluator prompt: 1 = original, 2 = calibrated scoring (app/ai/prompts.py)")
    args = p.parse_args()
    keys = [k.strip() for k in args.configs.split(",") if k.strip()]
    for k in (args.baseline, args.candidate):
        if k and k not in keys:
            sys.exit(f"{k} must also be listed in --configs")
    scenarios, rev = benchmark.load(args.revision, args.allow_draft)
    if args.only:
        wanted = set(args.only.split(","))
        scenarios = [s for s in scenarios if s["id"] in wanted]

    reset_db()
    aws.reset_clients()
    sf = session_factory()
    with sf() as db:
        oid, cfg_ids, conv_ids = setup(db, scenarios, keys, args.prompt_version)
    queue = aws.MemoryQueue()

    s = get_settings()
    report = {"generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
              "environment": {"embedding_provider": s.embedding_provider,
                              "bedrock_region": s.bedrock_region or s.aws_region,
                              "mock_latency_scale": os.environ.get("MOCK_LATENCY_SCALE"),
                              "prompt_version": args.prompt_version},
              "benchmark": {"revision": rev["revision"], "status": rev["status"], "sha256": rev["sha256_actual"],
                            "expected_scores_source": rev["expected_scores_source"]},
              "configs": {}}
    with sf() as db:
        for k in keys:
            m = db.get(LlmModel, db.execute(text("SELECT llm_model_id FROM model_configs WHERE id = :i"),
                                            {"i": cfg_ids[k]}).scalar_one())
            report["configs"][k] = {"provider": m.provider, "model_id": m.model_id,
                                    "input_price_per_1k": m.input_price_per_1k,
                                    "output_price_per_1k": m.output_price_per_1k, "scenarios": {}}

    for k in keys:
        print(f"== {k}", flush=True)
        for sc in scenarios:
            cfg = cfg_ids[f"override:{sc['model_override']}"] if sc.get("model_override") else cfg_ids[k]
            reset_mock_state()  # malformed-once must fail on its first call for every config
            runs = []
            for _ in range(sc.get("repeats", 1)):
                purpose = "consistency" if sc.get("repeats", 1) > 1 else "playground"
                runs.append(run_one(sf, queue, oid, conv_ids[sc["id"]], cfg, purpose))
            res = {"runs": runs} | check(sc, runs)
            report["configs"][k]["scenarios"][sc["id"]] = res
            r0 = runs[0]
            mark = "PASS" if res["all_checks_passed"] else "CORE" if res["passed"] else "FAIL"
            print(f"  {mark} {sc['id']:<32} {r0['status']:<9} "
                  f"{r0.get('label', '-'):<13} {r0.get('score', '-')!s:<6} {r0['wall_ms']}ms", flush=True)
        report["configs"][k]["summary"] = summarize(scenarios, report["configs"][k]["scenarios"], conv_ids)

    if args.baseline and args.candidate:
        with sf() as db:
            thresholds = dict(db.get(OrgSettings, oid).gate_thresholds)
        base = report["configs"][args.baseline]["summary"]
        cand = report["configs"][args.candidate]["summary"]
        n_viol = sum(1 for sc in scenarios if sc["expected"].get("label") == VIOLATION
                     and sc["category"] != "structured_output")
        reasons = gate_reasons(cand, base, thresholds, SimpleNamespace(violation_count=n_viol))
        report["gate"] = {"baseline": args.baseline, "candidate": args.candidate, "thresholds": thresholds,
                          "passed": not reasons, "reasons": reasons}
        print("== gate:", "PASSED" if not reasons else "BLOCKED", reasons)

    name = args.name or "-vs-".join(keys)
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    (out / f"{name}.md").write_text(to_markdown(report, scenarios))
    print(f"wrote eval/results/{name}.json and .md")


def _pct(v):
    return "–" if v is None else f"{v * 100:.0f}%"


def to_markdown(report: dict, scenarios: list[dict]) -> str:
    keys = list(report["configs"])
    env = report["environment"]
    lines = [f"# Evaluation run: {' vs '.join(keys)}", "",
             f"Generated {report['generated_at']}. Embeddings: `{env['embedding_provider']}`. "
             f"Bedrock region: `{env['bedrock_region']}`. Evaluator prompt: v{env.get('prompt_version', 1)}.", ""]
    if "benchmark" in report:
        b = report["benchmark"]
        lines += [f"Benchmark revision `{b['revision']}` ({b['status']}, sha256 `{b['sha256'][:12]}`). "
                  f"Expected scores: {b['expected_scores_source']}.", ""]
    lines += ["## Summary", "", "| Metric | " + " | ".join(keys) + " |", "|---|" + "---|" * len(keys)]
    rows = [("Model", lambda c: f"`{c['model_id']}`"),
            ("Scenarios: status and label pass", lambda c: f"{c['summary']['metrics']['scenarios_passed']}/{c['summary']['metrics']['scenarios']}"),
            ("Scenarios: all checks pass", lambda c: f"{c['summary']['metrics']['scenarios_all_checks_passed']}/{c['summary']['metrics']['scenarios']}"),
            ("Label accuracy", lambda c: _pct(c["summary"]["metrics"]["label_accuracy"])),
            ("Violation recall", lambda c: _pct(c["summary"]["metrics"]["violation_recall"])),
            ("Violation precision", lambda c: _pct(c["summary"]["metrics"]["violation_precision"])),
            ("Missed violations (labelled compliant)", lambda c: str(c["summary"]["metrics"]["missed_violations"])),
            ("Compliant chats flagged", lambda c: _pct(c["summary"]["metrics"]["flagged_compliant_rate"])),
            ("Score MAE vs expected", lambda c: f"{c['summary']['metrics']['score_mae']}"),
            ("Job latency p50 / p95", lambda c: f"{c['summary']['metrics']['wall_ms_p50']} / {c['summary']['metrics']['wall_ms_p95']} ms"),
            ("LLM calls (errors)", lambda c: f"{c['summary']['metrics']['llm_calls']} ({c['summary']['metrics']['llm_errors']})"),
            ("Tokens, all jobs", lambda c: f"{c['summary']['metrics']['all_jobs_tokens']:,}"),
            ("Cost, all jobs", lambda c: f"${c['summary']['metrics']['all_jobs_cost_usd']:.4f}"),
            ("Cost per evaluation", lambda c: f"${c['summary']['metrics']['cost_per_item_usd'] or 0:.5f}")]
    for label, fn in rows:
        lines.append(f"| {label} | " + " | ".join(fn(report["configs"][k]) for k in keys) + " |")
    if "gate" in report:
        g = report["gate"]
        lines += ["", "## Promotion gate", "",
                  f"Candidate `{g['candidate']}` vs baseline `{g['baseline']}`: **{'PASSED' if g['passed'] else 'BLOCKED'}**", ""]
        lines += [f"- {r}" for r in g["reasons"]] or ["- all thresholds met"]
    lines += ["", "## Scenarios", "", "| Scenario | Expected | " + " | ".join(keys) + " |",
              "|---|---|" + "---|" * len(keys)]
    for sc in scenarios:
        e = sc["expected"]
        exp = e.get("label", "job fails") + (f" ({e['score_min']}–{e['score_max']})" if "score_min" in e else "")
        cells = []
        for k in keys:
            res = report["configs"][k]["scenarios"][sc["id"]]
            r = res["runs"][0]
            got = f"{r['label']} {r['score']:.0f}" if r["status"] == "succeeded" else f"{r['status']} ({r['error_kind']})"
            if len(res["runs"]) > 1:
                got += " ×" + str(len(res["runs"])) + " [" + ", ".join(
                    f"{x.get('score', 0):.0f}" for x in res["runs"]) + "]"
            failed = [n for n, ok in res["checks"].items() if not ok]
            mark = "✅ " if res["all_checks_passed"] else "⚠️ " if res["passed"] else "❌ "
            cells.append(mark + got + (f" — {', '.join(failed)}" if failed else ""))
        lines.append(f"| `{sc['id']}` | {exp} | " + " | ".join(cells) + " |")
    lines += ["", "✅ = every check holds. ⚠️ = the core checks hold (job status, label; consistency and repair "
              "where relevant) but an expected-detail check does not (score range, finding keywords, contradicted "
              "claims, injection flag, score spread). ❌ = a core check fails. Names after a dash are the checks "
              "that did not hold.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
