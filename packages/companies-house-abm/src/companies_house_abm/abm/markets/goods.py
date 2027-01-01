"""Goods market for the ABM.

Firms post prices and quantities; households and government purchase
goods.  Buyers are allocated across sellers by the goods they have in
stock and their relative price competitiveness.  Buyers who find a firm
sold out go on to the others.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from companies_house_abm.abm.config import ModelConfig
from companies_house_abm.abm.markets.base import BaseMarket

if TYPE_CHECKING:
    from typing import Any

    from numpy.random import Generator

    from companies_house_abm.abm.agents.firm import Firm
    from companies_house_abm.abm.agents.government import Government
    from companies_house_abm.abm.agents.household import Household
    from companies_house_abm.abm.base import ConfiguredModel


#: Most excess demand that a firm reacts to, compared with its stock. The firms of the
#: whole economy never see as much. A sector with a handful of workers can.
MAX_EXCESS_DEMAND = 2.0


class GoodsMarket(BaseMarket[ModelConfig]):
    """The goods market.

    Attributes:
        total_sales: Aggregate sales volume (monetary) in the last round.
        average_price: Average price across firms after clearing.
        excess_demand: Aggregate excess demand (positive) or supply.
        inflation: Period-on-period price change.
    """

    def __init__(self, model: ConfiguredModel[ModelConfig]) -> None:
        super().__init__(model)
        self.total_sales: float = 0.0
        self.average_price: float = 1.0
        self.excess_demand: float = 0.0
        self.inflation: float = 0.0
        # None until the first clear() so that the period-1 transition from the
        # initialised price index (1.0) to cost-based firm prices does not
        # register as hyperinflation and destabilise the Taylor rule.
        self._previous_price: float | None = None

        self._firms: list[Firm] = []
        self._households: list[Household] = []
        self._government: Government | None = None

    def set_agents(
        self,
        firms: list[Firm],
        households: list[Household],
        government: Government | None = None,
    ) -> None:
        """Register participating agents.

        Args:
            firms: Firm agents supplying goods.
            households: Household agents demanding goods.
            government: Government agent demanding goods.
        """
        self._firms = firms
        self._households = households
        self._government = government

    def clear(self, rng: Generator | None = None) -> dict[str, Any]:
        """Clear the goods market.

        1. Compute total demand from households and government.
        2. Compute total supply from firms' inventory.
        3. Allocate demand across firms by stock and price competitiveness, and
           pass on what sold-out firms could not supply until either the goods or
           the buyers run out.
        4. Update firm turnover / inventory.
        5. Return the money for goods that could not be bought.

        Args:
            rng: Seeded numpy RNG forwarded to :meth:`~Firm.adapt_markup` for
                 reproducible stochastic markup adjustment.

        Returns:
            Aggregate market outcomes.
        """
        active_firms = [f for f in self._firms if not f.bankrupt]

        # ---- demand side ----
        total_demand = sum(h.consumption for h in self._households)
        if self._government:
            total_demand += self._government.expenditure

        # ---- supply side ----
        total_supply = sum(f.inventory * f.price for f in active_firms)

        self.excess_demand = total_demand - total_supply

        if not active_firms:
            self.total_sales = 0.0
            self._refund_unmet(total_demand)
            return self.get_state()

        # ---- matching ----
        prices = np.array([f.price for f in active_firms])
        stock = np.array([f.inventory for f in active_firms]) * prices
        wishes = self._preferences(active_firms)
        first_choice, sales = self._match(total_demand, wishes, stock)
        self.total_sales = float(sales.sum())

        for firm, wanted, available, sold in zip(
            active_firms, first_choice, stock, sales, strict=True
        ):
            quantity_sold = float(sold) / max(firm.price, 1e-9)
            firm.inventory = max(firm.inventory - quantity_sold, 0.0)
            firm.turnover = float(sold)

            # Firms adapt their markup to the excess demand. It counts up to a limit,
            # because next to an empty stock any demand is infinite.
            firm_excess = float((wanted - available) / max(available, 1e-9))
            firm.adapt_markup(min(firm_excess, MAX_EXCESS_DEMAND), rng=rng)

        self._refund_unmet(total_demand)

        # ---- average price and inflation ----
        # Use a sales-weighted (Paasche) price index so that firms with zero
        # sales get zero weight.  An arithmetic mean of all posted prices is
        # dominated by outliers (firms with near-zero output and therefore
        # extremely high unit costs) and is economically misleading.
        if active_firms:
            total_value = sum(f.turnover for f in active_firms if f.turnover > 0)
            total_qty = sum(
                f.turnover / f.price
                for f in active_firms
                if f.turnover > 0 and f.price > 0
            )
            new_price = (
                total_value / total_qty
                if total_qty > 0
                else self.average_price  # no sales this period — keep prior
            )

            if self._previous_price is not None and self._previous_price > 0:
                self.inflation = (
                    new_price - self._previous_price
                ) / self._previous_price
            # else: first call — no prior baseline, leave inflation = 0.0
            self._previous_price = new_price
            self.average_price = new_price

        return self.get_state()

    def _refund_unmet(self, demand: float) -> None:
        """Give buyers back the money for goods that were not there to buy."""
        if demand <= 0:
            return
        unmet = 1.0 - self.total_sales / demand
        for household in self._households:
            household.refund(household.consumption * unmet)
        if self._government:
            self._government.expenditure *= 1.0 - unmet

    def _preferences(self, firms: list[Firm]) -> np.ndarray:
        """Return how much buyers want to spend at each firm, compared with the others.

        All firms sell the same thing here, so buyers go to those that have a lot in
        stock and ask less than others.
        """
        prices = np.array([firm.price for firm in firms])
        stock = np.array([firm.inventory for firm in firms]) * prices
        return (prices.max() - prices + 1e-9) * stock

    @staticmethod
    def _match(
        demand: float, preferences: np.ndarray, stock: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Share *demand* out among firms.

        Args:
            demand: Money that buyers want to spend.
            preferences: How much of it they want to spend at each firm, in any unit.
            stock: Value of the goods that each firm has.

        Returns:
            The money that buyers first wanted to spend at each firm, and the money
            that they spent there in the end.
        """
        weights = preferences.astype(float)
        first_choice = np.zeros(len(stock))
        remaining = stock.copy()
        left = demand
        # Every round but the last sells out at least one firm
        for attempt in range(len(stock)):
            total = weights.sum()
            if left <= 1e-9 * demand or total <= 0:
                break
            wanted = left * weights / total
            if attempt == 0:
                first_choice = wanted
            sold = np.minimum(wanted, remaining)
            weights[wanted >= remaining] = 0.0
            remaining -= sold
            left -= float(sold.sum())
        return first_choice, stock - remaining

    def get_state(self) -> dict[str, Any]:
        """Return goods market statistics."""
        return {
            "total_sales": self.total_sales,
            "average_price": self.average_price,
            "excess_demand": self.excess_demand,
            "inflation": self.inflation,
        }
