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
    smtp_host: str = "localhost"
    smtp_port: int = 1026


settings = Settings()
