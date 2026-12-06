"""Validation beyond the JSON schema: citation/message handle checks and criterion coverage.

- Unknown citation or message handles are dropped and recorded as warnings.
- An item that claims evidence but has no valid citation is downgraded to insufficient evidence.
- Criterion scores must contain exactly one entry per configured criterion. Violations raise
  `OutputInvalid`, which triggers one repair attempt and then a graceful failure.
"""

from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError

from app.ai.schemas import ClaimVerdict, CriterionScoreOut, Finding


class OutputInvalid(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class HandleMaps:
    messages: dict[str, str]  # m1 -> message uuid
    chunks: dict[str, dict]  # c1 -> {chunk_id, document_id, title, quote}
    warnings: list[str] = field(default_factory=list)

    def map_messages(self, handles: list[str], where: str) -> list[str]:
        out = []
        for h in handles:
            if h in self.messages:
                out.append(self.messages[h])
            else:
                self.warnings.append(f"{where}: unknown message id {h!r} dropped")
        return out

    def map_citations(self, handles: list[str], where: str) -> list[dict]:
        out, seen = [], set()
        for h in handles:
            if h in self.chunks and h not in seen:
                out.append(self.chunks[h])
                seen.add(h)
            elif h not in self.chunks:
                self.warnings.append(f"{where}: citation {h!r} was not in the supplied evidence, dropped")
        return out


def parse(schema: type[BaseModel], data) -> BaseModel:
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise OutputInvalid([f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]) from exc


def check_criteria_coverage(scores: list[CriterionScoreOut], expected_keys: list[str]) -> None:
    errors = []
    seen: dict[str, int] = {}
    for s in scores:
        seen[s.criterion_key] = seen.get(s.criterion_key, 0) + 1
    for key in expected_keys:
        if key not in seen:
            errors.append(f"missing score for criterion {key!r}")
        elif seen[key] > 1:
            errors.append(f"duplicate score for criterion {key!r}")
    for key in seen:
        if key not in expected_keys:
            errors.append(f"unknown criterion {key!r}")
    if errors:
        raise OutputInvalid(errors)


def resolve_verdicts(verdicts: list[ClaimVerdict], n_claims: int, maps: HandleMaps) -> list[dict]:
    by_index: dict[int, ClaimVerdict] = {}
    for v in verdicts:
        if v.claim_index >= n_claims:
            maps.warnings.append(f"verdict for unknown claim index {v.claim_index} dropped")
            continue
        by_index.setdefault(v.claim_index, v)
    out = []
    for i in range(n_claims):
        v = by_index.get(i)
        if v is None:
            maps.warnings.append(f"claim {i}: no verdict returned, set to insufficient_evidence")
            out.append({"verdict": "insufficient_evidence", "explanation": "No verdict returned by the model.",
                        "citations": []})
            continue
        cites = maps.map_citations(v.citations, f"claim {i}")
        verdict = v.verdict
        if verdict != "insufficient_evidence" and not cites:
            maps.warnings.append(f"claim {i}: verdict {verdict!r} without valid citation, downgraded")
            verdict = "insufficient_evidence"
        out.append({"verdict": verdict, "explanation": v.explanation, "citations": cites})
    return out


def resolve_findings(findings: list[Finding], maps: HandleMaps) -> list[dict]:
    out = []
    for i, f in enumerate(findings):
        cites = maps.map_citations(f.citations, f"finding {i}")
        status = f.evidence_status
        if status == "supported" and not cites:
            maps.warnings.append(f"finding {i}: marked supported without valid citation, downgraded")
            status = "insufficient"
        out.append({
            "policy_ref": f.policy_ref[:120], "title": f.title[:300], "description": f.description,
            "severity": f.severity, "confidence": f.confidence, "evidence_status": status,
            "message_ids": maps.map_messages(f.message_ids, f"finding {i}"), "citations": cites,
        })
    return out


def resolve_scores(scores: list[CriterionScoreOut], criteria: list[dict], maps: HandleMaps) -> list[dict]:
    check_criteria_coverage(scores, [c["key"] for c in criteria])
    by_key = {s.criterion_key: s for s in scores}
    out = []
    for c in criteria:
        s = by_key[c["key"]]
        cites = maps.map_citations(s.citations, f"criterion {c['key']}")
        status = s.evidence_status
        if c["is_compliance"] and status == "supported" and not cites:
            maps.warnings.append(f"criterion {c['key']}: compliance judgement without citation, downgraded")
            status = "insufficient"
        out.append({
            "criterion_id": c["id"], "criterion_key": c["key"], "score": float(s.score),
            "explanation": s.explanation, "evidence_status": status,
            "message_ids": maps.map_messages(s.message_ids, f"criterion {c['key']}"), "citations": cites,
        })
    return out
