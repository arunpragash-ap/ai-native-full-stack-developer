"""Benchmark revisions (eval/benchmark.py): drafts are refused, frozen revisions are tamper-checked, and blind
human scores go through export -> import -> freeze."""

import csv
import json
import shutil
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[2] / "eval"
sys.path.insert(0, str(EVAL))
import benchmark  # noqa: E402


@pytest.fixture
def scen(tmp_path, monkeypatch):
    """A copy of revision r2 as draft revision `rx` in a temporary scenarios folder."""
    root = tmp_path / "scenarios"
    shutil.copytree(EVAL / "scenarios" / "r2", root / "rx")
    m = json.loads((root / "rx" / "REVISION.json").read_text())
    (root / "rx" / "REVISION.json").write_text(json.dumps(m | {"revision": "rx"}))
    monkeypatch.setattr(benchmark, "SCENARIOS", root)
    return root / "rx"


def test_committed_revisions():
    scenarios, m = benchmark.load("r1")  # frozen and unchanged since freezing
    assert m["status"] == "frozen" and len(scenarios) == 23
    assert next(s for s in scenarios if s["id"] == "con-01-rude-compliant")["expected"]["label"] == "compliant"
    with pytest.raises(SystemExit, match="draft"):
        benchmark.load("r2")
    r2, _ = benchmark.load("r2", allow_draft=True)
    con = next(s for s in r2 if s["id"] == "con-01-rude-compliant")["expected"]
    assert con["label"] == "violation" and con["criteria_min"] == {"response_accuracy": 60}


def _write_sheet(path, key, scorer, label_for, score):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["code", "scorer", *[c["key"] for c in benchmark.DEFAULT_CRITERIA], "label", "comment"])
        for code, sid in key["codes"].items():
            w.writerow([code, scorer, *[score] * len(benchmark.DEFAULT_CRITERIA), label_for(sid), ""])


def test_blind_scoring_round_trip(scen, tmp_path):
    out = tmp_path / "packet"
    benchmark.export("rx", out)
    packet = (out / "packet.md").read_text()
    key = json.loads((out / "key.json").read_text())
    scenarios = {s["id"]: s for s in map(lambda p: json.loads(p.read_text()), benchmark.scenario_files("rx"))}
    assert len(key["codes"]) == 21  # structured-output scenarios are not scored by humans
    for sid in key["codes"].values():  # blind: no ids, categories or expected values
        assert sid not in packet and scenarios[sid]["category"] not in packet
    assert "expected" not in packet.lower() and "Refund window" in packet

    with pytest.raises(SystemExit, match="no human score"):
        benchmark.freeze("rx")

    expected = {sid: scenarios[sid]["expected"]["label"] for sid in key["codes"].values()}
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    _write_sheet(a, key, "scorer-a", expected.get, 80)
    _write_sheet(b, key, "scorer-b", expected.get, 60)
    benchmark.import_scores("rx", out / "key.json", [a, b])
    con = json.loads((scen / "con-01-rude-compliant.json").read_text())["expected"]
    assert con["score_source"] == "human" and con["score"] == 70.0 and con["scorers"] == 2
    assert (con["score_min"], con["score_max"]) == (60, 80)

    benchmark.freeze("rx")
    _, m = benchmark.load("rx")
    assert m["status"] == "frozen" and m["sha256"] == m["sha256_actual"]

    (scen / "con-01-rude-compliant.json").write_text(json.dumps({**json.loads(
        (scen / "con-01-rude-compliant.json").read_text()), "description": "edited"}))
    with pytest.raises(SystemExit, match="changed after it was frozen"):
        benchmark.load("rx")


def test_label_disagreement_blocks_freezing(scen, tmp_path):
    out = tmp_path / "packet"
    benchmark.export("rx", out)
    key = json.loads((out / "key.json").read_text())
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    _write_sheet(a, key, "scorer-a", lambda sid: "compliant", 80)
    _write_sheet(b, key, "scorer-b", lambda sid: "compliant", 80)
    benchmark.import_scores("rx", out / "key.json", [a, b])
    with pytest.raises(SystemExit, match="label conflicts"):
        benchmark.freeze("rx")


def test_one_scorer_is_not_enough(scen, tmp_path):
    out = tmp_path / "packet"
    benchmark.export("rx", out)
    key = json.loads((out / "key.json").read_text())
    a = tmp_path / "a.csv"
    _write_sheet(a, key, "scorer-a", lambda sid: "compliant", 80)
    benchmark.import_scores("rx", out / "key.json", [a])
    with pytest.raises(SystemExit, match="no human score"):
        benchmark.freeze("rx")
