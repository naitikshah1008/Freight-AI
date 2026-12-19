"""Human approval and sending: one decision per draft, one email per approval."""

import smtplib
import uuid

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import worker
from app.ingest import ingest
from app.models import AuditEvent, Draft, Email, Job
from app.schemas import InboundEmail

AI_REPLY = "Thanks for reaching out. We'll have a rate on this lane for you shortly."


@pytest.fixture
def factory(app_engine: Engine) -> sessionmaker:
    return sessionmaker(bind=app_engine, expire_on_commit=False)


@pytest.fixture
def drafted(tenants, app_session, factory) -> tuple[uuid.UUID, dict]:
    """An email for tenant A, processed by the worker, with an AI draft awaiting approval."""
    a, _ = tenants
    msg = InboundEmail(message_id="<rate-1@shipper.example>", from_address="maria@shipper.example",
                       to="a@inbound.freight-ai.local", subject="Rate request: Dallas to Bentonville",
                       text="53' dry van, Dallas TX to Bentonville AR, Monday, 42,000 lbs.")
    with app_session(a) as s:
        email_id = ingest(s, a, msg).email_id
    worker.run_once(factory)
    return email_id, {"X-Tenant-ID": str(a), "X-User": "Naitik"}


def url(email_id: uuid.UUID, action: str = "") -> str:
    return f"/emails/{email_id}" + (f"/draft/{action}" if action else "")


