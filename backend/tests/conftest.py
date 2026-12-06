import os

os.environ["ENV_FILE"] = ""  # never read backend/.env: tests use moto and the memory queue
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://localhost/qa_test")
os.environ["QUEUE_BACKEND"] = "memory"
os.environ["EMBEDDING_PROVIDER"] = "mock"
os.environ["LLM_BACKOFF_BASE"] = "0"
os.environ["MOCK_LATENCY_SCALE"] = "0"
os.environ["JOB_RETRY_DELAY_S"] = "0"
os.environ["JOB_HEARTBEAT_SECONDS"] = "3600"
os.environ["AWS_ACCESS_KEY_ID"] = "testing"
os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
os.environ["AWS_DEFAULT_REGION"] = "us-east-1"
for _k in ("AWS_ENDPOINT_URL", "AWS_PROFILE", "S3_PUBLIC_ENDPOINT_URL", "BEDROCK_AWS_PROFILE"):
    os.environ.pop(_k, None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from moto import mock_aws  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.ai.providers.mock import reset_mock_state  # noqa: E402
from app.core import aws  # noqa: E402
from app.core.db import Base, get_engine, session_factory  # noqa: E402
from app.seed.bootstrap import bootstrap_org, create_super_admin  # noqa: E402
from app.seed.scenarios import scenario_conversation  # noqa: E402
from app.services import ingestion  # noqa: E402

PASSWORD = "Passw0rd!"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture(autouse=True)
def _clean(_schema):
    engine = get_engine()
    names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    reset_mock_state()
    yield


@pytest.fixture(autouse=True)
def _aws():
    with mock_aws():
        aws.reset_clients()
        aws.ensure_bucket()
        q = aws.MemoryQueue()
        aws.set_queue(q)
        yield q
    aws.reset_clients()


@pytest.fixture
def queue(_aws):
    return _aws


@pytest.fixture
def sf():
    return session_factory()


@pytest.fixture
def db(sf):
    s = sf()
    yield s
    s.close()


@pytest.fixture
def orgs(db):
    """Two fully configured orgs (A retail, B telecom) plus a super admin."""
    a = bootstrap_org(db, "Acme Retail", "acme", "retail")
    b = bootstrap_org(db, "Bolt Telecom", "bolt", "telecom")
    sa = create_super_admin(db)
    db.commit()
    return {"a": a, "b": b, "super_admin": sa}


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app)


def login(client, email: str) -> dict:
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def auth(client):
    cache = {}

    def _auth(email: str) -> dict:
        if email not in cache:
            cache[email] = login(client, email)
        return cache[email]
    return _auth


def add_scenario(db, org_id, name: str, agent_email: str | None = None):
    conv = ingestion.store_conversation(db, org_id, scenario_conversation(name, agent_email), "seed", None, [])
    db.flush()
    return conv
