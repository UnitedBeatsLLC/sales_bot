"""Regression: hub CSV export and lead webhook survive non-finite stored numbers.

SQLite type affinity can store a REAL (including NaN/Infinity from a
hand-edited ``sirens.db``) in the integer ``tts_latency_ms`` /
``feedback_score`` columns. The dashboard already degrades those via
``_display_number``, but the CSV export wrote ``value or 0`` verbatim,
so staff sums over the export hit ``nan``/``inf`` cells, and the lead
webhook payload carried the same value into strict JSON serialization,
which failed closed and dropped the dispatch.
"""
import math
import pathlib

from hub.main import _finite_stored_int

MAIN = pathlib.Path(__file__).resolve().parent.parent / "hub" / "main.py"


def test_finite_stored_int_passes_valid_values():
    assert _finite_stored_int(0) == 0
    assert _finite_stored_int(110) == 110
    assert _finite_stored_int(42.0) == 42
    assert _finite_stored_int("110") == 110


def test_finite_stored_int_degrades_non_finite_and_junk():
    assert _finite_stored_int(float("nan")) == 0
    assert _finite_stored_int(float("inf")) == 0
    assert _finite_stored_int(float("-inf")) == 0
    assert _finite_stored_int(None) == 0
    assert _finite_stored_int(True) == 0
    assert _finite_stored_int("junk") == 0
    assert _finite_stored_int({"ms": 110}) == 0
    assert math.isfinite(_finite_stored_int(1e308))


def test_export_and_lead_payload_use_finite_coercion():
    source = MAIN.read_text(encoding="utf-8")
    assert "_finite_stored_int(item.tts_latency_ms)" in source
    assert "_finite_stored_int(item.feedback_score)" in source
    assert "_finite_stored_int(interaction.feedback_score)" in source
    assert "item.tts_latency_ms or 0" not in source
    assert "item.feedback_score or 0" not in source
