"""Regression: a malformed crop must not kill vision attribute extraction.

``extract_visual_attributes`` checked ``crop_img.size`` before its
``try`` block, so a crop without a usable ``.size`` (no attribute, a
raising property, or a non-scalar size) raised out of the function.
Both vision loops call it per detection with no surrounding guard, so
that ended person tracking for the node. Malformed crops must degrade
to the same default attributes as an empty crop.

``src/vision.py`` imports cv2/YOLO, so the pure helper is loaded by
extracting its AST node instead of importing the module.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VISION_SOURCE = (ROOT / "src" / "vision.py").read_text(encoding="utf-8")
DEFAULT = ["casual attire", "customer"]


class _Logger:
    def info(self, message):
        pass


def _load(name):
    tree = ast.parse(VISION_SOURCE)
    node = next(
        (item for item in tree.body
         if isinstance(item, ast.FunctionDef) and item.name == name),
        None,
    )
    assert node is not None, f"{name} missing from src/vision.py"
    namespace = {"logger": _Logger(), "cv2": object(), "np": object(), "List": list}
    node.returns = None
    for arg in node.args.args:
        arg.annotation = None
    exec(compile(ast.Module(body=[node], type_ignores=[]), "vision_helper", "exec"), namespace)
    return namespace[name]


class _ExplodingSize:
    @property
    def size(self):
        raise RuntimeError("tensor exploded")


class _EmptyCrop:
    size = 0


def test_none_and_empty_crops_keep_default():
    extract = _load("extract_visual_attributes")
    assert extract(None) == DEFAULT
    assert extract(_EmptyCrop()) == DEFAULT


def test_crop_without_size_degrades_to_default():
    extract = _load("extract_visual_attributes")
    assert extract(object()) == DEFAULT
    assert extract(42) == DEFAULT
    assert extract("not a frame") == DEFAULT


def test_crop_with_exploding_size_degrades_to_default():
    extract = _load("extract_visual_attributes")
    assert extract(_ExplodingSize()) == DEFAULT


def test_size_check_is_inside_the_guard():
    start = VISION_SOURCE.index("def extract_visual_attributes")
    end = VISION_SOURCE.index("def is_target_dwelling", start)
    body = VISION_SOURCE[start:end]
    assert body.index("try:") < body.index("crop_img.size")
