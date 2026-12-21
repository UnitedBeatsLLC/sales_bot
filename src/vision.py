"""
Project Sirens - Core Vision Processing & Feature Extractor
Processes camera feed using YOLO tracking, calculates customer proximity from bounding boxes,
tracks dwell time (>1.5s lock threshold), extracts visual attribute heuristics (dominant colors),
and packages structured metadata alongside compressed context frames for the Frontier VLM.
"""

import asyncio
import base64
import json
import math
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
import redis.asyncio as redis

try:
    from ultralytics import YOLO
except ImportError:
    YOLO = None

try:
    from llm_client import get_system_config
except ImportError:
    from src.llm_client import get_system_config

try:
    from src.logger import get_logger
except ImportError:
    from logger import get_logger

logger = get_logger(__name__)

_vision_model = None


class MockYOLO:
    """Mock YOLO detector for environments without physical edge TPU or camera hardware."""

    def __init__(self, model_name: str = "yolo11n.pt"):
        self.model_name = model_name

    def track(self, frame: Any, persist: bool = True):
        class MockResult:
            def __init__(self):
                self.boxes = type(
                    "Boxes",
                    (),
                    {
                        "id": [1],
                        "xyxy": [[100, 80, 260, 420]],
                        "conf": [0.92],
                        "cls": [0],
                    },
                )

        return [MockResult()]


def load_vision_model(
    model_path: str = "yolo11n_edgetpu.tflite",
    pytorch_fallback: str = "yolo11n.pt",
) -> Tuple[Any, str]:
    """
    Loads edge vision models preferentially optimized for Coral Edge TPU (TFLite)
    to achieve 30+ FPS and prevent thermal throttling on Raspberry Pi 5.

    Falls back to standard PyTorch format or MockYOLO if model files or drivers are absent.
    Returns a tuple of (model_instance, model_type_string).
    """
    if os.path.exists(model_path) and YOLO is not None:
        try:
            print(f"Loading Coral Edge TPU optimized model: {model_path}")
            model = YOLO(model_path)
            return model, "coral_edgetpu"
        except Exception as e:
            print(f"Warning: Failed to initialize Coral Edge TPU model: {e}")

    if os.path.exists(pytorch_fallback) and YOLO is not None:
        try:
            print(f"Loading standard PyTorch model: {pytorch_fallback}")
            model = YOLO(pytorch_fallback)
            return model, "pytorch"
        except Exception as e:
            print(f"Warning: Failed to initialize PyTorch model: {e}")

    print("Falling back to MockYOLO tracker.")
    return MockYOLO(model_name=pytorch_fallback), "mock"


def capture_and_track(cap, process_frame=True):
    """Read one frame and, when requested, run tracking on it."""
    success, frame = cap.read()
    if not success or frame is None:
        return (False, None, None)
    results = None
    if process_frame and _vision_model is not None:
        results = _vision_model.track(frame, persist=True)
    return (True, frame, results)


def safe_capture_and_track(cap, process_frame=True):
    """Guarded capture: any glitch or malformed result is a failed read."""
    try:
        result = capture_and_track(cap, process_frame=process_frame)
    except Exception as exc:
        logger.info(f"Vision: capture/track failed ({exc}); treating as failed read.")
        return (False, None, None)
    if not isinstance(result, tuple) or len(result) != 3:
        logger.info("Vision: capture returned a malformed result; treating as failed read.")
        return (False, None, None)
    return result


def _track_id_value(raw_id) -> Optional[int]:
    """Tracked id as int, or None when the tracker id is unusable."""
    try:
        value = raw_id.item() if hasattr(raw_id, "item") else raw_id
    except Exception:
        return None
    if isinstance(value, bool) or value is None or isinstance(value, (str, bytes)):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _box_coords(box) -> Optional[List[float]]:
    """Box xyxy as four floats, or None when the box is malformed."""
    try:
        xyxy = box.xyxy if hasattr(box, "xyxy") else box
        if hasattr(xyxy, "tolist"):
            xyxy = xyxy.tolist()
        if (
            isinstance(xyxy, (list, tuple))
            and len(xyxy) == 1
            and isinstance(xyxy[0], (list, tuple))
        ):
            xyxy = xyxy[0]
        if not isinstance(xyxy, (list, tuple)) or len(xyxy) < 4:
            return None
        coords = [float(v) for v in xyxy[:4]]
        if not all(math.isfinite(v) for v in coords):
            return None
        return coords
    except Exception as exc:
        logger.info(f"Vision: malformed detection box ({exc}); skipping detection.")
        return None


