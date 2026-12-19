"""The Ollama client: structured output, validation, retry with feedback. Uses a fake HTTP server."""

import json

import httpx
import pytest
from pydantic import BaseModel

from app.llm import LLMOutputError, OllamaClient


class Answer(BaseModel):
    category: str
    weight_lbs: int


def ollama_returning(*contents: str, status: int = 200):
    """A fake Ollama that answers each request with the next content string."""
    requests: list[dict] = []
    replies = iter(contents)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(status, json={"message": {"role": "assistant", "content": next(replies, "")}})

    return OllamaClient(base_url="http://ollama", model="test-model", transport=httpx.MockTransport(handler)), requests


def test_sends_schema_and_returns_typed_result():
    client, requests = ollama_returning('{"category": "rate_request", "weight_lbs": 42000}')
    assert client.chat_json("system", "user", Answer) == Answer(category="rate_request", weight_lbs=42000)
    sent = requests[0]
    assert sent["format"] == Answer.model_json_schema()  # structured output
    assert sent["options"]["temperature"] == 0
    assert sent["stream"] is False


def test_invalid_output_is_retried_with_the_error_shown_to_the_model():
    client, requests = ollama_returning(
        '{"category": "rate_request", "weight_lbs": "heavy"}',  # wrong type
        '{"category": "rate_request", "weight_lbs": 42000}',
    )
    assert client.chat_json("system", "user", Answer).weight_lbs == 42000
    retry = requests[1]["messages"]
    assert retry[-2]["role"] == "assistant" and "heavy" in retry[-2]["content"]
    assert retry[-1]["content"].startswith("That was invalid")


def test_business_rule_check_triggers_retry():
    client, _ = ollama_returning('{"category": "x", "weight_lbs": 999999}', '{"category": "x", "weight_lbs": 42000}')

    def check(answer: Answer) -> None:
        if answer.weight_lbs > 80_000:
            raise ValueError("weight over the legal limit")

    assert client.chat_json("system", "user", Answer, check=check).weight_lbs == 42000


def test_gives_up_after_max_attempts():
    client, requests = ollama_returning("not json", "still not json", "never asked")
    with pytest.raises(LLMOutputError, match="no valid output after 2 attempts"):
        client.chat_json("system", "user", Answer)
    assert len(requests) == 2


def test_server_errors_raise_so_the_job_queue_retries():
    client, _ = ollama_returning("", status=500)
    with pytest.raises(httpx.HTTPStatusError):
        client.chat_json("system", "user", Answer)
