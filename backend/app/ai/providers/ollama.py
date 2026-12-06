import json
import os
import time

import httpx

from app.ai.providers.base import (
    LLMError,
    LLMResult,
    ModelSpec,
    StructuredRequest,
    inline_schema,
    parse_json_text,
)


class OllamaProvider:
    def generate(self, spec: ModelSpec, req: StructuredRequest) -> LLMResult:
        base = os.environ.get("OLLAMA_URL", "http://localhost:11434")
        user = req.user
        if req.repair_errors:
            user += "\n\nYour previous answer was invalid:\n- " + "\n- ".join(req.repair_errors)
        payload = {
            "model": spec.model_id, "stream": False, "format": inline_schema(req.schema),
            "options": {"temperature": req.temperature, "num_predict": spec.max_tokens},
            "messages": [{"role": "system", "content": req.system}, {"role": "user", "content": user}],
        }
        t0 = time.perf_counter()
        try:
            r = httpx.post(f"{base}/api/chat", json=payload, timeout=spec.timeout_s)
        except httpx.TimeoutException as exc:
            raise LLMError(f"timeout after {spec.timeout_s}s", transient=True, kind="timeout") from exc
        except httpx.HTTPError as exc:
            raise LLMError(str(exc), transient=True) from exc
        if r.status_code >= 500 or r.status_code == 429:
            raise LLMError(f"ollama {r.status_code}", transient=True)
        if r.status_code >= 400:
            raise LLMError(f"ollama {r.status_code}: {r.text[:200]}", transient=False)
        body = r.json()
        text = body.get("message", {}).get("content", "")
        try:
            data = parse_json_text(text)
        except (ValueError, json.JSONDecodeError):
            data = {"_raw_text": text[:2000]}
        return LLMResult(data=data, input_tokens=body.get("prompt_eval_count", 0),
                         output_tokens=body.get("eval_count", 0),
                         latency_ms=int((time.perf_counter() - t0) * 1000), provider="ollama",
                         model_id=spec.model_id)
