"""Regression: a malformed frame must not kill the vision loop.

The real-camera loop read ``frame.shape[:2]`` and sliced
``frame[y1:y2, x1:x2]`` directly. A capture returning success with a
frame lacking a usable shape (or not two-dimensionally indexable)
raised out of ``start_vision_loop`` and ended person tracking for the
node, even though every neighbouring step (capture, tracker result,
box, id, encode, attributes, proximity) already degrades. The height
must fall back to 480 and a bad crop to ``None`` (which
``extract_visual_attributes`` turns into default attributes).

``src/vision.py`` imports cv2/YOLO, so the pure helpers are loaded by
extracting their AST nodes instead of importing the module.
"""
import ast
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
    namespace = {"logger": _Logger()}
    node.returns = None
    for arg in node.args.args:
        arg.annotation = None
    for arg in node.args.kwonlyargs:
        arg.annotation = None
    exec(compile(ast.Module(body=[node], type_ignores=[]), "vision_helper", "exec"), namespace)
    return namespace[name]


class _Frame:
    def __init__(self, shape=(480, 640, 3)):
        self.shape = shape

    def __getitem__(self, key):
        return ("crop", key)


class _ExplodingShape:
    @property
    def shape(self):
        raise ValueError("shape unavailable")


class _ExplodingFrame:
    shape = (480, 640, 3)

    def __getitem__(self, key):
        raise IndexError("too many indices")


def test_frame_height_reads_valid_shape():
    height = _load("_frame_height")
    assert height(_Frame()) == 480
    assert height(_Frame(shape=(720, 1280, 3))) == 720


def test_frame_height_degrades_for_malformed_frames():
    height = _load("_frame_height")
    assert height(None) == 480
    assert height(object()) == 480
    assert height(_ExplodingShape()) == 480
    assert height(_Frame(shape=(0, 640, 3))) == 480
    assert height(_Frame(shape=("x", 640, 3))) == 480


def test_crop_frame_passes_valid_slice_through():
    crop = _load("_crop_frame")
    result = crop(_Frame(), 100, 80, 260, 420)
    assert result[0] == "crop"
    rows, cols = result[1]
    assert (rows.start, rows.stop) == (80, 420)
    assert (cols.start, cols.stop) == (100, 260)


def test_crop_frame_degrades_for_malformed_frames():
    crop = _load("_crop_frame")
    assert crop(None, 0, 0, 10, 10) is None
    assert crop(42, 0, 0, 10, 10) is None
    assert crop(_ExplodingFrame(), 0, 0, 10, 10) is None


def test_loop_uses_guarded_frame_helpers():
    assert "_frame_height(frame)" in VISION_SOURCE
    assert "_crop_frame(frame, x1, y1, x2, y2)" in VISION_SOURCE
    loop_tail = VISION_SOURCE.split("while cap.isOpened():", 1)[1]
    assert "frame.shape" not in loop_tail
    assert "frame[y1:y2" not in loop_tail
