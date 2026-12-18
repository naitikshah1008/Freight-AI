# Freight AI

AI triage and reply drafting for freight email, with a human approving every send.

> Work in progress. A weekend project to explore AI email agents for freight brokerage.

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
