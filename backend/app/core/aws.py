"""Thin wrappers over S3 and SQS. `AWS_ENDPOINT_URL` points them at LocalStack/moto locally."""

import json
import threading
import uuid
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

import boto3

from app.core.config import get_settings


def _s3(endpoint: str | None):
    """S3 client. With an explicit endpoint (LocalStack, moto) botocore's defaults apply. On real AWS use SigV4
    and the regional virtual-hosted endpoint: a new bucket outside us-east-1 answers the global endpoint with
    a redirect, which breaks presigned links for the first hours."""
    from botocore.config import Config

    s = get_settings()
    if endpoint:
        return boto3.client("s3", region_name=s.aws_region, endpoint_url=endpoint)
    return boto3.client("s3", region_name=s.aws_region, endpoint_url=f"https://s3.{s.aws_region}.amazonaws.com",
                        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))


@lru_cache
def _client(service: str):
    s = get_settings()
    if service == "s3":
        return _s3(s.aws_endpoint_url)
    return boto3.client(service, region_name=s.aws_region, endpoint_url=s.aws_endpoint_url)


@lru_cache
def _public_s3():
    s = get_settings()
    return _s3(s.s3_public_endpoint_url or s.aws_endpoint_url)


def bedrock_runtime(read_timeout: int = 60):
    """Bedrock client that ignores the LocalStack endpoint and, when set, uses BEDROCK_AWS_PROFILE.

    An explicit profile takes precedence over the AWS_ACCESS_KEY_ID/SECRET env vars, which locally hold
    LocalStack's dummy keys. The explicit endpoint overrides AWS_ENDPOINT_URL for the same reason.
    """
    return _bedrock_runtime(read_timeout)


@lru_cache(maxsize=16)
def _bedrock_runtime(read_timeout: int):
    from botocore.config import Config

    s = get_settings()
    region = s.bedrock_region or s.aws_region
    session = boto3.Session(profile_name=s.bedrock_aws_profile) if s.bedrock_aws_profile else boto3.Session()
    cfg = Config(read_timeout=read_timeout, connect_timeout=5, retries={"max_attempts": 1, "mode": "standard"})
    return session.client("bedrock-runtime", region_name=region, config=cfg,
                          endpoint_url=f"https://bedrock-runtime.{region}.amazonaws.com")


def reset_clients() -> None:
    _bedrock_runtime.cache_clear()
    _client.cache_clear()
    _public_s3.cache_clear()


# ---------- S3 ----------

def org_key(org_id: uuid.UUID, *parts: str) -> str:
    """All object keys are prefixed by org so ownership is visible in the key itself."""
    return "/".join(["org", str(org_id), *parts])


def put_object(key: str, body: bytes, content_type: str = "application/octet-stream") -> None:
    _client("s3").put_object(Bucket=get_settings().s3_bucket, Key=key, Body=body, ContentType=content_type)


def presigned_get(key: str, expires: int = 300) -> str:
    # Signed for the host the browser will use; the signature covers the host header.
    return _public_s3().generate_presigned_url(
        "get_object", Params={"Bucket": get_settings().s3_bucket, "Key": key}, ExpiresIn=expires
    )


def ensure_bucket() -> None:
    s3 = _client("s3")
    bucket = get_settings().s3_bucket
    try:
        s3.head_bucket(Bucket=bucket)
    except Exception:
        s3.create_bucket(Bucket=bucket)


# ---------- Queue ----------

@dataclass
class QueueMessage:
    job_id: uuid.UUID
    receipt: str
    receive_count: int = 1


class SqsQueue:
    def __init__(self, url: str):
        self.url = url

    def send(self, job_id: uuid.UUID) -> None:
        _client("sqs").send_message(QueueUrl=self.url, MessageBody=json.dumps({"job_id": str(job_id)}))

    def receive(self, max_messages: int = 5, wait_seconds: int = 10, visibility: int = 120) -> list[QueueMessage]:
        resp = _client("sqs").receive_message(
            QueueUrl=self.url, MaxNumberOfMessages=max_messages, WaitTimeSeconds=wait_seconds,
            VisibilityTimeout=visibility, MessageSystemAttributeNames=["ApproximateReceiveCount"],
        )
        out = []
        for m in resp.get("Messages", []):
            try:
                job_id = uuid.UUID(json.loads(m["Body"])["job_id"])
            except (KeyError, ValueError, json.JSONDecodeError):
                # Malformed body: drop it, it cannot be mapped to a job.
                self.delete(m["ReceiptHandle"])
                continue
            count = int(m.get("Attributes", {}).get("ApproximateReceiveCount", 1))
            out.append(QueueMessage(job_id=job_id, receipt=m["ReceiptHandle"], receive_count=count))
        return out

    def delete(self, receipt: str) -> None:
        _client("sqs").delete_message(QueueUrl=self.url, ReceiptHandle=receipt)

    def extend(self, receipt: str, seconds: int) -> None:
        _client("sqs").change_message_visibility(QueueUrl=self.url, ReceiptHandle=receipt,
                                                 VisibilityTimeout=seconds)


class MemoryQueue:
    """In-process queue for tests and single-process local runs. Mimics at-least-once delivery."""

    def __init__(self):
        self._items: deque[tuple[uuid.UUID, str]] = deque()
        self._inflight: dict[str, uuid.UUID] = {}
        self._lock = threading.Lock()
        self.sent: list[uuid.UUID] = []

    def send(self, job_id: uuid.UUID) -> None:
        with self._lock:
            self._items.append((job_id, str(uuid.uuid4())))
            self.sent.append(job_id)

    def receive(self, max_messages: int = 5, wait_seconds: int = 0, visibility: int = 120) -> list[QueueMessage]:
        out = []
        with self._lock:
            while self._items and len(out) < max_messages:
                job_id, receipt = self._items.popleft()
                self._inflight[receipt] = job_id
                out.append(QueueMessage(job_id=job_id, receipt=receipt))
        return out

    def delete(self, receipt: str) -> None:
        with self._lock:
            self._inflight.pop(receipt, None)

    def extend(self, receipt: str, seconds: int) -> None:
        return None

    def redeliver_inflight(self) -> None:
        """Simulate visibility timeout expiry: undeleted messages become visible again."""
        with self._lock:
            for receipt, job_id in list(self._inflight.items()):
                self._items.append((job_id, str(uuid.uuid4())))
                del self._inflight[receipt]

    def __len__(self) -> int:
        return len(self._items)


_queue = None


def get_queue():
    global _queue
    if _queue is None:
        s = get_settings()
        _queue = MemoryQueue() if s.queue_backend == "memory" or not s.sqs_queue_url else SqsQueue(s.sqs_queue_url)
    return _queue


def set_queue(q) -> None:
    global _queue
    _queue = q
