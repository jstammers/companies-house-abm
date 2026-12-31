"""Risky asset (security) for the financial-crash module.

See ``docs/financial-market-crash.md`` §5.2.  News is public, so a change in
the fundamental value moves the price one-for-one.  Order flow the dealer
cannot absorb then pushes the price away from fundamental value (M4), and that
gap closes gradually as the flow is digested.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RiskyAsset:
    """A tradable security with a fundamental value distinct from its price."""

    asset_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    asset_class: str = "equity"
    price: float = 100.0
    fundamental_value: float = 100.0
    shares_outstanding: float = 10_000_000.0
    daily_volume: float = 500_000.0  # average daily volume (ADV)
    realised_volatility: float = 0.01  # EWMA daily volatility
    haircut: float = 0.15
    previous_price: float = 100.0
    # Undigested net order flow (shares; negative = selling), split between
    # quick market-maker recovery and slow-moving capital (M4)
    fast_flow: float = 0.0
    slow_flow: float = 0.0

    @property
    def daily_return(self) -> float:
        """Return over the most recent :meth:`roll`."""
        if self.previous_price <= 0:
            return 0.0
        return self.price / self.previous_price - 1.0

    @property
    def mispricing(self) -> float:
        """Fractional gap between fundamental value and price; > 0 = cheap."""
        if self.price <= 0:
            return 0.0
        return (self.fundamental_value - self.price) / self.price

    @property
    def dislocation(self) -> float:
        """Log gap between price and fundamental value; < 0 = fire-sale discount."""
        return math.log(self.price / self.fundamental_value)

    def digest_flow(self, resiliency: float, slow_resiliency: float) -> None:
        """Let the market absorb one day's worth of past order flow (M4, M5)."""
        self.fast_flow *= 1.0 - resiliency
        self.slow_flow *= 1.0 - slow_resiliency

    def add_flow(self, shares: float) -> None:
        """Record net order flow that the dealer could not absorb."""
        self.fast_flow += shares
        self.slow_flow += shares

    def reprice(self, impact_coefficient: float, persistent_share: float) -> None:
        """Set the price from fundamental value and undigested flow (M4).

        The square-root law applies to *accumulated* flow, so the impact of an
        order does not depend on how many pieces it is split into.
        """
        depth = self.daily_volume
        if depth <= 0:
            return
        pressure = persistent_share * _signed_sqrt(self.slow_flow / depth) + (
            1.0 - persistent_share
        ) * _signed_sqrt(self.fast_flow / depth)
        impact = impact_coefficient * self.realised_volatility * pressure
        self.price = max(self.fundamental_value * math.exp(impact), 0.01)

    def roll(self) -> None:
        """Advance the return-calculation anchor to the current price."""
        self.previous_price = self.price

    def update_volatility(self, ewma_lambda: float = 0.94, floor: float = 0.0) -> None:
        """EWMA update of realised volatility from the latest return (M2).

        ``floor`` keeps market depth finite: price impact scales with realised
        volatility (M4), so volatility must not decay to exactly zero.
        """
        r = self.daily_return
        variance = ewma_lambda * self.realised_volatility**2 + (1 - ewma_lambda) * r**2
        self.realised_volatility = max(math.sqrt(max(variance, 0.0)), floor)

    def get_state(self) -> dict[str, Any]:
        """Return asset state for logging/analysis."""
        return {
            "asset_id": self.asset_id,
            "asset_class": self.asset_class,
            "price": self.price,
            "fundamental_value": self.fundamental_value,
            "realised_volatility": self.realised_volatility,
            "haircut": self.haircut,
            "daily_return": self.daily_return,
            "mispricing": self.mispricing,
        }


def _signed_sqrt(x: float) -> float:
    return math.copysign(math.sqrt(abs(x)), x)
