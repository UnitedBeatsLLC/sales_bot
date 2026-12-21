"""
Project Sirens - Multi-Armed Bandit A/B Testing Engine
Dynamically balances exploration and exploitation across sales frameworks
(e.g., Pattern Interrupt, Challenger, Consultative Selling) by evaluating
historical conversion rates (lead flags and positive staff feedback scores)
from the CRM interactions database.
"""

import math
import random
from typing import Dict, List, Optional, Tuple, Any
from sqlalchemy.future import select
from sqlalchemy import func, case
from hub.database import Interaction, AsyncSession


DEFAULT_FRAMEWORKS = [
    "Pattern Interrupt Cold-Open",
    "Challenger Sales Framework",
    "Consultative Problem-Solver",
    "Assumptive Close Narrative"
]


def _safe_float(value, default=0.0):
    """Finite float for a stat value; malformed or non-finite uses default."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _clamped_param(value, low, high, default):
    """Bandit tuning value clamped to [low, high]; malformed uses default.

    ``POST /api/ab/reset?epsilon=...`` passed its value straight into
    ``reset_parameters`` with no clamp at all, and the config endpoints
    clamped with ``max(low, min(high, float(value)))`` -- for NaN that
    inner ``min`` returns the bound, so NaN silently became the maximum
    (epsilon 1.0, forever). A non-finite or junk value must fall back to
    a sane default instead, and finite values keep the documented clamp.
    """
    if isinstance(value, bool) or value is None:
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(result):
        return default
    return max(low, min(high, result))


def _manual_prior(priors, framework, key):
    """Manual prior value as a non-negative float; malformed uses 0.0.

    ``manual_priors`` is the engine's in-memory override store, so a
    caller can leave a non-dict entry or a string/bool/non-finite/
    negative number where ``get_framework_performance`` expected a
    number. Adding that raw value raised out of the stats build (or
    produced a non-positive Beta prior), turning every dashboard,
    allocation, and simulation read into a 500. Junk counts as no
    prior, mirroring ``_safe_float``.
    """
    if not isinstance(priors, dict):
        return 0.0
    entry = priors.get(framework)
    if not isinstance(entry, dict):
        return 0.0
    return max(0.0, _safe_float(entry.get(key, 0.0), default=0.0))


def _safe_trials(value):
    """Trial count as a non-negative int; malformed values count as 0."""
    if isinstance(value, bool) or value is None:
        return 0
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        try:
            result = int(float(value))
        except (TypeError, ValueError, OverflowError):
            return 0
    return max(0, result)


def _arm_stats(stats):
    """(arm, data) pairs from stats; non-dict stats/arms degrade safely.

    Selectors used to do ``float(data.get(...))`` / ``int(data.get(...))``
    directly, so an empty stats dict raised ``IndexError`` on
    ``random.choice([])`` and a malformed arm (non-dict data, a string or
    non-finite alpha/trials/rate) raised out of selection, turning
    ``/api/ab/select_framework`` into a 500. Malformed arms now count as
    unvisited arms with default priors instead.
    """
    if not isinstance(stats, dict):
        return []
    return [
        (arm, data if isinstance(data, dict) else {})
        for arm, data in stats.items()
    ]


class MultiArmedBanditEngine:
    """
    Implements Thompson Sampling, Epsilon-Greedy (with decay), and Upper Confidence Bound (UCB1)
    algorithms to dynamically route customer interactions to the highest converting retail sales frameworks.
    Supports Contextual Bandit scoring based on vision features (dwell time and proximity distance).
    """

    def __init__(
        self,
        epsilon: float = 0.20,
        decay_rate: float = 0.99,
        min_epsilon: float = 0.05,
        default_method: str = "thompson",
        contextual_weighting: bool = True
    ):
        # Epsilon rate: random exploration probability
        self.initial_epsilon = _clamped_param(epsilon, 0.0, 1.0, 0.20)
        self.epsilon = self.initial_epsilon
        self.decay_rate = _clamped_param(decay_rate, 0.5, 1.0, 0.99)
        self.min_epsilon = _clamped_param(min_epsilon, 0.0, 1.0, 0.05)
        self.default_method = default_method
        self.contextual_weighting = contextual_weighting
        self.default_frameworks = list(DEFAULT_FRAMEWORKS)
        # In-memory overrides or custom prior adjustments
        self.manual_priors: Dict[str, Dict[str, float]] = {}

    def decay_epsilon(self) -> float:
        """Decays epsilon by decay_rate down to min_epsilon threshold."""
        if self.epsilon > 0.0:
            self.epsilon = max(self.min_epsilon, self.epsilon * self.decay_rate)
        return self.epsilon

    def reset_parameters(self, epsilon: Optional[float] = None) -> None:
        """Resets exploration parameters and clears manual priors."""
        if epsilon is None:
            self.epsilon = self.initial_epsilon
        else:
            self.epsilon = _clamped_param(epsilon, 0.0, 1.0, self.initial_epsilon)
        self.manual_priors.clear()

    async def get_framework_performance(self, session: AsyncSession) -> Dict[str, Dict[str, Any]]:
        """
        Aggregates interaction statistics per sales framework:
        total trials, qualified leads (successes), feedback score sums, and conversion rates.
        """
        # Query total count and positive lead conversions grouped by framework
        stmt = (
            select(
                Interaction.sales_framework,
                func.count(Interaction.id).label("total_interactions"),
                func.sum(case((Interaction.is_lead == True, 1), else_=0)).label("leads_count"),
                func.sum(case((Interaction.feedback_score > 0, 1), else_=0)).label("positive_ratings")
            )
            .group_by(Interaction.sales_framework)
        )

        res = await session.execute(stmt)
        rows = res.all()

        stats: Dict[str, Dict[str, Any]] = {}
        for fw in self.default_frameworks:
            stats[fw] = {
                "trials": 0,
                "leads": 0,
                "positive_ratings": 0,
                "conversion_rate": 0.0,
                "ci_lower": 0.0,
                "ci_upper": 0.0,
                "alpha": 1.0 + _manual_prior(self.manual_priors, fw, "alpha"),
                "beta": 1.0 + _manual_prior(self.manual_priors, fw, "beta")
            }

        for row in rows:
            fw_name = row.sales_framework
            if not fw_name or fw_name == "Unknown":
                continue
            # Only configured arms may enter selection: the defaults plus
            # any framework an operator configured via manual_priors.
            # Arbitrary names stored on interactions are visitor/LLM
            # controlled text; admitting them as arms let a single logged
            # row (e.g. a CSV-formula probe) become a selectable framework
            # and leak into LLM prompts via allocation.
            if fw_name not in self.default_frameworks and fw_name not in self.manual_priors:
                continue

            total = int(row.total_interactions or 0)
            leads = int(row.leads_count or 0)
            pos_ratings = int(row.positive_ratings or 0)

            # Combined reward: each qualified lead counts as 1.0, positive rating counts as 0.5
            successes = leads + (0.5 * pos_ratings)
            failures = max(0.0, total - successes)

            conversion_rate = round((leads / total) * 100.0, 1) if total > 0 else 0.0

            # 95% Wilson confidence interval approximation for conversion rate
            ci_margin = 0.0
            if total > 0:
                p = leads / total
                # Standard error approximation
                ci_margin = 1.96 * math.sqrt((p * (1.0 - p)) / total) if total > 1 else 0.5
            ci_lower = max(0.0, round((conversion_rate / 100.0 - ci_margin) * 100.0, 1))
            ci_upper = min(100.0, round((conversion_rate / 100.0 + ci_margin) * 100.0, 1))

            base_prior_alpha = _manual_prior(self.manual_priors, fw_name, "alpha")
            base_prior_beta = _manual_prior(self.manual_priors, fw_name, "beta")

            stats[fw_name] = {
                "trials": total,
                "leads": leads,
                "positive_ratings": pos_ratings,
                "conversion_rate": conversion_rate,
                "ci_lower": ci_lower,
                "ci_upper": ci_upper,
                "alpha": 1.0 + successes + base_prior_alpha,
                "beta": 1.0 + failures + base_prior_beta
            }

        return stats

    def sample_thompson(self, stats: Dict[str, Dict[str, Any]]) -> str:
        """
        Samples from Beta(alpha, beta) for each arm and selects the highest sampled value.
        Guarantees theoretical Bayesian regret bounds and continuous adaptation.
        """
        best_score = -1.0
        selected_arm = self.default_frameworks[0]

        for arm, data in _arm_stats(stats):
            alpha = max(0.001, _safe_float(data.get("alpha", 1.0), default=1.0))
            beta = max(0.001, _safe_float(data.get("beta", 1.0), default=1.0))
            # Sample Beta distribution via standard random.betavariate
            try:
                sampled_val = random.betavariate(alpha, beta)
            except Exception:
                sampled_val = 0.5

            if sampled_val > best_score:
                best_score = sampled_val
                selected_arm = arm

        return selected_arm

    def select_epsilon_greedy(self, stats: Dict[str, Dict[str, Any]]) -> str:
        """
        With probability epsilon, explore randomly.
        With probability 1 - epsilon, exploit the arm with the highest empirical conversion rate.
        Applies exploration decay automatically on each evaluation.
        """
        arms = _arm_stats(stats)
        if not arms:
            return self.default_frameworks[0]
        if random.random() < self.epsilon:
            self.decay_epsilon()
            return random.choice([arm for arm, _ in arms])

        self.decay_epsilon()
        best_rate = -1.0
        best_arm = self.default_frameworks[0]
        for arm, data in arms:
            rate = _safe_float(data.get("conversion_rate", 0.0))
            if rate > best_rate:
                best_rate = rate
                best_arm = arm

        return best_arm

    def select_ucb1(self, stats: Dict[str, Dict[str, Any]]) -> str:
        """
        Upper Confidence Bound (UCB1) algorithm:
        Score = empirical_mean + sqrt(2 * ln(total_trials) / arm_trials).
        Guarantees that unvisited or rarely explored arms are tested early,
        while converging to optimal conversion rates asymptotically.
        """
        arms = _arm_stats(stats)
        if not arms:
            return self.default_frameworks[0]
        total_trials = sum(_safe_trials(d.get("trials", 0)) for _, d in arms)
        if total_trials == 0:
            return random.choice([arm for arm, _ in arms])

        best_score = -1.0
        best_arm = self.default_frameworks[0]

        for arm, data in arms:
            trials = _safe_trials(data.get("trials", 0))
            # Any arm with zero trials receives infinite priority to ensure initial exploration
            if trials == 0:
                return arm

            mean_reward = _safe_float(data.get("conversion_rate", 0.0)) / 100.0
            exploration_bonus = math.sqrt((2.0 * math.log(total_trials)) / trials)
            ucb_score = mean_reward + exploration_bonus

            if ucb_score > best_score:
                best_score = ucb_score
                best_arm = arm

        return best_arm

    def calculate_context_affinity(
        self,
        framework: str,
        dwell_time: Optional[float] = None,
        distance_m: Optional[float] = None,
        persona: Optional[str] = None
    ) -> float:
        """
        Calculates a multiplicative contextual affinity score [0.5, 2.0] for a sales framework
        based on edge vision sensory attributes:
        - Distance <= 1.2m (Close): Customer is directly at kiosk display. Boost Assumptive Close & Challenger.
        - Distance > 2.5m (Far): Approaching or passing customer. Boost Pattern Interrupt Cold-Open.
        - Dwell Time >= 10.0s: Customer has engaged/browsed. Boost Consultative Problem-Solver.
        - Dwell Time < 3.0s: Fleeting glance. Boost Pattern Interrupt Cold-Open.
        """
        multiplier = 1.0

        # Context values arrive from vision packets / query params; a
        # non-numeric or non-finite dwell/distance and a non-string
        # persona must mean "no context", not raise out of selection.
        if distance_m is not None:
            distance_m = _safe_float(distance_m, default=None)
        if dwell_time is not None:
            dwell_time = _safe_float(dwell_time, default=None)
        if persona is not None and not isinstance(persona, str):
            persona = None

        if distance_m is not None:
            if distance_m <= 1.2:
                if framework in ["Assumptive Close Narrative", "Challenger Sales Framework"]:
                    multiplier *= 1.4
                elif framework == "Pattern Interrupt Cold-Open":
                    multiplier *= 0.8
            elif distance_m > 2.5:
                if framework == "Pattern Interrupt Cold-Open":
                    multiplier *= 1.5
                elif framework == "Assumptive Close Narrative":
                    multiplier *= 0.7

        if dwell_time is not None:
            if dwell_time >= 10.0:
                if framework == "Consultative Problem-Solver":
                    multiplier *= 1.5
                elif framework == "Pattern Interrupt Cold-Open":
                    multiplier *= 0.85
            elif dwell_time < 3.0:
                if framework == "Pattern Interrupt Cold-Open":
                    multiplier *= 1.4
                elif framework == "Consultative Problem-Solver":
                    multiplier *= 0.7

        if persona is not None:
            if "Athletic" in persona or "Commuter" in persona:
                if framework == "Challenger Sales Framework":
                    multiplier *= 1.25
            elif "Deep Evaluator" in persona or "Quality" in persona:
                if framework == "Consultative Problem-Solver":
                    multiplier *= 1.3
            elif "Spontaneous" in persona:
                if framework == "Pattern Interrupt Cold-Open":
                    multiplier *= 1.3

        return round(multiplier, 2)

    def select_contextual(
        self,
        stats: Dict[str, Dict[str, Any]],
        dwell_time: Optional[float] = None,
        distance_m: Optional[float] = None,
        persona: Optional[str] = None,
        base_method: Optional[str] = None
    ) -> Tuple[str, Dict[str, float]]:
        """
        Contextual Bandit selector:
        1. Derives baseline sampled or calculated scores across arms using the chosen bandit method.
        2. Adjusts scores via vision context affinities (dwell time and spatial distance).
        3. Returns the arm maximizing the context-adjusted expectation score along with context affinities.
        """
        method = base_method or self.default_method
        affinities: Dict[str, float] = {}

        arms = _arm_stats(stats)
        if not arms:
            return self.default_frameworks[0], affinities

        for arm, _ in arms:
            affinities[arm] = self.calculate_context_affinity(
                arm, dwell_time=dwell_time, distance_m=distance_m, persona=persona
            )

        best_score = -1.0
        best_arm = self.default_frameworks[0]

        total_trials = sum(_safe_trials(d.get("trials", 0)) for _, d in arms)

        for arm, data in arms:
            mult = affinities[arm] if self.contextual_weighting else 1.0

            if method == "ucb1":
                trials = _safe_trials(data.get("trials", 0))
                if trials == 0:
                    base_val = 1.0
                else:
                    mean_reward = _safe_float(data.get("conversion_rate", 0.0)) / 100.0
                    bonus = math.sqrt((2.0 * math.log(max(1, total_trials))) / trials)
                    base_val = mean_reward + bonus
            elif method == "epsilon_greedy":
                if random.random() < self.epsilon:
                    base_val = random.random()
                else:
                    base_val = _safe_float(data.get("conversion_rate", 0.0)) / 100.0
            else:
                # Default: Thompson sampling
                alpha = max(0.001, _safe_float(data.get("alpha", 1.0), default=1.0))
                beta = max(0.001, _safe_float(data.get("beta", 1.0), default=1.0))
                try:
                    base_val = random.betavariate(alpha, beta)
                except Exception:
                    base_val = 0.5

            adjusted_score = base_val * mult
            if adjusted_score > best_score:
                best_score = adjusted_score
                best_arm = arm

        if method == "epsilon_greedy":
            self.decay_epsilon()

        return best_arm, affinities

    async def allocate_next_framework(
        self,
        session: AsyncSession,
        method: Optional[str] = None,
        dwell_time: Optional[float] = None,
        distance_m: Optional[float] = None,
        persona: Optional[str] = None
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Selects the next sales framework to employ based on historical bandit performance.
        Supports 'thompson', 'epsilon_greedy', and 'ucb1'.
        Returns selected framework name and current stats dictionary.
        """
        algo = method or self.default_method
        stats = await self.get_framework_performance(session)

        if self.contextual_weighting and (dwell_time is not None or distance_m is not None or persona is not None):
            chosen, affinities = self.select_contextual(
                stats, dwell_time=dwell_time, distance_m=distance_m, persona=persona, base_method=algo
            )
            # Embed context affinity metrics into response stats for real-time observability
            for arm in stats:
                stats[arm]["context_affinity"] = affinities.get(arm, 1.0)
        else:
            if algo == "epsilon_greedy":
                chosen = self.select_epsilon_greedy(stats)
            elif algo == "ucb1":
                chosen = self.select_ucb1(stats)
            else:
                chosen = self.sample_thompson(stats)

        return chosen, stats


bandit_engine = MultiArmedBanditEngine()
