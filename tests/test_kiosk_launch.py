"""Regression: the kiosk must be launched as a module, not as a file.

``src/main.py`` imports ``src.*`` (``from src.logger import ...``).
Running it as a file (``python src/main.py``) puts ``src/`` on
``sys.path`` instead of the project root, so the import dies with
``ModuleNotFoundError: No module named 'src'`` and the kiosk never
starts. ``docker-compose.yml`` already uses the working form
(``python -m src.main``); the tray app and shell launchers used the
broken file form.
"""
import pathlib
import sys
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_tray_kiosk_uses_module_form():
    source = (ROOT / "src" / "tray_app.py").read_text(encoding="utf-8")
    assert '"-m", "src.main"' in source
    assert '"src/main.py"' not in source


def test_shell_launchers_use_module_form():
    for script in ["scripts/run_kiosk.sh", "scripts/manage_servers.sh"]:
        source = (ROOT / script).read_text(encoding="utf-8")
        assert "python3 -m src.main" in source, script
        assert "python3 src/main.py" not in source, script


def test_server_manager_kiosk_command_is_module_form():
    from src.tray_app import ServerManager

    manager = ServerManager(root_dir=str(ROOT))
    fake_proc = mock.Mock()
    fake_proc.poll.return_value = 0
    with mock.patch(
        "src.tray_app.subprocess.Popen", return_value=fake_proc
    ) as popen:
        assert manager.start_kiosk() is True

    cmd = popen.call_args[0][0]
    assert cmd[0] == sys.executable
    assert cmd[1:] == ["-m", "src.main"]
    assert popen.call_args[1]["cwd"] == str(ROOT)
