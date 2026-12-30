"""Integration tests run against the real PostgreSQL and Redis from docker compose."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _dotenv() -> dict[str, str]:
    path = ROOT / ".env"
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return dict(pairs)


_env = _dotenv()
_host = os.environ.get("TEST_DB_HOST", "127.0.0.1:55432")
_app_pw = os.environ.get("APP_DB_PASSWORD", _env.get("APP_DB_PASSWORD", ""))
_owner_pw = os.environ.get("OWNER_DB_PASSWORD", _env.get("OWNER_DB_PASSWORD", ""))
APP_URL = f"postgresql+asyncpg://nexus_app:{_app_pw}@{_host}/nexus_test"
OWNER_URL = f"postgresql+asyncpg://nexus_owner:{_owner_pw}@{_host}/nexus_test"

# Forced, not defaulted: tests truncate tables and must never point at the real database.
os.environ["NEXUS_DATABASE_URL"] = APP_URL
os.environ["NEXUS_MIGRATION_DATABASE_URL"] = OWNER_URL
os.environ["NEXUS_REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:56379/1")
os.environ["NEXUS_JWT_SECRET"] = "test-only-secret-" + "x" * 40
os.environ["NEXUS_WEB_ORIGIN"] = "http://localhost:3000"
os.environ["NEXUS_SIM_TOKEN"] = "test-sim-token"

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.core.ratelimit import get_redis  # noqa: E402
from app.main import app  # noqa: E402
from app.services import identity as identity_service  # noqa: E402

PASSWORD = "Correct-horse-42"


@pytest.fixture(scope="session", autouse=True)
def migrated():
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT / "backend", check=True)


@pytest.fixture(scope="session")
async def owner_engine(migrated):
    engine = create_async_engine(OWNER_URL)
    yield engine
    await engine.dispose()


@pytest.fixture(autouse=True)
async def clean(owner_engine):
    async with owner_engine.begin() as conn:
        await conn.execute(text("TRUNCATE organizations, users CASCADE"))
    await get_redis().flushdb()


@pytest.fixture
def mailbox(monkeypatch):
    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(identity_service, "send_mail", lambda to, subject, body: sent.append((to, subject, body)))
    return sent


@pytest.fixture
async def make_client():
    clients = []

    def factory() -> httpx.AsyncClient:
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000")
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


@pytest.fixture
def client(make_client):
    return make_client()


async def register(client: httpx.AsyncClient, email: str, org: str = "Acme") -> dict:
    response = await client.post("/api/v1/auth/register", json={
        "email": email, "password": PASSWORD, "full_name": "Test Person", "organization_name": org})
    assert response.status_code == 201, response.text
    return response.json()


def bearer(body: dict) -> dict:
    return {"Authorization": f"Bearer {body['access_token']}"}


def link_token(mail: tuple[str, str, str]) -> str:
    return mail[2].split("#token=")[1].split()[0]
