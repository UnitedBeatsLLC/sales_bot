"""Regression: hub settings save must normalize the camera index.

``update_system_config`` stored ``str(camera_index)`` verbatim, so a
blank, junk, or negative form value poisoned both the ``CAMERA_INDEX``
env var and ``config/system_config.json``; ``_camera_index()`` then
silently fell back to ``"0"`` on read-back instead of preserving the
configured camera. The save path must route through the read-side
``_camera_index_text`` validator, mirroring the webhook timeout choke
point: a usable value is stored normalized, an unusable or omitted
value preserves the current camera index.

The endpoint is called directly with ``get_config_path`` pointed at a
tmp file, so no live database, server, or real config file is needed.
"""
import json
import os

import hub.main as hub_main
from hub.main import _camera_index_text, update_system_config


def test_camera_index_text_accepts_usable_values():
    assert _camera_index_text(2) == "2"
    assert _camera_index_text(" 3 ") == "3"
    assert _camera_index_text(2.0) == "2"
    assert _camera_index_text("07") == "7"


def test_camera_index_text_rejects_unusable_values():
    for junk in (True, False, None, [1], {"i": 1}, "", "abc", "-1", "1.5"):
        assert _camera_index_text(junk) is None
    assert _camera_index_text(float("nan")) is None
    assert _camera_index_text(float("inf")) is None


def _save(monkeypatch, tmp_path, current="4"):
    config_file = tmp_path / "system_config.json"
    monkeypatch.setattr(hub_main, "get_config_path", lambda _name: str(config_file))
    monkeypatch.setenv("CAMERA_INDEX", current)
    monkeypatch.setenv("OPENAI_API_KEY", "before")
    monkeypatch.setenv("USE_MOCK_VISION", "True")
    return config_file


async def test_settings_save_normalizes_valid_camera_index(monkeypatch, tmp_path):
    config_file = _save(monkeypatch, tmp_path)

    response = await update_system_config(
        request=None, openai_api_key="key", use_mock_vision="True",
        camera_index=" 7 ", db=None, username="admin",
    )

    assert response.status_code == 303
    saved = json.loads(config_file.read_text())
    assert saved["CAMERA_INDEX"] == "7"


async def test_settings_save_junk_camera_index_preserves_current(monkeypatch, tmp_path):
    config_file = _save(monkeypatch, tmp_path)

    await update_system_config(
        request=None, openai_api_key="key", use_mock_vision="True",
        camera_index="abc", db=None, username="admin",
    )

    saved = json.loads(config_file.read_text())
    assert saved["CAMERA_INDEX"] == "4"
    assert os.environ["CAMERA_INDEX"] == "4"


async def test_settings_save_blank_and_omitted_camera_preserve_current(monkeypatch, tmp_path):
    for submitted in ("", None):
        config_file = _save(monkeypatch, tmp_path)

        await update_system_config(
            request=None, openai_api_key="key", use_mock_vision="True",
            camera_index=submitted, db=None, username="admin",
        )

        saved = json.loads(config_file.read_text())
        assert saved["CAMERA_INDEX"] == "4"
