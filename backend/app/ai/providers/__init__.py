"""Provider registry plus the resilience wrapper (retry with backoff, timeout errors, optional fallback)."""

import os

from app.ai.providers.base import LLMError, LLMResult, ModelSpec, StructuredRequest, backoff_sleep
from app.ai.providers.mock import MockProvider

_PROVIDERS: dict = {}


def get_provider(name: str):
    if name not in _PROVIDERS:
        if name == "mock":
            _PROVIDERS[name] = MockProvider()
        elif name == "bedrock":
            from app.ai.providers.bedrock import BedrockProvider
            _PROVIDERS[name] = BedrockProvider()
        elif name == "ollama":
            from app.ai.providers.ollama import OllamaProvider
            _PROVIDERS[name] = OllamaProvider()
        else:
            raise LLMError(f"unknown provider {name}", transient=False)
    return _PROVIDERS[name]


def generate_resilient(spec: ModelSpec, req: StructuredRequest, *, fallback: ModelSpec | None = None,
                       max_attempts: int = 3) -> LLMResult:
    """Retry transient errors (throttling, timeouts, 5xx) with exponential backoff and jitter.

    If all attempts fail and a fallback spec is given (never for regression jobs), try it once.
    """
    base = float(os.environ.get("LLM_BACKOFF_BASE", "1.0"))
    last: LLMError | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            result = get_provider(spec.provider).generate(spec, req)
            result.attempts = attempt
            return result
        except LLMError as exc:
            last = exc
            if not exc.transient:
                break
            if attempt < max_attempts:
                backoff_sleep(attempt, base)
    if fallback is not None:
        result = get_provider(fallback.provider).generate(fallback, req)
        result.used_fallback = True
        return result
    assert last is not None
    raise last


__all__ = ["LLMError", "LLMResult", "ModelSpec", "StructuredRequest", "generate_resilient", "get_provider"]
