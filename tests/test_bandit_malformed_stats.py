from hub.ab_engine import MultiArmedBanditEngine, DEFAULT_FRAMEWORKS


def test_empty_stats_return_default_framework():
    engine = MultiArmedBanditEngine(epsilon=0.0)
    assert engine.sample_thompson({}) == DEFAULT_FRAMEWORKS[0]
    assert engine.select_epsilon_greedy({}) == DEFAULT_FRAMEWORKS[0]
    assert engine.select_ucb1({}) == DEFAULT_FRAMEWORKS[0]
    chosen, affinities = engine.select_contextual({})
    assert chosen == DEFAULT_FRAMEWORKS[0]
    assert affinities == {}


def test_malformed_stats_values_do_not_raise():
    engine = MultiArmedBanditEngine(epsilon=0.0)
    stats = {
        "ArmA": {"alpha": None, "beta": "bad", "conversion_rate": None, "trials": "bad"},
        "ArmB": {"alpha": 10.0, "beta": 1.0, "conversion_rate": 90.0, "trials": 10},
        "ArmC": None,
    }
    assert engine.sample_thompson(stats) in stats
    assert engine.select_epsilon_greedy(stats) == "ArmB"
    assert engine.select_ucb1(stats) in stats
    chosen, affinities = engine.select_contextual(stats, base_method="ucb1")
    assert chosen in stats
    assert set(affinities) == set(stats)


def test_non_string_persona_and_bad_context_values_do_not_raise():
    engine = MultiArmedBanditEngine()
    assert engine.calculate_context_affinity("Challenger Sales Framework", persona=123) == 1.0
    assert engine.calculate_context_affinity(
        "Challenger Sales Framework", persona=["Athletic"], dwell_time="bad", distance_m={}
    ) == 1.0
    # Valid string context still applies its boost.
    assert engine.calculate_context_affinity("Challenger Sales Framework", persona="Athletic / Commuter") >= 1.25