def _detection_pairs(results) -> List[Tuple[Any, Any]]:
    """(box, raw tracked id) pairs from a tracker result, or [] when malformed.

    The real-camera loop used to truth-test ``results[0].boxes`` directly;
    tensor-backed boxes can raise on that test, which killed the loop.
    Any malformed result shape degrades to no detections for this frame.
    """
    try:
        if not results or len(results) == 0:
            return []
        boxes = getattr(results[0], "boxes", None)
        if boxes is None:
            return []
        raw_ids = getattr(boxes, "id", None)
        if raw_ids is None:
            return []
        if hasattr(raw_ids, "tolist"):
            raw_ids = raw_ids.tolist()
        box_list = list(boxes)
        id_list = list(raw_ids)
    except Exception as exc:
        logger.info(f"Vision: malformed tracker result ({exc}); skipping frame.")
        return []
    return list(zip(box_list, id_list))


def _frame_height(frame, default: int = 480) -> int:
    """Frame height for proximity, or default when the frame is malformed.

    The real-camera loop read ``frame.shape[:2]`` directly; a capture
    that returns a truthy success flag with a frame lacking a usable
    shape (driver glitch, malformed fake) raised out of
    ``start_vision_loop`` and ended person tracking for the node.
    """
    try:
        height = int(frame.shape[0])
    except Exception as exc:
        logger.info(f"Vision: malformed frame shape ({exc}); using default height.")
        return default
    return height if height > 0 else default


def _crop_frame(frame, x1: int, y1: int, x2: int, y2: int):
    """Frame crop for attribute extraction, or None when it cannot be cut.

    Slicing a malformed frame (wrong dimensionality, non-indexable)
    raised out of the vision loop; ``extract_visual_attributes(None)``
    already degrades to the default attributes for that detection.
    """
    try:
        return frame[y1:y2, x1:x2]
    except Exception as exc:
        logger.info(f"Vision: malformed frame crop ({exc}); using default attributes.")
        return None


def _encode_frame_b64(frame) -> str | None:
    """Base64 JPEG for a frame, or None when encoding fails.

    A single unencodable frame must skip that detection, not raise out
    of the vision loop and end person tracking for the node.
    """
    try:
        ok, buffer = cv2.imencode(
            ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 50]
        )
    except Exception as exc:
        logger.info(f"Vision: frame encode failed ({exc}); skipping detection.")
        return None
    if not ok or buffer is None:
        logger.info("Vision: frame encode returned no data; skipping detection.")
        return None
    try:
        return base64.b64encode(buffer).decode("utf-8")
    except Exception as exc:
        logger.info(f"Vision: frame base64 failed ({exc}); skipping detection.")
        return None


async def _publish_detection(redis_client, packet) -> bool:
    """Publish one detection packet; True only when Redis accepted it.

    Both vision loops published with a bare ``await r.publish``, so a
    transient Redis failure raised out of ``start_vision_loop`` and
    ended person tracking for the node (the orchestrator logs the
    failure but does not restart the service). A failed publish is
    logged and reported as False so the caller leaves the target
    untriggered and retries on the next frame/iteration, mirroring
    the per-message guards in analytics/audio/LLM. Cancellation
    still propagates.
    """
    try:
        await redis_client.publish("CUSTOMER_DETECTED", json.dumps(packet))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.info(f"Vision: detection publish failed ({exc}); will retry.")
        return False
    return True


