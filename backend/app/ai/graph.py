"""LangGraph evaluation pipeline.

sanitize -> extract_claims -> retrieve -> verify_claims -> detect_findings -> score_criteria -> aggregate

Every LLM stage: render the prompt version's template, call the model from the execution snapshot,
validate the structured output (one repair attempt), and write an ai_executions trace row.
Cancellation is checked before every node. Persistence happens outside the graph, in the job
runner, under the job's lease token.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.ai import scoring
from app.ai.prompts import render
from app.ai.providers import LLMError, ModelSpec, StructuredRequest, generate_resilient
from app.ai.providers.mock import INJECTION_PATTERNS
from app.ai.schemas import STAGE_SCHEMAS
from app.ai.validation import (
    HandleMaps,
    OutputInvalid,
    check_criteria_coverage,
    parse,
    resolve_findings,
    resolve_scores,
    resolve_verdicts,
)

MAX_EVIDENCE = 10


class Cancelled(Exception):
    pass


class PipelineFailed(Exception):
    def __init__(self, message: str, kind: str, transient: bool = False):
        super().__init__(message)
        self.kind = kind
        self.transient = transient


@dataclass
class PipelineDeps:
    search: Callable[[str, int], list[dict]]  # org-scoped retrieval, bound to the job's org
    is_cancelled: Callable[[], bool]
    trace: Callable[[dict], None]
    min_retrieval_score: float = 0.15


class EvalState(TypedDict, total=False):
    snapshot: dict
    conversation: dict
    messages: list[dict]
    injection_flag: bool
    summary: str
    complaint_category: str
    claims: list[dict]
    evidence: list[dict]
    verdicts: list[dict]
    findings: list[dict]
    scores: list[dict]
    warnings: list[str]
    usage: dict
    result: dict


def build_graph(deps: PipelineDeps):
    def guard(fn):
        def wrapped(state: EvalState) -> dict:
            if deps.is_cancelled():
                raise Cancelled()
            return fn(state)
        wrapped.__name__ = fn.__name__
        return wrapped

    def call_stage(state: EvalState, stage: str, variables: dict, context: dict, maps: HandleMaps,
                   extra_check: Callable[[Any], None] | None = None):
        snap = state["snapshot"]
        spec = ModelSpec.from_dict(snap["model"])
        fallback = ModelSpec.from_dict(snap["fallback_model"]) if snap.get("fallback_model") else None
        templates = snap["prompt"]["templates"]
        schema = STAGE_SCHEMAS[stage]
        req = StructuredRequest(stage=stage, system=templates["system"],
                                user=render(templates[stage], **variables), schema=schema,
                                temperature=snap.get("temperature", 0.0), context=context)
        usage = state["usage"]
        for attempt in (1, 2):
            try:
                res = generate_resilient(spec, req, fallback=fallback)
            except LLMError as exc:
                deps.trace({"stage": stage, "provider": spec.provider, "model_id": spec.model_id,
                            "status": "error", "error": str(exc)[:1000], "latency_ms": 0,
                            "detail": {"kind": exc.kind, "repair": attempt == 2}})
                raise PipelineFailed(str(exc), kind=exc.kind, transient=exc.transient) from exc
            used = fallback if res.used_fallback and fallback else spec
            cost = used.cost(res.input_tokens, res.output_tokens)
            usage["input_tokens"] += res.input_tokens
            usage["output_tokens"] += res.output_tokens
            usage["cost_usd"] = round(usage["cost_usd"] + cost, 6)
            usage["llm_latency_ms"] += res.latency_ms
            usage["used_fallback"] = usage["used_fallback"] or res.used_fallback
            base_trace = {"stage": stage if attempt == 1 else f"{stage}:repair", "provider": res.provider,
                          "model_id": res.model_id, "latency_ms": res.latency_ms,
                          "input_tokens": res.input_tokens, "output_tokens": res.output_tokens,
                          "cost_usd": cost, "detail": {"retries": res.attempts - 1,
                                                       "used_fallback": res.used_fallback}}
            try:
                parsed = parse(schema, res.data)
                if extra_check:
                    extra_check(parsed)
                deps.trace({**base_trace, "status": "ok"})
                return parsed
            except OutputInvalid as exc:
                deps.trace({**base_trace, "status": "error", "error": "invalid output: " + str(exc)[:900]})
                if attempt == 2:
                    raise PipelineFailed(f"{stage}: output invalid after repair: {exc}", kind="validation") from exc
                req.repair_errors = exc.errors
        raise AssertionError("unreachable")

    # ---------------- nodes ----------------

    def sanitize(state: EvalState) -> dict:
        conv = state["conversation"]
        messages = []
        injection = False
        for i, m in enumerate(conv["messages"], start=1):
            text = m["text"].replace("</transcript>", "[/transcript]").replace("<transcript", "[transcript")
            if INJECTION_PATTERNS.search(text):
                injection = True
            messages.append({"handle": f"m{i}", "id": m["id"], "role": m["speaker_role"],
                             "name": m.get("speaker_name"), "text": text})
        return {"messages": messages, "injection_flag": injection, "warnings": [],
                "usage": {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "llm_latency_ms": 0,
                          "used_fallback": False}}

    def _maps(state: EvalState) -> HandleMaps:
        return HandleMaps(messages={m["handle"]: m["id"] for m in state["messages"]},
                          chunks={c["handle"]: {k: c[k] for k in ("handle", "chunk_id", "document_id", "title")}
                                  | {"quote": c["text"][:280]} for c in state.get("evidence", [])})

    def _ctx(state: EvalState, **extra) -> dict:
        return {"conversation_id": state["conversation"]["id"], "messages": state["messages"],
                "evidence": state.get("evidence", []), **extra}

    def extract_claims(state: EvalState) -> dict:
        maps = _maps(state)
        out = call_stage(state, "extract_claims",
                         {"messages": state["messages"], "channel": state["conversation"]["channel"]},
                         _ctx(state), maps)
        claims = [{"text": c.text, "message_handles": [h for h in c.message_ids if h in maps.messages],
                   "message_ids": maps.map_messages(c.message_ids, f"claim {i}")}
                  for i, c in enumerate(out.claims)]
        return {"claims": claims, "summary": out.summary, "complaint_category": out.complaint_category,
                "warnings": state["warnings"] + maps.warnings, "usage": state["usage"]}

    def retrieve(state: EvalState) -> dict:
        crit = state["snapshot"]["criteria"]["criteria"]
        queries = [c["text"] for c in state["claims"]]
        queries += [f"{c['name']}: {c['description']}" for c in crit if c["is_compliance"]]
        queries += [m["text"][:500] for m in state["messages"] if m["role"] == "agent"]
        seen: dict[str, dict] = {}
        for q in queries:
            for hit in deps.search(q, 3):
                # Relevant = semantically close OR an exact keyword match (hybrid retrieval).
                if hit["score"] < deps.min_retrieval_score and not hit.get("keyword_match"):
                    continue
                if hit["chunk_id"] not in seen or hit["score"] > seen[hit["chunk_id"]]["score"]:
                    seen[hit["chunk_id"]] = hit
        top = sorted(seen.values(), key=lambda h: h["score"], reverse=True)[:MAX_EVIDENCE]
        evidence = [{**h, "handle": f"c{i}"} for i, h in enumerate(top, start=1)]
        return {"evidence": evidence}

    def verify_claims(state: EvalState) -> dict:
        claims = state["claims"]
        if not claims:
            return {"verdicts": []}
        maps = _maps(state)
        claims_ctx = [{"text": c["text"], "message_ids": c["message_handles"]} for c in claims]
        out = call_stage(state, "verify_claims", {"claims": claims_ctx, "evidence": state["evidence"]},
                         _ctx(state, claims=claims_ctx), maps)
        resolved = resolve_verdicts(out.verdicts, len(claims), maps)
        verdicts = [{"claim_index": i, **v} for i, v in enumerate(resolved)]
        return {"verdicts": verdicts, "warnings": state["warnings"] + maps.warnings, "usage": state["usage"]}

    def _verdicts_ctx(state):
        return [{"claim_index": v["claim_index"], "verdict": v["verdict"], "explanation": v["explanation"],
                 "citations": [c["handle"] for c in v["citations"]]} for v in state.get("verdicts", [])]

    def detect_findings(state: EvalState) -> dict:
        maps = _maps(state)
        vctx = _verdicts_ctx(state)
        claims_ctx = [{"text": c["text"], "message_ids": c["message_handles"]} for c in state["claims"]]
        out = call_stage(state, "detect_findings",
                         {"messages": state["messages"], "channel": state["conversation"]["channel"],
                          "evidence": state["evidence"], "verdicts": vctx},
                         _ctx(state, claims=claims_ctx, verdicts=vctx), maps)
        return {"findings": resolve_findings(out.findings, maps), "warnings": state["warnings"] + maps.warnings,
                "usage": state["usage"]}

    def score_criteria(state: EvalState) -> dict:
        maps = _maps(state)
        crit = state["snapshot"]["criteria"]["criteria"]
        keys = [c["key"] for c in crit]
        findings_ctx = [{**f, "citations": [c["handle"] for c in f["citations"]]} for f in state["findings"]]
        out = call_stage(state, "score_criteria",
                         {"messages": state["messages"], "channel": state["conversation"]["channel"],
                          "evidence": state["evidence"], "criteria": crit, "findings": findings_ctx},
                         _ctx(state, criteria=crit, verdicts=_verdicts_ctx(state), findings=findings_ctx),
                         maps, extra_check=lambda parsed: check_criteria_coverage(parsed.scores, keys))
        return {"scores": resolve_scores(out.scores, crit, maps), "warnings": state["warnings"] + maps.warnings,
                "usage": state["usage"]}

    def aggregate(state: EvalState) -> dict:
        crit_cfg = state["snapshot"]["criteria"]
        by_key = {c["key"]: c for c in crit_cfg["criteria"]}
        inputs = [scoring.CriterionInput(key=s["criterion_key"], weight=by_key[s["criterion_key"]]["weight"],
                                         pass_threshold=by_key[s["criterion_key"]]["pass_threshold"],
                                         mandatory=by_key[s["criterion_key"]]["mandatory"],
                                         is_compliance=by_key[s["criterion_key"]]["is_compliance"],
                                         score=s["score"], evidence_status=s["evidence_status"])
                  for s in state["scores"]]
        findings_in = [scoring.FindingInput(severity=f["severity"], confidence=f["confidence"],
                                            evidence_status=f["evidence_status"], policy_ref=f["policy_ref"])
                       for f in state["findings"]]
        inputs, cap_warnings = scoring.cap_compliance_scores(inputs, findings_in)
        capped = {c.key: c.score for c in inputs}
        for s in state["scores"]:
            s["model_score"] = s["score"]
            s["score"] = capped[s["criterion_key"]]
        res = scoring.evaluate(inputs, crit_cfg["pass_threshold"])
        finding_msgs = {mid for f in state["findings"] for mid in f["message_ids"]}
        contradicted_unmatched = sum(
            1 for v in state["verdicts"]
            if v["verdict"] == "contradicted"
            and not (set(state["claims"][v["claim_index"]]["message_ids"]) & finding_msgs))
        unverified = sum(1 for v in state["verdicts"] if v["verdict"] == "insufficient_evidence")
        label = scoring.compliance_label(inputs, findings_in, contradicted_unmatched, unverified)
        for s in state["scores"]:
            s["passed"] = res.criterion_passed[s["criterion_key"]]
        return {"result": {"overall_score": res.overall_score, "passed": res.passed,
                           "mandatory_failed": res.mandatory_failed, "compliance_label": label},
                "warnings": state["warnings"] + cap_warnings}

    g = StateGraph(EvalState)
    for name, fn in [("sanitize", sanitize), ("extract_claims", extract_claims), ("retrieve", retrieve),
                     ("verify_claims", verify_claims), ("detect_findings", detect_findings),
                     ("score_criteria", score_criteria), ("aggregate", aggregate)]:
        g.add_node(name, guard(fn))
    g.add_edge(START, "sanitize")
    g.add_edge("sanitize", "extract_claims")
    g.add_edge("extract_claims", "retrieve")
    g.add_edge("retrieve", "verify_claims")
    g.add_edge("verify_claims", "detect_findings")
    g.add_edge("detect_findings", "score_criteria")
    g.add_edge("score_criteria", "aggregate")
    g.add_edge("aggregate", END)
    return g.compile()


def run_pipeline(deps: PipelineDeps, snapshot: dict, conversation: dict) -> EvalState:
    graph = build_graph(deps)
    return graph.invoke({"snapshot": snapshot, "conversation": conversation})


def new_execution_id() -> uuid.UUID:
    return uuid.uuid4()

