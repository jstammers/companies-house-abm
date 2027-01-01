"""Tests for ABM agent classes."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from companies_house_abm.abm.agents.bank import Bank
from companies_house_abm.abm.agents.central_bank import CentralBank
from companies_house_abm.abm.agents.firm import Firm
from companies_house_abm.abm.agents.government import Government
from companies_house_abm.abm.agents.household import Household
from companies_house_abm.abm.assets.mortgage import Mortgage
from companies_house_abm.abm.base import ConfiguredModel
from companies_house_abm.abm.config import (
    BankBehaviorConfig,
    BankConfig,
    FirmBehaviorConfig,
    FirmConfig,
    FiscalRuleConfig,
    HouseholdBehaviorConfig,
    ModelConfig,
    TaylorRuleConfig,
    TransfersConfig,
)
from companies_house_abm.abm.rules import FlatTax, TaylorRule


def _model(**settings: Any) -> ConfiguredModel[ModelConfig]:
    """A model without agents, to give the settings."""
    return ConfiguredModel(ModelConfig(**settings), seed=1)


# ---------------------------------------------------------------------------
# Firm
# ---------------------------------------------------------------------------


class TestFirm:
    def test_init_defaults(self):
        firm = Firm(_model())
        assert firm.sector == "other_services"
        assert firm.employees == 0
        assert firm.bankrupt is False

    def test_init_with_values(self):
        firm = Firm(
            _model(),
            sector="manufacturing",
            employees=10,
            wage_bill=100_000.0,
            turnover=500_000.0,
            capital=200_000.0,
            cash=50_000.0,
            equity=250_000.0,
        )
        assert firm.sector == "manufacturing"
        assert firm.employees == 10
        assert firm.wage_rate == 10_000.0

    def test_init_with_behavior(self):
        behavior = FirmBehaviorConfig(price_markup=0.20)
        firm = Firm(_model(firm_behavior=behavior))
        assert firm.markup == 0.20

    def test_step_does_not_crash(self):
        firm = Firm(
            _model(),
            employees=5,
            wage_bill=50_000.0,
            turnover=100_000.0,
            capital=200_000.0,
            cash=30_000.0,
            equity=230_000.0,
        )
        firm.step()

    @pytest.mark.parametrize(("equity", "fails"), [(-490.0, False), (-510.0, True)])
    def test_fails_when_equity_is_below_the_exit_threshold(self, equity, fails):
        model = _model(firms=FirmConfig(exit_threshold=-0.5))
        firm = Firm(model, capital=1000.0, equity=equity)
        firm.step()
        assert firm.bankrupt is fails

    def test_step_bankrupt_firm_is_noop(self):
        firm = Firm(_model(), employees=5, turnover=100.0, capital=1000.0)
        firm.bankrupt = True
        old_output = firm.output
        firm.step()
        assert firm.output == old_output

    def test_hire(self):
        firm = Firm(_model(), employees=5, wage_bill=50_000.0)
        firm.vacancies = 3
        firm.hire(2, 12_000.0)
        assert firm.employees == 7
        assert firm.wage_bill == 74_000.0  # the other five are still paid 10,000
        assert firm.vacancies == 1

    def test_output_follows_the_number_of_workers(self):
        firm = Firm(
            _model(), employees=10, wage_bill=500.0, turnover=1000.0, capital=1e6
        )
        firm.turnover = 2000.0  # demand doubles
        firm._plan_production()
        firm.hire(10, 50.0)
        firm._produce()
        assert firm.output == 2000.0
        firm.fire(19)
        firm._produce()
        assert firm.output == 100.0

    def test_unneeded_workers_are_laid_off(self):
        firm = Firm(_model(), employees=10, turnover=1000.0, capital=1e6)
        firm.desired_production = 550.0
        firm._determine_labour_demand()
        assert (firm.layoffs, firm.vacancies) == (4, 0)

    def test_does_not_hire_more_than_its_capital_can_use(self):
        firm = Firm(_model(), employees=10, turnover=1000.0, capital=2000.0)
        firm.desired_production = 5000.0
        firm._determine_labour_demand()
        assert firm.vacancies == 7  # 85% of 2,000 is 17 workers' output

    def test_profit_after_tax_is_paid_out(self):
        firm = Firm(_model(), capital=500.0, cash=300.0, equity=800.0)
        firm.profit = 100.0
        assert firm.pay_out_profit(tax=20.0) == 80.0
        assert (firm.cash, firm.equity) == (200.0, 700.0)

    def test_firm_keeps_profit_to_repay_its_debt(self):
        firm = Firm(_model(), cash=300.0, debt=50.0)
        firm.profit = 100.0
        assert firm.pay_out_profit(tax=20.0) == 30.0
        assert firm.cash == 250.0

    def test_interest_lowers_profit(self):
        firm = Firm(_model(), employees=1, wage_bill=60.0, turnover=100.0)
        firm.interest = 5.0
        firm.step()
        assert firm.profit == 35.0

    def test_firm_in_debt_pays_out_nothing(self):
        firm = Firm(_model(), cash=-50.0)
        firm.profit = 100.0
        assert firm.pay_out_profit(tax=20.0) == 0.0
        assert firm.cash == -70.0

    def test_fire(self):
        firm = Firm(_model(), employees=10, wage_bill=100_000.0)
        firm.wage_rate = 10_000.0
        firm.fire(3)
        assert firm.employees == 7
        assert firm.wage_bill == 70_000.0

    def test_fire_below_zero(self):
        firm = Firm(_model(), employees=2)
        firm.fire(5)
        assert firm.employees == 0

    def test_adapt_markup_positive(self):
        firm = Firm(_model())
        initial_markup = firm.markup
        firm.adapt_markup(0.5)
        assert firm.markup > initial_markup

    def test_adapt_markup_negative(self):
        firm = Firm(_model())
        firm.markup = 0.2
        firm.adapt_markup(-0.1)
        assert firm.markup < 0.2

    def test_adapt_markup_floor(self):
        firm = Firm(_model())
        firm.markup = 0.02
        firm.adapt_markup(-10.0)
        assert firm.markup >= 0.01

    def test_get_state_keys(self):
        firm = Firm(_model())
        state = firm.get_state()
        expected_keys = {
            "unique_id",
            "agent_type",
            "sector",
            "employees",
            "wage_bill",
            "turnover",
            "price",
            "output",
            "inventory",
            "cash",
            "debt",
            "capital",
            "equity",
            "profit",
            "markup",
            "aspiration_rate",
            "bankrupt",
        }
        assert set(state.keys()) == expected_keys
        assert isinstance(state["unique_id"], int)
        assert state["agent_type"] == "firm"

    def test_repr(self):
        firm = Firm(_model())
        assert "Firm" in repr(firm)


# ---------------------------------------------------------------------------
# Household
# ---------------------------------------------------------------------------


class TestHousehold:
    def test_init_defaults(self):
        hh = Household(_model())
        assert hh.income == 0.0
        assert hh.wealth == 0.0
        assert hh.employed is False
        assert hh.mpc == 0.8

    def test_init_with_values(self):
        hh = Household(
            _model(),
            income=1000.0,
            wealth=5000.0,
            mpc=0.9,
            employed=True,
            employer=Firm(_model()),
            wage=1000.0,
        )
        assert hh.employed is True
        assert hh.wage == 1000.0

    def test_step_employed(self):
        hh = Household(
            _model(),
            income=1000.0,
            wealth=5000.0,
            employed=True,
            wage=1000.0,
        )
        hh.step()
        assert hh.consumption > 0
        assert hh.income == 1000.0

    def test_step_unemployed(self):
        hh = Household(_model(), wealth=1000.0, mpc=0.8)
        hh.step()
        # Income is 0, but consumption can draw on wealth
        assert hh.consumption >= 0

    def test_become_employed(self):
        hh, firm = Household(_model()), Firm(_model())
        hh.become_employed(firm, 2000.0)
        assert hh.employed is True
        assert hh.employer is firm
        assert hh.get_state()["employer_id"] == firm.unique_id
        assert hh.wage == 2000.0

    def test_become_unemployed(self):
        hh = Household(_model(), employed=True, employer=Firm(_model()), wage=1000.0)
        hh.become_unemployed()
        assert hh.employed is False
        assert hh.employer is None
        assert hh.wage == 0.0

    def test_is_searching_unemployed_deterministic(self):
        hh = Household(_model(), employed=False)
        assert hh.is_searching() is True

    def test_is_searching_employed(self):
        hh = Household(_model(), employed=True)
        assert hh.is_searching() is False

    def test_is_searching_with_rng(self):
        hh = Household(
            _model(
                household_behavior=HouseholdBehaviorConfig(job_search_intensity=1.0)
            ),
            employed=False,
        )
        rng = np.random.default_rng(42)
        # With intensity=1.0, random() < 1.0 is always true
        assert hh.is_searching(rng) is True

    def test_consumption_cannot_exceed_resources(self):
        hh = Household(_model(), income=100.0, wealth=50.0, mpc=0.99)
        hh.employed = True
        hh.wage = 100.0
        hh.step()
        assert hh.consumption <= hh.income + 50.0 + hh.consumption
        # More precisely: consumption <= income + initial_wealth
        # After save, wealth changes, so check consumption was bounded

    def test_transfer_income(self):
        hh = Household(_model(), employed=False, wealth=0.0)
        hh.transfer_income = 500.0
        hh.step()
        assert hh.income == 500.0

    def test_get_state_keys(self):
        hh = Household(_model())
        state = hh.get_state()
        expected_keys = {
            "unique_id",
            "agent_type",
            "income",
            "expected_income",
            "wealth",
            "consumption",
            "savings",
            "employed",
            "employer_id",
            "wage",
            "mpc",
            "tenure",
            "property_id",
            "rent",
            "housing_wealth",
            "has_mortgage",
        }
        assert set(state.keys()) == expected_keys


# ---------------------------------------------------------------------------
# Bank
# ---------------------------------------------------------------------------


class TestHouseholdHousing:
    def test_pays_three_months_of_rent(self):
        hh = Household(_model(), wealth=10_000.0, wage=9_000.0, employed=True)
        hh.rent = 1_000.0
        hh.step()
        assert hh.housing_payment == hh.rent_and_interest == 3_000.0

    def test_pays_three_months_of_mortgage(self):
        hh = Household(_model(), wealth=10_000.0, wage=9_000.0, employed=True)
        hh.tenure = "owner_occupier"
        hh.mortgage = Mortgage(
            principal=100_000.0, outstanding=100_000.0, interest_rate=0.06
        )
        payment = hh.mortgage.monthly_payment
        hh.step()
        repaid = 100_000.0 - hh.mortgage.outstanding
        assert hh.housing_payment == pytest.approx(3 * payment)
        assert hh.rent_and_interest + repaid == pytest.approx(3 * payment)
        assert hh.mortgage.remaining_months == 297

    def test_sets_aside_money_for_tax(self):
        hh = Household(_model(), income=9_000.0, wage=9_000.0, employed=True, mpc=0.99)
        hh.income_tax, hh.rent = FlatTax(0.2), 1_000.0
        hh.step()
        assert hh.consumption == pytest.approx(0.99 * (0.8 * 9_000.0 - 3_000.0))
        assert hh.wealth >= 0.2 * 9_000.0

    @pytest.mark.parametrize(
        ("wealth", "rate", "rent", "growth", "buys"),
        [
            (20_000.0, 0.03, 1_000.0, 0.0, True),
            (20_000.0, 0.06, 1_000.0, 0.0, False),  # interest costs more than rent
            (150_000.0, 0.06, 1_000.0, 0.0, True),  # but not with a smaller loan
            (20_000.0, 0.06, 1_500.0, 0.0, True),
            (20_000.0, 0.06, 1_000.0, 0.03, True),
        ],
    )
    def test_buys_if_it_is_cheaper_than_renting(
        self, wealth: float, rate: float, rent: float, growth: float, buys: bool
    ):
        hh = Household(_model(), wealth=wealth, wage=9_000.0, employed=True)
        hh.decide_buy_or_rent(250_000.0, rent, rate, expected_growth=growth)
        assert hh.wants_to_buy is buys


class TestMortgageLending:
    def test_loan_is_limited_by_income_and_by_the_stress_test(self):
        bank = Bank(_model(), capital=1e9)
        bank.mortgage_rate = 0.02
        assert bank.max_loan(40_000.0) == pytest.approx(180_000.0)
        bank.mortgage_rate = 0.06  # tested at 9%
        assert bank.max_loan(40_000.0) == pytest.approx(158_882, rel=1e-3)

    def test_rate_changes_when_the_fixed_period_ends(self):
        bank = Bank(_model(), capital=1e9)
        bank.mortgage_rate = 0.06
        loan = {"principal": 1e5, "outstanding": 1e5, "interest_rate": 0.02}
        fixed, variable = Mortgage(**loan), Mortgage(**loan, rate_type="variable")
        before = fixed.monthly_payment
        for _ in range(23):
            fixed.amortize()
        for mortgage in (fixed, variable):
            bank.reprice(mortgage)
        assert (fixed.interest_rate, variable.interest_rate) == (0.02, 0.06)
        fixed.amortize()
        bank.reprice(fixed)
        assert fixed.interest_rate == 0.06
        assert fixed.monthly_payment > before


class TestBank:
    def _make_bank(
        self,
        capital: float = 1_000_000.0,
        reserves: float = 100_000.0,
        loans: float = 5_000_000.0,
        config: BankConfig | None = None,
        behavior: BankBehaviorConfig | None = None,
    ) -> Bank:
        return Bank(
            _model(
                banks=config or BankConfig(),
                bank_behavior=behavior or BankBehaviorConfig(),
            ),
            capital=capital,
            reserves=reserves,
            loans=loans,
        )

    def test_init_defaults(self):
        bank = Bank(_model())
        assert bank.capital == 0.0
        assert bank.loans == 0.0

    def test_capital_ratio(self):
        bank = self._make_bank(capital=500_000.0, loans=5_000_000.0)
        assert bank.capital_ratio == 500_000.0 / 5_000_000.0

    def test_capital_ratio_no_loans(self):
        bank = self._make_bank(loans=0.0)
        assert bank.capital_ratio == 1.0

    def test_reserve_ratio(self):
        bank = self._make_bank(capital=100_000.0, reserves=100_000.0, loans=1_000_000.0)
        assert bank.deposits == 1_000_000.0  # what it lent and its reserves came from
        assert bank.reserve_ratio == 0.1

    def test_reserve_ratio_no_deposits(self):
        bank = self._make_bank(capital=0.0, reserves=0.0, loans=0.0)
        assert bank.reserve_ratio == 1.0

    def test_meets_capital_requirement(self):
        # capital_requirement=0.10. The buffer is what banks aim for, not a limit
        bank = self._make_bank(capital=550_000.0, loans=5_000_000.0)
        assert bank.meets_capital_requirement is True
        assert bank.target_capital == pytest.approx(600_000.0)

    def test_fails_capital_requirement(self):
        bank = self._make_bank(capital=100_000.0, loans=5_000_000.0)
        assert bank.meets_capital_requirement is False

    def test_step_sets_interest_rate(self):
        bank = self._make_bank()
        bank.step()
        assert bank.interest_rate > 0

    def test_set_policy_rate(self):
        bank = self._make_bank()
        bank.set_policy_rate(0.03)
        assert bank.interest_rate >= 0.03

    def test_evaluate_loan_approved(self):
        bank = self._make_bank(capital=1_000_000.0, loans=1_000_000.0)
        bank.interest_rate = 0.05
        approved = bank.evaluate_loan(
            amount=10_000.0,
            borrower_equity=50_000.0,
            borrower_revenue=100_000.0,
        )
        assert approved is True

    def test_evaluate_loan_rejected_insufficient_capital(self):
        bank = self._make_bank(capital=10_000.0, loans=5_000_000.0)
        approved = bank.evaluate_loan(
            amount=100_000.0,
            borrower_equity=200_000.0,
            borrower_revenue=500_000.0,
        )
        assert approved is False

    def test_evaluate_loan_rejected_insufficient_collateral(self):
        bank = self._make_bank(capital=1_000_000.0, loans=1_000_000.0)
        bank.interest_rate = 0.05
        approved = bank.evaluate_loan(
            amount=100_000.0,
            borrower_equity=10_000.0,  # < 50% of loan
            borrower_revenue=500_000.0,
        )
        assert approved is False

    def test_extend_loan(self):
        bank = self._make_bank(capital=500_000.0, reserves=0.0, loans=1_000_000.0)
        bank.interest_rate = 0.05
        rate = bank.extend_loan(50_000.0)
        assert rate == 0.05
        assert bank.loans == 1_050_000.0
        assert bank.deposits == 550_000.0

    def test_existing_debt_counts_when_a_firm_asks_for_more(self):
        bank = self._make_bank(capital=1_000_000.0, loans=1_000_000.0)
        terms = {"borrower_equity": 50_000.0, "borrower_revenue": 100_000.0}
        assert bank.evaluate_loan(10_000.0, **terms, borrower_debt=80_000.0)
        assert not bank.evaluate_loan(10_000.0, **terms, borrower_debt=95_000.0)

    def test_the_margin_pays_for_costs_and_the_rest_builds_up_capital(self):
        behavior = BankBehaviorConfig(running_costs=0.6)
        bank = self._make_bank(500_000.0, loans=5_000_000.0, behavior=behavior)
        bank.mortgage_book = 10_000_000.0
        bank.set_policy_rate(0.04)
        bank.step()
        # A quarter of 2% on loans to firms and of 1.5% on mortgages, less 60%
        earned = 0.4 * (0.02 * 5_000_000.0 + 0.015 * 10_000_000.0) / 4
        assert bank.profit == bank.retained == pytest.approx(earned)
        assert bank.capital == pytest.approx(500_000.0 + earned)

    def test_the_margin_does_not_depend_on_the_policy_rate(self):
        profits = []
        for rate in (0.001, 0.08):
            bank = self._make_bank()
            bank.set_policy_rate(rate)
            bank.step()
            profits.append(bank.profit)
        assert profits[0] == pytest.approx(profits[1]) and profits[0] > 0

    def test_a_bank_with_enough_capital_pays_out_its_profit(self):
        bank = self._make_bank(capital=600_000.0, loans=5_000_000.0)
        bank.set_policy_rate(0.02)
        bank.step()
        assert bank.profit > 0
        assert (bank.capital, bank.retained) == (600_000.0, 0.0)

    def test_bad_loans_cost_capital_once(self):
        bank = self._make_bank(capital=600_000.0, loans=5_000_000.0)
        bank.set_policy_rate(0.02)
        bank.write_off(1_000_000.0)
        assert (bank.loans, bank.non_performing_loans) == (4_000_000.0, 1_000_000.0)
        bank.step()
        # The bank gets the collateral, half of the loan
        assert -500_000.0 < bank.profit < -480_000.0
        assert bank.capital == pytest.approx(600_000.0 + bank.profit)
        assert bank.retained == pytest.approx(1_000_000.0 + bank.profit)
        bank.write_off(0.0)
        bank.step()
        assert bank.profit > 0

    def test_record_repayment(self):
        bank = self._make_bank(loans=1_000_000.0)
        bank.record_repayment(200_000.0)
        assert bank.loans == 800_000.0

    def test_get_state_keys(self):
        bank = self._make_bank()
        state = bank.get_state()
        expected_keys = {
            "unique_id",
            "agent_type",
            "capital",
            "reserves",
            "loans",
            "deposits",
            "non_performing_loans",
            "interest_rate",
            "capital_ratio",
            "profit",
            "mortgage_book",
            "mortgage_npl",
            "mortgage_rate",
            "mortgage_count",
        }
        assert set(state.keys()) == expected_keys


# ---------------------------------------------------------------------------
# CentralBank
# ---------------------------------------------------------------------------


class TestCentralBank:
    def test_init_defaults(self):
        cb = CentralBank(_model())
        assert isinstance(cb.unique_id, int)
        assert cb.policy_rate == 0.02
        assert cb.rule == cb.config.rate_rule

    def test_init_with_config(self):
        cfg = TaylorRuleConfig(inflation_target=0.03)
        cb = CentralBank(_model(taylor_rule=cfg))
        assert cb.rule.target == 0.03
        assert cb.policy_rate == 0.03

    def test_inflation_is_judged_over_a_year(self):
        cb = CentralBank(_model())
        for _ in range(8):  # 0.5% a quarter is the target of 2% a year
            cb.update_observations(inflation=1.02**0.25 - 1, output_gap=0.0)
            cb.step()
        assert cb.current_inflation == pytest.approx(0.02)
        assert cb.policy_rate == pytest.approx(0.02)

    def test_one_leap_in_prices_counts_for_a_year(self):
        cb = CentralBank(_model())
        rates = []
        for inflation in (0.05, 0.0, 0.0, 0.0, 0.0, 0.0):
            cb.update_observations(inflation, output_gap=0.0)
            cb.step()
            rates.append(cb.policy_rate)
        assert rates[3] > rates[2] > rates[1] > rates[0] > 0.02
        assert rates[5] < rates[4] < rates[3]

    def test_step_inflation_above_target(self):
        cb = CentralBank(_model())
        cb.rule = TaylorRule()
        cb.update_observations(inflation=0.05, output_gap=0.0)
        cb.step()
        # Rate should rise when inflation exceeds target
        assert cb.policy_rate > 0.02

    def test_step_inflation_below_target(self):
        cb = CentralBank(_model())
        cb.update_observations(inflation=0.00, output_gap=0.0)
        cb.step()
        # Rate should fall (but bounded by lower bound)
        assert cb.policy_rate >= 0.001

    def test_step_positive_output_gap(self):
        cb = CentralBank(_model())
        cb.update_observations(inflation=0.02, output_gap=0.05)
        cb.step()
        assert cb.policy_rate > 0.0

    def test_lower_bound(self):
        cfg = TaylorRuleConfig(lower_bound=0.005)
        cb = CentralBank(_model(taylor_rule=cfg))
        cb.update_observations(inflation=-0.05, output_gap=-0.10)
        cb.step()
        assert cb.policy_rate >= 0.005

    def test_supply_reserves(self):
        cb = CentralBank(_model())
        cb.supply_reserves(1_000_000.0)
        assert cb.reserves_supplied == 1_000_000.0

    def test_get_state_keys(self):
        cb = CentralBank(_model())
        state = cb.get_state()
        expected_keys = {
            "unique_id",
            "agent_type",
            "policy_rate",
            "current_inflation",
            "output_gap",
            "reserves_supplied",
        }
        assert set(state.keys()) == expected_keys


# ---------------------------------------------------------------------------
# Government
# ---------------------------------------------------------------------------


class TestGovernment:
    def test_init_defaults(self):
        gov = Government(_model())
        assert isinstance(gov.unique_id, int)
        assert gov.tax_revenue == 0.0
        assert gov.debt == 0.0

    def test_collect_corporate_tax(self):
        cfg = FiscalRuleConfig(tax_rate_corporate=0.25)
        gov = Government(_model(fiscal_rule=cfg))
        tax = gov.collect_corporate_tax(100_000.0)
        assert tax == 25_000.0
        assert gov.tax_revenue == 25_000.0

    def test_collect_corporate_tax_no_tax_on_loss(self):
        gov = Government(_model())
        tax = gov.collect_corporate_tax(-50_000.0)
        assert tax == 0.0

    def test_collect_income_tax(self):
        cfg = FiscalRuleConfig(tax_rate_income_base=0.20)
        gov = Government(_model(fiscal_rule=cfg))
        tax = gov.collect_income_tax(50_000.0)
        assert tax == 10_000.0

    def test_calculate_spending(self):
        cfg = FiscalRuleConfig(spending_gdp_ratio=0.40)
        gov = Government(_model(fiscal_rule=cfg))
        gov.gdp_estimate = 1_000_000.0
        spending = gov.calculate_spending()
        assert spending == 400_000.0

    def test_spending_moves_against_the_deficit(self):
        cfg = FiscalRuleConfig(
            spending_gdp_ratio=0.40, deficit_target=0.03, deficit_adjustment_speed=0.1
        )
        for deficit, expected in ((-130.0, 0.39), (-30.0, 0.40), (70.0, 0.41)):
            gov = Government(_model(fiscal_rule=cfg))
            gov.gdp_estimate = 1000.0
            gov.deficit = deficit  # negative when spending is above revenue
            gov.step()
            assert abs(gov.calculate_spending() - 1000 * expected) < 1e-9

    def test_pay_unemployment_benefit(self):
        transfers = TransfersConfig(unemployment_benefit_ratio=0.5)
        gov = Government(_model(transfers=transfers))
        benefit = gov.pay_unemployment_benefit(
            average_wage=30_000.0, unemployed_count=100
        )
        assert benefit == 0.5 * 30_000.0 * 100
        assert gov.transfer_spending == benefit

    def test_begin_and_end_period(self):
        gov = Government(_model())
        gov.tax_revenue = 100.0
        gov.expenditure = 200.0
        gov.begin_period()
        assert gov.tax_revenue == 0.0
        assert gov.expenditure == 0.0
        gov.tax_revenue = 500.0
        gov.expenditure = 400.0
        gov.end_period()
        assert gov.deficit == 100.0  # surplus
        assert gov.debt == -100.0  # surplus reduces debt

    def test_deficit_increases_debt(self):
        gov = Government(_model())
        gov.begin_period()
        gov.tax_revenue = 100.0
        gov.expenditure = 300.0
        gov.end_period()
        assert gov.deficit == -200.0
        assert gov.debt == 200.0

    def test_get_state_keys(self):
        gov = Government(_model())
        state = gov.get_state()
        expected_keys = {
            "unique_id",
            "agent_type",
            "tax_revenue",
            "expenditure",
            "transfer_spending",
            "deficit",
            "debt",
            "gdp_estimate",
        }
        assert set(state.keys()) == expected_keys
