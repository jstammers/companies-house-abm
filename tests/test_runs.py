"""One runner for every model: many seeds, with and without a policy."""

from __future__ import annotations

import pickle
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import Any

import numpy as np
import pytest

from companies_house_abm.abm import (
    financial_model,
    historical_simulation,
    model,
    sector_model,
    uk_economy,
)
from companies_house_abm.abm.config import (
    FinancialMarketConfig,
    HouseholdConfig,
    InvestorConfig,
    ModelConfig,
    PropertyConfig,
    RiskyAssetConfig,
)
from companies_house_abm.abm.farmer import imitation, leverage_cycle
from companies_house_abm.abm.farmer.leverage_cycle import LeverageCycleConfig
from companies_house_abm.abm.markets.funding import HeldHaircuts, usual_haircuts
from companies_house_abm.abm.rules import FlatTax
from companies_house_abm.abm.scenarios import HistoricalScenario
from companies_house_abm.abm.timeline import Timeline
from companies_house_abm.reporting.policy import policy_effect
from companies_house_abm.reporting.runs import Comparison, Estimate, Runs, run_seeds

ECONOMY = ModelConfig(
    households=HouseholdConfig(count=200), properties=PropertyConfig(count=200)
)
MARKET = FinancialMarketConfig(
    assets=RiskyAssetConfig(count=4), investors=InvestorConfig(count=20)
)
HISTORY = HistoricalScenario(
    name="made_up",
    start_quarter="2020Q1",
    n_periods=4,
    initial_average_price=200_000.0,
    bank_rate_path=[0.001] * 4,
    mortgage_rate_path=[0.025] * 4,
    income_growth_path=[0.005] * 4,
)
TOY = uk_economy.UKEconomyConfig(n_households=1000, n_firms=100)

MODELS = {
    "whole economy": partial(model.simulate, ECONOMY, 4),
    "history": partial(historical_simulation.simulate, HISTORY, ECONOMY),
    "sector model": partial(sector_model.simulate, periods=4, n_households=300),
    "crash model": partial(financial_model.simulate, MARKET, 4),
    "toy UK economy": partial(uk_economy.simulate, TOY, 4),
    "savings (Farmer)": partial(imitation.simulate, steps=50),
    "leverage (Farmer)": partial(
        leverage_cycle.simulate, LeverageCycleConfig(noise=True), years=5.0
    ),
}
#: For each model that takes rules, a policy that starts in period 2
INCOME_TAX = {"income_tax": Timeline(FlatTax(0.2)).since(2, FlatTax(0.4))}
HAIRCUTS = Timeline(usual_haircuts(MARKET.margin)).since(2, HeldHaircuts())
POLICIES: dict[str, dict[str, Timeline[Any]]] = {
    "whole economy": INCOME_TAX,
    "history": INCOME_TAX,
    "sector model": INCOME_TAX,
    "crash model": {"haircut_rule": HAIRCUTS},
    "toy UK economy": INCOME_TAX,
}


def walk(
    periods: int = 6, drift: Timeline[float] | None = None, *, seed: int
) -> dict[str, np.ndarray]:
    """A random walk: a model that the runner cannot have heard of."""
    drift = drift or Timeline(0.0)
    steps = np.random.default_rng(seed).normal(size=periods)
    steps += [drift.at(period) for period in range(periods)]
    return {"level": 100 + steps.cumsum()}


class TestRunSeeds:
    def test_each_seed_runs_once_in_order(self) -> None:
        runs = run_seeds(walk, seeds=(7, 3))
        assert runs.seeds == (7, 3)
        for row, seed in zip(runs["level"].by_seed, (7, 3), strict=True):
            np.testing.assert_array_equal(row, walk(seed=seed)["level"])

    def test_numbers_and_dataclasses_are_results_too(self) -> None:
        @dataclass
        class Result:
            seed: int
            pair: tuple[int, int]

        runs = run_seeds(lambda *, seed: Result(seed, (seed, -seed)), range(3))
        assert runs["seed"].by_seed.tolist() == [0, 1, 2]
        assert runs["pair"].by_seed.shape == (3, 2)

    def test_a_pool_does_not_change_the_results(self) -> None:
        usual = MODELS["whole economy"]
        expected = run_seeds(usual, range(3)).results
        with ThreadPoolExecutor(2) as threads, ProcessPoolExecutor(2) as processes:
            for pool in (threads, processes):
                results = run_seeds(usual, range(3), pool).results
                assert results.keys() == expected.keys()
                for name, values in results.items():
                    np.testing.assert_array_equal(values, expected[name])

    def test_a_failure_names_its_seed(self) -> None:
        def fail(*, seed: int) -> dict[str, float]:
            return {"inverse": 1 / (seed - 2)}

        with pytest.raises(ZeroDivisionError) as failure:
            run_seeds(fail, range(4))
        assert failure.value.__notes__ == ["in the run with seed 2"]

    def test_no_seeds_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="at least one seed"):
            run_seeds(walk, [])


