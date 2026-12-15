"""Regression: the hub dashboard must show and keep the camera index.

``hub/templates/index.html`` renders ``{{ camera_index }}`` in the
live-mode badge and the settings form, and ``/api/status`` reports it
from ``CAMERA_INDEX`` (env or ``config/system_config.json``), but
``read_root`` never put ``camera_index`` in the template context, so
the badge showed ``Cam ()`` and the field was always blank. The
settings save also rewrote ``system_config.json`` with only the API
key and mock-vision keys, silently dropping a configured camera.
"""
import json
from pathlib import Path

from hub import main as hub_main

MAIN_PY = Path(__file__).resolve().parents[1] / "hub" / "main.py"


def _point_config_at(monkeypatch, path):
    monkeypatch.setattr(hub_main, "get_config_path", lambda filename: str(path))


def test_camera_index_defaults_to_zero(monkeypatch, tmp_path):
    monkeypatch.delenv("CAMERA_INDEX", raising=False)
    _point_config_at(monkeypatch, tmp_path / "missing.json")

    assert hub_main._camera_index() == "0"


def test_camera_index_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CAMERA_INDEX", "3")
    _point_config_at(monkeypatch, tmp_path / "missing.json")

    assert hub_main._camera_index() == "3"


def test_camera_index_file_overrides_env(monkeypatch, tmp_path):
    cfg = tmp_path / "system_config.json"
    cfg.write_text(json.dumps({"CAMERA_INDEX": 2}))
    monkeypatch.setenv("CAMERA_INDEX", "3")
    _point_config_at(monkeypatch, cfg)

    assert hub_main._camera_index() == "2"


def test_camera_index_malformed_file_falls_back_to_env(monkeypatch, tmp_path):
    cfg = tmp_path / "system_config.json"
    cfg.write_text("{not json")
    monkeypatch.setenv("CAMERA_INDEX", "1")
    _point_config_at(monkeypatch, cfg)

    assert hub_main._camera_index() == "1"


def test_camera_index_null_file_value_falls_back_to_env(monkeypatch, tmp_path):
    cfg = tmp_path / "system_config.json"
    cfg.write_text(json.dumps({"CAMERA_INDEX": None}))
    monkeypatch.setenv("CAMERA_INDEX", "4")
    _point_config_at(monkeypatch, cfg)

    assert hub_main._camera_index() == "4"


def test_read_root_context_and_settings_save_carry_camera_index():
    source = MAIN_PY.read_text(encoding="utf-8")

    assert '"camera_index": _camera_index()' in source
    assert '"CAMERA_INDEX": effective_camera_index' in source
