"""Multi-tenant correctness, enforced by the database rather than by application code."""

import uuid

import pytest
from sqlalchemy import Engine, delete, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.models import AuditEvent, Email, LoadDetails


def make_email(tenant_id: uuid.UUID, message_id: str = "<m1@shipper.example>") -> Email:
    return Email(
        tenant_id=tenant_id,
        message_id=message_id,
        from_address="shipper@shipper.example",
        to_address="ops@broker.example",
        subject="Need a rate",
        body="Dry van Dallas TX to Bentonville AR, Monday, 42k lbs.",
    )


def test_tenant_sees_only_its_own_emails(tenants, app_session):
    a, b = tenants
    with app_session(a) as s:
        s.add(make_email(a, "<a@x>"))
        s.commit()
    with app_session(b) as s:
        s.add(make_email(b, "<b@x>"))
        s.commit()

    # No WHERE clause: RLS alone does the filtering.
    with app_session(a) as s:
        assert [e.message_id for e in s.scalars(select(Email))] == ["<a@x>"]
    with app_session(b) as s:
        assert [e.message_id for e in s.scalars(select(Email))] == ["<b@x>"]


def test_no_tenant_context_sees_nothing(tenants, app_session):
    a, _ = tenants
    with app_session(a) as s:
        s.add(make_email(a))
        s.commit()

    with app_session(None) as s:  # forgot to set a tenant: fail closed, not open
        assert s.scalars(select(Email)).all() == []


def test_cannot_write_a_row_for_another_tenant(tenants, app_session):
    a, b = tenants
    with app_session(a) as s:
        s.add(make_email(b))  # tenant A tries to insert a row owned by tenant B
        with pytest.raises(DBAPIError, match="row-level security"):
            s.commit()


def test_cannot_update_another_tenants_rows(tenants, app_session):
    a, b = tenants
    with app_session(b) as s:
        s.add(make_email(b))
        s.commit()

    with app_session(a) as s:
        result = s.execute(update(Email).values(subject="hijacked"))
        s.commit()
        assert result.rowcount == 0  # B's row is invisible to A, so nothing is updated


def test_tenant_setting_is_transaction_local_and_does_not_leak(app_engine: Engine):
    # The setting must vanish at commit, or a pooled connection would carry one
    # request's tenant into the next request.
    with app_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(uuid.uuid4())})
        with conn.begin():
            leftover = conn.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar()
    assert leftover in (None, "")


def test_tenant_is_reapplied_after_commit(tenants, app_session):
    a, _ = tenants
    with app_session(a) as s:
        s.add(make_email(a))
        s.commit()  # ends the transaction (and the transaction-local setting)
        # The next query starts a new transaction; the listener must set the tenant again.
        assert len(s.scalars(select(Email)).all()) == 1


def test_duplicate_message_id_is_rejected_within_a_tenant(tenants, app_session):
    a, _ = tenants
    with app_session(a) as s:
        s.add(make_email(a, "<same@x>"))
        s.commit()
        s.add(make_email(a, "<same@x>"))
        with pytest.raises(IntegrityError, match="uq_emails_tenant_message"):
            s.commit()


def test_same_message_id_is_allowed_for_different_tenants(tenants, app_session):
    a, b = tenants
    for tenant in (a, b):
        with app_session(tenant) as s:
            s.add(make_email(tenant, "<same@x>"))
            s.commit()


def test_child_row_cannot_point_at_another_tenants_email(tenants, owner_engine: Engine):
    # Use the owner (bypasses RLS) to prove the composite foreign key alone blocks this.
    a, b = tenants
    with Session(owner_engine) as s:
        email = make_email(a)
        s.add(email)
        s.commit()
        s.add(LoadDetails(email_id=email.id, tenant_id=b, origin="Dallas, TX"))
        with pytest.raises(IntegrityError, match="foreign key"):
            s.commit()


def test_audit_log_is_append_only_for_the_app(tenants, app_session):
    a, _ = tenants
    with app_session(a) as s:
        s.add(AuditEvent(tenant_id=a, actor="system", action="test.event"))
        s.commit()

    with app_session(a) as s:
        with pytest.raises(DBAPIError, match="permission denied"):
            s.execute(update(AuditEvent).values(action="tampered"))
        s.rollback()
        with pytest.raises(DBAPIError, match="permission denied"):
            s.execute(delete(AuditEvent))
