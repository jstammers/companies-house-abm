"""The toy UK economy: accounting, starting point, policy and calibration."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from companies_house_abm.abm.rules import FlatTax, RaisedRate
from companies_house_abm.abm.timeline import Timeline
from companies_house_abm.abm.uk_economy import (
    UKEconomy,
    UKEconomyConfig,
    UKEconomyRules,
    simulate,
)
from companies_house_abm.calibration import uk_economy as calibration
from companies_house_abm.reporting.policy import policy_effect
from companies_house_abm.reporting.stylised_facts import (
    FACTS,
    growth,
    measure,
    tolerance,
)

SMALL = UKEconomyConfig(n_households=1000, n_firms=100)


class TestAccounting:
    def test_lost_money_is_noticed(self) -> None:
        economy = UKEconomy(SMALL)
        economy.step()  # checks itself
        economy.deposits[0] += 1000 * economy.unit
        with pytest.raises(RuntimeError, match="do not balance"):
            economy.step()

    @pytest.mark.parametrize("seed", range(4))
    def test_accounts_balance_for_fifty_years(self, seed: int) -> None:
        result = simulate(SMALL, quarters=200, seed=seed, burn_in=0)
        assert all(np.all(np.isfinite(series)) for series in result.values())

    def test_spending_adds_up_to_gdp(self) -> None:
        r = simulate(SMALL, quarters=40)
        spending = r["consumption_nominal"] + r["investment_nominal"]
        spending += r["government_nominal"] + r["exports_nominal"]
        spending += r["stock_change_nominal"] - r["imports_nominal"]
        np.testing.assert_allclose(spending, r["gdp_nominal"], rtol=1e-9)

    def test_output_can_grow(self) -> None:
        # The first model of this package could only shrink
        result = simulate(SMALL, quarters=80)
        assert result["gdp_real"][-1] > 1.2 * result["gdp_real"][0]


class TestStartingPoint:
    def test_first_quarter_matches_the_data(self) -> None:
        config = UKEconomyConfig()
        first = UKEconomy(config).step()
        assert first["gdp_nominal"] == pytest.approx(config.gdp, rel=0.03)
        assert first["unemployment"] == pytest.approx(config.unemployment, abs=0.01)
        assert first["public_debt"] == pytest.approx(config.public_debt / 4, rel=0.03)
        assert first["deficit"] == pytest.approx(config.deficit, abs=0.015)
        wage_share = first["employee_compensation"] / first["gdp_nominal"]
        assert wage_share == pytest.approx(config.wage_share, rel=0.03)

    def test_impossible_inputs_are_refused(self) -> None:
        with pytest.raises(ValueError, match="households"):
            UKEconomyConfig(n_firms=2)
        with pytest.raises(ValueError, match="unemployment"):
            UKEconomyConfig(unemployment=4.6)
        with pytest.raises(ValueError, match="without deposits"):
            UKEconomy(replace(SMALL, public_debt=0.0, bank_equity=5.0))


RATE: UKEconomyRules = {
    "rate_rule": Timeline(SMALL.rate_rule).during(
        0, 1, RaisedRate(SMALL.rate_rule, 0.01)
    )
}
SPENDING: UKEconomyRules = {
    "public_spending": Timeline(SMALL.government_share).since(
        0, SMALL.government_share + 0.01
    )
}
SALES_TAX: UKEconomyRules = {
    "sales_tax": Timeline(SMALL.product_tax).since(0, SMALL.product_tax - 0.02)
}
INCOME_TAX: UKEconomyRules = {
    "income_tax": Timeline(FlatTax(SMALL.income_tax)).since(
        0, FlatTax(SMALL.income_tax + 0.02)
    )
}
IMPORTS: UKEconomyRules = {"import_price_rise": Timeline(0.0).since(0, 0.2)}
CAPITAL: UKEconomyRules = {
    "capital_requirement": Timeline(SMALL.capital_requirement).since(
        0, SMALL.capital_requirement + 0.04
    )
}


class TestPolicy:
    def test_runs_are_identical_until_the_policy_starts(self) -> None:
        share = SMALL.government_share
        spending = Timeline(share).since(6, share + 0.02)
        without = simulate(SMALL, quarters=12, seed=3)
        treated = simulate(SMALL, quarters=12, seed=3, public_spending=spending)
        for name, series in without.items():
            np.testing.assert_array_equal(series[:6], treated[name][:6])
        assert treated["gdp_real"][6:].mean() > without["gdp_real"][6:].mean()

    @pytest.mark.parametrize(
        ("rules", "series", "sign"),
        [
            (RATE, "gdp_real", -1),
            (RATE, "unemployment", 1),
            (SPENDING, "gdp_real", 1),
            (SPENDING, "cpi", 1),
            (SALES_TAX, "consumption_real", 1),
            (INCOME_TAX, "consumption_real", -1),
            (IMPORTS, "gdp_real", -1),
            (IMPORTS, "cpi", 1),
            (CAPITAL, "gdp_real", -1),
        ],
    )
    def test_direction_in_the_second_year(
        self, rules: UKEconomyRules, series: str, sign: int
    ) -> None:
        result = policy_effect(SMALL, seeds=range(12), quarters=8, **rules)
        effect, error = result.year(series, 2)
        assert sign * effect > 2 * error

    def test_a_rule_that_never_changes_has_no_effect_to_measure(self) -> None:
        with pytest.raises(ValueError, match="income_tax never changes"):
            policy_effect(SMALL, seeds=range(2), income_tax=Timeline(FlatTax(0.4)))

    def test_capital_rules_work_through_lending(self) -> None:
        without = simulate(SMALL, quarters=4, seed=1)
        treated = simulate(SMALL, quarters=4, seed=1, **CAPITAL)
        assert np.all(treated["credit"] < without["credit"] - 0.05)
        assert treated["investment_real"].mean() < without["investment_real"].mean()


class TestFacts:
    def test_growth_is_aligned_to_the_end(self) -> None:
        result = growth(np.array([1.0, 2.0, 3.0]), 2)
        assert np.isnan(result[:2]).all()
        assert result[2] == 2

    def test_measured_from_a_known_series(self) -> None:
        quarters = np.arange(60)
        gdp = 100 * 1.005**quarters
        series = {
            "gdp_real": gdp,
            "gdp_nominal": gdp,
            "consumption_real": 0.6 * gdp,
            "consumption_nominal": 0.6 * gdp,
            "investment_real": 0.2 * gdp,
            "investment_nominal": 0.2 * gdp,
            "employee_compensation": 0.5 * gdp,
            "inflation": 0.02 + 0.01 * np.sin(quarters / 5),
            "unemployment": 0.05 + 0.01 * np.sin(quarters / 5),
            "vacancies": 0.03 - 0.01 * np.sin(quarters / 5),
            "policy_rate": np.full(60, 0.04),
        }
        facts = measure(series)
        assert set(facts) == set(FACTS)
        assert facts["growth_mean"] == pytest.approx(0.005)
        assert facts["growth_sd"] == pytest.approx(0, abs=1e-12)
        assert facts["beveridge"] == pytest.approx(-1)
        assert facts["wage_share"] == pytest.approx(0.5)
        assert all(value > 0 for value in tolerance(series).values())


class TestCalibration:
    """Uses the stored UK data: unit tests cannot reach the network."""

    @pytest.fixture(scope="class")
    @staticmethod
    def history() -> tuple[list[str], dict[str, np.ndarray]]:
        return calibration.uk_history(end="2024Q4")

    def test_config_is_measured_from_the_period(self, history) -> None:
        period = calibration.select(*history, "2013Q1", "2024Q4")
        config = calibration.build_uk_economy(period)
        assert config.unemployment == pytest.approx(0.048, abs=0.01)
        assert 3 < config.public_debt < 4
        assert 0.45 < config.wage_share < 0.55
        assert config.gdp == pytest.approx(period["gdp_nominal"][-1])

    def test_pandemic_is_left_out(self, history) -> None:
        kept = calibration.select(*history, "2013Q1", "2024Q4")
        full = calibration.select(*history, "2013Q1", "2024Q4", drop_pandemic=False)
        assert np.isnan(kept["gdp_real"]).sum() == 8
        assert np.isfinite(full["gdp_real"]).all()
        assert measure(full)["growth_sd"] > 5 * measure(kept)["growth_sd"]

    @pytest.mark.parametrize(
        ("start", "end", "limit"),
        [("1997Q1", "2012Q4", 2.6), ("2013Q1", "2024Q4", 6.5)],
    )
    def test_defaults_do_not_drift_from_uk_data(
        self, history, start: str, end: str, limit: float
    ) -> None:
        period = calibration.select(*history, start, end)
        base = calibration.build_uk_economy(period)
        facts = calibration.simulated_facts(base, range(8))
        assert calibration.distance(facts, measure(period), tolerance(period)) < limit

    def test_fit_returns_values_in_range(self, history) -> None:
        period = calibration.select(*history, "1997Q1", "2012Q4")
        base = replace(
            calibration.build_uk_economy(period), n_households=300, n_firms=30
        )
        fitted, distances = calibration.fit_behaviour(
            base,
            measure(period),
            tolerance(period),
            rounds=2,
            candidates=8,
            elite=2,
            workers=2,
        )
        assert len(distances) == 2
        for name, (low, high) in calibration.SEARCH.items():
            assert low <= getattr(fitted, name) <= high