def _mock_vision_enabled(value) -> bool:
    """Mock-vision flag as a bool for string, boolean, or numeric values.

    ``get_system_config`` returns the env string or the raw
    ``config/system_config.json`` value, so a hand-edited config can hold
    JSON ``true``/``false`` or ``1``/``0`` where the vision loop expected
    a string. Calling ``.lower()`` on those raised before tracking
    started and killed ``start_vision_loop`` for the node.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    if isinstance(value, (int, float)):
        return value != 0
    return False


def calculate_proximity(bbox: List[float], frame_height: int = 480) -> Tuple[float, str]:
    """
    Calculates estimated customer distance (meters) based on bounding box height relative
    to frame height. An average human height (~1.7m) filling 70% of frame corresponds to ~1.2m distance.
    Returns estimated distance in meters and proximity descriptor string.
    A malformed box or frame height degrades to the far fallback instead
    of raising into the vision loop.
    """
    try:
        if len(bbox) < 4:
            return 2.5, "far"
        y1, y2 = float(bbox[1]), float(bbox[3])
        frame_h = float(frame_height)
        if not (math.isfinite(y1) and math.isfinite(y2) and math.isfinite(frame_h)):
            return 2.5, "far"
    except (TypeError, ValueError, OverflowError, IndexError):
        return 2.5, "far"

    box_height = max(1.0, y2 - y1)
    ratio = box_height / max(1.0, frame_h)

    # Inverse proportional distance model calibrated for in-store focal distance
    if ratio >= 0.65:
        distance = round(max(0.8, 1.2 * (0.7 / ratio)), 2)
        desc = f"{distance}m (close)"
    elif ratio >= 0.35:
        distance = round(1.2 * (0.7 / ratio), 2)
        desc = f"{distance}m (mid-range)"
    else:
        distance = round(1.2 * (0.7 / ratio), 2)
        desc = f"{distance}m (far)"

    return distance, desc


def extract_visual_attributes(crop_img: np.ndarray) -> List[str]:
    """
    Analyzes cropped target frame to extract dominant color heuristics and apparel traits
    without violating privacy directives.
    """
    try:
        # The size check itself can raise on a malformed crop (no
        # ``.size``, a raising property, a non-scalar size); it must be
        # inside the guard or it escapes and kills the vision loop.
        if crop_img is None or crop_img.size == 0:
            return ["casual attire", "customer"]

        # Resize crop for rapid analysis
        small = cv2.resize(crop_img, (64, 64))
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)

        # Separate upper torso (top 60% of crop) to identify shirt/coat colors
        h_crop, w_crop = small.shape[:2]
        torso = hsv[: int(h_crop * 0.6), :]

        mean_h = np.mean(torso[:, :, 0])
        mean_s = np.mean(torso[:, :, 1])
        mean_v = np.mean(torso[:, :, 2])

        attributes = []
        if mean_v < 60:
            attributes.append("dark jacket or coat")
        elif mean_s < 45 and mean_v > 180:
            attributes.append("light colored apparel")
        elif 95 <= mean_h <= 135 and mean_s > 50:
            attributes.append("navy blue or blue jacket")
        elif (mean_h <= 10 or mean_h >= 170) and mean_s > 60:
            attributes.append("red or warm-toned outerwear")
        elif 35 <= mean_h <= 85 and mean_s > 50:
            attributes.append("green outerwear")
        else:
            attributes.append("stylish casual attire")

        attributes.append("approaching customer")
        return attributes
    except Exception:
        return ["casual attire", "customer"]


def is_target_dwelling(
    first_seen: float,
    current_time: float,
    threshold_seconds: float = 1.5,
) -> bool:
    """Checks if target has dwelled within proximity threshold for longer than the required duration."""
    return (current_time - first_seen) >= threshold_seconds


async def start_vision_loop(redis_url: str):
    """
    Main vision execution loop: tracks objects, applies 1.5s dwell lock,
    extracts features, packages metadata with base64 JPEG, and publishes to Redis.
    """
    r = redis.from_url(redis_url)
    print("Vision system initializing hardware bindings...")

    _, use_mock_vision_value = get_system_config()
    use_mock_vision = _mock_vision_enabled(use_mock_vision_value)

    global _vision_model
    model, model_type = load_vision_model()
    _vision_model = model
    if model_type == "mock":
        use_mock_vision = True

    print(f"Vision system started using engine: {model_type} (mock_mode={use_mock_vision})")

    tracked_objects: Dict[int, Dict[str, Any]] = {}
    last_cleanup_time = time.time()

    if use_mock_vision:
        # Mock vision loop simulating customer approach and dwell
        for i in range(10):
            await asyncio.sleep(1)
            current_time = time.time()

            # Privacy Directive: Delete bounding box memory buffers every 60 seconds
            if current_time - last_cleanup_time > 60:
                tracked_objects.clear()
                last_cleanup_time = current_time
                print("Vision: Cleared bounding box memory buffers (Privacy Directive).")

            obj_id = 1
            mock_bbox = [100, 80, 260, 420]
            dist, prox_desc = calculate_proximity(mock_bbox, frame_height=480)

            if obj_id not in tracked_objects:
                tracked_objects[obj_id] = {"first_seen": current_time, "triggered": False}

            dwell_duration = round(current_time - tracked_objects[obj_id]["first_seen"], 2)
            if is_target_dwelling(tracked_objects[obj_id]["first_seen"], current_time, 1.5):
                if not tracked_objects[obj_id].get("triggered", False):
                    dummy_frame = np.zeros((480, 640, 3), dtype=np.uint8)
                    # Draw a mock blue rectangle simulating jacket
                    cv2.rectangle(dummy_frame, (100, 80), (260, 420), (180, 50, 20), -1)

                    crop = dummy_frame[80:420, 100:260]
                    attrs = extract_visual_attributes(crop)
                    # Include standard keywords for sales prompts
                    if "navy blue or blue jacket" in attrs:
                        attrs.extend(["windbreaker", "holding coffee"])

                    encoded_frame = _encode_frame_b64(dummy_frame)
                    if encoded_frame is None:
                        continue

                    metadata_packet = {
                        "id": obj_id,
                        "proximity": prox_desc,
                        "distance_m": dist,
                        "dwell_time_s": dwell_duration,
                        "attributes": attrs,
                        "frame_data": encoded_frame,
                    }

                    print(f"Vision: Target locked (ID {obj_id}, dist={dist}m). Publishing CUSTOMER_DETECTED to Redis.")
                    if await _publish_detection(r, metadata_packet):
                        tracked_objects[obj_id]["triggered"] = True
    else:
        # Real hardware vision loop using cv2.VideoCapture
        cap = cv2.VideoCapture(0)
        frame_count = 0

        while cap.isOpened():
            frame_count += 1
            process_this_frame = (frame_count % 2 == 1)
            success, frame, results = await asyncio.to_thread(safe_capture_and_track, cap, process_this_frame)
            if not success:
                cap.release()
                await asyncio.sleep(1)
                cap = cv2.VideoCapture(0)
                continue

            await asyncio.sleep(0.01)
            current_time = time.time()

            # Privacy Directive: Delete bounding box memory buffers every 60 seconds
            if current_time - last_cleanup_time > 60:
                tracked_objects.clear()
                last_cleanup_time = current_time
                print("Vision: Cleared bounding box memory buffers (Privacy Directive).")

            pairs = _detection_pairs(results)
            if pairs:
                h = _frame_height(frame)
                for box, obj_id_tensor in pairs:
                    obj_id = _track_id_value(obj_id_tensor)
                    coords = _box_coords(box)
                    if obj_id is None or coords is None:
                        continue
                    dist, prox_desc = calculate_proximity(coords, frame_height=h)

                    if obj_id not in tracked_objects:
                        tracked_objects[obj_id] = {"first_seen": current_time, "triggered": False}

                    dwell_duration = round(current_time - tracked_objects[obj_id]["first_seen"], 2)
                    # Check if customer has dwelled within frame for > 1.5s and is within close range
                    if is_target_dwelling(tracked_objects[obj_id]["first_seen"], current_time, 1.5):
                        if not tracked_objects[obj_id].get("triggered", False):
                            x1, y1, x2, y2 = [max(0, int(c)) for c in coords]
                            crop = _crop_frame(frame, x1, y1, x2, y2)
                            attrs = extract_visual_attributes(crop)

                            encoded_frame = _encode_frame_b64(frame)
                            if encoded_frame is None:
                                continue

                            metadata_packet = {
                                "id": obj_id,
                                "proximity": prox_desc,
                                "distance_m": dist,
                                "dwell_time_s": dwell_duration,
                                "attributes": attrs,
                                "frame_data": encoded_frame,
                            }

                            print(f"Vision: Detected live customer ID {obj_id} (prox={prox_desc}). Publishing to Redis.")
                            if await _publish_detection(r, metadata_packet):
                                tracked_objects[obj_id]["triggered"] = True

        cap.release()

    await r.aclose()
    print("Vision loop ended.")
