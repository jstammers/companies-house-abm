"""Tests for historical scenario construction."""

from __future__ import annotations

import math
from unittest.mock import patch

import pytest

from companies_house_abm.abm.config import (
    HousingMarketConfig,
    ModelConfig,
    MortgageConfig,
)
from companies_house_abm.abm.rules import FlatTax
from companies_house_abm.abm.scenarios import HistoricalScenario
from companies_house_abm.calibration.scenarios import (
    _compute_growth_rates,
    _series_to_values,
    build_uk_2013_2024,
)


class TestHistoricalScenario:
    def test_scenario_creation(self):

        scenario = HistoricalScenario(
            name="test",
            start_quarter="2020Q1",
            n_periods=4,
            initial_average_price=250_000.0,
            bank_rate_path=[0.001, 0.001, 0.001, 0.001],
            mortgage_rate_path=[0.02, 0.02, 0.02, 0.02],
            income_growth_path=[0.005, 0.005, 0.005, 0.005],
        )
        assert scenario.name == "test"
        assert scenario.n_periods == 4
        assert len(scenario.bank_rate_path) == 4

    def test_quarter_labels(self):

        scenario = HistoricalScenario(
            name="test",
            start_quarter="2022Q3",
            n_periods=4,
            initial_average_price=290_000.0,
            bank_rate_path=[0.0175, 0.0225, 0.035, 0.0425],
            mortgage_rate_path=[0.03, 0.035, 0.04, 0.045],
            income_growth_path=[0.01, 0.01, 0.01, 0.01],
        )
        labels = scenario.quarter_labels
        assert labels == ["2022Q3", "2022Q4", "2023Q1", "2023Q2"]

    @pytest.mark.parametrize(
        ("start", "expected"),
        [
            # Labels are not limited to the years that uk_data covers
            ("2024Q4", ["2024Q4", "2025Q1"]),
            ("1999Q4", ["1999Q4", "2000Q1"]),
            ("baseline", ["P0", "P1"]),
        ],
    )
    def test_quarter_labels_for_any_start(self, start, expected):
        scenario = HistoricalScenario(
            name="test",
            start_quarter=start,
            n_periods=2,
            initial_average_price=1.0,
            bank_rate_path=[0.0, 0.0],
            mortgage_rate_path=[0.0, 0.0],
            income_growth_path=[0.0, 0.0],
        )
        assert scenario.quarter_labels == expected


