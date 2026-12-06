"""Amazon Bedrock via the Converse API: one code path for Claude, Nova, Llama, etc.

Structured output uses a forced tool call whose input schema is the Pydantic schema.
Models without tool support get a JSON-only instruction and the text is parsed.
"""

import json
import time
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError

from app.ai.providers.base import (
    LLMError,
    LLMResult,
    ModelSpec,
    StructuredRequest,
    inline_schema,
    parse_json_text,
)
from app.core.config import get_settings

TRANSIENT_CODES = {"ThrottlingException", "ServiceUnavailableException", "InternalServerException",
                   "ModelTimeoutException", "ModelNotReadyException", "TooManyRequestsException"}
TOOL_NAME = "submit_result"


@lru_cache(maxsize=16)
def _client(timeout_s: int):
    s = get_settings()
    cfg = Config(read_timeout=timeout_s, connect_timeout=5, retries={"max_attempts": 1, "mode": "standard"})
    return boto3.client("bedrock-runtime", region_name=s.aws_region, config=cfg)


class BedrockProvider:
    def generate(self, spec: ModelSpec, req: StructuredRequest) -> LLMResult:
        user_text = req.user
        if req.repair_errors:
            user_text += ("\n\nYour previous answer was invalid:\n- " + "\n- ".join(req.repair_errors)
                          + "\nReturn a corrected answer that matches the schema exactly.")
        kwargs = {
            "modelId": spec.model_id,
            "system": [{"text": req.system}],
            "messages": [{"role": "user", "content": [{"text": user_text}]}],
            "inferenceConfig": {"maxTokens": spec.max_tokens, "temperature": req.temperature},
        }
        if spec.supports_tools:
            kwargs["toolConfig"] = {
                "tools": [{"toolSpec": {"name": TOOL_NAME, "description": f"Return the {req.stage} result",
                                        "inputSchema": {"json": inline_schema(req.schema)}}}],
                "toolChoice": {"tool": {"name": TOOL_NAME}},
            }
        else:
            kwargs["messages"][0]["content"][0]["text"] += (
                "\n\nRespond with ONLY a JSON object matching this schema:\n"
                + json.dumps(inline_schema(req.schema)))

        t0 = time.perf_counter()
        try:
            resp = _client(spec.timeout_s).converse(**kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            raise LLMError(f"{code}: {exc}", transient=code in TRANSIENT_CODES,
                           kind="throttled" if "Throttl" in code else "provider_error") from exc
        except (ReadTimeoutError, ConnectTimeoutError) as exc:
            raise LLMError(f"timeout after {spec.timeout_s}s", transient=True, kind="timeout") from exc
        latency = int((time.perf_counter() - t0) * 1000)

        content = resp["output"]["message"]["content"]
        data = None
        for block in content:
            if "toolUse" in block:
                data = block["toolUse"]["input"]
                break
        if data is None:
            text = "".join(b.get("text", "") for b in content)
            try:
                data = parse_json_text(text)
            except (ValueError, json.JSONDecodeError):
                data = {"_raw_text": text[:2000]}
        usage = resp.get("usage", {})
        return LLMResult(data=data, input_tokens=usage.get("inputTokens", 0),
                         output_tokens=usage.get("outputTokens", 0), latency_ms=latency,
                         provider="bedrock", model_id=spec.model_id)
