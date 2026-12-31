"""Government agent for the ABM.

The government collects taxes, provides public spending and transfers,
and follows a fiscal rule to adjust the deficit over time.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from companies_house_abm.abm.base import EconomyAgent
from companies_house_abm.abm.rules import FlatTax

if TYPE_CHECKING:
    from typing import Any

    from companies_house_abm.abm.base import ConfiguredModel
    from companies_house_abm.abm.config import ModelConfig
    from companies_house_abm.abm.rules import Tax


class Government(EconomyAgent):
    """The government agent.

    Attributes:
        income_tax: Tax on the income of households.
        profits_tax: Tax on the profits of firms.
        benefit_rate: Unemployment benefit as a share of the average wage.
        tax_revenue: Total tax collected this period.
        expenditure: Government spending this period.
        deficit: Revenue minus expenditure (negative = deficit).
        debt: Accumulated deficits.
        gdp_estimate: Latest estimate of GDP for fiscal rule calculations.
        spending_ratio: Planned spending as a fraction of GDP.
    """

    def __init__(self, model: ConfiguredModel[ModelConfig]) -> None:
        super().__init__(model)
        fiscal = self.config.fiscal_rule
        self.income_tax: Tax = FlatTax(fiscal.tax_rate_income_base)
        self.profits_tax: Tax = FlatTax(fiscal.tax_rate_corporate)
        self.benefit_rate = self.config.transfers.unemployment_benefit_ratio

        self.tax_revenue: float = 0.0
        self.expenditure: float = 0.0
        self.deficit: float = 0.0
        self.debt: float = 0.0
        self.gdp_estimate: float = 0.0
        self.transfer_spending: float = 0.0
        self.spending_ratio = self._plan = fiscal.spending_gdp_ratio

    # ------------------------------------------------------------------
    # Tax collection
    # ------------------------------------------------------------------

    def collect_corporate_tax(self, profits: float) -> float:
        """Calculate and return corporate tax due.

        Args:
            profits: Pre-tax profits to levy.

        Returns:
            Tax amount collected.
        """
        tax = self.profits_tax.due(max(profits, 0.0))
        self.tax_revenue += tax
        return tax

    def collect_income_tax(self, income: float) -> float:
        """Calculate and return income tax due.

        Args:
            income: Gross income to levy.

        Returns:
            Tax amount collected.
        """
        tax = self.income_tax.due(max(income, 0.0))
        self.tax_revenue += tax
        return tax

    def collect_transaction_tax(self, amount: float) -> None:
        """Collect what buyers of homes paid on top of the price."""
        self.tax_revenue += amount

    # ------------------------------------------------------------------
    # Spending
    # ------------------------------------------------------------------

    def plan_spending(self, share: float) -> None:
        """Plan to spend *share* of GDP.

        The fiscal rule moves spending away from the plan, to keep the deficit near its
        target. A new plan moves it by as much as the plan changes.
        """
        self.spending_ratio += share - self._plan
        self._plan = share

    def calculate_spending(self) -> float:
        """Determine government spending for the period.

        Returns:
            Planned spending amount.
        """
        self.expenditure = self.spending_ratio * max(self.gdp_estimate, 0.0)
        return self.expenditure

    def pay_unemployment_benefit(
        self, average_wage: float, unemployed_count: int
    ) -> float:
        """Calculate and return unemployment benefit payments.

        Args:
            average_wage: Economy-wide average wage.
            unemployed_count: Number of unemployed households.

        Returns:
            Total transfer amount.
        """
        total = self.benefit_rate * average_wage * unemployed_count
        self.transfer_spending += total
        return total

    # ------------------------------------------------------------------
    # Step logic
    # ------------------------------------------------------------------

    def step(self) -> None:
        """Execute one period of government behaviour.

        Call it after :meth:`end_period`: it sets the spending of the next period
        from the deficit of this one.
        """
        self._apply_fiscal_rule()

    def begin_period(self) -> None:
        """Reset per-period flow variables."""
        self.tax_revenue = 0.0
        self.expenditure = 0.0
        self.transfer_spending = 0.0

    def end_period(self) -> None:
        """Finalize the period: compute deficit and accumulate debt."""
        self.deficit = self.tax_revenue - (self.expenditure + self.transfer_spending)
        self.debt -= self.deficit  # deficit is negative → debt increases

    def _apply_fiscal_rule(self) -> None:
        """Move planned spending toward the deficit target.

        Spending falls when the deficit is above its target, and rises when the
        deficit is below it or there is a surplus.
        """
        if not self.config.fiscal_rule.active:
            return

        if self.gdp_estimate <= 0:
            return

        target = self.config.fiscal_rule.deficit_target
        speed = self.config.fiscal_rule.deficit_adjustment_speed

        deficit_ratio = -self.deficit / self.gdp_estimate  # deficit is negative
        self.spending_ratio += speed * (target - deficit_ratio)
        self.spending_ratio = max(self.spending_ratio, 0.0)

    # ------------------------------------------------------------------
    # State reporting
    # ------------------------------------------------------------------

    def get_state(self) -> dict[str, Any]:
        """Return a snapshot of the government's state."""
        return {
            "unique_id": self.unique_id,
            "agent_type": type(self).__name__.lower(),
            "tax_revenue": self.tax_revenue,
            "expenditure": self.expenditure,
            "transfer_spending": self.transfer_spending,
            "deficit": self.deficit,
            "debt": self.debt,
            "gdp_estimate": self.gdp_estimate,
        }
