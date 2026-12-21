"""Regression: a non-string prompt override must not replace the prompt.

Detection packets arrive as decoded JSON, so ``system_prompt_override``
can be a dict, list, number, or bool where the hub form sends text.
``generate_sales_response`` did ``str(value or "")``, which stringified
those containers and silently replaced the whole system prompt with
their repr instead of keeping the constructed prompt. Only a string
may override, mirroring the string-only ``proximity`` coercion in
``format_multimodal_user_content``.
"""
from unittest.mock import AsyncMock

import src.llm_client as llm_client
from src.llm_client import _prompt_override, generate_sales_response


def test_prompt_override_accepts_only_strings():
    assert _prompt_override("  Be concise.  ") == "Be concise."
    assert _prompt_override("") == ""
    assert _prompt_override("   ") == ""


def test_prompt_override_rejects_non_strings():
    assert _prompt_override(None) == ""
    assert _prompt_override(True) == ""
    assert _prompt_override(123) == ""
    assert _prompt_override(1.5) == ""
    assert _prompt_override({"role": "x"}) == ""
    assert _prompt_override(["Be concise."]) == ""


def _fake_api(monkeypatch):
    mock_client = AsyncMock()
    mock_completion = AsyncMock()
    mock_choice = AsyncMock()
    mock_choice.message.content = "API pitch."
    mock_completion.choices = [mock_choice]
    mock_client.chat.completions.create.return_value = mock_completion
    monkeypatch.setattr(llm_client, "get_system_config", lambda: ("sk-test", "True"))
    monkeypatch.setattr(llm_client, "AsyncOpenAI", lambda api_key: mock_client)
    return mock_client


async def test_non_string_override_keeps_constructed_prompt(monkeypatch):
    mock_client = _fake_api(monkeypatch)
    pitch = await generate_sales_response(
        "Constructed prompt.",
        {"attributes": [], "system_prompt_override": {"role": "x"}},
    )
    assert pitch == "API pitch."
    kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert kwargs["messages"][0] == {"role": "system", "content": "Constructed prompt."}


async def test_string_override_still_replaces_prompt(monkeypatch):
    mock_client = _fake_api(monkeypatch)
    pitch = await generate_sales_response(
        "Constructed prompt.",
        {"attributes": [], "system_prompt_override": "  Override prompt.  "},
    )
    assert pitch == "API pitch."
    kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert kwargs["messages"][0] == {"role": "system", "content": "Override prompt."}
