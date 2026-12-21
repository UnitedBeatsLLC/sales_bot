"""Regression: a failed detection publish must not kill the vision loop.

Both vision loops published with a bare ``await r.publish``, so a
transient Redis failure raised out of ``start_vision_loop`` and ended
person tracking for the node (the orchestrator logs the failure but
does not restart the service). ``_publish_detection`` must report
failure as False so the caller leaves the target untriggered and
retries on the next frame/iteration, and cancellation must still
propagate.

``src/vision.py`` imports cv2/YOLO, so the pure helper is loaded by
extracting its AST node instead of importing the module.
"""
import ast
import asyncio
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VISION_SOURCE = (ROOT / "src" / "vision.py").read_text(encoding="utf-8")


class _Logger:
    def __init__(self):
        self.messages = []

    def info(self, message):
        self.messages.append(message)


def _load():
    tree = ast.parse(VISION_SOURCE)
    node = next(
        (item for item in tree.body
         if isinstance(item, ast.AsyncFunctionDef) and item.name == "_publish_detection"),
        None,
    )
    assert node is not None, "_publish_detection missing from src/vision.py"
    node.returns = None
    for arg in node.args.args:
        arg.annotation = None
    namespace = {"logger": _Logger(), "asyncio": asyncio, "json": json}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "vision_helper", "exec"), namespace)
    return namespace["_publish_detection"]


class _OkRedis:
    def __init__(self):
        self.published = []

    async def publish(self, channel, payload):
        self.published.append((channel, payload))


class _DownRedis:
    async def publish(self, channel, payload):
        raise ConnectionError("redis down")


class _CancelledRedis:
    async def publish(self, channel, payload):
        raise asyncio.CancelledError()


async def test_publish_detection_passes_packet_through():
    publish = _load()
    client = _OkRedis()

    assert await publish(client, {"id": 7, "attributes": ["blue jacket"]}) is True

    assert len(client.published) == 1
    channel, payload = client.published[0]
    assert channel == "CUSTOMER_DETECTED"
    assert json.loads(payload) == {"id": 7, "attributes": ["blue jacket"]}


async def test_publish_detection_survives_redis_failure():
    publish = _load()

    assert await publish(_DownRedis(), {"id": 7}) is False


async def test_publish_detection_propagates_cancellation():
    publish = _load()

    with pytest.raises(asyncio.CancelledError):
        await publish(_CancelledRedis(), {"id": 7})


def test_loops_route_through_guarded_publish():
    assert VISION_SOURCE.count("_publish_detection(r, metadata_packet)") == 2
    assert 'await r.publish("CUSTOMER_DETECTED"' not in VISION_SOURCE
    # A failed publish must not mark the target triggered (no retry otherwise).
    assert 'tracked_objects[obj_id]["triggered"] = True' in VISION_SOURCE
