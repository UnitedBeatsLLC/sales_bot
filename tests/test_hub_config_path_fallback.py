"""Regression: a missing config file must resolve inside the project.

``get_config_path`` returned ``../config/<file>`` when neither location
had the file. ``config/system_config.json`` does not exist on a fresh
checkout, so the first hub settings save wrote (or failed, when the
parent had no ``config/`` dir) outside the project instead of creating
``config/system_config.json``. The hub always runs from the project
root (``scripts/run_hub.sh``, tray ``ServerManager`` cwd), so the
create-new default must be the project ``config/`` path. Existing
files keep their current resolution.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

from hub.main import get_config_path


def test_missing_config_defaults_to_project_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()

    assert get_config_path("system_config.json") == "config/system_config.json"


def test_existing_project_config_wins(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "inventory.json").write_text("{}")

    assert get_config_path("inventory.json") == "config/inventory.json"


def test_parent_config_used_when_only_parent_exists(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "inventory.json").write_text("{}")
    workdir = tmp_path / "hub"
    workdir.mkdir()
    monkeypatch.chdir(workdir)

    assert get_config_path("inventory.json") == "../config/inventory.json"


def test_first_save_target_stays_under_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()

    target = get_config_path("system_config.json")
    with open(target, "w") as f:
        f.write("{}")

    assert (tmp_path / "config" / "system_config.json").exists()
    assert target.startswith("config/")
