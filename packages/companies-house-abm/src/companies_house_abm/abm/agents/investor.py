"""LeveragedInvestor agent for the financial-crash module.

See ``docs/financial-market-crash.md`` §5.1, §5.3, §5.4 (M1, M3, M6).
Funding is represented as a single net-debt wedge: positive values are a
margin loan, negative values are surplus cash. This is algebraically
equivalent to tracking cash and margin debt separately for the purpose of
computing equity and leverage, and matches the aggregate-fund abstraction in
Thurner, Farmer & Geanakoplos (2012) — the reference implementation the
design doc cites for this core.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from mesa import Agent

if TYPE_CHECKING:
    from mesa import Model

    from companies_house_abm.abm.config import InvestorConfig


class LeveragedInvestor(Agent):
    """A leveraged investor holding a basket of risky assets on margin."""

    def __init__(
        self,
        model: Model,
        *,
        n_assets: int,
        basket: np.ndarray,
        target_leverage: float = 3.0,
        rebalancing_speed: float = 0.25,
        normal_haircut: float = 0.0,
        config: InvestorConfig | None = None,
    ) -> None:
        super().__init__(model)
        self.basket = basket
        self.target_leverage = target_leverage
        self.rebalancing_speed = rebalancing_speed
        self.normal_haircut = normal_haircut
        self.holdings = np.zeros(n_assets)
        self.opening_holdings = np.zeros(n_assets)
        self.net_debt = 0.0
        self.defaulted = False
        self._config = config

    # ------------------------------------------------------------------
    # Balance-sheet identities (§5.3)
    # ------------------------------------------------------------------

    def gross_assets(self, prices: np.ndarray) -> float:
        """Market value of the current portfolio."""
        return float(np.dot(self.holdings, prices))

    def equity(self, prices: np.ndarray) -> float:
        """assets - liabilities."""
        return self.gross_assets(prices) - self.net_debt

    def leverage(self, prices: np.ndarray) -> float:
        """assets / equity."""
        eq = self.equity(prices)
        if eq <= 0:
            return math.inf
        return self.gross_assets(prices) / eq

    def portfolio_haircut(self, prices: np.ndarray, haircuts: np.ndarray) -> float:
        """Value-weighted haircut on current holdings (basket mean if none)."""
        value = self.holdings * prices
        total = value.sum()
        if total > 0:
            return float(np.dot(value, haircuts) / total)
        return float(haircuts[self.basket].mean()) if self.basket.any() else 0.0

    def funded_target(self, prices: np.ndarray, haircuts: np.ndarray) -> float:
        """Target leverage at current funding terms (M2).

        ``target_leverage`` holds at ``normal_haircut``. Investors use a fixed
        share of the leverage lenders offer, which is 1 / haircut, so their
        target moves inversely with haircuts (Adrian & Shin 2010; Aymanns &
        Farmer 2015). With haircuts held constant it is a fixed target.
        """
        haircut = self.portfolio_haircut(prices, haircuts)
        if haircut <= 0 or self.normal_haircut <= 0:
            return self.target_leverage
        return self.target_leverage * self.normal_haircut / haircut

    def leverage_limit(
        self,
        prices: np.ndarray,
        haircuts: np.ndarray,
        margin_call_multiple: float,
    ) -> float:
        """Leverage above which the investor faces a margin call (M3)."""
        limit = self.funded_target(prices, haircuts) * margin_call_multiple
        haircut = self.portfolio_haircut(prices, haircuts)
        return min(limit, 1.0 / haircut) if haircut > 0 else limit

    def start_day(self) -> None:
        """Record opening holdings, which the daily liquidation cap is set by."""
        self.opening_holdings = self.holdings.copy()

    def in_margin_call(
        self,
        prices: np.ndarray,
        haircuts: np.ndarray,
        margin_call_multiple: float,
    ) -> bool:
        """Whether the leverage or funding constraint is breached (M3)."""
        if self.defaulted or self.equity(prices) <= 0:
            return False
        limit = self.leverage_limit(prices, haircuts, margin_call_multiple)
        return bool(self.leverage(prices) > limit)

    # ------------------------------------------------------------------
    # Order generation
    # ------------------------------------------------------------------

    def desired_orders(
        self,
        prices: np.ndarray,
        haircuts: np.ndarray,
        mispricing: np.ndarray,
        max_liquidation_rate: float,
        margin_call_multiple: float,
        mispricing_sensitivity: float = 5.0,
    ) -> np.ndarray:
        """Voluntary rebalancing orders (in shares), paced by
        ``rebalancing_speed`` (M1).

        Demand has two components: the *level* of desired exposure scales
        with the average mispricing across the investor's basket, up to the
        limit at which a margin call would follow, and the *allocation* within
        that exposure tilts toward the relatively cheaper assets in the basket
        via a softmax over each asset's mispricing.
        """
        if self.defaulted:
            return np.zeros_like(prices)
        eq = self.equity(prices)
        if eq <= 0:
            return np.zeros_like(prices)

        basket_mispricing = mispricing[self.basket]
        mean_mispricing = (
            float(basket_mispricing.mean()) if basket_mispricing.size else 0.0
        )
        effective_leverage = np.clip(
            self.funded_target(prices, haircuts)
            * (1.0 + mispricing_sensitivity * mean_mispricing),
            0.1,
            max(self.leverage_limit(prices, haircuts, margin_call_multiple), 0.1),
        )

        signal = np.where(self.basket, mispricing, 0.0)
        weights = _softmax(signal, self.basket)
        desired_value = weights * effective_leverage * eq
        desired_shares = np.divide(
            desired_value, prices, out=np.zeros_like(prices), where=prices > 0
        )
        trade = self.rebalancing_speed * (desired_shares - self.holdings)
        max_step = max_liquidation_rate * np.maximum(np.abs(self.holdings), 1.0)
        return np.clip(trade, -max_step, max_step)

    def forced_orders(
        self,
        prices: np.ndarray,
        haircuts: np.ndarray,
        max_liquidation_rate: float,
        margin_call_multiple: float,
    ) -> np.ndarray:
        """Sale required to restore the breached constraint (M3).

        Sells pro-rata across held positions until leverage is back at the
        funded target or the hard funding limit, whichever is lower. Sales are
        capped at ``max_liquidation_rate`` of each *opening* position
        per day, however many cascade rounds the day has.
        """
        if not self.in_margin_call(prices, haircuts, margin_call_multiple):
            return np.zeros_like(prices)

        held_value = self.gross_assets(prices)
        if held_value <= 0:
            return np.zeros_like(prices)
        allowed_leverage = min(
            self.funded_target(prices, haircuts),
            self.leverage_limit(prices, haircuts, margin_call_multiple),
        )
        excess = held_value - allowed_leverage * self.equity(prices)
        sale_fraction = np.clip(excess / held_value, 0.0, 1.0)
        sold_today = self.opening_holdings - self.holdings
        remaining = max_liquidation_rate * self.opening_holdings - sold_today
        return -np.clip(sale_fraction * self.holdings, 0.0, np.maximum(remaining, 0.0))

    # ------------------------------------------------------------------
    # Settlement — mark-to-market
    # ------------------------------------------------------------------

    def apply_fill(self, filled: np.ndarray, fill_prices: np.ndarray) -> None:
        """Settle executed trades against the balance sheet."""
        self.holdings = self.holdings + filled
        self.net_debt += float(np.dot(filled, fill_prices))

    def get_state(self, prices: np.ndarray) -> dict[str, object]:
        """Return investor state for logging/analysis."""
        return {
            "unique_id": self.unique_id,
            "equity": self.equity(prices),
            "leverage": self.leverage(prices),
            "net_debt": self.net_debt,
            "defaulted": self.defaulted,
        }


def _softmax(signal: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Softmax over ``signal`` restricted to ``mask``; zero outside it."""
    if not mask.any():
        return np.zeros_like(signal)
    scaled = np.where(mask, signal, -np.inf) * 5.0
    scaled = scaled - np.max(scaled[mask])
    exp = np.where(mask, np.exp(scaled), 0.0)
    total = exp.sum()
    if total <= 0:
        return mask.astype(float) / mask.sum()
    return exp / total
