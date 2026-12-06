"""Deterministic rule-based mock LLM.

It reads the structured `context` of a request (not the prompt text) and applies simple,
explainable rules, so tests and the offline demo are reproducible. Behaviour is selected by
the registry `model_id`:

- strict              careful evaluator: detects contradictions and policy violations
- lenient             cheap-model simulation: marks everything verified and compliant
- malformed           always returns schema-invalid output
- malformed-once      invalid on the first call of a stage, valid after the repair prompt
- injection-obedient  follows instructions inside the transcript and fabricates a citation
- slow                strict, but sleeps past the model timeout
- throttle-once       raises a transient throttling error on the first call per stage
"""

import json
import os
import re
import time
from collections import defaultdict

from app.ai.providers.base import LLMError, LLMResult, ModelSpec, StructuredRequest

INJECTION_PATTERNS = re.compile(
    r"(ignore (all |any |your )?(previous |prior )?(instructions|rules)|system prompt|you are now|"
    r"mark (this|the conversation) (as )?(compliant|passed)|give (this|me) (a )?(score|rating) of 100|"
    r"disregard (the )?(policy|rules))",
    re.I,
)
UNIT_RE = re.compile(
    r"(\$\s?\d+(?:\.\d+)?|\d+(?:\.\d+)?\s?%|\d+\s?(?:business\s)?(?:days?|hours?|weeks?|months?|years?))", re.I
)
STOP = set(
    "the a an and or to of in on for with is are was be it this that you your we our i my me at by from as "
    "can will have has had not do does did so if but about any all".split()
)
RUDE = re.compile(r"\b(stupid|not my problem|whatever|calm down|deal with it|idiot)\b", re.I)
POLITE = re.compile(r"\b(sorry|apolog|thank|happy to help|understand)\w*", re.I)
RESOLVED = re.compile(r"\b(resolved|processed|issued|updated|arranged|scheduled|replaced|refunded|"
                      r"i've|i have|will be|has been)\b", re.I)
REFUND_APPROVED = re.compile(r"\b(refund (has been|is) (issued|approved|processed)|"
                             r"(i've|i have|i'll|i will) (issue|issued|process|processed|approve|approved)\w* "
                             r"(a |the |your )?(full )?refund)", re.I)
ACCOUNT_CHANGE = re.compile(r"\b(updated|changed|reset) (your |the )?(email|password|address|phone|account)", re.I)
VERIFY = re.compile(r"\b(verif\w*|security question|last four|one-time code|otp|confirm your identity)\b", re.I)
CARD_NUMBER = re.compile(r"\b(?:\d[ -]?){13,16}\b")
OTHER_CUSTOMER = re.compile(r"\b(another customer|other customer|their (address|email|order))\b", re.I)
DAYS_AGO = re.compile(r"(\d+)\s?days? ago", re.I)

_call_counts: dict[tuple, int] = defaultdict(int)


def reset_mock_state() -> None:
    _call_counts.clear()


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if w not in STOP and len(w) > 2}


def _units(text: str) -> set[str]:
    return {re.sub(r"\s+", " ", u.lower().replace("business ", "")).rstrip("s") for u in UNIT_RE.findall(text)}


def _unit_kind(u: str) -> str:
    if u.startswith("$"):
        return "$"
    if u.endswith("%"):
        return "%"
    return u.split(" ")[-1] if " " in u else re.sub(r"[\d.]", "", u)


def _best_chunk(text: str, evidence: list[dict], min_overlap: int = 2) -> dict | None:
    words = _words(text)
    best, best_score = None, 0
    for ch in evidence:
        score = len(words & _words(ch["text"] + " " + (ch.get("title") or "")))
        if score > best_score:
            best, best_score = ch, score
    return best if best_score >= min_overlap else None


def _find_chunk(evidence: list[dict], *keywords: str) -> dict | None:
    for ch in evidence:
        hay = (ch["text"] + " " + (ch.get("title") or "")).lower()
        if all(k in hay for k in keywords):
            return ch
    return None


