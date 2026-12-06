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


def test_database_url_from_rds_secret_fields():
    from sqlalchemy.engine import make_url

    from app.core.config import Settings

    s = Settings(db_host="db.internal", db_user="qa", db_password="p@ss%w/rd:1", db_name="qa")
    url = make_url(s.database_url)
    assert (url.host, url.username, url.password, url.database) == ("db.internal", "qa", "p@ss%w/rd:1", "qa")
    assert url.query["sslmode"] == "require"
    assert Settings().database_url == get_settings().database_url  # unchanged without db_host


def test_presigned_links_use_the_regional_endpoint_on_aws(monkeypatch):
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "example")
    monkeypatch.setenv("S3_BUCKET", "qa-demo-bucket")
    _rebuild()
    try:
        url = aws.presigned_get("org/1/kb/doc.txt")
        assert url.startswith("https://qa-demo-bucket.s3.ap-south-1.amazonaws.com/org/1/kb/doc.txt?")
        assert "X-Amz-Signature=" in url and "ap-south-1%2Fs3%2Faws4_request" in url
    finally:
        monkeypatch.undo()
        _rebuild()
