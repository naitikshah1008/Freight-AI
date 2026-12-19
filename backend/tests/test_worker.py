"""Postgres job queue and worker: claiming, retries, crash recovery, idempotency, tenant scoping."""

import uuid

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import worker
from app.ingest import ingest
from app.models import AuditEvent, Email, Job
from app.queue import claim
from app.schemas import InboundEmail


@pytest.fixture
def factory(app_engine: Engine) -> sessionmaker:
    """Sessions as the restricted app role, exactly like the real worker uses."""
    return sessionmaker(bind=app_engine, expire_on_commit=False)


def receive(app_session, tenant_id: uuid.UUID, n: int = 1) -> uuid.UUID:
    """Ingest an email for a tenant (which also queues its job). Returns the email id."""
    msg = InboundEmail(
        message_id=f"<{uuid.uuid4()}@shipper.example>",
        from_address="dispatch@shipper.example",
        to="ops@inbound.freight-ai.local",
        subject=f"Rate request {n}",
        text="53' dry van, Dallas TX to Bentonville AR, Monday, 42k lbs.",
    )
    with app_session(tenant_id) as s:
        return ingest(s, tenant_id, msg).email_id


def boom(session, job):
    raise TimeoutError("model did not answer")


def test_empty_queue_does_nothing(factory):
    assert worker.run_once(factory) is False


def test_job_runs_and_email_moves_on(tenants, app_session, factory, owner_engine):
    a, _ = tenants
    email_id = receive(app_session, a)

    assert worker.run_once(factory) is True

    with Session(owner_engine) as s:
        assert s.get(Email, email_id).status == "awaiting_approval"
        job = s.scalars(select(Job)).one()
        assert (job.status, job.attempts, job.locked_at) == ("done", 1, None)
        actions = s.scalars(select(AuditEvent.action).order_by(AuditEvent.id)).all()
        assert actions == ["email.received", "email.analyzed", "draft.created"]


def test_skip_locked_lets_workers_share_the_queue(tenants, app_session, factory, owner_engine):
    a, _ = tenants
    receive(app_session, a, 1)
    receive(app_session, a, 2)

    with owner_engine.connect() as other_worker:
        # Another worker is in the middle of claiming the oldest job and holds its row lock.
        locked_id = other_worker.execute(
            text("SELECT id FROM jobs ORDER BY id LIMIT 1 FOR UPDATE")
        ).scalar_one()

        # We don't wait for that lock and we don't take the same job: we get the next one.
        with factory() as s:
            job = claim(s)
        assert job is not None and job.id != locked_id
        other_worker.rollback()


def test_failed_job_is_retried_later_with_backoff(tenants, app_session, factory, owner_engine, monkeypatch):
    a, _ = tenants
    email_id = receive(app_session, a)
    monkeypatch.setitem(worker.HANDLERS, "process_email", boom)

    assert worker.run_once(factory) is True

    with Session(owner_engine) as s:
        job = s.scalars(select(Job)).one()
        assert (job.status, job.attempts) == ("queued", 1)
        assert "TimeoutError: model did not answer" in job.last_error
        assert s.scalar(select(Job.run_after > func.now())) is True  # backed off into the future
        assert s.get(Email, email_id).status == "received"  # not failed yet: it will be retried

    assert worker.run_once(factory) is False  # not ready until the backoff passes


def test_job_fails_permanently_after_max_attempts(tenants, app_session, factory, owner_engine, monkeypatch):
    a, _ = tenants
    email_id = receive(app_session, a)
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET max_attempts = 1"))
    monkeypatch.setitem(worker.HANDLERS, "process_email", boom)

    worker.run_once(factory)

    with Session(owner_engine) as s:
        assert s.scalars(select(Job.status)).one() == "failed"
        email = s.get(Email, email_id)
        assert email.status == "failed"
        assert "model did not answer" in email.error
        assert s.scalars(select(AuditEvent.action).order_by(AuditEvent.id.desc())).first() == "email.failed"


def test_job_from_a_crashed_worker_is_reclaimed_after_its_lease(tenants, app_session, factory, owner_engine):
    a, _ = tenants
    email_id = receive(app_session, a)
    with owner_engine.begin() as conn:
        # A worker claimed this an hour ago and then died without finishing.
        conn.execute(text("UPDATE jobs SET status = 'running', attempts = 1, locked_at = now() - interval '1 hour'"))

    assert worker.run_once(factory) is True

    with Session(owner_engine) as s:
        job = s.scalars(select(Job)).one()
        assert (job.status, job.attempts) == ("done", 2)
        assert s.get(Email, email_id).status == "awaiting_approval"


def test_running_a_job_twice_is_harmless(tenants, app_session, factory, owner_engine):
    a, _ = tenants
    receive(app_session, a)
    worker.run_once(factory)
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET status = 'queued'"))  # e.g. redelivered after a lease expiry

    worker.run_once(factory)

    with Session(owner_engine) as s:
        actions = s.scalars(select(AuditEvent.action)).all()
        assert actions.count("draft.created") == 1  # second run was a no-op


def test_handler_only_sees_the_jobs_tenant(tenants, app_session, factory, monkeypatch):
    a, b = tenants
    receive(app_session, a)
    receive(app_session, b)
    seen: list[set[uuid.UUID]] = []

    def spy(session, job):
        seen.append(set(session.scalars(select(Email.tenant_id))))

    monkeypatch.setitem(worker.HANDLERS, "process_email", spy)
    worker.run_once(factory)
    worker.run_once(factory)

    # The queue is shared, but each handler ran with RLS limited to its own job's tenant.
    assert sorted(seen, key=str) == sorted([{a}, {b}], key=str)