class TestBuildUk2013_2024:
    @pytest.fixture(autouse=True)
    def _mock_apis(self):
        """Mock all external API calls for offline testing."""
        with patch(
            "uk_data.adapters.historical_quarterly.get_json",
            side_effect=Exception("offline"),
        ):
            yield

    def test_builds_scenario(self):

        scenario = build_uk_2013_2024()
        assert scenario.name == "uk_2013_2024"
        assert scenario.start_quarter == "2013Q1"
        assert scenario.n_periods == 48

    def test_bank_rate_path_length(self):

        scenario = build_uk_2013_2024()
        assert len(scenario.bank_rate_path) == 48
        # Bank Rate values should be decimal fractions (not percentages)
        assert all(0 <= r <= 0.10 for r in scenario.bank_rate_path)

    def test_mortgage_rate_path(self):

        scenario = build_uk_2013_2024()
        assert len(scenario.mortgage_rate_path) == 48
        # Mortgage rates should be decimal fractions
        assert all(0.01 <= r <= 0.10 for r in scenario.mortgage_rate_path)
        # On average, mortgage rate should exceed the bank rate
        # (individual quarters may differ because the effective rate on
        # the outstanding stock lags rapid policy rate changes)
        avg_spread = sum(
            mr - br
            for mr, br in zip(
                scenario.mortgage_rate_path,
                scenario.bank_rate_path,
                strict=True,
            )
        ) / len(scenario.mortgage_rate_path)
        assert avg_spread > 0

    def test_income_growth_path(self):

        scenario = build_uk_2013_2024()
        assert len(scenario.income_growth_path) == 48
        # First period growth should be 0 (no previous period)
        assert scenario.income_growth_path[0] == pytest.approx(0.0)

    def test_actual_hpi(self):

        scenario = build_uk_2013_2024()
        assert len(scenario.actual_hpi) == 48
        assert scenario.actual_hpi[0] == pytest.approx(155_385, rel=0.01)

    def test_events(self):

        scenario = build_uk_2013_2024()
        starts = {
            scenario.quarter_labels[start]: note for start, note in scenario.events
        }
        assert list(starts) == sorted(starts)
        assert "Help to Buy" in starts["2013Q2"]
        assert "stamp duty holiday" in starts["2020Q3"]
        assert "Stamp duty holiday ends" in starts["2021Q4"]

    def test_a_later_start_has_the_prices_pay_and_rules_of_its_time(self):

        whole = build_uk_2013_2024()
        part = whole.between("2020Q1", "2021Q4")
        assert part.quarter_labels == whole.quarter_labels[28:36]
        assert part.initial_average_price == whole.actual_hpi[28]
        assert part.bank_rate_path == whole.bank_rate_path[28:36]
        assert part.actual_transactions == whole.actual_transactions[28:36]
        # Pay goes on from where the whole history has it by then
        growth = [1 + g for g in whole.income_growth_path]
        assert part.initial_pay_level > 1.1 * whole.initial_pay_level
        assert part.initial_pay_level * math.prod(growth[28:]) == pytest.approx(
            whole.initial_pay_level * math.prod(growth)
        )
        rules, later = whole.rules(ModelConfig()), part.rules(ModelConfig())
        assert rules.keys() == later.keys()
        for period in range(8):
            assert [t.at(period) for t in later.values()] == [
                t.at(period + 28) for t in rules.values()
            ]
        assert later["max_loan_to_value"].at(0) == 0.95
        assert [start for start, _ in part.events] == [2, 7]

    def test_usual_rules_come_from_the_settings_of_the_run(self):

        market = HousingMarketConfig(search_share=0.2, transaction_cost=0.01)
        config = ModelConfig(
            housing_market=market, mortgage=MortgageConfig(max_ltv=0.8, max_dti=3.0)
        )
        rules = build_uk_2013_2024().rules(config)
        assert rules["buyer_search"].at(0) == 0.2
        assert rules["stamp_duty"].at(0) == FlatTax(0.01)
        assert rules["max_loan_to_value"].at(0) == 0.8
        assert rules["loan_limit"].at(0) == config.loan_limit

    @pytest.mark.parametrize(
        ("start", "end", "message"),
        [
            ("2012Q4", "2020Q1", "not between 2013Q1 and 2024Q4"),
            ("2020Q1", "2025", "not between"),
            ("2020Q1", "2019Q4", "before the start"),
        ],
    )
    def test_a_part_must_lie_in_the_scenario(self, start, end, message):

        with pytest.raises(ValueError, match=message):
            build_uk_2013_2024().between(start, end)

    def test_initial_average_price(self):

        scenario = build_uk_2013_2024()
        assert scenario.initial_average_price == pytest.approx(155_385, rel=0.01)


class TestSeriesHelpers:
    def test_series_to_values_fills_forward(self):

        series = [
            {"quarter": "2020Q1", "value": 100},
            {"quarter": "2020Q3", "value": 200},
        ]
        quarters = ["2020Q1", "2020Q2", "2020Q3", "2020Q4"]
        result = _series_to_values(series, quarters)
        assert result == [100.0, 100.0, 200.0, 200.0]

    def test_compute_growth_rates(self):

        levels = [100.0, 110.0, 121.0, 108.9]
        rates = _compute_growth_rates(levels)
        assert len(rates) == 4
        assert rates[0] == 0.0
        assert rates[1] == pytest.approx(0.1)
        assert rates[2] == pytest.approx(0.1)
        assert rates[3] == pytest.approx(-0.1, abs=0.001)
