"""Tests for ABM market mechanisms."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from companies_house_abm.abm.agents.bank import Bank
from companies_house_abm.abm.agents.firm import Firm
from companies_house_abm.abm.agents.government import Government
from companies_house_abm.abm.agents.household import Household
from companies_house_abm.abm.base import ConfiguredModel
from companies_house_abm.abm.config import (
    CreditMarketConfig,
    LaborMarketConfig,
    ModelConfig,
)
from companies_house_abm.abm.markets.credit import CreditMarket
from companies_house_abm.abm.markets.goods import GoodsMarket
from companies_house_abm.abm.markets.labor import LaborMarket

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _model(**settings: Any) -> ConfiguredModel[ModelConfig]:
    """A model without agents, to give the settings."""
    return ConfiguredModel(ModelConfig(**settings))


def _make_firms(n: int = 3) -> list[Firm]:
    firms = []
    for _ in range(n):
        firm = Firm(
            _model(),
            sector="manufacturing",
            employees=10,
            wage_bill=10_000.0,
            turnover=50_000.0,
            capital=100_000.0,
            cash=20_000.0,
            equity=120_000.0,
        )
        firm.inventory = 100.0
        firm.price = 10.0
        firms.append(firm)
    return firms


def _make_households(n: int = 10) -> list[Household]:
    return [
        Household(
            _model(),
            income=2000.0,
            wealth=5000.0,
            mpc=0.8,
            employed=False,
        )
        for i in range(n)
    ]


def _make_banks(n: int = 2) -> list[Bank]:
    return [
        Bank(
            _model(),
            capital=1_000_000.0,
            reserves=100_000.0,
            loans=500_000.0,
        )
        for i in range(n)
    ]


# ---------------------------------------------------------------------------
# GoodsMarket
# ---------------------------------------------------------------------------


class TestGoodsMarket:
    def test_init(self):
        market = GoodsMarket(_model())
        assert market.total_sales == 0.0
        assert market.average_price == 1.0

    def test_clear_no_agents(self):
        market = GoodsMarket(_model())
        market.set_agents([], [])
        state = market.clear()
        assert state["total_sales"] == 0.0

    def test_clear_with_agents(self):
        firms = _make_firms(2)
        households = _make_households(5)
        # Set household consumption
        for hh in households:
            hh.consumption = 100.0

        market = GoodsMarket(_model())
        market.set_agents(firms, households)
        state = market.clear()
        assert state["total_sales"] > 0
        assert "inflation" in state
        assert "average_price" in state

    def test_clear_updates_firm_turnover(self):
        firms = _make_firms(1)
        firms[0].inventory = 1000.0
        firms[0].price = 5.0

        households = _make_households(3)
        for hh in households:
            hh.consumption = 500.0

        market = GoodsMarket(_model())
        market.set_agents(firms, households)
        market.clear()
        # Firm turnover should be updated
        assert firms[0].turnover >= 0.0

    def test_clear_with_government(self):
        firms = _make_firms(2)
        households = _make_households(3)
        for hh in households:
            hh.consumption = 100.0
        gov = Government(_model())
        gov.expenditure = 500.0

        market = GoodsMarket(_model())
        market.set_agents(firms, households, gov)
        state = market.clear()
        assert state["total_sales"] > 0

    def test_bankrupt_firms_excluded(self):
        firms = _make_firms(2)
        firms[0].bankrupt = True
        firms[0].inventory = 1000.0
        firms[1].inventory = 100.0
        firms[1].price = 10.0

        households = _make_households(2)
        for hh in households:
            hh.consumption = 50.0

        market = GoodsMarket(_model())
        market.set_agents(firms, households)
        market.clear()
        # Bankrupt firm's inventory should be unchanged
        assert firms[0].inventory == 1000.0

    def test_buyers_move_on_from_a_sold_out_firm(self):
        small, large = _make_firms(2)
        small.inventory, large.inventory = 1.0, 99.0
        small.price = 9.0  # cheaper, so buyers try it first
        (buyer,) = _make_households(1)
        buyer.consumption = 900.0

        market = GoodsMarket(_model())
        market.set_agents([small, large], [buyer])
        market.clear()
        assert small.turnover == pytest.approx(9.0)
        assert market.total_sales == pytest.approx(900.0)

    def test_nobody_pays_for_goods_that_were_not_there(self):
        firms = _make_firms(1)  # has goods worth 1,000
        (buyer,) = _make_households(1)
        buyer.consumption = 1500.0
        gov = Government(_model())
        gov.expenditure = 500.0

        market = GoodsMarket(_model())
        market.set_agents(firms, [buyer], gov)
        market.clear()
        assert firms[0].turnover == pytest.approx(1000.0)
        assert buyer.consumption == pytest.approx(750.0)
        assert buyer.wealth == pytest.approx(5000.0 + 750.0)
        assert gov.expenditure == pytest.approx(250.0)

        firms[0].bankrupt = True
        buyer.consumption, buyer.wealth = 100.0, 0.0
        market.clear()
        assert (buyer.consumption, buyer.wealth) == (0.0, 100.0)

    def test_inflation_computed(self):
        firms = _make_firms(2)
        households = _make_households(3)
        for hh in households:
            hh.consumption = 100.0

        market = GoodsMarket(_model())
        market.set_agents(firms, households)
        # First clearing sets baseline
        market.clear()
        # Adjust prices
        for f in firms:
            f.price *= 1.1
            f.inventory = 100.0
        # Second clearing shows inflation
        state = market.clear()
        assert isinstance(state["inflation"], float)

    def test_get_state(self):
        market = GoodsMarket(_model())
        state = market.get_state()
        assert "total_sales" in state
        assert "average_price" in state
        assert "excess_demand" in state
        assert "inflation" in state


# ---------------------------------------------------------------------------
# LaborMarket
# ---------------------------------------------------------------------------


class TestLaborMarket:
    def test_init(self):
        market = LaborMarket(_model())
        assert market.total_employed == 0
        assert market.unemployment_rate == 0.0

    def test_clear_no_agents(self):
        market = LaborMarket(_model())
        market.set_agents([], [])
        state = market.clear()
        assert state["total_employed"] == 0

    def test_clear_deterministic(self):
        """Test matching without random separations."""
        firms = _make_firms(2)
        for f in firms:
            f.vacancies = 3

        households = _make_households(5)
        market = LaborMarket(_model())
        market.set_agents(firms, households)
        state = market.clear()

        # Without RNG, no separations happen, but matching still works
        assert state["total_matches"] >= 0

    def test_clear_with_rng(self):
        """Test matching with stochastic separations."""
        firms = _make_firms(2)
        for f in firms:
            f.vacancies = 5

        households = _make_households(8)
        # Make some employed
        for i in range(4):
            households[i].become_employed(str(firms[i % 2].unique_id), 1000.0)

        rng = np.random.default_rng(42)
        config = LaborMarketConfig(matching_efficiency=0.5, separation_rate=0.1)
        market = LaborMarket(_model(labor_market=config))
        market.set_agents(firms, households, rng)
        state = market.clear()
        assert "unemployment_rate" in state
        assert "average_wage" in state

    def test_matching_produces_employment(self):
        firms = _make_firms(2)
        for f in firms:
            f.vacancies = 5
            f.wage_rate = 2000.0

        households = _make_households(6)
        rng = np.random.default_rng(42)
        config = LaborMarketConfig(matching_efficiency=1.0, separation_rate=0.0)
        market = LaborMarket(_model(labor_market=config))
        market.set_agents(firms, households, rng)
        state = market.clear()
        assert state["total_matches"] > 0

    def test_layoffs_and_failures_reach_the_workers(self):
        model = _model()  # shared, so that the firms have different ids
        shrinking, failed = (
            Firm(model, employees=10, wage_bill=10_000.0) for _ in range(2)
        )
        shrinking.layoffs = 4
        failed.bankrupt = True
        households = _make_households(20)
        for i, household in enumerate(households):
            employer = shrinking if i < 10 else failed
            household.become_employed(str(employer.unique_id), 1000.0 + i)

        market = LaborMarket(
            _model(labor_market=LaborMarketConfig(separation_rate=0.0))
        )
        market.set_agents([shrinking, failed], households, np.random.default_rng(0))
        market.clear()
        employed = [h for h in households if h.employed]
        assert {h.employer_id for h in employed} == {str(shrinking.unique_id)}
        assert (shrinking.employees, failed.employees) == (6, 0)
        assert market.total_separations == 14

    def test_all_firms_can_hire_when_workers_are_scarce(self):
        model = _model(labor_market=LaborMarketConfig(separation_rate=0.0))
        firms = [Firm(model, employees=10, wage_bill=10_000.0) for _ in range(4)]
        for firm in firms:
            firm.vacancies = 100
        market = LaborMarket(model)
        market.set_agents(firms, _make_households(200), np.random.default_rng(0))
        market.clear()
        hired = [firm.employees - 10 for firm in firms]
        assert sum(hired) == market.total_matches < 150
        assert min(hired) > 0.5 * max(hired)

    def test_no_vacancies_no_matches(self):
        firms = _make_firms(2)
        for f in firms:
            f.vacancies = 0

        households = _make_households(5)
        rng = np.random.default_rng(42)
        market = LaborMarket(_model())
        market.set_agents(firms, households, rng)
        state = market.clear()
        assert state["total_matches"] == 0

    def test_get_state(self):
        market = LaborMarket(_model())
        state = market.get_state()
        expected = {
            "total_employed",
            "total_unemployed",
            "unemployment_rate",
            "average_wage",
            "total_matches",
            "total_separations",
        }
        assert set(state.keys()) == expected


# ---------------------------------------------------------------------------
# CreditMarket
# ---------------------------------------------------------------------------


class TestCreditMarket:
    def test_init(self):
        market = CreditMarket(_model())
        assert market.total_lending == 0.0

    def test_clear_no_agents(self):
        market = CreditMarket(_model())
        market.set_agents([], [])
        state = market.clear()
        assert state["total_lending"] == 0.0

    def test_clear_no_credit_needed(self):
        firms = _make_firms(3)
        banks = _make_banks(1)
        market = CreditMarket(_model())
        market.set_agents(firms, banks)
        state = market.clear()
        assert state["total_applications"] == 0

    def test_clear_with_credit_demand(self):
        firms = _make_firms(3)
        # Make one firm need credit
        firms[0].cash = -10_000.0
        banks = _make_banks(1)
        banks[0].interest_rate = 0.05

        market = CreditMarket(_model())
        market.set_agents(firms, banks)
        state = market.clear()
        assert state["total_applications"] >= 1

    def test_credit_rationing(self):
        firms = _make_firms(3)
        firms[0].cash = -100_000.0
        firms[0].equity = 1_000.0  # low equity → rejected

        banks = _make_banks(1)
        banks[0].interest_rate = 0.05

        config = CreditMarketConfig(rationing=True)
        market = CreditMarket(_model(credit_market=config))
        market.set_agents(firms, banks)
        state = market.clear()
        assert state["total_rejections"] >= 0

    def test_no_rationing(self):
        firms = _make_firms(2)
        firms[0].cash = -10_000.0
        firms[0].equity = 100.0

        banks = _make_banks(1)
        banks[0].interest_rate = 0.05

        config = CreditMarketConfig(rationing=False)
        market = CreditMarket(_model(credit_market=config))
        market.set_agents(firms, banks)
        state = market.clear()
        # Without rationing, loan should still go through
        assert state["total_approvals"] >= 1

    def test_bankrupt_firms_excluded(self):
        firms = _make_firms(2)
        firms[0].cash = -10_000.0
        firms[0].bankrupt = True

        banks = _make_banks(1)
        market = CreditMarket(_model())
        market.set_agents(firms, banks)
        state = market.clear()
        # Bankrupt firm shouldn't apply
        assert state["total_applications"] == 0

    def test_get_state(self):
        market = CreditMarket(_model())
        state = market.get_state()
        expected = {
            "total_lending",
            "total_applications",
            "total_approvals",
            "total_rejections",
            "average_rate",
            "total_defaults",
            "interest_paid",
        }
        assert set(state.keys()) == expected

    def _market(self, n_firms: int, n_banks: int):
        firms, banks = _make_firms(n_firms), _make_banks(n_banks)
        for bank in banks:
            bank.loans = 0.0
            bank.interest_rate = 0.08
        market = CreditMarket(_model())
        market.set_agents(firms, banks)
        return market, firms, banks

    def test_firms_pay_interest_and_repay_what_they_can(self):
        market, firms, banks = self._market(2, 1)
        for firm, cash in zip(firms, (30_000.0, 500_000.0), strict=True):
            firm.debt, firm.cash = 100_000.0, cash
        banks[0].loans = 200_000.0
        state = market.clear()
        assert [firm.interest for firm in firms] == [2_000.0, 2_000.0]
        assert state["interest_paid"] == 4_000.0
        assert [firm.debt for firm in firms] == [70_000.0, 0.0]
        assert [firm.cash for firm in firms] == [0.0, 400_000.0]
        assert banks[0].loans == 70_000.0

    def test_each_firm_has_one_bank(self):
        market, firms, banks = self._market(4, 2)
        for _ in range(2):
            firms[2].cash = firms[3].cash = -10_000.0
            market.clear()
        assert banks[0].loans == firms[2].debt == 20_000.0
        assert banks[1].loans == firms[3].debt == 20_000.0

    def test_the_bank_of_a_failed_firm_writes_off_its_loan(self):
        market, firms, banks = self._market(2, 2)
        firms[1].debt = banks[1].loans = 50_000.0
        firms[1].bankrupt = True
        assert market.clear()["total_defaults"] == 1
        assert (banks[0].non_performing_loans, banks[0].loans) == (0.0, 0.0)
        assert (banks[1].non_performing_loans, banks[1].loans) == (50_000.0, 0.0)
        assert market.clear()["total_defaults"] == 0  # only once
        assert banks[1].non_performing_loans == 0.0
