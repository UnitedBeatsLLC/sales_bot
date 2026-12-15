"""Regression: analytics funnel session ids are coerced to ints.

``process_analytics`` bound the raw payload ``id`` into sqlite, so a
detection or conversion whose id was a dict/list raised InterfaceError
and the whole valid funnel event was skipped, while a numeric-string or
bool id silently split one customer across funnel rows. Ids now go
through ``_coerce_session_id`` on both the detection path (nested
``metadata.id`` wins) and the reply/objection/conversion path.
"""
import pathlib

from src.analytics import _coerce_session_id, _detection_session_id

ANALYTICS_PY = pathlib.Path(__file__).resolve().parent.parent / "src" / "analytics.py"


def test_int_ids_pass_through():
    assert _coerce_session_id(100) == 100
    assert _coerce_session_id(0) == 0
    assert _coerce_session_id(-3) == -3


def test_numeric_string_and_integral_float_ids_coerce():
    assert _coerce_session_id("100") == 100
    assert _coerce_session_id(" 42 ") == 42
    assert _coerce_session_id(7.0) == 7
    assert _coerce_session_id("7.0") == 7


def test_unusable_ids_degrade_to_zero():
    assert _coerce_session_id(None) == 0
    assert _coerce_session_id(True) == 0
    assert _coerce_session_id(False) == 0
    assert _coerce_session_id("") == 0
    assert _coerce_session_id("abc") == 0
    assert _coerce_session_id("1.5") == 0
    assert _coerce_session_id(1.5) == 0
    assert _coerce_session_id(float("nan")) == 0
    assert _coerce_session_id(float("inf")) == 0
    assert _coerce_session_id({"id": 1}) == 0
    assert _coerce_session_id([1]) == 0


def test_detection_session_id_coerces_both_shapes():
    assert _detection_session_id({"metadata": {"id": "100"}, "id": 5}) == 100
    assert _detection_session_id({"id": "7"}) == 7
    assert _detection_session_id({"metadata": {"id": {"x": 1}}, "id": 5}) == 0
    assert _detection_session_id({"metadata": {"id": None}, "id": 9}) == 9
    assert _detection_session_id({}) == 0


def test_all_funnel_branches_coerce_the_session_id():
    source = ANALYTICS_PY.read_text(encoding="utf-8")
    assert "session_id = _coerce_session_id(data.get(\"id\", 0))" in source
    assert "session_id = data.get(\"id\", 0)" not in source
