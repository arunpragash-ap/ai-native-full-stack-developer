"""Structured outputs requested from the LLM at each pipeline stage.

Messages are referenced by short handles (m1, m2, ...) and evidence chunks by (c1, c2, ...).
The validator maps handles back to real IDs and rejects anything not supplied to the call.
"""

from typing import Literal

from pydantic import BaseModel, Field

ComplaintCategory = Literal[
    "refund", "delivery", "billing", "account_access", "product_defect", "cancellation", "other"
]
Verdict = Literal["verified", "unsupported", "contradicted", "insufficient_evidence"]
EvidenceStatus = Literal["supported", "insufficient"]
Severity = Literal["low", "medium", "high"]


class ExtractedClaim(BaseModel):
    text: str = Field(description="A factual statement made by the support agent, in neutral wording")
    message_ids: list[str] = Field(default_factory=list, description="Handles of agent messages, e.g. m3")


class ExtractClaimsOut(BaseModel):
    summary: str = Field(description="One or two sentence summary of the conversation")
    complaint_category: ComplaintCategory
    claims: list[ExtractedClaim] = Field(default_factory=list, max_length=12)


class ClaimVerdict(BaseModel):
    claim_index: int = Field(ge=0, description="Index of the claim in the supplied list")
    verdict: Verdict
    explanation: str
    citations: list[str] = Field(default_factory=list, description="Evidence chunk handles, e.g. c2")


class VerifyClaimsOut(BaseModel):
    verdicts: list[ClaimVerdict]


class Finding(BaseModel):
    policy_ref: str = Field(description="Short identifier of the policy rule, e.g. refund-window")
    title: str
    description: str
    severity: Severity
    confidence: float = Field(ge=0, le=1)
    evidence_status: EvidenceStatus
    message_ids: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)


class FindingsOut(BaseModel):
    findings: list[Finding] = Field(default_factory=list)


class CriterionScoreOut(BaseModel):
    criterion_key: str
    score: int = Field(ge=0, le=100)
    explanation: str
    evidence_status: EvidenceStatus
    message_ids: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)


class ScoreCriteriaOut(BaseModel):
    scores: list[CriterionScoreOut]


STAGE_SCHEMAS: dict[str, type[BaseModel]] = {
    "extract_claims": ExtractClaimsOut,
    "verify_claims": VerifyClaimsOut,
    "detect_findings": FindingsOut,
    "score_criteria": ScoreCriteriaOut,
}
