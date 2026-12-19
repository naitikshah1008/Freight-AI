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
| **App (React UI)** | **http://localhost:5180** |
| API docs (Swagger) | http://localhost:8010/docs |
| Mailpit (sent-mail inbox) | http://localhost:8026 |
| Postgres | `localhost:5442` (user/pass/db: `freight`) |

```bash
# Create the demo tenants (Acme Freight, Globex Logistics)
docker compose exec api python -m app.seed

# Send test email: use "Simulate email" in the UI, or act as the email provider from the CLI
# (a signed webhook call to Acme's inbound address)
docker compose exec api python -m app.simulate_inbound --tenant acme

# Run the tests (a fake LLM is used, so no model is needed)
docker compose exec api pytest

# Score the real model on 15 labeled emails (accuracy per field, latency)
docker compose exec api python -m evals.run
```

## How an email flows

1. The email provider posts to `POST /webhooks/inbound-email`, signed with HMAC-SHA256.
2. The recipient (`acme@inbound.freight-ai.local`) picks the tenant. The email is stored once per
   Message-ID, so provider retries are ignored, and a job is queued **in the same transaction**.
3. The `worker` service claims jobs from Postgres with `FOR UPDATE SKIP LOCKED`, and runs each
   one in a session bound to the job's tenant, so row-level security applies. Failed jobs retry
   with backoff. A job from a crashed worker is picked up again once its lease expires.
4. The worker asks the local LLM (Ollama, `qwen2.5:7b-instruct`) to classify the email and extract
   the load as schema-constrained JSON, then to draft a reply. Code checks the model's work: it
   resolves dates itself, drops any rate or weight the email never states, and rejects drafts
   with placeholders or invented prices. Emails with prompt-injection text, non-freight emails,
   and unusable model output go to `needs_review` with no draft.
5. A drafted reply waits in `awaiting_approval`. Nothing is sent without a human.
6. A dispatcher approves (optionally after editing) or rejects it. Approval is a conditional
   update on a still-pending draft, so double clicks or two dispatchers racing produce exactly
   one approval (the rest get `409`). The send job is queued in the same transaction.
7. The worker sends the reply over SMTP (Mailpit locally), threaded under the original email.
   A retried send job is a no-op once the draft is `sent`, and the Message-ID comes from the
   draft's idempotency key, so even a crash right after SMTP accepts can't produce two distinct
   emails. The AI's original text is kept next to what was sent, to measure how often people edit it.

## AI accuracy (eval set: 15 labeled emails)

| Field | Accuracy |
|---|---|
| Category, origin, destination, equipment, weight, rate | 100% |
| Pickup date | 100% (was 43% when the model did the date math itself) |
| Prompt-injection detection | 2/2 attacks caught, 0 false alarms on 13 normal emails |
| Reference number | 3/4 |
| **Overall** | **98.7%**, about 5s per email for analysis |
