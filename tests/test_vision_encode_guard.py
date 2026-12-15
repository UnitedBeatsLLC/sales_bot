"""Regression: one unencodable frame must not kill vision tracking.

``start_vision_loop`` encoded each locked frame with a bare
``cv2.imencode`` + ``base64.b64encode(buffer)``. When encoding fails
(``ok`` is False, ``buffer`` is None, or ``imencode`` raises), the
exception raised out of the loop, which only reconnects on a failed
*capture*, and ended person tracking for the node. Encoding must
degrade to skipping that detection (without marking it triggered, so
the next frame retries), mirroring ``safe_capture_and_track``.

``src/vision.py`` imports cv2/YOLO at module load, so the pure helper
is exercised here by extracting its AST node, like the capture guard.
"""
import ast
import base64
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VISION_SOURCE = (ROOT / "src" / "vision.py").read_text(encoding="utf-8")


class _Logger:
    def info(self, message):
        pass


class _Cv2Stub:
    IMWRITE_JPEG_QUALITY = 1

    def __init__(self, result=None, raises=False):
        self._result = result
        self._raises = raises

    def imencode(self, ext, frame, params):
        if self._raises:
            raise RuntimeError("encoder glitch")
        return self._result


def _load_encoder(cv2_stub):
    tree = ast.parse(VISION_SOURCE)
    node = next(
        (item for item in tree.body
         if isinstance(item, ast.FunctionDef) and item.name == "_encode_frame_b64"),
        None,
    )
    assert node is not None, "_encode_frame_b64 helper is missing"
    namespace = {"logger": _Logger(), "cv2": cv2_stub, "base64": base64}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "vision_helper", "exec"), namespace)
    return namespace["_encode_frame_b64"]


def test_valid_frame_encodes_to_base64():
    encode = _load_encoder(_Cv2Stub(result=(True, b"\xff\xd8jpeg-bytes")))
    assert encode(object()) == base64.b64encode(b"\xff\xd8jpeg-bytes").decode("utf-8")


def test_failed_encode_returns_none():
    assert _load_encoder(_Cv2Stub(result=(False, b"partial")))(object()) is None
    assert _load_encoder(_Cv2Stub(result=(True, None)))(object()) is None


def test_raising_encode_returns_none():
    assert _load_encoder(_Cv2Stub(raises=True))(object()) is None


def test_both_loops_route_through_guarded_encode():
    assert VISION_SOURCE.count("_encode_frame_b64(") >= 3  # helper + both loops
    assert "cv2.imencode(\".jpg\", dummy_frame" not in VISION_SOURCE
    assert "cv2.imencode(\".jpg\", frame" not in VISION_SOURCE
    # A skipped encode must not mark the target triggered.
    assert "if encoded_frame is None:" in VISION_SOURCE
