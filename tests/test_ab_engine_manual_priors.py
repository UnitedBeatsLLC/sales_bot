"""Regression: bandit stats must survive malformed manual priors.

``MultiArmedBanditEngine.manual_priors`` is an in-memory override
store, but ``get_framework_performance`` added its values raw:
``1.0 + priors.get(fw, {}).get("alpha", 0.0)``. A non-dict entry raised
``AttributeError``, a string/container raised ``TypeError``, and a
negative or non-finite value produced a broken Beta prior. That
stats build runs on the dashboard, allocations, selection, and
simulation paths, so one junk prior turned all of them into 500s.
Junk priors must count as no prior; valid priors keep their effect.
"""
from types import SimpleNamespace

from hub.ab_engine import DEFAULT_FRAMEWORKS, MultiArmedBanditEngine, _manual_prior


def test_manual_prior_valid_values_pass_through():
    priors = {"ArmA": {"alpha": 2.5, "beta": "1.5"}}
    assert _manual_prior(priors, "ArmA", "alpha") == 2.5
    assert _manual_prior(priors, "ArmA", "beta") == 1.5
    assert _manual_prior(priors, "Missing", "alpha") == 0.0


def test_manual_prior_malformed_values_degrade_to_zero():
    assert _manual_prior(None, "ArmA", "alpha") == 0.0
    assert _manual_prior("junk", "ArmA", "alpha") == 0.0
    assert _manual_prior({"ArmA": None}, "ArmA", "alpha") == 0.0
    assert _manual_prior({"ArmA": "junk"}, "ArmA", "alpha") == 0.0
    assert _manual_prior({"ArmA": {"alpha": "bad"}}, "ArmA", "alpha") == 0.0
    assert _manual_prior({"ArmA": {"alpha": True}}, "ArmA", "alpha") == 0.0
    assert _manual_prior({"ArmA": {"alpha": {"x": 1}}}, "ArmA", "alpha") == 0.0
    assert _manual_prior({"ArmA": {"alpha": float("nan")}}, "ArmA", "alpha") == 0.0
    assert _manual_prior({"ArmA": {"alpha": float("inf")}}, "ArmA", "alpha") == 0.0
    assert _manual_prior({"ArmA": {"alpha": -3.0}}, "ArmA", "alpha") == 0.0


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeSession:
    def __init__(self, rows=()):
        self._rows = list(rows)

    async def execute(self, stmt):
        return _FakeResult(self._rows)


async def test_framework_performance_survives_junk_priors():
    engine = MultiArmedBanditEngine()
    fw = DEFAULT_FRAMEWORKS[0]
    engine.manual_priors = {
        fw: {"alpha": "bad", "beta": None},
        DEFAULT_FRAMEWORKS[1]: "junk",
        DEFAULT_FRAMEWORKS[2]: {"alpha": float("inf"), "beta": -2.0},
    }
    stats = await engine.get_framework_performance(_FakeSession())
    assert stats[fw]["alpha"] == 1.0
    assert stats[fw]["beta"] == 1.0
    assert stats[DEFAULT_FRAMEWORKS[2]]["alpha"] == 1.0
    assert stats[DEFAULT_FRAMEWORKS[2]]["beta"] == 1.0


async def test_framework_performance_applies_valid_priors():
    engine = MultiArmedBanditEngine()
    fw = DEFAULT_FRAMEWORKS[0]
    engine.manual_priors = {fw: {"alpha": 3.0, "beta": 1.0}}
    stats = await engine.get_framework_performance(_FakeSession())
    assert stats[fw]["alpha"] == 4.0
    assert stats[fw]["beta"] == 2.0


async def test_framework_performance_row_with_junk_prior():
    engine = MultiArmedBanditEngine()
    engine.manual_priors = {"Custom Framework": {"alpha": ["bad"], "beta": "bad"}}
    row = SimpleNamespace(
        sales_framework="Custom Framework",
        total_interactions=10,
        leads_count=4,
        positive_ratings=2,
    )
    stats = await engine.get_framework_performance(_FakeSession([row]))
    # successes = 4 leads + 0.5 * 2 ratings = 5; failures = 5.
    assert stats["Custom Framework"]["alpha"] == 6.0
    assert stats["Custom Framework"]["beta"] == 6.0
    assert stats["Custom Framework"]["conversion_rate"] == 40.0
