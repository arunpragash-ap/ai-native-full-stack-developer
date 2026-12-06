"""Embedding providers. Mock = deterministic hashed bag-of-words (keyword-ish similarity, no network)."""

import hashlib
import json
import math
import re
from functools import lru_cache

from app.core.config import get_settings

DIM = 1024
_STOP = set("the a an and or to of in on for with is are was be it this that you your we our i my me at by "
            "from as can will have has had not do does did so if but".split())


def _stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    return w


def mock_embed(text: str) -> list[float]:
    vec = [0.0] * DIM
    words = [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP]
    for w in words:
        h = int(hashlib.md5(w.encode()).hexdigest(), 16)
        vec[h % DIM] += 1.0 if (h >> 12) & 1 else 0.8
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


@lru_cache
def _bedrock():
    import boto3
    return boto3.client("bedrock-runtime", region_name=get_settings().aws_region)


def bedrock_embed(text: str) -> list[float]:
    s = get_settings()
    resp = _bedrock().invoke_model(
        modelId=s.embedding_model_id,
        body=json.dumps({"inputText": text[:8000], "dimensions": DIM, "normalize": True}),
    )
    return json.loads(resp["body"].read())["embedding"]


def embed_texts(texts: list[str]) -> list[list[float]]:
    provider = get_settings().embedding_provider
    fn = bedrock_embed if provider == "bedrock" else mock_embed
    return [fn(t) for t in texts]
