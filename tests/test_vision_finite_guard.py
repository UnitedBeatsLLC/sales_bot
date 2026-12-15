"""Regression: non-finite tracker coordinates must not kill vision.

A tensor-backed box can carry NaN or infinite coordinates. ``float()``
accepts them, so ``_box_coords`` used to pass them through; the loop then
raised at ``int(c)`` for the crop slice (ValueError for NaN, OverflowError
for infinity) and ended person tracking, and ``calculate_proximity``
returned a NaN distance that would be published in the detection packet.
Non-finite coordinates must degrade like any other malformed box.
"""
import ast
import math
from pathlib import Path

from src.vision import calculate_proximity

ROOT = Path(__file__).resolve().parents[1]
VISION_SOURCE = (ROOT / "src" / "vision.py").read_text(encoding="utf-8")


class _Logger:
    def info(self, message):
        pass


def _load_box_coords():
    tree = ast.parse(VISION_SOURCE)
    node = next(
        item for item in tree.body
        if isinstance(item, ast.FunctionDef) and item.name == "_box_coords"
    )
    node.returns = None
    for arg in node.args.args:
        arg.annotation = None
    namespace = {"logger": _Logger(), "Optional": object, "List": list, "math": math}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "vision_helper", "exec"), namespace)
    return namespace["_box_coords"]


class _Box:
    def __init__(self, xyxy):
        self.xyxy = xyxy


def test_box_coords_rejects_non_finite_values():
    coords = _load_box_coords()
    assert coords(_Box([0.0, float("nan"), 10.0, 20.0])) is None
    assert coords(_Box([0.0, 0.0, float("inf"), 20.0])) is None
    assert coords(_Box([0.0, 0.0, 10.0, float("-inf")])) is None


def test_box_coords_still_accepts_finite_values():
    coords = _load_box_coords()
    assert coords(_Box([100, 80, 260, 420])) == [100.0, 80.0, 260.0, 420.0]


def test_proximity_degrades_to_far_on_non_finite_values():
    assert calculate_proximity([0, float("nan"), 10, 400], frame_height=480) == (2.5, "far")
    assert calculate_proximity([0, 50, 10, float("inf")], frame_height=480) == (2.5, "far")
    assert calculate_proximity([100, 50, 250, 400], frame_height=float("nan")) == (2.5, "far")
    assert calculate_proximity([100, 50, 250, 400], frame_height=float("inf")) == (2.5, "far")


def test_loop_crop_conversion_cannot_receive_non_finite_coords():
    assert "math.isfinite" in VISION_SOURCE
