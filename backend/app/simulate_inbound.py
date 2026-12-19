"""Pretend to be the email provider: send a signed email to our webhook.

Run inside the api container:
    docker compose exec api python -m app.simulate_inbound --tenant acme \\
        --subject "Rate request: Dallas to Bentonville" \\
        --body "Need a rate on a 53' dry van, Dallas TX to Bentonville AR, Monday, 42k lbs."

Pass --message-id to resend the same email and watch the duplicate get ignored.
"""

import argparse
import json
import uuid

import httpx

from app.api.webhooks import SIGNATURE_HEADER, sign
from app.config import settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tenant", default="acme", help="tenant slug, e.g. acme or globex")
    parser.add_argument("--sender", default="dispatch@shipper.example")
    parser.add_argument("--subject", default="Rate request: Dallas, TX to Bentonville, AR")
    parser.add_argument(
        "--body",
        default="Hi, need a rate on a 53' dry van, Dallas TX to Bentonville AR, pickup Monday, 42,000 lbs.",
    )
    parser.add_argument("--message-id", help="reuse an id to test duplicate handling")
    parser.add_argument("--url", default="http://localhost:8000/webhooks/inbound-email")
    args = parser.parse_args()

    payload = {
        "message_id": args.message_id or f"<{uuid.uuid4()}@shipper.example>",
        "from": args.sender,
        "to": f"{args.tenant}@{settings.inbound_domain}",
        "subject": args.subject,
        "text": args.body,
    }
    body = json.dumps(payload).encode()
    resp = httpx.post(
        args.url,
        content=body,
        headers={"Content-Type": "application/json", SIGNATURE_HEADER: sign(body)},
    )
    print(resp.status_code, resp.text)
    print("message_id:", payload["message_id"])


if __name__ == "__main__":
    main()
