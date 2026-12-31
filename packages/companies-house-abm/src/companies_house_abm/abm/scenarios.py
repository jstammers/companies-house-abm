"""Historical scenario definitions for the UK housing market ABM.

A :class:`HistoricalScenario` bundles exogenous time-series inputs
(Bank Rate, mortgage rates, income growth) with the rules of the
time (FPC caps, stamp duty changes) so that the simulation can be
driven by actual UK data.

This module only defines the inputs the model accepts. Scenarios are built from
data in :mod:`companies_house_abm.calibration.scenarios`.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, cast

from companies_house_abm.abm.config import ModelConfig
from companies_house_abm.abm.timeline import Timeline, delay_all

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from companies_house_abm.abm.model import EconomyRules


def usual_rules(config: ModelConfig) -> EconomyRules:  # noqa: ARG001
    """Leave every rule as the settings have it."""
    return {}


def _delayed(
    rules: Callable[[ModelConfig], EconomyRules], periods: int, config: ModelConfig
) -> EconomyRules:
    return delay_all(rules(config), periods)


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
        rules: Returns the taxes, lending rules and conditions that changed in the
            period. It is given the settings of the run, which hold the usual ones.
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
    rules: Callable[[ModelConfig], EconomyRules] = usual_rules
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

    @property
    def events(self) -> list[tuple[int, str]]:
        """What changed in the rules and conditions, with the period of each change."""
        rules = self.rules(
            ModelConfig()
        )  # dates and notes are the same for any settings
        timelines = cast("Mapping[str, Timeline]", rules).values()
        return sorted(
            (change.start, change.note)
            for timeline in timelines
            for change in timeline.changes
            if change.note and 0 <= change.start < self.n_periods
        )

    def between(self, start: str, end: str) -> HistoricalScenario:
        """Return the part of the scenario from one quarter to another, both included.

        It begins with the house prices and pay of the new start, and keeps the
        rules that were already in force by then.

        Args:
            start: First quarter (e.g. ``"2015Q1"``).
            end: Last quarter.

        Raises:
            ValueError: If a quarter is not in the scenario, or *end* is before *start*.
        """
        labels = self.quarter_labels
        for quarter in (start, end):
            if quarter not in labels:
                raise ValueError(
                    f"{quarter!r} is not between {labels[0]} and {labels[-1]}"
                )
        first, last = labels.index(start), labels.index(end) + 1
        if last <= first:
            raise ValueError(f"the end ({end}) is before the start ({start})")
        growth = math.prod(1 + g for g in self.income_growth_path[:first])
        prices = self.actual_hpi[first:last]
        return replace(
            self,
            start_quarter=start,
            n_periods=last - first,
            initial_average_price=prices[0] if prices else self.initial_average_price,
            initial_pay_level=self.initial_pay_level * growth,
            bank_rate_path=self.bank_rate_path[first:last],
            mortgage_rate_path=self.mortgage_rate_path[first:last],
            income_growth_path=self.income_growth_path[first:last],
            rules=partial(_delayed, self.rules, -first),
            actual_hpi=prices,
            actual_transactions=self.actual_transactions[first:last],
        )
