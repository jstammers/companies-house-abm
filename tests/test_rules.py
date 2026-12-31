"""Rules, when they apply, and the models that use them."""

from __future__ import annotations

import dataclasses
import inspect
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from companies_house_abm.abm.config import (
    FinancialMarketConfig,
    FirmConfig,
    HouseholdConfig,
    ModelConfig,
    PropertyConfig,
)
from companies_house_abm.abm.financial_model import FinancialSimulation
from companies_house_abm.abm.markets.funding import HeldHaircuts, usual_haircuts
from companies_house_abm.abm.model import EconomyRules, Simulation
from companies_house_abm.abm.rules import (
    BandedTax,
    Economy,
    FlatTax,
    HeldRate,
    IncomeLimit,
    RaisedRate,
    StressTest,
    Strictest,
    TaylorRule,
    largest_purchase,
)
from companies_house_abm.abm.sector_model import (
    create_sector_representative_simulation,
)
from companies_house_abm.abm.timeline import Timeline
from companies_house_abm.abm.uk_economy import (
    UKEconomy,
    UKEconomyConfig,
    UKEconomyRules,
    simulate,
)

if TYPE_CHECKING:
    from typing import Unpack

SMALL = ModelConfig(
    households=HouseholdConfig(count=300),
    firms=FirmConfig(sample_size=30),
    properties=PropertyConfig(count=300),
)
SMALL_UK = UKEconomyConfig(n_households=500, n_firms=50)


def _simulation(
    config: ModelConfig = SMALL, **rules: Unpack[EconomyRules]
) -> Simulation:
    simulation = Simulation(config, **rules)
    simulation.initialize_agents()
    return simulation


class TestTimeline:
    def test_a_change_lasts_as_long_as_it_says(self) -> None:
        timeline = Timeline("usual").during(2, 4, "sale").since(6, "new")
        assert [timeline.at(t) for t in range(8)] == (
            ["usual"] * 2 + ["sale"] * 2 + ["usual"] * 2 + ["new"] * 2
        )
        assert timeline.at(1_000) == "new"

    def test_the_last_change_added_wins(self) -> None:
        timeline = Timeline(0).since(1, 1).during(2, 3, 2)
        assert [timeline.at(t) for t in range(5)] == [0, 1, 2, 1, 1]

    def test_adding_a_change_leaves_the_original_alone(self) -> None:
        usual = Timeline(0)
        usual.since(0, 1)
        assert usual.at(0) == 0

    def test_a_list_gives_a_value_for_every_period(self) -> None:
        timeline = Timeline(0.0).following([0.1, 0.2])
        assert [timeline.at(t) for t in range(3)] == [0.1, 0.2, 0.0]

    def test_can_be_moved(self) -> None:
        timeline = Timeline(0).during(2, 4, 1, "a change")
        assert [timeline.delayed(1).at(t) for t in range(6)] == [0, 0, 0, 1, 1, 0]
        # Already in force when the run begins
        assert [timeline.delayed(-3).at(t) for t in range(2)] == [1, 0]
        assert timeline.delayed(1).changes[0].note == "a change"

    def test_a_change_must_take_time(self) -> None:
        with pytest.raises(ValueError, match="end after it starts"):
            Timeline(0).during(3, 3, 1)


class TestTaxes:
    def test_flat(self) -> None:
        assert FlatTax(0.2).due(50.0) == 10.0

    def test_bands_tax_only_the_part_in_each(self) -> None:
        tax = BandedTax(((0, 0.0), (100, 0.2), (200, 0.4)))
        due = [tax.due(amount) for amount in (50.0, 100.0, 150.0, 250.0)]
        assert due == pytest.approx([0.0, 0.0, 10.0, 40.0])
        many = tax.due(np.array([50.0, 100.0, 150.0, 250.0]))
        np.testing.assert_allclose(many, due)

    @pytest.mark.parametrize(
        "tax", [FlatTax(0.05), BandedTax(((0, 0.0), (100, 0.05), (300, 0.12)))]
    )
    @pytest.mark.parametrize("share", [1.0, 0.1])
    def test_largest_purchase_spends_all_the_money(self, tax, share) -> None:
        price = largest_purchase(tax, 500.0, share)
        assert share * price + tax.due(price) == pytest.approx(500.0)

    def test_nothing_can_be_bought_without_money(self) -> None:
        assert largest_purchase(FlatTax(0.05), -10.0) == 0.0


