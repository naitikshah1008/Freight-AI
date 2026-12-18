"""Create the two demo tenants. Safe to run repeatedly.

Run: docker compose exec api python -m app.seed
"""

import uuid

from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import insert

from app.config import settings
from app.models import Tenant

# Fixed ids so the frontend and seed emails can refer to them.
DEMO_TENANTS = [
    {"id": uuid.UUID("11111111-1111-1111-1111-111111111111"), "name": "Acme Freight", "slug": "acme"},
    {"id": uuid.UUID("22222222-2222-2222-2222-222222222222"), "name": "Globex Logistics", "slug": "globex"},
]


def main() -> None:
    # Tenants are created by the owner role; the app role can only read them.
    engine = create_engine(settings.migrations_database_url)
    with engine.begin() as conn:
        conn.execute(insert(Tenant).values(DEMO_TENANTS).on_conflict_do_nothing(index_elements=["id"]))
    print(f"Seeded {len(DEMO_TENANTS)} demo tenants")


if __name__ == "__main__":
    main()
