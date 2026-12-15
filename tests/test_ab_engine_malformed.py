"""Regression: bandit selection must survive empty or malformed stats.

The selectors did ``float(data.get(...))`` / ``int(data.get(...))`` and
``random.choice(list(stats.keys()))`` directly, so an empty stats dict
raised ``IndexError``, a non-dict arm or a string/non-finite
alpha/trials/rate raised ``TypeError``/``ValueError``, and a negative
trial count hit a ``math domain error`` in UCB1. That turned
``/api/ab/select_framework`` (via ``allocate_next_framework``) into a
500 instead of a framework choice. Malformed arms must count as
unvisited arms with default priors, and empty stats must fall back to
the first default framework, while valid stats keep their behaviour.
"""
from hub.ab_engine import DEFAULT_FRAMEWORKS, MultiArmedBanditEngine


def test_empty_stats_fall_back_to_default_framework():
    engine = MultiArmedBanditEngine(epsilon=0.0)
    assert engine.sample_thompson({}) == DEFAULT_FRAMEWORKS[0]
    assert engine.select_epsilon_greedy({}) == DEFAULT_FRAMEWORKS[0]
    assert engine.select_ucb1({}) == DEFAULT_FRAMEWORKS[0]
    chosen, affinities = engine.select_contextual({})
    assert chosen == DEFAULT_FRAMEWORKS[0]
    assert affinities == {}


def test_non_dict_stats_and_arms_degrade():
    engine = MultiArmedBanditEngine(epsilon=0.0)
    assert engine.sample_thompson(None) == DEFAULT_FRAMEWORKS[0]
    assert engine.select_ucb1("not-a-dict") == DEFAULT_FRAMEWORKS[0]
    stats = {"ArmA": None, "ArmB": "junk", "ArmC": ["not", "a", "dict"]}
    assert engine.select_ucb1(stats) in stats
    assert engine.sample_thompson(stats) in stats


def test_malformed_numeric_fields_degrade_to_defaults():
    greedy = MultiArmedBanditEngine(epsilon=0.0)
    stats = {
        "ArmBad": {"alpha": "bad", "beta": None, "conversion_rate": "bad", "trials": "bad"},
        "ArmGood": {"alpha": 10.0, "beta": 1.0, "conversion_rate": 80.0, "trials": 10},
    }
    assert greedy.select_epsilon_greedy(stats) == "ArmGood"
    # Bad trials count as 0, so UCB1 gives that arm unvisited priority.
    assert greedy.select_ucb1(stats) == "ArmBad"
    chosen, _ = greedy.select_contextual(stats, base_method="ucb1")
    assert chosen == "ArmGood"


def test_non_finite_and_negative_trials_do_not_raise():
    engine = MultiArmedBanditEngine(epsilon=0.0)
    stats = {
        "ArmInf": {"alpha": float("inf"), "beta": float("nan"), "conversion_rate": float("inf"), "trials": float("inf")},
        "ArmNeg": {"alpha": 1.0, "beta": 1.0, "conversion_rate": 10.0, "trials": -5},
    }
    assert engine.select_ucb1(stats) in stats
    assert engine.sample_thompson(stats) in stats
    chosen, _ = engine.select_contextual(stats, base_method="ucb1")
    assert chosen in stats


def test_valid_selection_behaviour_is_unchanged():
    greedy = MultiArmedBanditEngine(epsilon=0.0)
    stats = {
        "ArmA": {"conversion_rate": 12.0, "trials": 10},
        "ArmB": {"conversion_rate": 45.0, "trials": 10},
    }
    assert greedy.select_epsilon_greedy(stats) == "ArmB"
    assert greedy.select_ucb1(
        {"ArmTested": {"trials": 100, "conversion_rate": 80.0}, "ArmNew": {"trials": 0, "conversion_rate": 0.0}}
    ) == "ArmNew"


def test_context_affinity_tolerates_malformed_context():
    engine = MultiArmedBanditEngine()
    assert engine.calculate_context_affinity("Pattern Interrupt Cold-Open", dwell_time="soon", distance_m="nearby", persona=42) == 1.0
    assert engine.calculate_context_affinity("Pattern Interrupt Cold-Open", dwell_time=float("nan"), distance_m=float("inf")) == 1.0
    # Valid context still boosts as before.
    assert engine.calculate_context_affinity("Pattern Interrupt Cold-Open", dwell_time=1.0, distance_m=3.5) >= 1.5
