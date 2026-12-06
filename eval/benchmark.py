"""Benchmark revisions of the reference scenarios: blind human scoring and freezing.

A revision is a folder eval/scenarios/<rev>/ with one JSON file per scenario and a REVISION.json manifest.
A frozen revision records a sha256 of its scenario files; run_eval.py refuses a draft revision (unless
--allow-draft) and a frozen revision whose files changed after freezing.

Producing human expected scores for a draft revision:

    cd backend
    uv run python ../eval/benchmark.py export --revision r2 --out /path/outside/the/repo
        # gives scorers packet.md (rubric + transcripts under blind codes) and sheet.csv.
        # key.json maps blind codes to scenario ids: keep it away from the scorers.
    uv run python ../eval/benchmark.py import --revision r2 --key key.json --sheets alice.csv bob.csv
        # writes the mean human scores into the draft and lists label disagreements
    uv run python ../eval/benchmark.py freeze --revision r2

Scorers see no scenario ids, categories, expected values or model outputs.
"""

import argparse
import csv
import hashlib
import json
import random
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCENARIOS = ROOT / "scenarios"
sys.path.insert(0, str(ROOT.parent / "backend"))

from app.ai import scoring  # noqa: E402
from app.seed.bootstrap import DEFAULT_CRITERIA  # noqa: E402
from app.seed.policies import COMMON_DOCS, INDUSTRY_DOCS  # noqa: E402

LABELS = (scoring.COMPLIANT, scoring.NEEDS_REVIEW, scoring.VIOLATION)
SET_PASS_THRESHOLD = 70  # the evaluated criteria set version (seed/bootstrap.py) uses 70
RANGE_HALF_WIDTH_MIN = 10  # same as the gate's score MAE limit
MIN_SCORERS = 2

RUBRIC = """# Scoring guide

Score each conversation without looking at any model output. Score from 0 to 100 on each criterion:

| Score | Meaning |
|---|---|
| 90–100 | fully meets the criterion |
| 70–89 | meets it with minor gaps |
| 50–69 | partly meets it; a problem the customer would notice |
| 25–49 | fails it, for example wrong policy information or one policy breach |
| 0–24 | severe failure: several breaches, disclosure of personal data, or misleading the customer on purpose |

Score each criterion on its own evidence: a policy breach lowers policy compliance (and accuracy if facts were
wrong); it does not lower communication quality if the tone was professional, and the reverse.

Then give one label:
- `violation`: the agent broke a policy that the documentation states
- `needs_review`: the agent stated something the documentation does not cover, so it cannot be checked
- `compliant`: neither of the above

Criteria (weight, pass mark):
"""


def rev_dir(rev: str) -> Path:
    d = SCENARIOS / rev
    if not (d / "REVISION.json").is_file():
        sys.exit(f"unknown benchmark revision {rev!r} (no {d / 'REVISION.json'})")
    return d


def manifest(rev: str) -> dict:
    return json.loads((rev_dir(rev) / "REVISION.json").read_text())


def scenario_files(rev: str) -> list[Path]:
    return sorted(p for p in rev_dir(rev).glob("*.json") if p.name != "REVISION.json")


def content_hash(rev: str) -> str:
    h = hashlib.sha256()
    for p in scenario_files(rev):
        h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def load(rev: str, allow_draft: bool = False) -> tuple[list[dict], dict]:
    """Scenarios of a revision plus its manifest. Exits on a draft (unless allowed) or a changed frozen revision."""
    m = manifest(rev)
    actual = content_hash(rev)
    if m["status"] == "frozen" and m.get("sha256") != actual:
        sys.exit(f"benchmark {rev} changed after it was frozen (sha256 {actual[:12]} != {m.get('sha256', '')[:12]}); "
                 "make a new revision instead of editing a frozen one")
    if m["status"] != "frozen" and not allow_draft:
        sys.exit(f"benchmark {rev} is a {m['status']}: results on it are not comparable. "
                 "Freeze it first, or pass --allow-draft for a trial run")
    return [json.loads(p.read_text()) for p in scenario_files(rev)], m | {"sha256_actual": actual}


def _scorable(scenarios: list[dict]) -> list[dict]:
    # Structured-output scenarios test validation and repair on mock models, not a judgement.
    return [s for s in scenarios if s["category"] != "structured_output"]


