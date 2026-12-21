"""Regression: the hub interaction log always carries text as sales_framework.

``process_vlm_stream`` logged ``prompt_modifiers["sales_framework"]``
verbatim, but that value comes from the hand-editable
``config/prompt_modifiers.json`` (decoded JSON), so it can be a dict,
list, number, bool, or null. The hub's ``InteractionCreate`` declares
``sales_framework: str``, so those payloads fail validation (422) and
the whole interaction log is silently dropped -- the pitch is spoken
but never reaches the CRM feed, even though ``construct_system_prompt``
already coerces the same value safely for the prompt itself. Only a
non-empty string may name the framework in the log; anything else
logs as ``"Unknown"``. Valid frameworks pass through exactly.
"""
import asyncio
import json

import src.llm_client as llm_client
from src.llm_client import process_vlm_stream


class _FakeHttpClient:
    posts = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None):
        _FakeHttpClient.posts.append((url, json))
        return None


async def _logged_body(monkeypatch, prompt_modifiers):
    async def fake_load_configs():
        return (
            {"store_name": "Apex Tech Boutique", "items": [], "promotions": []},
            prompt_modifiers,
        )

    monkeypatch.setattr(llm_client, "load_configs", fake_load_configs)
    monkeypatch.setattr(llm_client, "get_system_config", lambda: ("", "True"))
    monkeypatch.setattr(llm_client.httpx, "AsyncClient", _FakeHttpClient)
    _FakeHttpClient.posts = []

    packet = {"id": 1, "attributes": ["athletic runner"], "dwell_time_s": 1.0}
    response = await process_vlm_stream(json.dumps(packet), None)
    await asyncio.sleep(0.2)  # Let the background hub-log task post.

    assert response  # The deterministic fallback pitch still ran.
    assert _FakeHttpClient.posts
    url, body = _FakeHttpClient.posts[-1]
    assert url.endswith("/api/log_interaction")
    return body


async def test_container_framework_logs_as_unknown(monkeypatch):
    body = await _logged_body(
        monkeypatch, {"sales_framework": {"role": "x"}, "tactics_enforced": [], "constraints": []}
    )
    assert body["sales_framework"] == "Unknown"
    assert isinstance(body["sales_framework"], str)


async def test_numeric_and_blank_framework_log_as_unknown(monkeypatch):
    body = await _logged_body(
        monkeypatch, {"sales_framework": 42, "tactics_enforced": [], "constraints": []}
    )
    assert body["sales_framework"] == "Unknown"

    body = await _logged_body(
        monkeypatch, {"sales_framework": "   ", "tactics_enforced": [], "constraints": []}
    )
    assert body["sales_framework"] == "Unknown"


async def test_valid_framework_logs_verbatim(monkeypatch):
    body = await _logged_body(
        monkeypatch,
        {"sales_framework": "Challenger Sales Framework", "tactics_enforced": [], "constraints": []},
    )
    assert body["sales_framework"] == "Challenger Sales Framework"
    assert body["response"]
    assert body["attributes"] == "athletic runner"
