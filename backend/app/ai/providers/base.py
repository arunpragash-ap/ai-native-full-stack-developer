import json
import random
import time
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel


@dataclass
class ModelSpec:
    """Resolved from the job's immutable execution snapshot. Never read from the live registry."""

    key: str
    provider: str  # bedrock | ollama | mock
    model_id: str
    input_price_per_1k: float = 0.0
    output_price_per_1k: float = 0.0
    max_tokens: int = 2048
    timeout_s: int = 60
    supports_tools: bool = True

    @classmethod
    def from_dict(cls, d: dict) -> "ModelSpec":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return round(input_tokens / 1000 * self.input_price_per_1k + output_tokens / 1000 * self.output_price_per_1k, 6)


@dataclass
class StructuredRequest:
    stage: str
    system: str
    user: str
    schema: type[BaseModel]
    temperature: float = 0.0
    context: dict = field(default_factory=dict)  # raw structured inputs (used by the mock provider)
    repair_errors: list[str] | None = None


@dataclass
class LLMResult:
    data: dict | list | str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    provider: str
    model_id: str
    attempts: int = 1
    used_fallback: bool = False


class LLMError(Exception):
    def __init__(self, message: str, *, transient: bool, kind: str = "provider_error"):
        super().__init__(message)
        self.transient = transient
        self.kind = kind


class LLMProvider(Protocol):
    def generate(self, spec: ModelSpec, req: StructuredRequest) -> LLMResult: ...


def inline_schema(schema: type[BaseModel]) -> dict:
    """JSON schema with $refs inlined: some Bedrock models reject $defs in tool input schemas."""
    raw = schema.model_json_schema()
    defs = raw.pop("$defs", {})

    def resolve(node, is_properties: bool = False):
        if isinstance(node, dict):
            if "$ref" in node and not is_properties:
                return resolve(defs[node["$ref"].split("/")[-1]])
            # Drop Pydantic's "title" annotations, but never a field that is itself named "title".
            return {k: resolve(v, is_properties=(k == "properties" and not is_properties))
                    for k, v in node.items() if is_properties or k != "title"}
        if isinstance(node, list):
            return [resolve(x) for x in node]
        return node

    return resolve(raw)


def parse_json_text(text: str):
    """Extract the first JSON object from a text response (for models without tool use)."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("\n") + 1:] if "\n" in text else text
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in response")
    return json.loads(text[start:end + 1])


def backoff_sleep(attempt: int, base: float) -> None:
    if base <= 0:
        return
    time.sleep(base * (2 ** (attempt - 1)) + random.uniform(0, base / 2))