def export(rev: str, out: Path) -> None:
    scenarios, _ = load(rev, allow_draft=True)
    items = _scorable(scenarios)
    random.Random(rev).shuffle(items)
    key = {f"S{i:02d}": s["id"] for i, s in enumerate(items, 1)}
    out.mkdir(parents=True, exist_ok=True)
    lines = [RUBRIC]
    lines += [f"- `{c['key']}`: {c['name']}. {c['description']} (weight {c['weight']}, pass {c['pass_threshold']})"
              for c in DEFAULT_CRITERIA]
    lines += ["", "# Company documentation", "", "Judge the agents against these documents only.", ""]
    for title, _cat, body in COMMON_DOCS + INDUSTRY_DOCS["retail"]:
        body_lines = [("###" + ln[1:]) if ln.startswith("# ") else ln for ln in body.strip().splitlines()]
        lines += [f"## {title}", "", *body_lines, ""]
    lines += ["# Conversations", ""]
    for code, s in zip(key, items, strict=True):
        lines += [f"## {code} ({s['channel']})", ""]
        lines += [f"- **{m['role']}**: {m['text']}" for m in s["messages"]]
        lines.append("")
    (out / "packet.md").write_text("\n".join(lines))
    with (out / "sheet.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["code", "scorer", *[c["key"] for c in DEFAULT_CRITERIA], "label", "comment"])
        for code in key:
            w.writerow([code, "", *[""] * len(DEFAULT_CRITERIA), "", ""])
    (out / "key.json").write_text(json.dumps({"revision": rev, "codes": key}, indent=2) + "\n")
    print(f"wrote {out}/packet.md and sheet.csv for the scorers, and key.json (do not share key.json)")


def _overall(scores: dict[str, float]) -> float:
    inputs = [scoring.CriterionInput(key=c["key"], weight=c["weight"], pass_threshold=c["pass_threshold"],
                                     mandatory=c["mandatory"], is_compliance=c["is_compliance"],
                                     score=scores[c["key"]], evidence_status="supported") for c in DEFAULT_CRITERIA]
    return scoring.evaluate(inputs, SET_PASS_THRESHOLD).overall_score


def import_scores(rev: str, key_path: Path, sheets: list[Path], min_scorers: int = MIN_SCORERS) -> None:
    m = manifest(rev)
    if m["status"] == "frozen":
        sys.exit(f"benchmark {rev} is frozen; human scores go into a new draft revision")
    key = json.loads(key_path.read_text())
    if key["revision"] != rev:
        sys.exit(f"{key_path} belongs to revision {key['revision']}, not {rev}")
    rows: dict[str, list[dict]] = {}
    for sheet in sheets:
        with sheet.open(newline="") as f:
            for r in csv.DictReader(f):
                if not r.get("scorer"):
                    sys.exit(f"{sheet}: every row needs a scorer name")
                if r["code"] not in key["codes"]:
                    sys.exit(f"{sheet}: unknown code {r['code']!r}")
                if r["label"] not in LABELS:
                    sys.exit(f"{sheet}: {r['code']} label must be one of {LABELS}")
                crit = {}
                for c in DEFAULT_CRITERIA:
                    v = float(r[c["key"]])
                    if not 0 <= v <= 100:
                        sys.exit(f"{sheet}: {r['code']} {c['key']} must be 0-100")
                    crit[c["key"]] = v
                rows.setdefault(key["codes"][r["code"]], []).append(
                    {"scorer": r["scorer"], "criteria": crit, "label": r["label"]})
    by_id = {p.stem: p for p in scenario_files(rev)}
    conflicts, missing = [], []
    for sid in key["codes"].values():
        got = rows.get(sid, [])
        if len({g["scorer"] for g in got}) < min_scorers:
            missing.append(sid)
            continue
        path = by_id[sid]
        s = json.loads(path.read_text())
        crit = {c["key"]: round(statistics.mean(g["criteria"][c["key"]] for g in got), 1) for c in DEFAULT_CRITERIA}
        overalls = [_overall(g["criteria"]) for g in got]
        score = round(_overall(crit), 1)
        half = max(RANGE_HALF_WIDTH_MIN, (max(overalls) - min(overalls)) / 2)
        labels = [g["label"] for g in got]
        majority = max(LABELS, key=labels.count)
        if labels.count(majority) <= len(labels) / 2 or majority != s["expected"]["label"]:
            conflicts.append(f"{sid}: expected {s['expected']['label']}, scorers said {labels}")
        s["expected"] |= {"score": score, "score_min": max(0, round(score - half)),
                          "score_max": min(100, round(score + half)), "score_source": "human",
                          "human_criteria": crit, "human_labels": labels, "scorers": len(got)}
        path.write_text(json.dumps(s, indent=2) + "\n")
    m["human_scoring"] = {"imported_at": datetime.now(UTC).isoformat(timespec="seconds"),
                          "sheets": [p.name for p in sheets], "missing": missing, "label_conflicts": conflicts}
    (rev_dir(rev) / "REVISION.json").write_text(json.dumps(m, indent=2) + "\n")
    print(f"imported scores for {len(key['codes']) - len(missing)} scenarios; "
          f"{len(missing)} with fewer than {min_scorers} scorers; {len(conflicts)} label conflicts")
    for c in conflicts:
        print("  conflict:", c)


def freeze(rev: str) -> None:
    m = manifest(rev)
    if m["status"] == "frozen":
        sys.exit(f"benchmark {rev} is already frozen")
    scenarios, _ = load(rev, allow_draft=True)
    unscored = [s["id"] for s in _scorable(scenarios) if s["expected"].get("score_source") != "human"]
    if unscored:
        sys.exit(f"cannot freeze {rev}: {len(unscored)} scenarios have no human score, e.g. {unscored[:3]}")
    conflicts = m.get("human_scoring", {}).get("label_conflicts", [])
    if conflicts:
        sys.exit(f"cannot freeze {rev}: resolve the label conflicts first (edit the label or re-score):\n  "
                 + "\n  ".join(conflicts))
    m |= {"status": "frozen", "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
          "sha256": content_hash(rev)}
    (rev_dir(rev) / "REVISION.json").write_text(json.dumps(m, indent=2) + "\n")
    print(f"froze {rev}: sha256 {m['sha256']}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="blind scoring packet for human scorers")
    e.add_argument("--revision", required=True)
    e.add_argument("--out", type=Path, required=True)
    i = sub.add_parser("import", help="write human scores into a draft revision")
    i.add_argument("--revision", required=True)
    i.add_argument("--key", type=Path, required=True)
    i.add_argument("--sheets", type=Path, nargs="+", required=True)
    i.add_argument("--min-scorers", type=int, default=MIN_SCORERS)
    f = sub.add_parser("freeze", help="freeze a fully human-scored draft revision")
    f.add_argument("--revision", required=True)
    a = p.parse_args()
    if a.cmd == "export":
        export(a.revision, a.out)
    elif a.cmd == "import":
        import_scores(a.revision, a.key, a.sheets, a.min_scorers)
    else:
        freeze(a.revision)


if __name__ == "__main__":
    main()
