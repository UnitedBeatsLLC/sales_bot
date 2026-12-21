"""Regression: hub analytics summary must not emit non-finite averages.

``GET /api/analytics/summary`` built its averages with ``float(avg)``.
SQLite type affinity can store a non-finite REAL in an integer column
of a hand-edited ``sirens.db``, so ``AVG`` can return ``inf``/``nan``;
the bare ``float()`` passed that through and the JSON response rendered
bare ``Infinity``/``NaN``, which strict JSON parsers reject. Averages
must degrade to 0.0 through the existing ``_display_number`` finite
guard, mirroring the dashboard price rendering. Finite averages pass
through rounded as before.

The endpoint is called directly with a fake async session whose
``execute`` returns queued scalar results (total, leads, avg latency,
avg feedback), so no live database is needed.
"""
import math

from hub.main import get_analytics_summary


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class _FakeDB:
    def __init__(self, scalars):
        self._scalars = iter(scalars)

    async def execute(self, _stmt):
        return _Result(next(self._scalars))


async def test_non_finite_averages_degrade_to_zero():
    db = _FakeDB([10, 2, float("inf"), float("nan")])

    summary = await get_analytics_summary(db=db, username="admin")

    assert summary["total_interactions"] == 10
    assert summary["total_leads"] == 2
    assert summary["conversion_rate_percent"] == 20.0
    assert summary["avg_tts_latency_ms"] == 0.0
    assert summary["avg_feedback_score"] == 0.0
    assert math.isfinite(summary["avg_tts_latency_ms"])
    assert math.isfinite(summary["avg_feedback_score"])


async def test_bool_and_text_averages_degrade_to_zero():
    db = _FakeDB([4, 1, True, "not-a-number"])

    summary = await get_analytics_summary(db=db, username="admin")

    assert summary["avg_tts_latency_ms"] == 0.0
    assert summary["avg_feedback_score"] == 0.0


async def test_finite_averages_pass_through_rounded():
    db = _FakeDB([8, 2, 123.456, 4.567])

    summary = await get_analytics_summary(db=db, username="admin")

    assert summary["conversion_rate_percent"] == 25.0
    assert summary["avg_tts_latency_ms"] == 123.5
    assert summary["avg_feedback_score"] == 4.57


async def test_empty_totals_report_zero_conversion():
    db = _FakeDB([0, 0, None, None])

    summary = await get_analytics_summary(db=db, username="admin")

    assert summary["conversion_rate_percent"] == 0.0
    assert summary["avg_tts_latency_ms"] == 0.0
    assert summary["avg_feedback_score"] == 0.0