class TestRateRules:
    NORMAL = Economy(inflation=0.02, slack=0.0, last_rate=0.03)

    def test_taylor_rule_answers_inflation_and_slack(self) -> None:
        rule = TaylorRule(neutral=0.01, smoothing=0.0)
        assert rule.rate(self.NORMAL) == pytest.approx(0.03)
        inflation = dataclasses.replace(self.NORMAL, inflation=0.04)
        assert rule.rate(inflation) == pytest.approx(0.06)
        slack = dataclasses.replace(self.NORMAL, slack=0.02)
        assert rule.rate(slack) == pytest.approx(0.02)

    def test_taylor_rule_moves_slowly_and_within_limits(self) -> None:
        crisis = Economy(inflation=-0.5, slack=0.1, last_rate=0.05)
        assert TaylorRule(smoothing=0.9).rate(crisis) == 0.001
        boom = Economy(inflation=0.5, slack=0.0, last_rate=0.05)
        assert TaylorRule(ceiling=0.1).rate(boom) == 0.1
        assert 0.03 < TaylorRule().rate(Economy(0.05, 0.0, 0.03)) < 0.04

    def test_taylor_rule_can_ignore_leaps_in_prices(self) -> None:
        rule = TaylorRule(noisy_prices=True)
        leaps = [Economy(inflation, 0.0, 0.03) for inflation in (0.02, 0.9)]
        assert rule.rate(leaps[0]) == rule.rate(leaps[1])

    def test_held_and_raised(self) -> None:
        assert HeldRate(0.05).rate(self.NORMAL) == 0.05
        assert RaisedRate(HeldRate(0.05), 0.01).rate(self.NORMAL) == pytest.approx(0.06)


class TestLoanLimits:
    def test_stress_test_leaves_payments_affordable(self) -> None:
        limit = StressTest(margin=0.03, share=0.40, months=300)
        loan = limit.multiple(0.03) * 60_000
        monthly = 0.06 / 12
        payment = loan * monthly / (1 - (1 + monthly) ** -300)
        assert payment == pytest.approx(0.40 * 60_000 / 12)

    def test_stress_test_works_without_interest(self) -> None:
        limit = StressTest(margin=0.0, share=0.5, months=240)
        assert limit.multiple(0.0) == pytest.approx(10.0)  # half of pay, 20 years

    def test_the_strictest_limit_counts(self) -> None:
        limit = Strictest((IncomeLimit(4.5), StressTest()))
        assert limit.multiple(0.01) == 4.5
        assert limit.multiple(0.10) < 4.5


#: A change to each rule that every run should feel
CHANGES: EconomyRules = {
    "income_tax": Timeline(FlatTax(0.5)),
    "profits_tax": Timeline(FlatTax(0.9)),
    "stamp_duty": Timeline(FlatTax(0.5)),
    "public_spending": Timeline(0.1),
    "benefit_rate": Timeline(0.9),
    "rate_rule": Timeline(HeldRate(0.10)),
    # Banks have about 100 times more capital than loans, so it takes a lot
    "capital_requirement": Timeline(5.0),
    "loan_limit": Timeline(IncomeLimit(0.0)),
    "max_loan_to_value": Timeline(0.0),
    "mortgage_rate": Timeline(0.15),
    "pay_growth": Timeline(0.1),
    "buyer_search": Timeline(1.0),
}
UK_CHANGES: UKEconomyRules = {
    "income_tax": Timeline(FlatTax(0.5)),
    "profits_tax": Timeline(FlatTax(0.9)),
    "sales_tax": Timeline(0.5),
    "public_spending": Timeline(0.1),
    "extra_transfers": Timeline(0.05),
    "benefit_rate": Timeline(0.9),
    "rate_rule": Timeline(HeldRate(0.10)),
    "capital_requirement": Timeline(0.5),
    "loan_limit": Timeline(IncomeLimit(0.0)),
    "import_price_rise": Timeline(0.5),
}


class TestEveryRuleReachesItsModel:
    @pytest.mark.parametrize("name", CHANGES)
    def test_simulation(self, name: str) -> None:
        change: Any = {name: dict(CHANGES)[name]}
        runs = [_simulation(**rules).run(6).records for rules in ({}, change)]
        assert runs[0] != runs[1]

    @pytest.mark.parametrize("name", UK_CHANGES)
    def test_uk_economy(self, name: str) -> None:
        change: Any = {name: dict(UK_CHANGES)[name]}
        runs = [UKEconomy(SMALL_UK, **rules) for rules in ({}, change)]
        records = [[economy.step() for _ in range(6)] for economy in runs]
        assert records[0] != records[1]

    @pytest.mark.parametrize(
        ("economy", "rules", "changes"),
        [
            (Simulation, EconomyRules, CHANGES),
            (UKEconomy, UKEconomyRules, UK_CHANGES),
        ],
    )
    def test_none_is_forgotten(self, economy, rules, changes) -> None:
        """The constructor, the dict to pass rules on and these tests must agree."""
        parameters = inspect.signature(economy).parameters.values()
        accepted = {p.name for p in parameters if p.kind is p.KEYWORD_ONLY}
        assert accepted == rules.__annotations__.keys() == changes.keys()

    def test_unknown_rules_are_refused(self) -> None:
        duty: Any = {"stamp_duty": Timeline(FlatTax(0.02))}
        with pytest.raises(TypeError, match="stamp_duty"):
            UKEconomy(SMALL_UK, **duty)
        with pytest.raises(TypeError, match="stamp_duty"):
            simulate(SMALL_UK, quarters=1, **duty)
        with pytest.raises(TypeError, match="stamp_duty"):
            FinancialSimulation(**duty)
        sales: Any = {"sales_tax": Timeline(0.2)}
        with pytest.raises(TypeError, match="sales_tax"):
            Simulation(SMALL, **sales)
        with pytest.raises(TypeError, match="sales_tax"):
            create_sector_representative_simulation(n_households=300, **sales)


