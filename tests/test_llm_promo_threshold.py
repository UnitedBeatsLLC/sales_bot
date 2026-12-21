"""Regression: a malformed promo threshold must not gate on its repr.

Promotions come from the hand-editable ``config/inventory.json``, so a
dwell-time threshold can be a list or dict where ``match_promotions``
expects text like ``"30s"``. The old ``str(value).lower()`` searched the
container's repr for digits, so ``["0s"]`` opened the gate at 0 seconds
for every customer and ``{"seconds": 999}`` kept it shut at almost any
dwell. Non-string thresholds must fall back to the missing-threshold
default (2.0s), mirroring the string-only coercion for ``proximity``.
"""
from src.llm_client import _promo_threshold, match_promotions


def _dwell_promo(threshold):
    return {"trigger_type": "dwell_time", "threshold": threshold}


def test_promo_threshold_accepts_only_strings():
    assert _promo_threshold(" 30S ") == "30s"
    assert _promo_threshold("") == ""
    assert _promo_threshold(None) == ""
    assert _promo_threshold(30) == ""
    assert _promo_threshold(["0s"]) == ""
    assert _promo_threshold({"seconds": 999}) == ""


def test_valid_string_threshold_still_gates_on_its_seconds():
    promo = _dwell_promo("30s")
    assert match_promotions([promo], {"dwell_time_s": 10}) == []
    assert match_promotions([promo], {"dwell_time_s": 35}) == [promo]


def test_container_threshold_repr_digits_do_not_open_the_gate():
    promo = _dwell_promo(["0s"])
    # Repr digits (0) would match any dwell; the 2.0s default must not
    # match a 1.0s dwell.
    assert match_promotions([promo], {"dwell_time_s": 1.0}) == []


def test_container_threshold_uses_default_gate_not_repr_digits():
    promo = _dwell_promo({"seconds": 999})
    # Repr digits (999) would never match; the 2.0s default must match
    # a dwell past it.
    assert match_promotions([promo], {"dwell_time_s": 10}) == [promo]
