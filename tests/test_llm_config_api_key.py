"""Regression: a non-string API key in system_config.json must not kill the pitch.

``get_system_config`` returned the raw JSON value, so a hand-edited
``config/system_config.json`` holding a number/bool/object as
``OPENAI_API_KEY`` made ``generate_sales_response`` call ``.strip()``
on it before its API try block. That raised out of pitch generation
instead of reaching the deterministic fallback.
"""
import json

from src.llm_client import _config_api_key, generate_sales_response, get_system_config


def _write_config(tmp_path, payload):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "system_config.json").write_text(json.dumps(payload), encoding="utf-8")


def test_config_api_key_coercion():
    assert _config_api_key("sk-live", "sk-env") == "sk-live"
    assert _config_api_key("", "sk-env") == ""
    assert _config_api_key(12345, "sk-env") == "sk-env"
    assert _config_api_key(True, "sk-env") == "sk-env"
    assert _config_api_key({"key": "sk-live"}, "sk-env") == "sk-env"
    assert _config_api_key(None, None) is None


def test_numeric_config_key_falls_back_to_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    _write_config(tmp_path, {"OPENAI_API_KEY": 12345, "USE_MOCK_VISION": "True"})
    api_key, _ = get_system_config()
    assert api_key == "sk-env"


def test_string_config_key_wins_over_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    _write_config(tmp_path, {"OPENAI_API_KEY": "sk-config"})
    api_key, _ = get_system_config()
    assert api_key == "sk-config"


def test_non_object_config_falls_back_to_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    _write_config(tmp_path, ["not", "an", "object"])
    api_key, _ = get_system_config()
    assert api_key == "sk-env"


async def test_numeric_config_key_still_gets_fallback_pitch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    _write_config(tmp_path, {"OPENAI_API_KEY": 12345})
    pitch = await generate_sales_response("You are a seller.", {"attributes": []})
    assert isinstance(pitch, str)
    assert pitch.strip()
