"""Regression: a malformed CAMERA_INDEX must not render as the camera.

``hub/main._camera_index`` stringified any hand-edited
``config/system_config.json`` value, so JSON ``true``, a list, or junk
text rendered verbatim into the dashboard badge (``Cam (True)``), the
settings number field, and ``/api/status``. Only a non-negative integer
(int, integral float, or integer text) is a usable index; an unusable
file value falls back to the env value, and an unusable env value falls
back to ``"0"``, mirroring the existing null fallback.
"""
import json

from hub import main as hub_main


def _point_config_at(monkeypatch, path):
    monkeypatch.setattr(hub_main, "get_config_path", lambda filename: str(path))


def _write_config(tmp_path, value):
    cfg = tmp_path / "system_config.json"
    cfg.write_text(json.dumps({"CAMERA_INDEX": value}))
    return cfg


def test_camera_index_text_accepts_usable_values():
    assert hub_main._camera_index_text(2) == "2"
    assert hub_main._camera_index_text(0) == "0"
    assert hub_main._camera_index_text(2.0) == "2"
    assert hub_main._camera_index_text(" 3 ") == "3"
    assert hub_main._camera_index_text("0") == "0"


def test_camera_index_text_rejects_unusable_values():
    for junk in (True, False, None, [1], {"index": 1}, "abc", "", -1, -2.0, 1.5, float("nan"), float("inf")):
        assert hub_main._camera_index_text(junk) is None, junk


def test_bool_file_value_falls_back_to_env(monkeypatch, tmp_path):
    _point_config_at(monkeypatch, _write_config(tmp_path, True))
    monkeypatch.setenv("CAMERA_INDEX", "4")

    assert hub_main._camera_index() == "4"


def test_list_file_value_falls_back_to_env(monkeypatch, tmp_path):
    _point_config_at(monkeypatch, _write_config(tmp_path, [1]))
    monkeypatch.setenv("CAMERA_INDEX", "1")

    assert hub_main._camera_index() == "1"


def test_junk_file_value_falls_back_to_env(monkeypatch, tmp_path):
    _point_config_at(monkeypatch, _write_config(tmp_path, "front camera"))
    monkeypatch.setenv("CAMERA_INDEX", "2")

    assert hub_main._camera_index() == "2"


def test_negative_file_value_falls_back_to_env(monkeypatch, tmp_path):
    _point_config_at(monkeypatch, _write_config(tmp_path, -1))
    monkeypatch.setenv("CAMERA_INDEX", "3")

    assert hub_main._camera_index() == "3"


def test_integral_float_file_value_is_used(monkeypatch, tmp_path):
    _point_config_at(monkeypatch, _write_config(tmp_path, 2.0))
    monkeypatch.setenv("CAMERA_INDEX", "3")

    assert hub_main._camera_index() == "2"


def test_unusable_env_value_falls_back_to_zero(monkeypatch, tmp_path):
    _point_config_at(monkeypatch, tmp_path / "missing.json")
    monkeypatch.setenv("CAMERA_INDEX", "not-a-camera")

    assert hub_main._camera_index() == "0"
