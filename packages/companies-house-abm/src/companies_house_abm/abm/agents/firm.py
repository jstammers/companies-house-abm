"""Firm agent for the ABM.

Firms are the core productive agents.  Each firm holds a balance sheet
derived from Companies House data and makes pricing, production,
employment and investment decisions each period.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from mesa import Agent, Model

if TYPE_CHECKING:
    from typing import Any

    import numpy as np

    from companies_house_abm.abm.config import FirmBehaviorConfig


class Firm(Agent):
    """A firm agent initialised from financial data.

    Attributes:
        sector: Industry sector the firm operates in.
        employees: Number of employees.
        wage_bill: Total wage costs per period.
        wage_rate: Average pay per worker, and the wage offered to new ones.
        productivity: Quantity one worker makes per period.
        turnover: Revenue from sales.
        price: Unit price for the firm's output.
        output: Quantity produced.
        inventory: Stock of unsold goods.
        cash: Liquid assets.
        debt: Outstanding loans.
        capital: Tangible fixed assets (productive capacity).
        equity: Net assets (assets minus liabilities).
        profit: Net profit for the current period.
        markup: Current price markup over unit cost.
    """

    def __init__(
        self,
        model: Model,
        *,
        sector: str = "other_services",
        employees: int = 0,
        wage_bill: float = 0.0,
        turnover: float = 0.0,
        capital: float = 0.0,
        cash: float = 0.0,
        debt: float = 0.0,
        equity: float = 0.0,
        behavior: FirmBehaviorConfig | None = None,
    ) -> None:
        super().__init__(model)
        self.sector = sector
        self.employees = employees
        self.wage_bill = wage_bill
        self.turnover = turnover
        self.capital = capital
        self.cash = cash
        self.debt = debt
        self.equity = equity

        # Derived / mutable state
        self.price: float = 1.0
        self.output: float = turnover  # initial output = revenue at p=1
        self.inventory: float = 0.0
        self.profit: float = 0.0
        self.markup: float = behavior.price_markup if behavior else 0.15
        self.vacancies: int = 0
        self.layoffs: int = 0
        self.wage_rate: float = (wage_bill / employees) if employees > 0 else 0.0
        self.productivity: float = (
            turnover / employees if employees > 0 and turnover > 0 else 1.0
        )
        self.desired_production: float = self.output
        self.bankrupt: bool = False

        # Bounded rationality: satisficing markup heuristic
        self._profit_rate_history: list[float] = []

        self._behavior = behavior

    # ------------------------------------------------------------------
    # Step logic
    # ------------------------------------------------------------------

    def step(self) -> None:
        """Execute one period of firm behaviour.

        The sequence follows the design document:
        1. Set desired production based on past demand
        2. Set price based on markup over unit cost
        3. Determine employment needs
        4. Produce
        5. Update financials
        """
        if self.bankrupt:
            return

        self._plan_production()
        self._set_price()
        self._determine_labour_demand()
        self._produce()
        self._update_financials()

    def _plan_production(self) -> None:
        """Decide how much to produce based on demand and inventories."""
        inv_target = self._behavior.inventory_target_ratio if self._behavior else 0.2
        # Target production to meet expected sales + replenish inventory
        expected_sales = self.turnover / max(self.price, 1e-9)
        desired = expected_sales + inv_target * expected_sales - self.inventory
        self.desired_production = max(desired, 0.0)

    def _set_price(self) -> None:
        """Set the output price as a markup over the wages in one unit of output."""
        if self.wage_rate > 0:
            self.price = self.wage_rate / self.productivity * (1 + self.markup)

    @property
    def _capacity(self) -> float:
        """The most that the firm's capital can produce in one period."""
        utilization = (
            self._behavior.capacity_utilization_target if self._behavior else 0.85
        )
        return self.capital * utilization

    def _determine_labour_demand(self) -> None:
        """Calculate how many workers to hire or lay off for desired production."""
        planned = min(self.desired_production, self._capacity)
        needed = math.ceil(planned / self.productivity - 1e-9)
        self.vacancies = max(needed - self.employees, 0)
        self.layoffs = max(self.employees - needed, 0)

    def _produce(self) -> None:
        """Produce output using available labour and capital."""
        labour_output = self.employees * self.productivity
        self.output = min(self.desired_production, labour_output, self._capacity)
        self.inventory += self.output

    def _update_financials(self) -> None:
        """Update financial state using last-period goods-market revenue.

        ``self.turnover`` is set by the goods market after clearing and
        represents monetary revenue from actual sales.  Inventory is
        managed by the goods market; this method handles only the
        profit-and-loss accounting.

        The previous implementation also reduced inventory here, which
        left zero stock for the goods market.  The goods market would
        then record zero sales, the firm would plan for zero production,
        and the resulting zero output would spiral into bankruptcy even
        for otherwise-viable firms.
        """
        revenue = self.turnover  # monetary; set by goods market each period
        self.wage_bill = self.employees * self.wage_rate
        self.profit = revenue - self.wage_bill
        self.cash += self.profit
        self.equity += self.profit

        # Bankruptcy check
        if self.equity < 0 and self.capital > 0:
            ratio = self.equity / self.capital
            threshold = (
                self._behavior.capacity_utilization_target * -1
                if self._behavior
                else -0.5
            )
            if ratio < threshold:
                self.bankrupt = True

    def pay_out_profit(self, tax: float) -> float:
        """Pay *tax* on this period's profit, and the rest to the firm's owners.

        Args:
            tax: Corporate tax due.

        Returns:
            The amount paid to the owners. A firm keeps what it needs to stay out
            of debt.
        """
        dividend = max(min(self.profit - tax, self.cash - tax), 0.0)
        self.cash -= tax + dividend
        self.equity -= tax + dividend
        return dividend

    # ------------------------------------------------------------------
    # Markup adaptation
    # ------------------------------------------------------------------

    def adapt_markup(
        self,
        excess_demand: float,
        rng: np.random.Generator | None = None,
    ) -> None:
        """Adjust markup in response to market conditions.

        Implements a satisficing heuristic (Simon 1955): the firm only responds
        fully to market signals when its recent profit rate is below its
        aspiration level.  When satisficed (profit above aspiration), the firm
        makes a much smaller adjustment, conserving behavioural inertia.

        Args:
            excess_demand: Positive means demand exceeds supply.
            rng: Optional random number generator.  When provided and
                ``markup_noise_std > 0``, Gaussian noise is added to the
                markup adjustment.
        """
        if self._behavior:
            speed = self._behavior.markup_adjustment_speed
            aspiration = self._behavior.satisficing_aspiration_rate
            window = self._behavior.satisficing_window
            noise_std = self._behavior.markup_noise_std
        else:
            speed = 0.1
            aspiration = 0.5
            window = 4
            noise_std = 0.0

        # Track rolling profit rate (profit / turnover)
        profit_rate = self.profit / max(abs(self.turnover), 1e-9)
        self._profit_rate_history.append(profit_rate)
        if len(self._profit_rate_history) > window:
            self._profit_rate_history.pop(0)

        avg_profit_rate = sum(self._profit_rate_history) / len(
            self._profit_rate_history
        )

        # Satisficing: firms that are "satisficed" (above aspiration) respond
        # much less aggressively to market signals (Simon 1955)
        if len(self._profit_rate_history) >= 2 and avg_profit_rate >= aspiration:
            adjustment = speed * excess_demand * 0.1
        else:
            adjustment = speed * excess_demand

        # Optional stochastic noise
        if rng is not None and noise_std > 0:
            adjustment += float(rng.normal(0, noise_std))

        if adjustment > 0 or self.markup > 0.01:
            self.markup = max(0.01, self.markup + adjustment)

    # ------------------------------------------------------------------
    # Hire / fire interface used by the labor market
    # ------------------------------------------------------------------

    def hire(self, count: int, wage: float) -> None:
        """Hire *count* workers at the given *wage*.

        Args:
            count: Number of workers to hire.
            wage: Wage per new worker. The pay of the others does not change.
        """
        self.employees += count
        self.wage_bill += count * wage
        self.wage_rate = self.wage_bill / self.employees
        self.vacancies = max(self.vacancies - count, 0)

    def fire(self, count: int, wage: float | None = None) -> None:
        """Lay off *count* workers.

        Args:
            count: Number of workers to fire.
            wage: Wage of each of them. Defaults to the firm's average.
        """
        count = min(count, self.employees)
        self.employees -= count
        self.layoffs = max(self.layoffs - count, 0)
        if self.employees == 0:
            self.wage_bill = 0.0  # keep the wage rate, to offer to new workers
            return
        self.wage_bill -= count * (self.wage_rate if wage is None else wage)
        self.wage_rate = self.wage_bill / self.employees

    # ------------------------------------------------------------------
    # State reporting
    # ------------------------------------------------------------------

    @property
    def aspiration_rate(self) -> float:
        """Rolling average profit rate used as the satisficing aspiration."""
        if not self._profit_rate_history:
            return self._behavior.satisficing_aspiration_rate if self._behavior else 0.5
        return sum(self._profit_rate_history) / len(self._profit_rate_history)

    def get_state(self) -> dict[str, Any]:
        """Return a snapshot of the firm's state."""
        return {
            "unique_id": self.unique_id,
            "agent_type": type(self).__name__.lower(),
            "sector": self.sector,
            "employees": self.employees,
            "wage_bill": self.wage_bill,
            "turnover": self.turnover,
            "price": self.price,
            "output": self.output,
            "inventory": self.inventory,
            "cash": self.cash,
            "debt": self.debt,
            "capital": self.capital,
            "equity": self.equity,
            "profit": self.profit,
            "markup": self.markup,
            "aspiration_rate": self.aspiration_rate,
            "bankrupt": self.bankrupt,
        }
