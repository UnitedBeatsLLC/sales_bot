"""Regression: OpenAI HTTP 429 must be retried with backoff, not dropped.

``generate_sales_response`` caught every API exception on the first
attempt and fell straight to the deterministic fallback, so a transient
429 (the ``BACKLOG.md`` "API Rate Limit Handling" item) lost the VLM
pitch. Non-429 errors must not be retried, and exhausted retries must
still reach the fallback.
"""
from unittest.mock import AsyncMock

import src.llm_client as llm_client
from src.llm_client import _is_rate_limit_error, generate_sales_response


class _RateLimitError(Exception):
    status_code = 429


class _AuthError(Exception):
    status_code = 401


def _completion(text):
    choice = AsyncMock()
    choice.message.content = text
    result = AsyncMock()
    result.choices = [choice]
    return result


def _install_client(monkeypatch, create):
    client = AsyncMock()
    client.chat.completions.create = create
    monkeypatch.setattr(llm_client, "get_system_config", lambda: ("sk-test", "False"))
    monkeypatch.setattr(llm_client, "AsyncOpenAI", lambda api_key: client)
    return client


def test_is_rate_limit_error():
    assert _is_rate_limit_error(_RateLimitError("slow down"))
    assert _is_rate_limit_error(Exception("HTTP 429 Too Many Requests"))
    assert not _is_rate_limit_error(_AuthError("bad key"))
    assert not _is_rate_limit_error(Exception("connection reset"))


async def test_429_is_retried_until_success(monkeypatch):
    delays = []

    async def _record_sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(llm_client.asyncio, "sleep", _record_sleep)
    attempts = {"count": 0}

    async def _create(**_kwargs):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise _RateLimitError("slow down")
        return _completion("VLM pitch after retry.")

    _install_client(monkeypatch, _create)
    pitch = await generate_sales_response("Prompt", {"attributes": ["blue coat"]})
    assert pitch == "VLM pitch after retry."
    assert attempts["count"] == 3
    assert delays == [0.5, 1.0]


async def test_429_exhaustion_falls_back(monkeypatch):
    monkeypatch.setattr(llm_client.asyncio, "sleep", AsyncMock())
    attempts = {"count": 0}

    async def _create(**_kwargs):
        attempts["count"] += 1
        raise _RateLimitError("slow down")

    _install_client(monkeypatch, _create)
    pitch = await generate_sales_response("Prompt", {"attributes": ["blue coat"]})
    assert attempts["count"] == 3
    assert "winter coat" in pitch


async def test_non_429_is_not_retried(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(llm_client.asyncio, "sleep", sleep)
    attempts = {"count": 0}

    async def _create(**_kwargs):
        attempts["count"] += 1
        raise _AuthError("bad key")

    _install_client(monkeypatch, _create)
    pitch = await generate_sales_response("Prompt", {"attributes": ["blue coat"]})
    assert attempts["count"] == 1
    sleep.assert_not_awaited()
    assert "winter coat" in pitch
