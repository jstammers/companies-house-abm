"""Historical scenario definitions for the UK housing market ABM.

A :class:`HistoricalScenario` bundles exogenous time-series inputs
(Bank Rate, mortgage rates, income growth) with a timeline of
regulatory events (FPC caps, stamp duty changes) so that the
simulation can be driven by actual UK data.

This module only defines the inputs the model accepts. Scenarios are built from
data in :mod:`companies_house_abm.calibration.scenarios`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RegulatoryEvent:
    """A dated change to mortgage or housing config parameters.

    Each event is applied at the start of the given simulation period
    by the :class:`~companies_house_abm.abm.historical_simulation.HistoricalSimulation`
    runner, which uses ``dataclasses.replace()`` to update the relevant
    frozen config dataclass.

    Attributes:
        period: Simulation period index (0-based) when the event takes effect.
        quarter: Calendar quarter label (e.g. ``"2014Q2"``), for documentation.
        description: Human-readable description of the regulatory change.
        mortgage_overrides: Fields to override on
            :class:`~companies_house_abm.abm.config.MortgageConfig`.
        housing_overrides: Fields to override on
            :class:`~companies_house_abm.abm.config.HousingMarketConfig`.
    """

    period: int
    quarter: str
    description: str
    mortgage_overrides: dict[str, Any] = field(default_factory=dict)
    housing_overrides: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HistoricalScenario:
    """Complete specification for a historical simulation run.

    All time-series paths are lists of length ``n_periods``, indexed by
    simulation period (0 = ``start_quarter``).

    Attributes:
        name: Short identifier (e.g. ``"uk_2013_2024"``).
        start_quarter: Calendar quarter of period 0 (e.g. ``"2013Q1"``).
        n_periods: Number of quarterly periods to simulate.
        initial_average_price: UK average house price at the start.
        initial_pay_level: Pay at the start, as a share of pay in the model's settings.
        bank_rate_path: End-of-quarter Bank Rate as decimal fractions.
        mortgage_rate_path: Effective mortgage rate as decimal fractions.
        income_growth_path: Quarter-on-quarter nominal earnings growth
            as decimal fractions (e.g. 0.005 for 0.5% quarterly growth).
        regulatory_events: Dated regulatory/policy changes, sorted by period.
        actual_hpi: Actual UK average house prices per quarter (for validation).
        actual_transactions: Actual residential transactions per quarter.
        data_quality: Where each input series came from: ``"live"``,
            ``"derived"`` or ``"fallback"`` (stored values).
    """

    name: str
    start_quarter: str
    n_periods: int
    initial_average_price: float
    bank_rate_path: list[float]
    mortgage_rate_path: list[float]
    income_growth_path: list[float]
    regulatory_events: list[RegulatoryEvent] = field(default_factory=list)
    actual_hpi: list[float] = field(default_factory=list)
    actual_transactions: list[int] = field(default_factory=list)
    data_quality: dict[str, str] = field(default_factory=dict)
    initial_pay_level: float = 1.0

    @property
    def quarter_labels(self) -> list[str]:
        """Return the calendar quarter label for each period."""
        match = re.fullmatch(r"(\d{4})Q([1-4])", self.start_quarter)
        if match is None:
            return [f"P{i}" for i in range(self.n_periods)]
        first = int(match[1]) * 4 + int(match[2]) - 1
        return [f"{q // 4}Q{q % 4 + 1}" for q in range(first, first + self.n_periods)]
