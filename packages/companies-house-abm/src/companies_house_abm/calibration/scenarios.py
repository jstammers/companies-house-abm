"""Build historical scenarios for the housing market ABM from UK data.

Turns the quarterly series fetched by :mod:`uk_data` into the
:class:`~companies_house_abm.abm.scenarios.HistoricalScenario` that
:class:`~companies_house_abm.abm.historical_simulation.HistoricalSimulation`
runs.

Usage::

    from companies_house_abm.calibration import build_uk_2013_2024

    scenario = build_uk_2013_2024()
    # scenario.bank_rate_path[0]  -> 0.005 (0.50% in 2013Q1)
    # scenario.events             -> [(1, "Help to Buy ..."), ...]
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from companies_house_abm.abm.rules import FlatTax, IncomeLimit, StressTest, Strictest
from companies_house_abm.abm.scenarios import HistoricalScenario
from companies_house_abm.abm.timeline import Timeline
from uk_data.adapters.historical_quarterly import fetch_history

if TYPE_CHECKING:
    from companies_house_abm.abm.config import ModelConfig
    from companies_house_abm.abm.model import EconomyRules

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


def rules_2013_2024(config: ModelConfig) -> EconomyRules:
    """Return what changed in taxes, lending rules and the housing market.

    Periods count quarters from 2013Q1.

    Args:
        config: Settings with the usual rules, for the times when nothing differed.
    """
    fees = config.housing_market.transaction_cost
    return {
        # Modelled as a smaller deposit
        "max_loan_to_value": Timeline(config.mortgage.max_ltv).since(
            1, 0.95, "Help to Buy equity loan launched (April 2013)"
        ),
        # Limits loans above 4.5 times income, and asks lenders to check that borrowers
        # could pay a rate 3 points higher. The usual settings already do both.
        "loan_limit": Timeline(config.loan_limit).since(
            5,
            Strictest((IncomeLimit(4.5), StressTest(margin=0.03))),
            "MMR: FPC formalises DTI cap and affordability stress test",
        ),
        # Spread over all buyers, as the model does not tell second homes apart. In the
        # holiday, most sales were below the new threshold of GBP 500,000.
        "stamp_duty": Timeline(FlatTax(fees))
        .since(12, FlatTax(0.06), "3% stamp duty surcharge on additional properties")
        .during(30, 35, FlatTax(0.02), "COVID stamp duty holiday (July 2020)")
        .since(35, FlatTax(0.05), "Stamp duty holiday ends, normal rates resume"),
        # Fewer people look for a home
        "buyer_search": Timeline(config.housing_market.search_share).during(
            13, 15, 0.038, "Brexit vote: demand uncertainty shock"
        ),
    }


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

    logger.info("Built UK 2013-2024 scenario: %d periods", n_periods)

    return HistoricalScenario(
        name="uk_2013_2024",
        start_quarter=start,
        n_periods=n_periods,
        initial_average_price=hpi_values[0],
        bank_rate_path=bank_rate_path,
        mortgage_rate_path=mortgage_rate_path,
        income_growth_path=income_growth_path,
        rules=rules_2013_2024,
        actual_hpi=hpi_values,
        actual_transactions=actual_transactions,
        # The model's settings describe pay at the end of the scenario
        initial_pay_level=values["earnings_index"][0] / values["earnings_index"][-1],
        data_quality={key: series.quality for key, series in history.items()},
    )