class OneOffLevy:
    """A tax that the models know nothing about: a fixed sum from high earners."""

    def due(self, amount):
        return np.where(amount > 5_000.0, 1_000.0, 0.0) + 0.1 * amount


class TestRulesWorkInAnyModel:
    def test_the_same_tax_rise_runs_in_both_economies(self) -> None:
        rise = Timeline(FlatTax(0.2)).during(2, 4, FlatTax(0.3))
        simulation, plain = _simulation(income_tax=rise), _simulation()
        revenue = []
        for _ in range(5):
            for sim in (simulation, plain):
                sim.step()
            revenue.append(simulation.government.tax_revenue)
            revenue[-1] /= plain.government.tax_revenue
        assert revenue[:2] == [1.0, 1.0]
        assert min(revenue[2:4]) > 1.2
        assert revenue[4] == pytest.approx(1.0, abs=0.05)

        # The usual rate of the toy economy is higher
        rise = Timeline(FlatTax(0.3)).during(2, 4, FlatTax(0.4))
        runs = [UKEconomy(SMALL_UK, 1, income_tax=rise), UKEconomy(SMALL_UK, 1)]
        spending = [[e.step()["consumption_real"] for _ in range(5)] for e in runs]
        assert spending[0][:2] == spending[1][:2]
        assert spending[0][3] < 0.99 * spending[1][3]

    def test_a_new_rule_needs_no_change_to_the_models(self) -> None:
        levy: Any = Timeline(OneOffLevy())
        simulation = _simulation(income_tax=levy)
        assert simulation.run(3).records[-1].gdp > 0
        paid = simulation.government.collect_income_tax(20_000.0)
        assert paid == pytest.approx(3_000.0)
        assert UKEconomy(SMALL_UK, income_tax=levy).step()["gdp_real"] > 0

    def test_stamp_duty_can_have_bands(self) -> None:
        bands = BandedTax(((0, 0.0), (250_000, 0.05), (925_000, 0.10)))
        simulation = _simulation(stamp_duty=Timeline(bands))
        result = simulation.run(8)
        assert sum(r.housing_transactions for r in result.records) > 0

    def test_the_usual_rules_are_those_of_the_settings(self) -> None:
        fiscal = SMALL.fiscal_rule
        same = _simulation(
            income_tax=Timeline(FlatTax(fiscal.tax_rate_income_base)),
            profits_tax=Timeline(FlatTax(fiscal.tax_rate_corporate)),
            rate_rule=Timeline(SMALL.rate_rule),
            loan_limit=Timeline(SMALL.loan_limit),
        )
        assert same.run(4).records == _simulation().run(4).records


class TestSimulation:
    def test_policy_rate_can_be_held(self) -> None:
        held = Timeline(SMALL.rate_rule).during(1, 3, HeldRate(0.05))
        rates = [r.policy_rate for r in _simulation(rate_rule=held).run(5).records]
        assert rates[1:3] == [0.05, 0.05]
        assert 0.01 < rates[4] < rates[3] < 0.05  # the rule returns to normal slowly

    def test_planned_spending_returns_after_a_cut(self) -> None:
        rule = dataclasses.replace(SMALL.fiscal_rule, active=False)
        settings = dataclasses.replace(SMALL, fiscal_rule=rule)
        simulation = _simulation(
            settings, public_spending=Timeline(0.4).during(1, 2, 0.3)
        )
        ratios = []
        for _ in range(3):
            simulation.step()
            ratios.append(simulation.government.spending_ratio)
        assert ratios == pytest.approx([0.4, 0.3, 0.4])

    def test_pay_and_rents_can_rise_from_outside(self) -> None:
        growth = Timeline(0.0).during(0, 1, 0.5)
        wages, rents = [], []
        for simulation in (_simulation(), _simulation(pay_growth=growth)):
            before = simulation.properties[0].rental_value
            wages.append(simulation.run(1).records[0].average_wage)
            rents.append(simulation.properties[0].rental_value / before)
        assert wages[1] == pytest.approx(1.5 * wages[0], rel=0.01)
        assert rents == pytest.approx([1.0, 1.5])


def test_haircuts_can_be_held() -> None:
    config = FinancialMarketConfig()
    rule = Timeline(usual_haircuts(config.margin)).during(3, 5, HeldHaircuts())
    simulation = FinancialSimulation.from_config(config, haircut_rule=rule)
    haircuts = [r.mean_haircut for r in simulation.run(6).records]
    assert haircuts[2] == haircuts[3] == haircuts[4]
    assert len({haircuts[0], haircuts[1], haircuts[2], haircuts[5]}) == 4
