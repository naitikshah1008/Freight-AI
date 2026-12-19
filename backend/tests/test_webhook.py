"""Inbound email webhook: signature check, tenant routing, idempotent ingestion."""

import json
import uuid

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.api.webhooks import SIGNATURE_HEADER, sign
from app.models import AuditEvent, Email, Job


def payload(to: str = "a@inbound.freight-ai.local", message_id: str = "<rate-1@shipper.example>") -> dict:
    return {
        "message_id": message_id,
        "from": "dispatch@shipper.example",
        "to": to,
        "subject": "Rate request: Dallas to Bentonville",
        "text": "53' dry van, Dallas TX to Bentonville AR, Monday, 42k lbs.",
    }


def post(client, data: dict, signature: str | None = None):
    body = json.dumps(data).encode()
    headers = {"Content-Type": "application/json", SIGNATURE_HEADER: signature or sign(body)}
    return client.post("/webhooks/inbound-email", content=body, headers=headers)


def count(owner_engine: Engine, model) -> int:
    with Session(owner_engine) as s:
        return s.scalar(select(func.count()).select_from(model))


def test_new_email_is_stored_queued_and_audited(tenants, client, owner_engine):
    a, _ = tenants
    resp = post(client, payload())

    assert resp.status_code == 202
    assert resp.json()["status"] == "accepted"
    email_id = uuid.UUID(resp.json()["email_id"])

    with Session(owner_engine) as s:
        email = s.get(Email, email_id)
        assert (email.tenant_id, email.status) == (a, "received")
        job = s.scalars(select(Job)).one()
        assert (job.email_id, job.tenant_id, job.kind, job.status) == (email_id, a, "process_email", "queued")
        event = s.scalars(select(AuditEvent)).one()
        assert (event.action, event.actor, event.email_id) == ("email.received", "webhook", email_id)


def test_duplicate_delivery_is_ignored(tenants, client, owner_engine):
    first = post(client, payload())
    second = post(client, payload())  # provider retried the same message

    assert second.status_code == 200
    assert second.json() == {"email_id": first.json()["email_id"], "status": "duplicate"}
    assert count(owner_engine, Email) == 1
    assert count(owner_engine, Job) == 1  # no second round of AI processing


def test_recipient_address_picks_the_tenant(tenants, client, owner_engine):
    a, b = tenants
    # Same Message-ID to two tenants (e.g. a shipper cc'd both brokers): two separate emails.
    post(client, payload(to="a@inbound.freight-ai.local"))
    post(client, payload(to="Tenant B Ops <B@inbound.freight-ai.local>"))

    with Session(owner_engine) as s:
        assert sorted(s.scalars(select(Email.tenant_id))) == sorted([a, b])


def test_unknown_recipient_is_404(tenants, client, owner_engine):
    assert post(client, payload(to="nobody@inbound.freight-ai.local")).status_code == 404
    assert post(client, payload(to="a@some-other-domain.example")).status_code == 404
    assert count(owner_engine, Email) == 0


def test_bad_signature_is_rejected(tenants, client, owner_engine):
    data = payload()
    forged = sign(json.dumps(data).encode(), secret="wrong-secret")
    assert post(client, data, signature=forged).status_code == 401
    assert count(owner_engine, Email) == 0


def test_body_changed_after_signing_is_rejected(tenants, client):
    original = json.dumps(payload()).encode()
    tampered = original.replace(b"42k", b"10k")
    resp = client.post(
        "/webhooks/inbound-email",
        content=tampered,
        headers={"Content-Type": "application/json", SIGNATURE_HEADER: sign(original)},
    )
    assert resp.status_code == 401


def test_missing_signature_is_rejected(tenants, client):
    resp = client.post("/webhooks/inbound-email", json=payload())
    assert resp.status_code == 401


def test_invalid_payload_is_422(tenants, client):
    data = payload()
    del data["text"]
    assert post(client, data).status_code == 422


def test_dev_simulator_is_off_by_default(tenants, client, monkeypatch):
    monkeypatch.setattr("app.api.dev.settings.dev_tools", False)
    resp = client.post("/dev/inbound-email", json={"tenant_slug": "a", "subject": "x", "text": "hi"})
    assert resp.status_code == 404


def test_dev_simulator_uses_normal_ingestion(tenants, client, owner_engine, monkeypatch):
    a, _ = tenants
    monkeypatch.setattr("app.api.dev.settings.dev_tools", True)
    resp = client.post("/dev/inbound-email", json={"tenant_slug": "a", "subject": "Rate?", "text": "Dallas to Tulsa"})
    assert resp.status_code == 202
    with Session(owner_engine) as s:
        assert s.scalars(select(Email.tenant_id)).one() == a
        assert s.scalars(select(Job.kind)).one() == "process_email"