def test_detail_shows_email_load_draft_and_audit(client, drafted):
    email_id, headers = drafted
    resp = client.get(url(email_id), headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "awaiting_approval"
    assert body["load"]["origin"] == "Dallas, TX"
    assert body["draft"]["status"] == "pending"
    assert [e["action"] for e in body["audit"]] == ["email.received", "email.analyzed", "draft.created"]


def test_approve_then_send(client, drafted, factory, owner_engine, outbox):
    email_id, headers = drafted
    resp = client.post(url(email_id, "approve"), json={}, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["status"] == "approved"
    assert resp.json()["draft"]["decided_by"] == "Naitik"
    assert outbox == []  # approving only queues the send

    worker.run_once(factory)

    assert len(outbox) == 1
    sent = outbox[0]
    assert sent["To"] == "maria@shipper.example"
    assert sent["Subject"] == "Re: Rate request: Dallas to Bentonville"
    assert sent["In-Reply-To"] == "<rate-1@shipper.example>"  # threads under the original
    assert sent.get_content().startswith(AI_REPLY)

    with Session(owner_engine) as s:
        draft = s.scalars(select(Draft)).one()
        assert draft.status == "sent" and draft.sent_at is not None
        assert sent["Message-ID"] == f"<{draft.send_idempotency_key}@inbound.freight-ai.local>"
        assert s.get(Email, email_id).status == "sent"
        actions = s.scalars(select(AuditEvent.action).order_by(AuditEvent.id)).all()
        assert actions[-2:] == ["draft.approved", "email.sent"]


def test_edited_reply_is_sent_and_ai_text_is_kept(client, drafted, factory, owner_engine, outbox):
    email_id, headers = drafted
    edited = "Hi Maria, thanks! We can cover this. Rate coming within the hour.\n\nNaitik, Acme"
    client.post(url(email_id, "approve"), json={"body": edited}, headers=headers)
    worker.run_once(factory)

    assert outbox[0].get_content().strip() == edited
    with Session(owner_engine) as s:
        draft = s.scalars(select(Draft)).one()
        assert draft.body == edited and draft.ai_body.startswith(AI_REPLY)
        approved = s.scalars(select(AuditEvent).where(AuditEvent.action == "draft.approved")).one()
        assert approved.details["edited"] is True


def test_double_approve_sends_once(client, drafted, factory, owner_engine, outbox):
    email_id, headers = drafted
    first = client.post(url(email_id, "approve"), json={}, headers=headers)
    second = client.post(url(email_id, "approve"), json={}, headers=headers)  # double click

    assert first.status_code == 200
    assert second.status_code == 409
    assert "already approved" in second.json()["detail"]
    with Session(owner_engine) as s:
        assert len(s.scalars(select(Job).where(Job.kind == "send_reply")).all()) == 1  # one send queued

    worker.run_once(factory)
    assert len(outbox) == 1


def test_redelivered_send_job_does_not_send_twice(client, drafted, factory, owner_engine, outbox):
    email_id, headers = drafted
    client.post(url(email_id, "approve"), json={}, headers=headers)
    worker.run_once(factory)
    with owner_engine.begin() as conn:
        # Simulate the queue handing the same send job out again (e.g. after a lease expiry).
        conn.execute(text("UPDATE jobs SET status = 'queued' WHERE kind = 'send_reply'"))

    worker.run_once(factory)
    assert len(outbox) == 1


def test_smtp_failure_retries_and_then_sends(client, drafted, factory, owner_engine, outbox, monkeypatch):
    email_id, headers = drafted
    client.post(url(email_id, "approve"), json={}, headers=headers)

    def smtp_down(msg):
        raise smtplib.SMTPServerDisconnected("connection lost")

    monkeypatch.setattr("app.sending.deliver", smtp_down)
    worker.run_once(factory)
    with Session(owner_engine) as s:
        job = s.scalars(select(Job).where(Job.kind == "send_reply")).one()
        assert (job.status, job.attempts) == ("queued", 1)
        assert s.scalars(select(Draft.status)).one() == "approved"  # not marked sent

    monkeypatch.setattr("app.sending.deliver", outbox.append)
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET run_after = now()"))  # skip the backoff wait
    worker.run_once(factory)
    assert len(outbox) == 1


def test_reject_sends_nothing_and_locks_the_draft(client, drafted, factory, outbox):
    email_id, headers = drafted
    resp = client.post(url(email_id, "reject"), json={"reason": "Customer already booked elsewhere"}, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"
    assert resp.json()["audit"][-1]["details"]["reason"] == "Customer already booked elsewhere"
    assert client.post(url(email_id, "approve"), json={}, headers=headers).status_code == 409
    assert worker.run_once(factory) is False
    assert outbox == []


def test_other_tenant_cannot_see_or_approve(client, drafted, tenants):
    email_id, _ = drafted
    _, b = tenants
    other = {"X-Tenant-ID": str(b), "X-User": "mallory"}

    assert client.get(url(email_id), headers=other).status_code == 404
    assert client.post(url(email_id, "approve"), json={}, headers=other).status_code == 404


def test_approve_requires_a_user(client, drafted):
    email_id, headers = drafted
    del headers["X-User"]
    assert client.post(url(email_id, "approve"), json={}, headers=headers).status_code == 422


def test_header_injection_in_subject_is_neutralized(tenants, app_session, factory, client, outbox):
    a, _ = tenants
    msg = InboundEmail(message_id="<evil@x>", from_address="x@shipper.example", to="a@inbound.freight-ai.local",
                       subject="Rate\r\nBcc: everyone@example.net", text="Dry van Dallas TX to Tulsa OK, 42,000 lbs.")
    with app_session(a) as s:
        email_id = ingest(s, a, msg).email_id
    worker.run_once(factory)
    client.post(url(email_id, "approve"), json={}, headers={"X-Tenant-ID": str(a), "X-User": "Naitik"})
    worker.run_once(factory)

    assert outbox[0]["Bcc"] is None
    assert outbox[0]["Subject"] == "Re: Rate Bcc: everyone@example.net"


def test_concurrent_approvals_have_exactly_one_winner(client, drafted, factory, owner_engine, outbox):
    """Five dispatchers click Approve at the same moment: one 200, four 409s, one email."""
    import threading

    email_id, headers = drafted
    start = threading.Barrier(5)
    codes: list[int] = []

    def click(n: int) -> None:
        start.wait()  # release all threads at once
        resp = client.post(url(email_id, "approve"), json={}, headers={**headers, "X-User": f"user{n}"})
        codes.append(resp.status_code)

    threads = [threading.Thread(target=click, args=(n,)) for n in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(codes) == [200, 409, 409, 409, 409]
    while worker.run_once(factory):
        pass
    assert len(outbox) == 1
    with Session(owner_engine) as s:
        assert len(s.scalars(select(Job).where(Job.kind == "send_reply")).all()) == 1
