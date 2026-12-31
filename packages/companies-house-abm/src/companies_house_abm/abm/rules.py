"""Rules set by the government, the central bank and the regulator.

Each rule answers one question: how much tax is due, what the interest rate should be,
how much a person can borrow. A rule does not know which model asks or when it applies
(see :mod:`companies_house_abm.abm.timeline`). To add a new kind, write a class with the
same method; the models need no change.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, cast

import numpy as np

# ---------------------------------------------------------------------------
# Taxes
# ---------------------------------------------------------------------------


class Tax(Protocol):
    """Says how much tax is due."""

    def due[A: (float, np.ndarray)](self, amount: A) -> A:
        """Return the tax on *amount*, or on each of an array of amounts."""
        ...


@dataclass(frozen=True)
class FlatTax:
    """The same share of every pound."""

    rate: float

    def due[A: (float, np.ndarray)](self, amount: A) -> A:
        return cast("A", self.rate * amount)


@dataclass(frozen=True)
class BandedTax:
    """A rate for the part of an amount in each band.

    Attributes:
        bands: Where each band begins and its rate, from the lowest. For example,
            ``((0, 0.0), (250_000, 0.05))`` takes nothing up to 250,000 and 5% of the
            rest.
    """

    bands: tuple[tuple[float, float], ...]

    def due[A: (float, np.ndarray)](self, amount: A) -> A:
        total = 0.0 * amount
        rate_below = 0.0
        for begins, rate in self.bands:
            total = total + (rate - rate_below) * np.maximum(amount - begins, 0.0)
            rate_below = rate
        return cast("A", total)


def largest_purchase(tax: Tax, money: float, share: float = 1.0) -> float:
    """Return the highest price at which *share* of it, plus the tax, costs *money*."""
    if money <= 0:
        return 0.0
    low, high = 0.0, money / max(share, 1e-9)
    for _ in range(60):
        middle = (low + high) / 2
        if share * middle + tax.due(middle) <= money:
            low = middle
        else:
            high = middle
    return low


# ---------------------------------------------------------------------------
# Interest rates
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Economy:
    """What a central bank sees when it sets its rate.

    Attributes:
        inflation: Inflation over the last year, or the last period.
        slack: How far the economy is below its normal level. Negative in a boom.
        last_rate: The rate it set last time.
    """

    inflation: float
    slack: float
    last_rate: float


class RateRule(Protocol):
    """Says what the policy rate should be."""

    def rate(self, economy: Economy) -> float:
        """Return the rate for the state of the *economy*."""
        ...


@dataclass(frozen=True)
class TaylorRule:
    """A rate that rises with inflation and falls with slack, a little at a time.

    Attributes:
        target: The inflation that the central bank wants.
        neutral: The real rate when inflation is on target and there is no slack.
        on_inflation: Rise in the rate per unit of inflation above the target.
        on_slack: Fall in the rate per unit of slack.
        smoothing: Weight of the last rate.
        floor: Lowest rate.
        ceiling: Highest rate.
        noisy_prices: Take inflation beyond the target, on either side of zero, to be
            on it. For models whose prices jump far more than real ones.
    """

    target: float = 0.02
    neutral: float = 0.0
    on_inflation: float = 1.5
    on_slack: float = 0.5
    smoothing: float = 0.8
    floor: float = 0.001
    ceiling: float = float("inf")
    noisy_prices: bool = False

    def rate(self, economy: Economy) -> float:
        inflation = economy.inflation
        if self.noisy_prices:
            inflation = max(min(inflation, self.target), -self.target)
        wanted = self.neutral + self.target
        wanted += self.on_inflation * (inflation - self.target)
        wanted -= self.on_slack * economy.slack
        rate = self.smoothing * economy.last_rate + (1 - self.smoothing) * wanted
        return max(min(rate, self.ceiling), self.floor)


@dataclass(frozen=True)
class HeldRate:
    """A rate that does not respond to the economy."""

    level: float

    def rate(self, economy: Economy) -> float:  # noqa: ARG002
        return self.level


@dataclass(frozen=True)
class RaisedRate:
    """The rate of another rule, plus a margin."""

    rule: RateRule
    margin: float

    def rate(self, economy: Economy) -> float:
        return self.rule.rate(economy) + self.margin


# ---------------------------------------------------------------------------
# Lending
# ---------------------------------------------------------------------------


class LoanLimit(Protocol):
    """Says how much a person can borrow."""

    def multiple(self, mortgage_rate: float) -> float:
        """Return the largest mortgage, as a multiple of annual income."""
        ...


@dataclass(frozen=True)
class IncomeLimit:
    """The same multiple of income at any interest rate."""

    times: float

    def multiple(self, mortgage_rate: float) -> float:  # noqa: ARG002
        return self.times


@dataclass(frozen=True)
class StressTest:
    """The loan that a borrower could still repay if the rate went up.

    Attributes:
        margin: Rise in the mortgage rate to test.
        share: Part of income that can go on repayments.
        months: Length of the mortgage.
    """

    margin: float = 0.03
    share: float = 0.40
    months: int = 300

    def multiple(self, mortgage_rate: float) -> float:
        monthly = (mortgage_rate + self.margin) / 12
        payment = 1 / self.months  # per pound borrowed
        if monthly > 0:
            factor = (1 + monthly) ** self.months
            payment = monthly * factor / (factor - 1)
        return self.share / 12 / payment


@dataclass(frozen=True)
class Strictest:
    """The lowest of several limits."""

    limits: tuple[LoanLimit, ...]

    def multiple(self, mortgage_rate: float) -> float:
        return min(limit.multiple(mortgage_rate) for limit in self.limits)
