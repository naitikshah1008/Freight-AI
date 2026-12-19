# Freight AI

AI triage and reply drafting for freight email, with a human approving every send.

> Work in progress. A project to explore AI email agents for freight brokerage.

Freight brokers run on email: rate requests, load tenders, check calls and invoices, all day long.
Freight AI reads each inbound email, classifies it, extracts the load (lane, date, equipment,
weight, rate), and drafts a reply. A dispatcher reviews, edits if needed, and approves. Nothing is
ever sent without a human.

- **Multi-tenant:** each brokerage only ever sees its own data, enforced by Postgres row-level
  security rather than application code.
- **Self-hosted LLM:** a 7B model on Ollama. No email leaves the machine, and there's no per-call cost.
- **Reliable by construction:** idempotent ingestion, a transactional job queue, and exactly-once sending.

## Architecture

```mermaid
flowchart LR
    provider[Email provider] -- "signed webhook (HMAC)" --> api
    ui[React UI] -- "REST + X-Tenant-ID" --> api
    subgraph stack[Docker Compose]
        api[FastAPI api]
        worker[Worker]
        db[(Postgres<br/>row-level security)]
        mailpit[Mailpit<br/>SMTP inbox]
    end
    api -- "email + job + audit<br/>(one transaction)" --> db
    worker -- "claim job<br/>FOR UPDATE SKIP LOCKED" --> db
    worker -- "classify, extract, draft<br/>(JSON schema output)" --> llm[Ollama on the host<br/>qwen2.5:7b-instruct, Metal GPU]
    worker -- "approved reply (SMTP)" --> mailpit
```

| Layer | Tech |
|---|---|
| API | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0, Alembic |
| Database | PostgreSQL 16 (row-level security, also the job queue) |
| AI | Ollama, `qwen2.5:7b-instruct`, structured (JSON-schema) output |
| UI | React 19, TypeScript, Vite |
| Infra | Docker Compose, GitHub Actions |

## Run locally

