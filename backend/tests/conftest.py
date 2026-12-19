"""Test setup: a fresh `freight_test` database, migrated with Alembic, used by every test.

Two engines, on purpose:
  - owner_engine: the table owner/superuser. Bypasses RLS; used only to set up and clean data.
  - app_engine:   the restricted freight_app role the real app uses. RLS applies to it,
                  so tests that use it exercise the same rules production would.
"""

import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

import app.tenancy  # noqa: F401  (registers the tenant listener on all sessions)
from app.config import settings
from app.db import get_db
from app.main import app
from app.models import Tenant
from app.tenancy import set_tenant

TEST_DB = "freight_test"
ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


@pytest.fixture(scope="session")
def owner_engine() -> Iterator[Engine]:
    owner_url = make_url(settings.migrations_database_url)

    admin = create_engine(owner_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {TEST_DB}"))
    admin.dispose()

    test_url = owner_url.set(database=TEST_DB)
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_INI.parent / "migrations"))
    cfg.set_main_option("sqlalchemy.url", test_url.render_as_string(hide_password=False))
    command.upgrade(cfg, "head")

    engine = create_engine(test_url)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine(owner_engine: Engine) -> Iterator[Engine]:
    engine = create_engine(make_url(settings.database_url).set(database=TEST_DB))
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_tables(owner_engine: Engine) -> None:
    with owner_engine.begin() as conn:
        conn.execute(text("TRUNCATE jobs, audit_events, drafts, load_details, emails, tenants CASCADE"))


@pytest.fixture
def tenants(owner_engine: Engine) -> tuple[uuid.UUID, uuid.UUID]:
    """Two tenants, A and B. Created as owner because the app role can only read tenants."""
    with Session(owner_engine) as s:
        a = Tenant(name="Tenant A", slug="a")
        b = Tenant(name="Tenant B", slug="b")
        s.add_all([a, b])
        s.commit()
        return a.id, b.id


@pytest.fixture
def app_session(app_engine: Engine) -> Iterator[Callable[[uuid.UUID | None], Session]]:
    """Factory for sessions as the restricted app role, optionally bound to a tenant."""
    factory = sessionmaker(bind=app_engine, expire_on_commit=False)
    opened: list[Session] = []

    def make(tenant_id: uuid.UUID | None = None) -> Session:
        session = factory()
        if tenant_id is not None:
            set_tenant(session, tenant_id)
        opened.append(session)
        return session

    yield make
    for session in opened:
        session.close()


@pytest.fixture
def client(app_engine: Engine) -> Iterator[TestClient]:
    """HTTP client for the API, with its DB sessions pointed at the test database."""
    factory = sessionmaker(bind=app_engine, expire_on_commit=False)

    def test_db() -> Iterator[Session]:
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = test_db
    yield TestClient(app)
    app.dependency_overrides.clear()


class FakeLLM:
    """Stands in for Ollama in tests: returns canned output, but runs the same validation path.

    Set .analysis / .reply to a dict/str to return, or to an exception to raise.
    """

    model = "fake-llm"

    def __init__(self) -> None:
        self.analysis: dict | Exception = {
            "summary": "Rate request for a dry van, Dallas to Bentonville.",
            "category": "rate_request",
            "origin": "Dallas TX",
            "destination": "Bentonville, AR",
            "pickup_date_text": "Monday",
            "equipment": "dry_van",
            "weight_lbs": 42000,
            "rate_usd": None,
            "reference_number": None,
            "suspicious_instructions": False,
        }
        self.reply: str | Exception = "Thanks for reaching out. We'll have a rate on this lane for you shortly."
        self.calls: list[str] = []

    def chat_json(self, system, user, schema, check=None):
        from app.agent import Analysis
        from app.llm import LLMOutputError

        self.calls.append(schema.__name__)
        data = self.analysis if schema is Analysis else {"reply": self.reply}
        if isinstance(data, Exception):
            raise data
        result = schema.model_validate(data)
        if check is not None:
            try:
                check(result)
            except ValueError as exc:  # the real client would retry, then give up like this
                raise LLMOutputError(str(exc)) from exc
        return result


@pytest.fixture(autouse=True)
def fake_llm(monkeypatch) -> FakeLLM:
    """No test ever talks to the real model. (The eval in backend/evals measures the real one.)"""
    fake = FakeLLM()
    monkeypatch.setattr("app.pipeline.get_llm", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def outbox(monkeypatch) -> list:
    """Captures replies instead of sending them over SMTP."""
    sent: list = []
    monkeypatch.setattr("app.sending.deliver", sent.append)
    return sent
