# Freight AI

AI triage and reply drafting for freight email, with a human approving every send.

> Work in progress. A project to explore AI email agents for freight brokerage.

## Run locally

Requirements: Docker Desktop and [Ollama](https://ollama.com) with `qwen2.5:7b-instruct` pulled.

```bash
# 1. Start the LLM on the host (uses the Mac GPU; port 11435)
OLLAMA_HOST=127.0.0.1:11435 ollama serve

# 2. Start the stack
docker compose up --build
```

| Service | URL |
|---|---|
| API docs (Swagger) | http://localhost:8010/docs |
| Mailpit (sent-mail inbox) | http://localhost:8026 |
| Postgres | `localhost:5442` (user/pass/db: `freight`) |

```bash
# Create the demo tenants (Acme Freight, Globex Logistics)
docker compose exec api python -m app.seed

# Simulate the email provider: send a signed email to Acme's inbound address
docker compose exec api python -m app.simulate_inbound --tenant acme

# Run the tests
docker compose exec api pytest
```

## How an email flows

1. The email provider posts to `POST /webhooks/inbound-email`, signed with HMAC-SHA256.
2. The recipient (`acme@inbound.freight-ai.local`) picks the tenant. The email is stored once per
   Message-ID, so provider retries are ignored, and a job is queued **in the same transaction**.
3. The `worker` service claims jobs from Postgres with `FOR UPDATE SKIP LOCKED`, and runs each
   one in a session bound to the job's tenant, so row-level security applies. Failed jobs retry
   with backoff. A job from a crashed worker is picked up again once its lease expires.
