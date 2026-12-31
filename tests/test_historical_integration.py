"""Integration tests for live historical data downloads.

These tests make **real HTTP requests** to the ONS, Land Registry and OECD. They
are marked ``integration`` and skipped when there is no network access.

Stored values are never accepted for these sources: a test that passed on them
would not notice that a service had moved or changed.

Run selectively with::

    pytest tests/test_historical_integration.py -m integration -v
"""

from __future__ import annotations

import socket

import pytest

from companies_house_abm.calibration.scenarios import build_uk_2013_2024
from uk_data.adapters.historical_quarterly import _HISTORICAL_SERIES_IDS, fetch_history

#: Only the Bank of England publishes these, and it refuses automated requests.
_BANK_OF_ENGLAND_ONLY = {"mortgage_rate", "mortgage_approvals"}


def _is_network_available() -> bool:
    try:
        socket.create_connection(("api.beta.ons.gov.uk", 443), timeout=5).close()
    except OSError:
        return False
    return True


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _is_network_available(), reason="no network access"),
]


@pytest.mark.parametrize(
    "series", [s for s in _HISTORICAL_SERIES_IDS if s not in _BANK_OF_ENGLAND_ONLY]
)
def test_series_is_live_and_complete(series: str) -> None:
    history = fetch_history(series, "2013Q1", "2024Q4")
    assert history.quality in {"live", "derived"}
    assert len(history.rows) == 48


def test_known_values() -> None:
    """Spot checks against published figures, allowing for later revisions."""

    def value(series: str, quarter: str) -> float:
        return fetch_history(series, quarter, quarter).rows[0]["value"]

    assert value("hpi", "2013Q1") == pytest.approx(155_000, rel=0.03)
    assert value("bank_rate", "2020Q2") == pytest.approx(0.10)
    assert value("bank_rate", "2023Q4") == pytest.approx(5.25)
    lockdown_fall = value("gdp_real", "2020Q2") / value("gdp_real", "2020Q1") - 1
    assert lockdown_fall == pytest.approx(-0.20, abs=0.03)


def test_historical_scenario_uses_live_data() -> None:
    scenario = build_uk_2013_2024()
    assert scenario.n_periods == len(scenario.actual_hpi) == 48
    stored = {k for k, v in scenario.data_quality.items() if v == "fallback"}
    assert stored <= {"mortgage_rate"}
