"""Tests for historical quarterly data fetchers.

Network calls are mocked so tests run offline and deterministically.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from uk_data.adapters.historical_quarterly import (
    _BANK_RATE_LEVELS,
    _HISTORICAL_SERIES_IDS,
    _build_iadb_url,
    _fallbacks,
    _parse_boe_date,
    _parse_iadb_csv,
    _quarter_end,
    _quarter_sum,
    _to_quarter_label,
    fetch_all_historical,
    fetch_bank_rate_quarterly,
    fetch_earnings_index_quarterly,
    fetch_history,
    fetch_hpi_quarterly,
    fetch_mortgage_approvals_quarterly,
    fetch_mortgage_rate_quarterly,
    fetch_transactions_quarterly,
)
from uk_data.workflows.historical import HistoricalAdapter

GET_JSON = "uk_data.adapters.historical_quarterly.get_json"
GET_TEXT = "uk_data.adapters.historical_quarterly.get_text"


@pytest.fixture
def offline():
    """Make every request fail."""
    error = OSError("offline")
    with patch(GET_JSON, side_effect=error), patch(GET_TEXT, side_effect=error):
        yield


# ---------------------------------------------------------------------------
# Stored values
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("offline")
class TestHistoricalFallbacks:
    @pytest.mark.parametrize("series", _HISTORICAL_SERIES_IDS)
    def test_every_series_covers_2013_to_2024(self, series):
        history = fetch_history(series, "2013Q1", "2024Q4")
        assert history.quality == "fallback"
        assert len(history.rows) == 48
        assert history.rows[0]["quarter"] == "2013Q1"
        assert history.rows[-1]["quarter"] == "2024Q4"

    def test_house_prices_match_the_published_index(self):
        prices = {d["quarter"]: d["value"] for d in fetch_hpi_quarterly()}
        assert prices["2013Q1"] == pytest.approx(155_000, rel=0.02)
        assert prices["2024Q4"] == pytest.approx(264_000, rel=0.02)

    def test_bank_rate_matches_known_decisions(self):
        rates = {d["quarter"]: d["value"] for d in fetch_bank_rate_quarterly()}
        known = {"2013Q1": 0.5, "2016Q3": 0.25, "2020Q1": 0.1, "2023Q3": 5.25}
        assert {q: rates[q] for q in known} == known

    def test_mortgage_rates_plausible(self):
        data = fetch_mortgage_rate_quarterly()
        assert all(1.0 <= d["value"] <= 6.0 for d in data)

    def test_earnings_index_is_100_in_2015(self):
        data = fetch_earnings_index_quarterly("2015Q1", "2015Q4")
        assert sum(d["value"] for d in data) / 4 == pytest.approx(100, abs=0.01)

    def test_sales_dip_in_the_first_lockdown(self):
        sales = {d["quarter"]: d["value"] for d in fetch_transactions_quarterly()}
        assert sales["2020Q2"] < 0.75 * sales["2019Q2"]

    def test_mortgage_approvals_positive(self):
        assert all(d["value"] > 0 for d in fetch_mortgage_approvals_quarterly())

    def test_start_and_end_are_inclusive(self):
        data = fetch_hpi_quarterly(start="2020Q1", end="2022Q4")
        assert len(data) == 12
        assert (data[0]["quarter"], data[-1]["quarter"]) == ("2020Q1", "2022Q4")

    def test_fetch_all_returns_every_series(self):
        assert set(fetch_all_historical()) == set(_HISTORICAL_SERIES_IDS)

    def test_failure_reason_is_logged(self, caplog):
        fetch_hpi_quarterly()
        assert "Could not fetch live data for hpi: offline" in caplog.text

    def test_adapter_reports_stored_values(self):
        series = HistoricalAdapter().fetch_series("gdp_real", end="2024Q4")
        assert series.metadata["source_quality"] == "fallback"
        assert series.seasonal_adjustment == "SA"


# ---------------------------------------------------------------------------
# Helper tests
# ---------------------------------------------------------------------------


class TestHelpers:
    def test_quarter_end_takes_last_month_and_skips_unfinished_quarters(self):
        monthly = {(2020, 1): 1.0, (2020, 2): 2.0, (2020, 3): 3.0, (2020, 4): 4.0}
        assert _quarter_end(monthly) == {"2020Q1": 3.0}

    def test_quarter_sum_needs_all_three_months(self):
        monthly = {(2020, 1): 1.0, (2020, 2): 2.0, (2020, 3): 3.0, (2020, 4): 4.0}
        assert _quarter_sum(monthly) == {"2020Q1": 6.0}

    def test_to_quarter_label(self):

        assert _to_quarter_label(2024, 1) == "2024Q1"
        assert _to_quarter_label(2024, 4) == "2024Q2"
        assert _to_quarter_label(2024, 7) == "2024Q3"
        assert _to_quarter_label(2024, 12) == "2024Q4"

    def test_to_quarter_label_invalid_month(self):

        # Month 0 is unknown → empty string
        assert _to_quarter_label(2024, 0) == ""

    def test_parse_boe_date_valid(self):

        year, month = _parse_boe_date("01 Mar 2024")
        assert year == 2024
        assert month == 3

    def test_parse_boe_date_invalid_format(self):

        # Fewer than 3 parts → (0, 0)
        year, month = _parse_boe_date("2024-03")
        assert year == 0
        assert month == 0

    def test_parse_iadb_csv_basic(self):

        csv_text = (
            "Date,Bank Rate\n01 Jan 2024,5.25\n01 Feb 2024,5.25\n01 Mar 2024,5.25\n"
        )
        rows = _parse_iadb_csv(csv_text)
        assert len(rows) == 3
        assert rows[0]["date"] == "01 Jan 2024"
        assert rows[0]["value"] == "5.25"

    def test_parse_iadb_csv_stops_after_data(self):

        # Non-numeric line after data starts → parser stops
        csv_text = "Date,Series\n01 Jan 2024,1.0\nLegal Notice,blah\n01 Feb 2024,2.0\n"
        rows = _parse_iadb_csv(csv_text)
        assert len(rows) == 1  # stops at the non-numeric line

    def test_parse_iadb_csv_empty(self):

        rows = _parse_iadb_csv("")
        assert rows == []

    def test_build_iadb_url(self):

        url = _build_iadb_url("IUMABEDR", from_year=2013)
        assert "IUMABEDR" in url
        assert "01/Jan/2013" in url
        assert "csv.x=yes" in url


# ---------------------------------------------------------------------------
# Live responses
# ---------------------------------------------------------------------------


def _land_registry_response(values: dict[str, float]) -> dict:
    return {
        "results": {
            "bindings": [
                {"period": {"value": month}, "value": {"value": str(value)}}
                for month, value in values.items()
            ]
        }
    }


class TestLiveResponses:
    def test_house_prices_use_the_last_month(self):
        response = _land_registry_response({"2020-02": 1.0, "2020-03": 240_000})
        with patch(GET_JSON, return_value=response) as get:
            history = fetch_history("hpi", "2020Q1", "2020Q1")
        assert history == ([{"quarter": "2020Q1", "value": 240_000}], "live")
        # refPeriod does not hold the month, so querying it returns nothing
        assert "refMonth" in get.call_args.args[0]

    def test_sales_are_summed(self):
        response = _land_registry_response(
            {"2020-01": 10, "2020-02": 20, "2020-03": 30, "2020-04": 40}
        )
        with patch(GET_JSON, return_value=response):
            assert fetch_transactions_quarterly("2020Q1") == [
                {"quarter": "2020Q1", "value": 60}
            ]

    def test_empty_response_falls_back(self):
        with patch(GET_JSON, return_value=_land_registry_response({})):
            assert fetch_history("hpi", "2020Q1", "2020Q1").quality == "fallback"

    def test_bank_rate_from_the_bank_of_england(self):
        text = "Date,Bank Rate\n01 Jan 2020,0.75\n01 Feb 2020,0.75\n01 Mar 2020,0.10\n"
        with patch(GET_TEXT, return_value=text):
            history = fetch_history("bank_rate", "2020Q1", "2020Q1")
        assert history == ([{"quarter": "2020Q1", "value": 0.10}], "live")

    def test_bank_rate_worked_out_from_the_overnight_rate(self):
        def respond(url: str, **_: object) -> str:
            if "oecd" not in url:
                return "<html>Access denied</html>"
            # April shows the rate after the March 2020 cut; March does not
            return (
                "TIME_PERIOD,OBS_VALUE\n2020-03,0.35\n2020-04,0.067\n"
                "2023-10,5.1859\n2024-01,5.1869\n"
            )

        with patch(GET_TEXT, side_effect=respond):
            history = fetch_history("bank_rate", "2020Q1", "2023Q4")
        assert history.quality == "derived"
        assert {d["quarter"]: d["value"] for d in history.rows} == {
            "2020Q1": 0.10,
            "2023Q3": 5.25,
            "2023Q4": 5.25,
        }

    def test_stored_bank_rates_are_levels_the_committee_uses(self):
        assert set(_fallbacks()["bank_rate"].values()) <= set(_BANK_RATE_LEVELS)

    def test_ons_series_and_earnings_rebasing(self):
        quarters = [{"date": f"2015 Q{q}", "value": "480"} for q in range(1, 5)]
        quarters += [
            {"date": "2020 Q1", "value": "540"},
            {"date": "2020 Q2", "value": ""},
        ]
        with patch(GET_JSON, return_value={"quarters": quarters}):
            earnings = fetch_earnings_index_quarterly("2020Q1")
            gdp = fetch_history("gdp_real", "2020Q1")
        assert earnings == [{"quarter": "2020Q1", "value": pytest.approx(112.5)}]
        assert gdp == ([{"quarter": "2020Q1", "value": 540.0}], "live")

    def test_mortgage_approvals_are_summed(self):
        text = "Date,Approvals\n01 Jan 2020,60\n01 Feb 2020,65\n01 Mar 2020,70\n"
        with patch(GET_TEXT, return_value=text):
            data = fetch_mortgage_approvals_quarterly("2020Q1", "2020Q1")
        assert data == [{"quarter": "2020Q1", "value": 195}]
