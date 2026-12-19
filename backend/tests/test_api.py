"""The HTTP layer applies the tenant from the X-Tenant-ID header."""

from tests.test_tenancy import make_email


def test_emails_are_scoped_to_the_header_tenant(tenants, app_session, client):
    a, b = tenants
    for tenant, msg in ((a, "<a@x>"), (b, "<b@x>")):
        with app_session(tenant) as s:
            s.add(make_email(tenant, msg))
            s.commit()

    resp = client.get("/emails", headers={"X-Tenant-ID": str(a)})
    assert resp.status_code == 200
    assert [e["message_id"] for e in resp.json()] == ["<a@x>"]


def test_unknown_tenant_is_404(tenants, client):
    resp = client.get("/emails", headers={"X-Tenant-ID": "00000000-0000-0000-0000-000000000000"})
    assert resp.status_code == 404


def test_missing_tenant_header_is_rejected(client):
    assert client.get("/emails").status_code == 422
