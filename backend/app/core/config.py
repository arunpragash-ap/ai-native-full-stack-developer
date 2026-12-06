import os
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    # ENV_FILE="" disables the dotenv file (the test suite does this so a local .env never leaks in).
    model_config = SettingsConfigDict(env_file=os.environ.get("ENV_FILE", ".env") or None, extra="ignore")

    app_env: str = "local"
    database_url: str = "postgresql+psycopg://localhost/qa_dev"
    # On AWS the RDS secret supplies the connection as separate fields; when db_host is set they replace
    # database_url (the password is quoted correctly and TLS is required).
    db_host: str | None = None
    db_port: int = 5432
    db_name: str = "qa"
    db_user: str | None = None
    db_password: str | None = None

    # Auth
    jwt_secret: str = "local-dev-only-secret-change-me-0123456789"
    jwt_ttl_minutes: int = 480
    cookie_secure: bool = False
    allowed_origins: str = "http://localhost:3000"

    # AWS (LocalStack/moto locally when aws_endpoint_url is set)
    aws_region: str = "us-east-1"
    aws_endpoint_url: str | None = None
    # Endpoint used only to sign browser download links. In Compose the services reach LocalStack as
    # http://localstack:4566 but the browser must use http://localhost:4566. Unset on AWS.
    s3_public_endpoint_url: str | None = None
    s3_bucket: str = "qa-platform-local"
    sqs_queue_url: str | None = None
    sqs_dlq_url: str | None = None
    queue_backend: str = "sqs"  # sqs | memory

    # Bedrock. Its client never uses aws_endpoint_url (LocalStack), so S3/SQS can stay local while
    # Bedrock calls go to real AWS. bedrock_aws_profile picks a named profile from ~/.aws locally;
    # leave it unset on AWS, where the ECS task role supplies credentials.
    bedrock_region: str | None = None  # defaults to aws_region
    bedrock_aws_profile: str | None = None

    # AI
    llm_provider_default: str = "mock"
    embedding_provider: str = "mock"  # mock | bedrock
    embedding_model_id: str = "amazon.titan-embed-text-v2:0"
    embedding_dim: int = 1024
    retrieval_min_score: float = 0.15

    # Jobs
    job_lease_seconds: int = 120
    job_heartbeat_seconds: int = 30
    job_max_attempts: int = 3
    job_retry_delay_s: float = 30.0
    worker_concurrency: int = 4
    # Local convenience: run the worker inside the API process (memory queue, no Docker needed)
    worker_inprocess: bool = False

    # Password for every seeded demo login. Local default is public (README); on AWS it comes from
    # Secrets Manager so the deployed demo is not open to anyone who read the README.
    seed_password: str = "Passw0rd!"

    @model_validator(mode="after")
    def _database_url_from_parts(self) -> "Settings":
        if self.db_host:
            self.database_url = URL.create(
                "postgresql+psycopg", username=self.db_user, password=self.db_password, host=self.db_host,
                port=self.db_port, database=self.db_name, query={"sslmode": "require"},
            ).render_as_string(hide_password=False)
        return self

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
