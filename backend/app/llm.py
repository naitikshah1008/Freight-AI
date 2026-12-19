"""Client for the self-hosted LLM (Ollama), returning validated, typed output.

Two layers of protection against a model that returns junk:
  1. Structured output: we send Ollama the JSON schema of the Pydantic model we want, and it
     constrains generation to that shape (it literally can't emit a field we didn't ask for).
  2. Validation: we still parse the result with Pydantic and run an optional `check` for
     business rules. If either fails, we show the model its error and let it try again,
     up to llm_max_attempts. After that we give up with LLMOutputError, and the caller routes
     the email to a human instead of guessing.

Network problems (Ollama down, timeout) raise httpx errors instead, and the job queue retries
the whole job later with backoff.
"""

import logging
import time
from collections.abc import Callable
from functools import lru_cache
from typing import TypeVar

import httpx
from pydantic import BaseModel

from app.config import settings

log = logging.getLogger("freight.llm")

T = TypeVar("T", bound=BaseModel)


class LLMOutputError(Exception):
    """The model kept returning output that failed validation."""


class OllamaClient:
    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        transport: httpx.BaseTransport | None = None,  # tests pass a fake transport
    ) -> None:
        self.model = model or settings.ollama_model
        self._http = httpx.Client(
            base_url=base_url or settings.ollama_url,
            timeout=settings.llm_timeout_seconds,
            transport=transport,
        )

    def chat_json(
        self,
        system: str,
        user: str,
        schema: type[T],
        check: Callable[[T], None] | None = None,
    ) -> T:
        """Ask the model for an instance of `schema`. `check` may raise ValueError to reject it."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        error: Exception | None = None

        for attempt in range(1, settings.llm_max_attempts + 1):
            content = self._chat(messages, schema)
            try:
                result = schema.model_validate_json(content)  # pydantic's ValidationError is a ValueError
                if check is not None:
                    check(result)
                return result
            except ValueError as exc:
                error = exc
                log.warning("%s attempt %s rejected: %s", schema.__name__, attempt, exc)
                # Show the model what it got wrong, the way you'd correct a person.
                messages += [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": f"That was invalid: {str(exc)[:500]}\nReply again with corrected JSON only."},
                ]

        raise LLMOutputError(f"{schema.__name__}: no valid output after {settings.llm_max_attempts} attempts: {error}")

    def _chat(self, messages: list[dict], schema: type[BaseModel]) -> str:
        started = time.monotonic()
        resp = self._http.post(
            "/api/chat",
            json={
                "model": self.model,
                "messages": messages,
                "format": schema.model_json_schema(),  # structured output
                "stream": False,
                "keep_alive": "30m",  # keep the model in memory between emails
                "options": {"temperature": 0, "num_ctx": 8192},  # deterministic; room for long emails
            },
        )
        resp.raise_for_status()
        log.info("%s answered in %.1fs", schema.__name__, time.monotonic() - started)
        return resp.json()["message"]["content"]


@lru_cache
def get_llm() -> OllamaClient:
    """One shared client per process (reuses HTTP connections)."""
    return OllamaClient()
