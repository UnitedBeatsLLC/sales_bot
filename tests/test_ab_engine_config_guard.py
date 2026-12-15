"""Regression: bandit tuning params must stay finite and in range.

``POST /api/ab/reset?epsilon=...`` passed its value straight into
``reset_parameters`` with no clamp, so epsilon could become NaN, 999,
or negative and poison epsilon-greedy/decay for the process lifetime.
The config endpoints clamped with ``max(low, min(high, float(v)))``;
for NaN the inner ``min`` returns the bound, so NaN silently became
the maximum (epsilon 1.0). Malformed values must fall back (engine:
initial/default; hub endpoints: the running value), finite values
keep the documented clamp.
"""
import math

from hub.ab_engine import MultiArmedBanditEngine, _clamped_param
from hub.main import _clamp_bandit_param


def test_clamped_param_finite_values_clamp():
    assert _clamped_param(0.12, 0.0, 1.0, 0.20) == 0.12
    assert _clamped_param(999.0, 0.0, 1.0, 0.20) == 1.0
    assert _clamped_param(-5.0, 0.0, 1.0, 0.20) == 0.0
    assert _clamped_param(0.1, 0.5, 1.0, 0.99) == 0.5


def test_clamped_param_malformed_uses_default():
    for bad in (float("nan"), float("inf"), float("-inf"), "junk", None, True, {}, []):
        assert _clamped_param(bad, 0.0, 1.0, 0.20) == 0.20


def test_engine_init_guards_params():
    engine = MultiArmedBanditEngine(epsilon=float("nan"), decay_rate=float("inf"), min_epsilon=-3)
    assert engine.epsilon == 0.20
    assert engine.initial_epsilon == 0.20
    assert engine.decay_rate == 0.99
    assert engine.min_epsilon == 0.0
    assert math.isfinite(engine.decay_epsilon())


def test_reset_parameters_clamps_and_rejects_nan():
    engine = MultiArmedBanditEngine(epsilon=0.20)
    engine.reset_parameters(epsilon=999.0)
    assert engine.epsilon == 1.0
    engine.reset_parameters(epsilon=-5.0)
    assert engine.epsilon == 0.0
    engine.reset_parameters(epsilon=float("nan"))
    assert engine.epsilon == 0.20
    engine.reset_parameters(epsilon=float("inf"))
    assert engine.epsilon == 0.20
    engine.reset_parameters()
    assert engine.epsilon == 0.20
    engine.reset_parameters(epsilon=0.33)
    assert engine.epsilon == 0.33


def test_hub_clamp_keeps_current_on_malformed():
    assert _clamp_bandit_param(0.12, 0.0, 1.0, 0.30) == 0.12
    assert _clamp_bandit_param(999.0, 0.0, 1.0, 0.30) == 1.0
    for bad in (float("nan"), float("inf"), float("-inf"), "junk", None, True):
        assert _clamp_bandit_param(bad, 0.0, 1.0, 0.30) == 0.30
    # The old max/min expression turned NaN into the maximum; it must not.
    assert _clamp_bandit_param(float("nan"), 0.0, 1.0, 0.30) != 1.0