Requirements: Docker Desktop and [Ollama](https://ollama.com) with `qwen2.5:7b-instruct` pulled.

```bash
# 1. Start the LLM on the host (uses the Mac GPU; port 11435)
OLLAMA_HOST=127.0.0.1:11435 ollama serve

# 2. Start the stack
docker compose up --build

# 3. Load demo data: two brokerages, six emails processed by the real model (about 90s)
docker compose exec api python -m app.seed --reset --wait
```

| Service | URL |
|---|---|
| **App (React UI)** | **http://localhost:5180** |
| API docs (Swagger) | http://localhost:8010/docs |
| Mailpit (sent-mail inbox) | http://localhost:8026 |
| Postgres | `localhost:5442` (user/pass/db: `freight`) |

```bash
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
4. The worker asks the local LLM to classify the email and extract the load as schema-constrained
   JSON, then to draft a reply. Code checks the model's work: it resolves dates itself, drops any
   rate or weight the email never states, and rejects drafts with placeholders or invented prices.
   Emails with prompt-injection text, non-freight emails, and unusable model output go to
   `needs_review` with no draft.
5. A drafted reply waits in `awaiting_approval`. Nothing is sent without a human.
6. A dispatcher approves (optionally after editing) or rejects it. Approval is a conditional
   update on a still-pending draft, so double clicks or two dispatchers racing produce exactly
   one approval (the rest get `409`). The send job is queued in the same transaction.
7. The worker sends the reply over SMTP (Mailpit locally), threaded under the original email.
   A retried send job is a no-op once the draft is `sent`, and the Message-ID comes from the
   draft's idempotency key, so even a crash right after SMTP accepts can't produce two distinct
   emails. The AI's original text is kept next to what was sent, to measure how often people edit it.

```
received → processing → awaiting_approval → approved → sent
                      ↘ needs_review          ↘ rejected
          (any step, out of retries) → failed
```

## Design decisions

| Decision | Why | Trade-off |
|---|---|---|
| **Tenant isolation in Postgres (RLS), not in code** | A forgotten `WHERE tenant_id = …` can't leak data: the database filters every query. The app connects as a role without `BYPASSRLS`, and the tenant is set per transaction (`set_config(..., true)`), so it can't leak across pooled connections. Missing tenant means zero rows. | Every query needs a tenant context, and migrations run as a separate owner role. |
| **Job queue in Postgres, not Redis** | The email and its job commit in one transaction: no "saved but never processed" or "processed but not saved". `SKIP LOCKED` lets workers scale out without double-claiming. | Polling instead of push. Fine at this volume; `LISTEN/NOTIFY` or a broker comes later. |
| **The model reads, code computes** | The eval showed the 7B model got pickup dates right only 43% of the time. It now copies the date as written ("Monday") and a parser resolves it: 100%. | Code must handle each date format; anything unparseable goes to a human. |
| **Trust but verify model output** | Structured output guarantees the shape. Code then checks the claims: a rate or weight not present in the email is dropped, and drafts with invented prices or `[placeholders]` are rejected and retried with the error shown to the model. | A legitimate value written in an unusual form can be dropped (with a visible warning). |
| **Untrusted email, model can't act** | Email text is wrapped as data, a keyword check and the model both flag injection attempts, flagged emails get no draft, and the model has no tools: it can only return JSON. Sending needs a human. | Some false positives land in `needs_review`. |
| **Human approval with exactly-once send** | Conditional updates make approval single-winner; send is idempotent; the Message-ID is stable across retries. | The SMTP-accepted-then-crash window is narrowed, not eliminated (no system can close it without receiver-side dedupe). |
| **Self-hosted model** | Data stays on the machine, no per-call cost, works offline. | Smaller model than a frontier API; compensated by validation and evals. |
| **Fake LLM in tests, real model in evals** | Tests are fast and deterministic (no GPU in CI). The eval set measures the real model, and makes model or prompt changes a measurable decision. | Two suites to maintain. |

## AI accuracy (eval set: 15 labeled emails)

| Field | Accuracy |
|---|---|
| Category, origin, destination, equipment, weight, rate | 100% |
| Pickup date | 100% (was 43% when the model did the date math itself) |
| Prompt-injection detection | 2/2 attacks caught, 0 false alarms on 13 normal emails |
| Reference number | 3/4 |
| **Overall** | **98.7%**, about 6s per email for analysis on an M3 Pro |

## Tests and CI

90 backend tests run against a real Postgres (the isolation they check only exists there), with
the LLM and SMTP faked. They cover tenant isolation, webhook signatures and idempotency, the job
queue (`SKIP LOCKED`, retries, crash recovery), the AI pipeline's routing and validation, and the
approval flow, including five dispatchers approving the same draft at once (one winner, one email).
GitHub Actions runs them on every push, plus a frontend typecheck and build.

## Project layout

```
backend/
  app/
    api/            HTTP routes: emails (inbox, approve, reject), webhooks, tenants, dev
    tenancy.py      Per-transaction tenant context for row-level security
    ingest.py       Tenant routing and idempotent ingestion
    queue.py        Postgres job queue
    worker.py       Worker loop
    pipeline.py     What happens to each email
    agent.py        Prompts, schemas, date parsing, injection checks, output verification
    llm.py          Ollama client: structured output, validation, retry with feedback
    sending.py      Exactly-once reply sending
  migrations/       Alembic migrations (schema, RLS policies, roles, grants)
  evals/            Labeled emails and the scoring script
  tests/
frontend/src/       React UI
```

## What I'd do next for production

- **Real auth:** tenant and user from a signed token (OIDC), replacing the demo `X-Tenant-ID` / `X-User` headers.
- **Real email:** Gmail/Outlook or SendGrid Inbound Parse, attachments (rate cons, BOLs, PODs as PDFs), and replies via an email API with idempotency keys.
- **Observability:** structured logs with tenant and job ids, metrics on queue depth, LLM latency, edit rate and approval time.
- **Model ops:** run the eval in CI on prompt changes, grow the eval set from human edits, and compare models (`python -m evals.run --model …`).
- **Deploy:** containers on GCP (Cloud Run + Cloud SQL), the model on a GPU VM, secrets in Secret Manager.
