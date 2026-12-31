"""One way to change settings during a run, for every model."""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

import pytest

from companies_house_abm.abm.config import (
    SHARED_NAMES,
    FinancialMarketConfig,
    FirmConfig,
    HouseholdConfig,
    ModelConfig,
    PropertyConfig,
)
from companies_house_abm.abm.financial_model import FinancialSimulation
from companies_house_abm.abm.model import Simulation
from companies_house_abm.abm.policy import (
    Policy,
    check_policies,
    follow,
    settings_in,
)
from companies_house_abm.abm.uk_economy import (
    FIXED_SETTINGS,
    UKEconomy,
    UKEconomyConfig,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

SMALL = ModelConfig(
    households=HouseholdConfig(count=300),
    firms=FirmConfig(sample_size=30),
    properties=PropertyConfig(count=300),
)
SMALL_UK = UKEconomyConfig(n_households=500, n_firms=50)


def _simulation(*policies: Policy) -> Simulation:
    simulation = Simulation(SMALL, policies)
    simulation.initialize_agents()
    return simulation


class TestPolicy:
    def test_lasts_as_long_as_it_says(self) -> None:
        policy = Policy(start=2, periods=3)
        assert [policy.active(t) for t in range(6)] == [False] * 2 + [True] * 3 + [
            False
        ]
        assert Policy(start=2).active(1_000)
        assert policy.delayed(-3).active(0)  # already in force when the run begins
        with pytest.raises(ValueError, match="at least one period"):
            Policy(periods=0)

    def test_changes_end_by_themselves(self) -> None:
        policies = [
            Policy(start=1, set={"mortgage.max_ltv": 0.75}),
            Policy(start=2, periods=1, add={"mortgage.max_ltv": 0.05}),
            Policy(start=4, set={"mortgage.max_ltv": 0.60}),  # the last one wins
        ]
        limits = [settings_in(SMALL, policies, t).mortgage.max_ltv for t in range(5)]
        assert limits == pytest.approx([0.90, 0.75, 0.80, 0.75, 0.60])
        assert SMALL.mortgage.max_ltv == 0.90

    def test_follow_gives_a_value_for_every_period(self) -> None:
        policies = follow("rate_shock", [0.01, 0.02])
        rates = [settings_in(SMALL_UK, policies, t).rate_shock for t in range(3)]
        assert rates == [0.01, 0.02, 0.0]


class TestMistakes:
    @pytest.mark.parametrize(
        ("policy", "message"),
        [
            (Policy(set={"mortgage.max_ltvv": 0.9}), "no setting 'mortgage.max_ltvv'"),
            (Policy(set={"max_ltv": 0.9}), "no setting 'max_ltv'"),
            (Policy(set={"mortgage": 0.9}), "group of settings"),
            (Policy(add={"households.income_mean": 1e3}), "no effect"),
            (Policy(add={"firm_behavior.price_markup": 0.1}), "no effect"),
            (Policy(add={"credit_market.rationing": 1}), "not a number"),
            (Policy(add={"mortgage.rate_override": 0.01}), "not a number"),
        ],
    )
    def test_are_refused_before_the_run(self, policy: Policy, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            Simulation(SMALL, [policy])

    def test_the_other_models_check_too(self) -> None:
        with pytest.raises(ValueError, match="no effect"):
            FinancialSimulation(policies=[Policy(set={"investors.count": 5})])
        with pytest.raises(ValueError, match="no effect"):
            UKEconomy(SMALL_UK, [Policy(set={"n_firms": 60})])


class _Watched:
    """Settings that remember which of them were read."""

    def __init__(self, config: Any, seen: set[str], prefix: str = "") -> None:
        self._parts = config, seen, prefix

    def __getattr__(self, name: str) -> Any:
        config, seen, prefix = self._parts
        value = getattr(config, name)
        if dataclasses.is_dataclass(value):
            return _Watched(value, seen, f"{prefix}{name}.")
        seen.add(prefix + name)
        return value


def _names(config: Any, prefix: str = "") -> Iterator[str]:
    for field in dataclasses.fields(config):
        value = getattr(config, field.name)
        if dataclasses.is_dataclass(value):
            yield from _names(value, f"{prefix}{field.name}.")
        else:
            yield prefix + field.name


def _unread(config: Any, seen: set[str], fixed: frozenset[str]) -> tuple[set, set]:
    """Return the settings that were not read, and those listed as fixed."""
    names = set(_names(config))
    listed = {n for n in names if n in fixed or n.partition(".")[0] in fixed}
    return names - seen, listed


class TestEverySettingIsReadOrRefused:
    """A policy must reach the model, or be refused: never be ignored."""

    def test_simulation(self) -> None:
        simulation, seen = _simulation(), set[str]()
        simulation.config = _Watched(SMALL, seen)  # type: ignore[assignment]
        simulation.run(8)
        # Money troubles, for the settings that matter only then
        borrowers = [h for h in simulation.households if h.mortgage]
        for household in borrowers:
            household.wealth = -1e9
        for firm in simulation.firms:
            firm.cash = -1e6
        simulation.run(2)
        assert borrowers
        unread, listed = _unread(SMALL, seen, Simulation.fixed_settings)
        assert unread == listed

    def test_crash_model(self) -> None:
        config, seen = FinancialMarketConfig(), set[str]()
        simulation = FinancialSimulation.from_config(config)
        simulation.config = _Watched(config, seen)  # type: ignore[assignment]
        simulation.run(3)
        unread, listed = _unread(config, seen, FinancialSimulation.fixed_settings)
        assert unread == listed

    def test_uk_economy(self) -> None:
        economy, seen = UKEconomy(SMALL_UK), set[str]()
        economy.starting_config = _Watched(SMALL_UK, seen)  # type: ignore[assignment]
        economy.step()
        unread, listed = _unread(SMALL_UK, seen, FIXED_SETTINGS)
        # The numbers of agents are read, but cannot change
        assert unread == listed - {"n_households", "n_firms"}


class TestSharedPolicies:
    @pytest.mark.parametrize("name", SHARED_NAMES)
    def test_short_names_work_in_both_economies(self, name: str) -> None:
        policy = Policy(add={name: 0.01})
        section, _, setting = SHARED_NAMES[name].partition(".")
        checked = Simulation(SMALL, [policy]).policies
        changed = getattr(settings_in(SMALL, checked, 0), section)
        before = getattr(getattr(SMALL, section), setting)
        assert getattr(changed, setting) == pytest.approx(before + 0.01)
        assert UKEconomy(SMALL_UK, [policy]).policies == (policy,)

    def test_the_same_policy_runs_in_both_economies(self) -> None:
        policy = Policy("Tax rise", start=2, periods=2, add={"income_tax": 0.10})
        simulation = _simulation(policy)
        plain = _simulation()
        rates, revenue = [], []
        for _ in range(5):
            for sim in (simulation, plain):
                sim.step()
            rates.append(simulation.government.income_tax_rate)
            revenue.append(simulation.government.tax_revenue)
            revenue[-1] /= plain.government.tax_revenue
        assert rates == pytest.approx([0.2, 0.2, 0.3, 0.3, 0.2])
        assert revenue[:2] == [1.0, 1.0]
        assert min(revenue[2:4]) > 1.2
        assert revenue[4] == pytest.approx(1.0, abs=0.05)

        runs = [UKEconomy(SMALL_UK, p, seed=1) for p in ([policy], [])]
        spending = [
            [economy.step()["consumption_real"] for _ in range(5)] for economy in runs
        ]
        assert spending[0][:2] == spending[1][:2]
        assert spending[0][3] < 0.99 * spending[1][3]


class TestSimulation:
    def test_policy_rate_can_be_held(self) -> None:
        held = Policy(start=1, periods=2, set={"taylor_rule.rate_override": 0.05})
        rates = [r.policy_rate for r in _simulation(held).run(5).records]
        assert rates[1:3] == [0.05, 0.05]
        assert 0.01 < rates[4] < rates[3] < 0.05  # the rule returns to normal slowly

    def test_planned_spending_follows_its_setting(self) -> None:
        rule = dataclasses.replace(SMALL.fiscal_rule, active=False)
        settings = dataclasses.replace(SMALL, fiscal_rule=rule)
        cut = Policy(start=1, periods=1, add={"government_share": -0.1})
        ratios = []
        for policies in ([], [cut]):
            simulation = Simulation(settings, policies)
            simulation.initialize_agents()
            path = []
            for _ in range(3):
                simulation.step()
                path.append(simulation.government.spending_ratio)
            ratios.append(path)
        assert ratios[0] == [0.4] * 3
        assert ratios[1] == pytest.approx([0.4, 0.3, 0.4])

    def test_pay_and_rents_can_rise_from_outside(self) -> None:
        growth = Policy(periods=1, set={"labor_market.pay_growth": 0.5})
        wages, rents = [], []
        for simulation in (_simulation(), _simulation(growth)):
            before = simulation.properties[0].rental_value
            wages.append(simulation.run(1).records[0].average_wage)
            rents.append(simulation.properties[0].rental_value / before)
        assert wages[1] == pytest.approx(1.5 * wages[0], rel=0.01)
        assert rents == pytest.approx([1.0, 1.5])


def test_haircuts_can_be_frozen() -> None:
    freeze = Policy(start=3, periods=2, set={"margin.frozen_haircuts": True})
    simulation = FinancialSimulation.from_config(FinancialMarketConfig(), [freeze])
    haircuts = [r.mean_haircut for r in simulation.run(6).records]
    assert haircuts[2] == haircuts[3] == haircuts[4]
    assert len({haircuts[0], haircuts[1], haircuts[2], haircuts[5]}) == 4


def test_policies_are_not_changed_by_the_check() -> None:
    policy = Policy("x", start=3, add={"income_tax": 0.1})
    (checked,) = check_policies([policy], SMALL, shared_names=SHARED_NAMES)
    assert dict(checked.add) == {"fiscal_rule.tax_rate_income_base": 0.1}
    assert dict(policy.add) == {"income_tax": 0.1}
    assert (checked.name, checked.start) == ("x", 3)