class TestEstimate:
    def test_mean_and_standard_error(self) -> None:
        estimate = Estimate(np.array([[1.0, 10.0], [3.0, 10.0]]))
        assert estimate.mean.tolist() == [2, 10]
        assert estimate.error.tolist() == pytest.approx([1, 0])

    def test_error_of_an_average_over_periods(self) -> None:
        """What a run gains in one quarter and loses in the next is not uncertain."""
        estimate = Estimate(np.array([[0.0, 5.0, 1.0], [0.0, 1.0, 5.0]]))
        assert estimate.error[1:].tolist() == pytest.approx([2, 2])
        assert estimate.over(1, 3).mean == 3
        assert estimate.over(1, 3).error == 0

    @pytest.mark.parametrize(("start", "end"), [(0, 4), (2, 2), (-1, 2)])
    def test_periods_outside_the_run_are_refused(self, start: int, end: int) -> None:
        with pytest.raises(ValueError, match="no periods"):
            Estimate(np.zeros((2, 3))).over(start, end)


class TestComparison:
    def test_difference_is_in_the_unit_of_the_result(self) -> None:
        usual = Runs((1, 2), {"failures": np.array([0, 4])})
        changed = Runs((1, 2), {"failures": np.array([3, 5])})
        difference = Comparison(usual, changed).difference("failures")
        assert difference.by_seed.tolist() == [3, 1]

    def test_percent_and_points(self) -> None:
        usual = Runs((1, 2), {"rate": np.array([0.10, 0.20])})
        changed = Runs((1, 2), {"rate": np.array([0.11, 0.25])})
        comparison = Comparison(usual, changed)
        assert comparison.percent("rate").by_seed == pytest.approx([10, 25])
        assert comparison.points("rate").by_seed == pytest.approx([1, 5])

    def test_runs_must_share_their_seeds(self) -> None:
        with pytest.raises(ValueError, match="same seeds"):
            Comparison(run_seeds(walk, (1, 2)), run_seeds(walk, (2, 1)))


class TestPolicyEffect:
    def test_the_same_random_events_cancel_out(self) -> None:
        drift = Timeline(0.0).since(3, 2.0)
        effect = policy_effect(walk, seeds=range(5), drift=drift).points("level")
        assert effect.mean == pytest.approx([0, 0, 0, 200, 400, 600])
        assert effect.error == pytest.approx(0, abs=1e-9)

    def test_only_the_changes_count(self) -> None:
        """The usual value need not be the one that the model would have used."""
        drift = Timeline(5.0).since(4, 6.0)
        effect = policy_effect(walk, seeds=range(5), drift=drift).points("level")
        assert effect.mean == pytest.approx([0, 0, 0, 0, 100, 200])

    def test_a_rule_that_never_changes_is_refused(self) -> None:
        with pytest.raises(ValueError, match="drift never changes"):
            policy_effect(walk, seeds=range(2), drift=Timeline(2.0))

    def test_a_policy_must_change_something(self) -> None:
        with pytest.raises(ValueError, match="at least one rule"):
            policy_effect(walk, seeds=range(2))

    def test_a_model_refuses_a_rule_that_it_does_not_have(self) -> None:
        duty = Timeline(FlatTax(0.05)).since(0, FlatTax(0.02))
        with pytest.raises(TypeError, match="stamp_duty"):
            policy_effect(MODELS["toy UK economy"], seeds=range(2), stamp_duty=duty)


class TestEveryModel:
    @pytest.mark.parametrize("name", MODELS)
    def test_runs_from_a_seed(self, name: str) -> None:
        sent = pickle.loads(pickle.dumps(MODELS[name]))  # as to another process
        first, again = (run_seeds(sent, seeds=(1, 2)).results for _ in range(2))
        for key, values in first.items():
            assert len(values) == 2, key
            np.testing.assert_array_equal(values, again[key])
        assert any(not np.array_equal(*values) for values in first.values())

    @pytest.mark.parametrize("name", POLICIES)
    def test_a_policy_works_from_the_day_it_starts(self, name: str) -> None:
        effect = policy_effect(MODELS[name], seeds=(1, 2), **POLICIES[name])
        changes = [effect.points(key).by_seed for key in effect.usual.results]
        assert all(np.all(change[:, :2] == 0) for change in changes)
        assert any(np.any(change[:, 2:] != 0) for change in changes)

    def test_history_can_be_changed(self) -> None:
        higher = partial(MODELS["history"], pay_growth=Timeline(0.1))
        effect = Comparison(
            run_seeds(MODELS["history"], (1, 2)), run_seeds(higher, (1, 2))
        )
        assert np.all(effect.percent("average_wage").over(0, 4).by_seed > 10)
