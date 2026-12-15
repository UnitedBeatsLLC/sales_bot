"""Regression: one malformed detection must not kill vision tracking.

The real-camera loop read each tracked id with a bare
``int(obj_id_tensor.item())`` and each box with
``box.xyxy[0].tolist()`` (or a fabricated fallback box), so a plain-int
id, a list-shaped box, or a short/non-numeric box raised out of
``start_vision_loop`` and ended person tracking for the node.
Malformed detections must be skipped; valid ones pass through.

``src/vision.py`` imports cv2/YOLO, so the pure helpers are loaded by
extracting their AST nodes instead of importing the module.
"""
import ast
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VISION_SOURCE = (ROOT / "src" / "vision.py").read_text(encoding="utf-8")


class _Logger:
    def __init__(self):
        self.messages = []

    def info(self, message):
        self.messages.append(message)


def _load(name):
    tree = ast.parse(VISION_SOURCE)
    node = next(
        (item for item in tree.body
         if isinstance(item, ast.FunctionDef) and item.name == name),
        None,
    )
    assert node is not None, f"{name} missing from src/vision.py"
    namespace = {"logger": _Logger(), "Optional": object, "List": list, "math": math}
    # Annotations are irrelevant at runtime here; strip them for exec.
    node.returns = None
    for arg in node.args.args:
        arg.annotation = None
    exec(compile(ast.Module(body=[node], type_ignores=[]), "vision_helper", "exec"), namespace)
    return namespace[name]


class _TensorLike:
    def __init__(self, value):
        self._value = value

    def item(self):
        return self._value


class _Box:
    def __init__(self, xyxy):
        self.xyxy = xyxy


class _ArrayLike:
    def __init__(self, rows):
        self._rows = rows

    def tolist(self):
        return self._rows


def test_track_id_accepts_tensor_and_plain_ids():
    track_id = _load("_track_id_value")
    assert track_id(_TensorLike(7)) == 7
    assert track_id(3) == 3
    assert track_id(4.0) == 4


def test_track_id_rejects_unusable_ids():
    track_id = _load("_track_id_value")
    assert track_id(_TensorLike("x")) is None
    assert track_id(None) is None
    assert track_id("3") is None
    assert track_id(True) is None
    assert track_id(object()) is None


def test_box_coords_accepts_nested_and_flat_boxes():
    coords = _load("_box_coords")
    assert coords(_Box(_ArrayLike([[100, 80, 260, 420]]))) == [100.0, 80.0, 260.0, 420.0]
    assert coords(_Box([100, 80, 260, 420])) == [100.0, 80.0, 260.0, 420.0]
    assert coords([100, 80, 260, 420]) == [100.0, 80.0, 260.0, 420.0]


def test_box_coords_rejects_malformed_boxes():
    coords = _load("_box_coords")
    assert coords(_Box([100, 80])) is None
    assert coords(_Box(["a", "b", "c", "d"])) is None
    assert coords(None) is None
    assert coords(_Box(None)) is None


def test_loop_skips_malformed_detections():
    assert "_track_id_value(obj_id_tensor)" in VISION_SOURCE
    assert "_box_coords(box)" in VISION_SOURCE
    assert "if obj_id is None or coords is None:" in VISION_SOURCE
    assert "int(obj_id_tensor.item())" not in VISION_SOURCE
    assert "box.xyxy[0].tolist()" not in VISION_SOURCE
