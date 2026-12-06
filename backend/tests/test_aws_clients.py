"""Bedrock must reach real AWS even when S3/SQS point at LocalStack."""

from app.core import aws
from app.core.config import get_settings


def _rebuild():
    get_settings.cache_clear()
    aws.reset_clients()


def test_bedrock_ignores_localstack_endpoint(monkeypatch):
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://localstack:4566")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("BEDROCK_REGION", "ap-south-1")
    _rebuild()
    try:
        client = aws.bedrock_runtime()
        assert client.meta.endpoint_url == "https://bedrock-runtime.ap-south-1.amazonaws.com"
        assert client.meta.region_name == "ap-south-1"
        assert aws._client("s3").meta.endpoint_url == "http://localstack:4566"  # S3 stays local
    finally:
        monkeypatch.undo()
        _rebuild()


def test_tests_do_not_read_local_dotenv():
    assert get_settings().model_config["env_file"] is None
    assert get_settings().queue_backend == "memory"
