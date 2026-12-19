"""Demo data.

    python -m app.seed                  # create the two demo tenants (safe to run repeatedly)
    python -m app.seed --reset          # wipe all email data and Mailpit, then queue demo emails
    python -m app.seed --reset --wait   # ...and wait until the worker has processed them

Demo emails go through the same ingestion path as real mail, and the worker processes them with
the real model, so what you see in the UI is genuine AI output. All data is synthetic.
"""

import argparse
import time
import uuid

import httpx
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.dialects.postgresql import insert

from app.config import settings
from app.db import SessionLocal
from app.ingest import receive
from app.models import Job, Tenant
from app.schemas import InboundEmail

# Fixed ids so the frontend and seed emails can refer to them.
DEMO_TENANTS = [
    {"id": uuid.UUID("11111111-1111-1111-1111-111111111111"), "name": "Acme Freight", "slug": "acme"},
    {"id": uuid.UUID("22222222-2222-2222-2222-222222222222"), "name": "Globex Logistics", "slug": "globex"},
]

# (tenant slug, sender, subject, body). Oldest first. The UI's "Simulate email" menu has more,
# including the prompt-injection example, to send live during a demo.
DEMO_EMAILS = [
    ("acme", "billing@ozark-carriers.example", "Invoice INV-20931",
     "Attached is invoice INV-20931 for load 55120. Amount due $900, POD attached. Terms net 30."),
    ("acme", "dispatch@ozark-carriers.example", "PO 77812 picked up",
     "Driver picked up PO 77812 at 9:40 this morning. ETA to Bentonville tomorrow around 2pm."),
    ("acme", "tenders@riverbend-mfg.example", "Load tender #LT-88213",
     "Tendering load LT-88213: Memphis, TN to Rogers, AR, dry van, 40,000 lbs, pickup 12/23 at 08:00. "
     "Paying $1,450 all-in. Please confirm you can cover."),
    ("acme", "maria@northstar-shippers.example", "Rate request: Dallas to Bentonville",
     "Hi, need a rate on a 53' dry van, Dallas TX to Bentonville AR, pickup Monday, 42,000 lbs. Thanks, Maria"),
    ("globex", "logistics@sunvalley-produce.example", "Reefer quote: Fresno to Phoenix",
     "Can you quote a reefer from Fresno, CA to Phoenix, AZ? Picks up 12/22, 38k lbs of produce, needs to run at 34F."),
    ("globex", "loads@heartland-steel.example", "Load 55120 available",
     "Load 55120: Omaha NE -> Kansas City MO, flatbed, 41k lbs of steel coils, pick Monday 12/21. "
     "We pay $900 all in. Can you book it?"),
]


def seed_tenants(owner_engine) -> None:
    # Tenants are created by the owner role; the app role can only read them.
    with owner_engine.begin() as conn:
        conn.execute(insert(Tenant).values(DEMO_TENANTS).on_conflict_do_nothing(index_elements=["id"]))
    print(f"Tenants ready: {', '.join(t['name'] for t in DEMO_TENANTS)}")


def reset(owner_engine) -> None:
    with owner_engine.begin() as conn:
        conn.execute(text("TRUNCATE jobs, audit_events, drafts, load_details, emails"))
    try:
        httpx.delete(f"{settings.mailpit_url}/api/v1/messages", timeout=5).raise_for_status()
        print("Cleared email data and the Mailpit inbox")
    except httpx.HTTPError as exc:
        print(f"Cleared email data (Mailpit not cleared: {exc})")


def queue_demo_emails() -> None:
    for slug, sender, subject, body in DEMO_EMAILS:
        msg = InboundEmail(
            message_id=f"<{uuid.uuid4()}@demo.freight-ai.local>", from_address=sender,
            to=f"{slug}@{settings.inbound_domain}", subject=subject, text=body,
        )
        with SessionLocal() as session:  # the app role, exactly like the webhook
            receive(session, msg)
        time.sleep(0.05)  # distinct received_at, so the inbox order is stable
    print(f"Queued {len(DEMO_EMAILS)} demo emails for the worker")


def wait_for_worker(timeout_s: int = 300) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with SessionLocal() as session:
            left = session.scalar(select(func.count()).select_from(Job).where(Job.status.in_(("queued", "running"))))
        if not left:
            print("All demo emails processed")
            return
        print(f"  waiting for the worker... {left} job(s) left")
        time.sleep(5)
    print("Timed out waiting. Is the worker running, and is Ollama up?")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="wipe email data and Mailpit, then queue demo emails")
    parser.add_argument("--wait", action="store_true", help="wait until the worker has processed them")
    args = parser.parse_args()

    owner_engine = create_engine(settings.migrations_database_url)
    seed_tenants(owner_engine)
    if args.reset:
        reset(owner_engine)
        queue_demo_emails()
        if args.wait:
            wait_for_worker()


if __name__ == "__main__":
    main()
