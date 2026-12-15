"""Regression: a malformed tracker result must not kill the vision loop.

The real-camera loop truth-tested ``results[0].boxes`` directly.
Tensor-backed boxes can raise on that test (and on ``len``/iteration),
so one bad frame raised out of ``start_vision_loop`` and ended person
tracking for the node. ``_detection_pairs`` must degrade every malformed
shape to no detections for that frame and pass valid pairs through.

``src/vision.py`` imports cv2/YOLO, so the pure helper is loaded by
extracting its AST node instead of importing the module.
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
    namespace = {
        "logger": _Logger(),
        "Optional": object, "List": list, "Tuple": tuple,
        "Any": object, "Dict": dict,
    }
    node.returns = None
    for arg in node.args.args:
        arg.annotation = None
    exec(compile(ast.Module(body=[node], type_ignores=[]), "vision_helper", "exec"), namespace)
    return namespace[name]


class _Ids:
    def __init__(self, values):
        self._values = values

    def tolist(self):
        return list(self._values)


class _Boxes:
    def __init__(self, boxes, ids):
        self._boxes = boxes
        self.id = ids

    def __iter__(self):
        return iter(self._boxes)


class _Result:
    def __init__(self, boxes):
        self.boxes = boxes


class _ExplodingBoxes:
    id = [1]

    def __bool__(self):
        raise ValueError("truth value is ambiguous")

    def __iter__(self):
        raise ValueError("truth value is ambiguous")


def test_detection_pairs_passes_valid_pairs_through():
    pairs = _load("_detection_pairs")
    box_a, box_b = object(), object()
    result = [_Result(_Boxes([box_a, box_b], _Ids([7, 8])))]
    assert pairs(result) == [(box_a, 7), (box_b, 8)]


def test_detection_pairs_accepts_plain_list_ids():
    pairs = _load("_detection_pairs")
    box = object()
    assert pairs([_Result(_Boxes([box], [3]))]) == [(box, 3)]


def test_detection_pairs_rejects_malformed_results():
    pairs = _load("_detection_pairs")
    assert pairs(None) == []
    assert pairs([]) == []
    assert pairs([_Result(None)]) == []
    assert pairs([_Result(_Boxes([], None))]) == []
    assert pairs([object()]) == []


def test_detection_pairs_survives_exploding_boxes():
    pairs = _load("_detection_pairs")
    assert pairs([_Result(_ExplodingBoxes())]) == []


def test_loop_uses_guarded_pairs():
    assert "_detection_pairs(results)" in VISION_SOURCE
    loop_tail = VISION_SOURCE.split("while cap.isOpened():", 1)[1]
    assert "results[0].boxes" not in loop_tail
    assert "_track_id_value(obj_id_tensor)" in loop_tail
