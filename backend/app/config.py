from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """App configuration, read from environment variables.

    Each field maps to an env var of the same name (DATABASE_URL, OLLAMA_URL, ...).
    Defaults are for running on the host; docker-compose overrides them.
    """

    # The app connects as a restricted role (freight_app) that row-level security applies to.
    database_url: str = "postgresql+psycopg://freight_app:freight_app@localhost:5442/freight"
    # Migrations run as the owner role, which can create tables, roles and policies.
    migrations_database_url: str = "postgresql+psycopg://freight:freight@localhost:5442/freight"

    ollama_url: str = "http://localhost:11435"
    ollama_model: str = "qwen2.5:7b-instruct"
    llm_timeout_seconds: float = 120.0  # first call after idle includes loading the model
    llm_max_attempts: int = 2  # tries per call when the output fails validation
    # "Today" for resolving dates like "Monday" in emails. FR8relay is in Bentonville, AR.
    business_timezone: str = "America/Chicago"
    smtp_host: str = "localhost"
    smtp_port: int = 1026
    mailpit_url: str = "http://localhost:8026"  # Mailpit's web API, used by the demo reset

    # Inbound email webhook. The email provider signs each request with this shared secret.
    # The dev default is fine locally; in production it comes from a secret manager.
    webhook_secret: str = "dev-webhook-secret"
    # Mail to <tenant-slug>@<inbound_domain> is routed to that tenant.
    inbound_domain: str = "inbound.freight-ai.local"

    # Dev-only helpers (POST /dev/inbound-email). Never enable in production.
    dev_tools: bool = False

    # Background worker.
    worker_poll_seconds: float = 1.0  # how long to sleep when the queue is empty
    job_lease_seconds: int = 300  # a "running" job older than this is assumed crashed and retried
    job_retry_base_seconds: int = 5  # retry backoff: 5s, 10s, 20s, ...


settings = Settings()
