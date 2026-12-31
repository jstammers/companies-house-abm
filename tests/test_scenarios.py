"""Tests for historical scenario construction."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from companies_house_abm.abm.scenarios import HistoricalScenario, RegulatoryEvent
from companies_house_abm.calibration.scenarios import (
    _compute_growth_rates,
    _series_to_values,
    build_uk_2013_2024,
)


class TestRegulatoryEvent:
    def test_event_creation(self):

        event = RegulatoryEvent(
            period=5,
            quarter="2014Q2",
            description="MMR",
            mortgage_overrides={"max_dti": 4.5},
        )
        assert event.period == 5
        assert event.quarter == "2014Q2"
        assert event.mortgage_overrides == {"max_dti": 4.5}
        assert event.housing_overrides == {}

    def test_event_frozen(self):

        event = RegulatoryEvent(period=0, quarter="2013Q1", description="x")
        with pytest.raises(AttributeError):
            event.period = 10  # type: ignore[misc]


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

    def test_regulatory_events(self):

        scenario = build_uk_2013_2024()
        assert len(scenario.regulatory_events) > 0
        # Events should be sorted by period
        periods = [e.period for e in scenario.regulatory_events]
        assert periods == sorted(periods)
        # All event periods should be within simulation range
        assert all(0 <= e.period < 48 for e in scenario.regulatory_events)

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
