"""Regression: a boolean/numeric mock-vision config must not kill vision.

``get_system_config`` returns the raw ``config/system_config.json``
value, so ``USE_MOCK_VISION: true`` (JSON boolean) or ``1`` reached
``start_vision_loop``, which called ``.lower()`` on it and raised
before person tracking started. ``_mock_vision_enabled`` must accept
every shape the config can hold.

``src/vision.py`` imports cv2/YOLO, so the pure helper is loaded by
extracting its AST node instead of importing the module.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VISION_SOURCE = (ROOT / "src" / "vision.py").read_text(encoding="utf-8")


def _load(name):
    tree = ast.parse(VISION_SOURCE)
    node = next(
        (item for item in tree.body
         if isinstance(item, ast.FunctionDef) and item.name == name),
        None,
    )
    assert node is not None, f"{name} missing from src/vision.py"
    node.returns = None
    for arg in node.args.args:
        arg.annotation = None
    namespace = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "vision_helper", "exec"), namespace)
    return namespace[name]


def test_mock_flag_accepts_json_booleans():
    enabled = _load("_mock_vision_enabled")
    assert enabled(True) is True
    assert enabled(False) is False


def test_mock_flag_accepts_strings():
    enabled = _load("_mock_vision_enabled")
    assert enabled("True") is True
    assert enabled(" true ") is True
    assert enabled("1") is True
    assert enabled("yes") is True
    assert enabled("False") is False
    assert enabled("0") is False
    assert enabled("") is False


def test_mock_flag_accepts_numbers_and_rejects_junk():
    enabled = _load("_mock_vision_enabled")
    assert enabled(1) is True
    assert enabled(0) is False
    assert enabled(0.0) is False
    assert enabled(None) is False
    assert enabled(["True"]) is False
    assert enabled({"value": True}) is False


def test_loop_uses_coerced_flag():
    assert "_mock_vision_enabled(use_mock_vision_value)" in VISION_SOURCE
    assert "use_mock_vision_str.lower()" not in VISION_SOURCE
