"""Build historical scenarios for the housing market ABM from UK data.

Turns the quarterly series fetched by :mod:`uk_data` into the
:class:`~companies_house_abm.abm.scenarios.HistoricalScenario` that
:class:`~companies_house_abm.abm.historical_simulation.HistoricalSimulation`
runs.

Usage::

    from companies_house_abm.calibration import build_uk_2013_2024

    scenario = build_uk_2013_2024()
    # scenario.bank_rate_path[0]  -> 0.005 (0.50% in 2013Q1)
    # scenario.policies           -> [Policy(...), ...]
"""

from __future__ import annotations

import logging
from typing import Any

from companies_house_abm.abm.policy import Policy
from companies_house_abm.abm.scenarios import HistoricalScenario
from uk_data.adapters.historical_quarterly import fetch_history

logger = logging.getLogger(__name__)


def _series_to_values(
    series: list[dict[str, Any]],
    quarters: list[str],
) -> list[float]:
    """Extract values from a quarterly series aligned to *quarters*.

    Missing quarters are forward-filled from the previous available value.
    """
    lookup = {d["quarter"]: float(d["value"]) for d in series}
    result: list[float] = []
    prev = 0.0
    for q in quarters:
        val = lookup.get(q, prev)
        result.append(val)
        prev = val
    return result


def _compute_growth_rates(levels: list[float]) -> list[float]:
    """Compute quarter-on-quarter growth rates from an index series.

    The first period gets a growth rate of 0.
    """
    rates = [0.0]
    for i in range(1, len(levels)):
        if levels[i - 1] > 0:
            rates.append((levels[i] - levels[i - 1]) / levels[i - 1])
        else:
            rates.append(0.0)
    return rates


def build_uk_2013_2024() -> HistoricalScenario:
    """Build the UK 2013Q1-2024Q4 historical scenario.

    Fetches (or uses fallback) time-series data and lists the major changes in UK
    housing policy.

    Returns:
        A fully populated :class:`HistoricalScenario`.
    """
    start = "2013Q1"
    end = "2024Q4"
    quarter_labels = [f"{y}Q{q}" for y in range(2013, 2025) for q in range(1, 5)]
    n_periods = len(quarter_labels)

    history = {
        key: fetch_history(key, start, end)
        for key in (
            "hpi",
            "bank_rate",
            "mortgage_rate",
            "earnings_index",
            "transactions",
        )
    }
    values = {
        key: _series_to_values(series.rows, quarter_labels)
        for key, series in history.items()
    }

    hpi_values = values["hpi"]
    # Convert Bank Rate and mortgage rates from percentage to decimal fraction
    bank_rate_path = [r / 100.0 for r in values["bank_rate"]]
    mortgage_rate_path = [r / 100.0 for r in values["mortgage_rate"]]
    income_growth_path = _compute_growth_rates(values["earnings_index"])
    actual_transactions = [int(v) for v in values["transactions"]]

    # The rules and taxes of the time. Starts count quarters from 2013Q1.
    policies = [
        # Modelled as a smaller deposit
        Policy(
            "Help to Buy equity loan launched (April 2013)",
            start=1,
            set={"mortgage.max_ltv": 0.95},
        ),
        # The FPC limits loans above 4.5 times income, and asks lenders to check that
        # borrowers could pay a rate 3 points higher
        Policy(
            "MMR: FPC formalises DTI cap and affordability stress test",
            start=5,
            set={"mortgage.max_dti": 4.5, "mortgage.stress_test_buffer": 0.03},
        ),
        # Spread over all buyers, as the model does not tell second homes apart
        Policy(
            "3% stamp duty surcharge on additional properties",
            start=12,
            set={"housing_market.transaction_cost": 0.06},
        ),
        # Fewer people look for a home
        Policy(
            "Brexit vote: demand uncertainty shock",
            start=13,
            periods=2,
            set={"housing_market.search_share": 0.038},
        ),
        # Most sales are below the new threshold of GBP 500,000
        Policy(
            "COVID stamp duty holiday (July 2020)",
            start=30,
            periods=5,
            set={"housing_market.transaction_cost": 0.02},
        ),
        Policy(
            "Stamp duty holiday ends, normal rates resume",
            start=35,
            set={"housing_market.transaction_cost": 0.05},
        ),
        # Only matters in runs without the mortgage rates of the time, which include it
        Policy(
            "Mini-budget crisis: mortgage spread spike",
            start=39,
            periods=2,
            set={"mortgage.mortgage_spread": 0.030},
        ),
    ]

    logger.info(
        "Built UK 2013-2024 scenario: %d periods, %d policies",
        n_periods,
        len(policies),
    )

    return HistoricalScenario(
        name="uk_2013_2024",
        start_quarter=start,
        n_periods=n_periods,
        initial_average_price=hpi_values[0],
        bank_rate_path=bank_rate_path,
        mortgage_rate_path=mortgage_rate_path,
        income_growth_path=income_growth_path,
        policies=policies,
        actual_hpi=hpi_values,
        actual_transactions=actual_transactions,
        # The model's settings describe pay at the end of the scenario
        initial_pay_level=values["earnings_index"][0] / values["earnings_index"][-1],
        data_quality={key: series.quality for key, series in history.items()},
    )
