"""Regression: demo benchmark detection must use the flat vision shape.

``src/demo_benchmark.py`` used to publish ``{"metadata": {"id": ...,
"attributes": [...]}, "image_b64": ...}``. Only ``src/analytics.py``
unwraps that nested shape; the LLM path reads flat fields
(``_packet_attributes``/``derive_customer_persona``/
``format_multimodal_user_content`` read top-level ``attributes``,
``dwell_time_s`` and ``frame_data``), so the benchmark's athletic-jacket
attribute never reached persona/pitch logic and the run benchmarked a
generic pitch instead of the personalized pipeline. The payload must
mirror the vision packet (``src/vision.py``) exactly.
"""
import json

from src.demo_benchmark import build_benchmark_payload
from src.llm_client import _packet_attributes, derive_customer_persona


def test_payload_is_flat_vision_shape():
    payload = build_benchmark_payload()
    assert "metadata" not in payload
    assert "image_b64" not in payload
    assert payload["id"] == 9999
    assert payload["dwell_time_s"] == 1.8
    assert payload["frame_data"]


def test_payload_attributes_reach_persona_logic():
    payload = build_benchmark_payload()
    assert _packet_attributes(payload) == [
        "wearing a blue athletic jacket, holding a coffee cup"
    ]
    persona = derive_customer_persona(payload)
    assert persona["persona"] == "Athletic / Commuter"


def test_payload_is_json_serializable():
    payload = build_benchmark_payload()
    decoded = json.loads(json.dumps(payload))
    assert decoded["id"] == 9999
    assert decoded["attributes"] == payload["attributes"]