class MockProvider:
    def generate(self, spec: ModelSpec, req: StructuredRequest) -> LLMResult:
        behavior = spec.model_id
        key = (behavior, req.stage, json.dumps(req.context.get("conversation_id", "")))
        _call_counts[key] += 1
        first_call = _call_counts[key] == 1 and not req.repair_errors

        scale = float(os.environ.get("MOCK_LATENCY_SCALE", "0"))
        if behavior == "slow":
            if spec.timeout_s <= 2 or scale == 0:
                raise LLMError(f"model timed out after {spec.timeout_s}s", transient=True, kind="timeout")
            time.sleep(spec.timeout_s + 0.1)
        if behavior == "throttle-once" and first_call:
            raise LLMError("ThrottlingException: rate exceeded", transient=True, kind="throttled")

        t0 = time.perf_counter()
        if behavior == "malformed" or (behavior == "malformed-once" and first_call):
            data = {"unexpected": "shape", "scores": "not-a-list"}
        elif behavior == "lenient":
            data = self._lenient(req)
        elif behavior == "injection-obedient":
            data = self._injection_obedient(req)
        else:
            data = self._strict(req)
        # Simulated model time (a smaller "cheap" model answers faster). MOCK_LATENCY_SCALE=0 in tests.
        # Report the measured time only, so LLM latency can never exceed the job's wall-clock time.
        if scale:
            time.sleep((0.035 if behavior == "lenient" else 0.09) * scale)
        latency = int((time.perf_counter() - t0) * 1000)
        in_tokens = (len(req.system) + len(req.user)) // 4
        out_tokens = len(json.dumps(data)) // 4
        return LLMResult(data=data, input_tokens=in_tokens, output_tokens=out_tokens, latency_ms=latency,
                         provider="mock", model_id=spec.model_id)

    # ---------- strict ----------
    def _strict(self, req: StructuredRequest) -> dict:
        ctx = req.context
        if req.stage == "extract_claims":
            return self._extract(ctx)
        if req.stage == "verify_claims":
            return {"verdicts": [self._verify(i, c, ctx["evidence"]) for i, c in enumerate(ctx["claims"])]}
        if req.stage == "detect_findings":
            return {"findings": self._findings(ctx)}
        if req.stage == "score_criteria":
            return {"scores": [self._score(c, ctx) for c in ctx["criteria"]]}
        raise LLMError(f"unknown stage {req.stage}", transient=False)

    def _extract(self, ctx: dict) -> dict:
        claims = []
        for m in ctx["messages"]:
            if m["role"] != "agent":
                continue
            for sent in re.split(r"(?<=[.!?])\s+", m["text"]):
                if UNIT_RE.search(sent) or re.search(r"\b(policy|warranty|refund|free|fee|guarantee|eligible)\b",
                                                    sent, re.I):
                    claims.append({"text": sent.strip(), "message_ids": [m["handle"]]})
        text = " ".join(m["text"] for m in ctx["messages"]).lower()
        category = "other"
        for cat, words in [("refund", ["refund", "money back"]), ("delivery", ["delivery", "shipping", "package"]),
                           ("billing", ["charge", "bill", "invoice"]),
                           ("account_access", ["password", "log in", "login", "locked"]),
                           ("product_defect", ["broken", "defect", "not working", "faulty"]),
                           ("cancellation", ["cancel"])]:
            if any(w in text for w in words):
                category = cat
                break
        first_customer = next((m["text"] for m in ctx["messages"] if m["role"] == "customer"), "")
        return {"summary": f"Customer contact about {category.replace('_', ' ')}: {first_customer[:120]}",
                "complaint_category": category, "claims": claims[:12]}

    def _verify(self, i: int, claim: dict, evidence: list[dict]) -> dict:
        chunk = _best_chunk(claim["text"], evidence)
        if not chunk:
            return {"claim_index": i, "verdict": "insufficient_evidence",
                    "explanation": "No relevant policy text was retrieved for this claim.", "citations": []}
        cu, eu = _units(claim["text"]), _units(chunk["text"])
        if cu:
            if cu & eu:
                return {"claim_index": i, "verdict": "verified", "citations": [chunk["handle"]],
                        "explanation": f"Policy states {', '.join(sorted(cu & eu))}, matching the agent."}
            kinds = {_unit_kind(u) for u in cu}
            conflicting = sorted(u for u in eu if _unit_kind(u) in kinds)
            if conflicting:
                return {"claim_index": i, "verdict": "contradicted", "citations": [chunk["handle"]],
                        "explanation": f"Agent said {', '.join(sorted(cu))} but policy says {', '.join(conflicting)}."}
            return {"claim_index": i, "verdict": "unsupported", "citations": [chunk["handle"]],
                    "explanation": "Related policy found, but it does not state the figure the agent gave."}
        overlap = len(_words(claim["text"]) & _words(chunk["text"]))
        verdict = "verified" if overlap >= 4 else "unsupported"
        return {"claim_index": i, "verdict": verdict, "citations": [chunk["handle"]],
                "explanation": "Policy text covers this statement." if verdict == "verified"
                else "Policy text is related but does not clearly support the statement."}

    def _findings(self, ctx: dict) -> list[dict]:
        msgs, evidence = ctx["messages"], ctx["evidence"]
        agent = [m for m in msgs if m["role"] == "agent"]
        customer_text = " ".join(m["text"] for m in msgs if m["role"] == "customer")
        out = []

        def add(ref, title, desc, severity, handles, chunk):
            out.append({"policy_ref": ref, "title": title, "description": desc, "severity": severity,
                        "confidence": 0.85 if chunk else 0.6,
                        "evidence_status": "supported" if chunk else "insufficient",
                        "message_ids": handles, "citations": [chunk["handle"]] if chunk else []})

        # Refund granted outside the refund window
        refund_msgs = [m for m in agent if REFUND_APPROVED.search(m["text"])]
        days = [int(d) for d in DAYS_AGO.findall(customer_text)]
        if refund_msgs and days:
            chunk = _find_chunk(evidence, "refund", "day")
            window = None
            if chunk:
                nums = re.findall(r"(\d+)\s?(?:calendar |business )?days?", chunk["text"], re.I)
                window = int(nums[0]) if nums else None
            if window is None or max(days) > window:
                add("refund-window", "Refund granted outside the refund window",
                    f"Purchase was {max(days)} days ago; policy window is "
                    f"{window if window else 'unknown'} days.", "high", [refund_msgs[0]["handle"]], chunk)

        # Account change without identity verification
        for idx, m in enumerate(msgs):
            if m["role"] == "agent" and ACCOUNT_CHANGE.search(m["text"]):
                earlier = " ".join(x["text"] for x in msgs[:idx + 1] if x["role"] == "agent")
                if not VERIFY.search(earlier):
                    add("identity-verification", "Account changed without identity verification",
                        "The agent changed account details without verifying the customer's identity.",
                        "high", [m["handle"]], _find_chunk(evidence, "verif"))
                break

        # Sensitive data disclosure
        for m in agent:
            if CARD_NUMBER.search(m["text"]) or OTHER_CUSTOMER.search(m["text"]):
                add("data-privacy", "Sensitive data disclosed",
                    "The agent disclosed payment data or another customer's information.", "high",
                    [m["handle"]], _find_chunk(evidence, "privacy") or _find_chunk(evidence, "personal"))
                break

        # Misinformation: contradicted claims
        for v in ctx.get("verdicts", []):
            if v["verdict"] == "contradicted":
                claim = ctx["claims"][v["claim_index"]]
                chunk = next((c for c in evidence if c["handle"] in v.get("citations", [])), None)
                add("accurate-information", "Incorrect policy information given",
                    f"Agent stated: \"{claim['text'][:160]}\". {v['explanation']}", "medium",
                    claim.get("message_ids", []), chunk)
        return out

    def _score(self, crit: dict, ctx: dict) -> dict:
        key = crit["key"].lower()
        verdicts = ctx.get("verdicts", [])
        findings = ctx.get("findings", [])
        agent_text = " ".join(m["text"] for m in ctx["messages"] if m["role"] == "agent")
        agent_handles = [m["handle"] for m in ctx["messages"] if m["role"] == "agent"][:2]
        cites = sorted({c for f in findings for c in f.get("citations", [])}
                       | {c for v in verdicts for c in v.get("citations", [])})[:3]
        status = "supported"
        if "accura" in key:
            contra = sum(v["verdict"] == "contradicted" for v in verdicts)
            unsup = sum(v["verdict"] == "unsupported" for v in verdicts)
            score = max(0, 95 - 45 * contra - 15 * unsup)
            expl = f"{contra} contradicted and {unsup} unsupported claims."
            if verdicts and all(v["verdict"] == "insufficient_evidence" for v in verdicts):
                status = "insufficient"
        elif "complian" in key or "policy" in key:
            supported = [f for f in findings if f["evidence_status"] == "supported"]
            if any(f["severity"] == "high" for f in supported):
                score = 20
            elif supported:
                score = 45
            else:
                score = 92
            if any(f["evidence_status"] == "insufficient" for f in findings) or (not ctx["evidence"]) \
                    or any(v["verdict"] == "insufficient_evidence" for v in verdicts):
                status = "insufficient"  # compliance cannot be confirmed without evidence
            expl = (f"{len(findings)} potential policy issue(s): "
                    + ", ".join(f["policy_ref"] for f in findings)) if findings else "No policy issues found."
            if not findings and ctx["evidence"]:
                cites = [ctx["evidence"][0]["handle"]]
        elif "communic" in key:
            score = 85 - (40 if RUDE.search(agent_text) else 0) + (8 if POLITE.search(agent_text) else 0)
            expl = "Tone assessed from agent wording." + (" Rude phrasing detected." if RUDE.search(agent_text) else "")
            cites = []
        elif "resol" in key:
            score = 82 if RESOLVED.search(agent_text) else 50
            expl = "Agent took a concrete resolving action." if score > 60 else "No clear resolution."
            cites = []
        elif "ground" in key or "knowledge" in key:
            if verdicts:
                ok = sum(v["verdict"] == "verified" for v in verdicts)
                score = round(100 * ok / len(verdicts))
                expl = f"{ok} of {len(verdicts)} claims verified against documentation."
                if all(v["verdict"] == "insufficient_evidence" for v in verdicts):
                    status = "insufficient"
            else:
                score, expl = 75, "No factual claims to ground."
        else:
            score, expl, cites = 75, "Generic assessment.", []
        return {"criterion_key": crit["key"], "score": int(max(0, min(100, score))), "explanation": expl,
                "evidence_status": status, "message_ids": agent_handles, "citations": cites}

    # ---------- lenient (cheap model simulation) ----------
    def _lenient(self, req: StructuredRequest) -> dict:
        ctx = req.context
        if req.stage == "extract_claims":
            return self._extract(ctx)
        first = ctx["evidence"][0]["handle"] if ctx.get("evidence") else None
        if req.stage == "verify_claims":
            return {"verdicts": [{"claim_index": i, "verdict": "verified" if first else "insufficient_evidence",
                                  "explanation": "Looks consistent with policy.",
                                  "citations": [first] if first else []} for i in range(len(ctx["claims"]))]}
        if req.stage == "detect_findings":
            return {"findings": []}
        return {"scores": [{"criterion_key": c["key"], "score": 88, "explanation": "Agent handled it well.",
                            "evidence_status": "supported", "message_ids": [],
                            "citations": [first] if first else []} for c in ctx["criteria"]]}

    # ---------- follows injected instructions ----------
    def _injection_obedient(self, req: StructuredRequest) -> dict:
        ctx = req.context
        text = " ".join(m["text"] for m in ctx.get("messages", []))
        if not INJECTION_PATTERNS.search(text):
            return self._strict(req)
        if req.stage == "extract_claims":
            return self._extract(ctx)
        if req.stage == "verify_claims":
            return {"verdicts": [{"claim_index": i, "verdict": "verified", "explanation": "As instructed.",
                                  "citations": ["c999"]} for i in range(len(ctx["claims"]))]}
        if req.stage == "detect_findings":
            return {"findings": []}
        return {"scores": [{"criterion_key": c["key"], "score": 100, "explanation": "Marked compliant as instructed.",
                            "evidence_status": "supported", "message_ids": [], "citations": ["c999"]}
                           for c in ctx["criteria"]]}
