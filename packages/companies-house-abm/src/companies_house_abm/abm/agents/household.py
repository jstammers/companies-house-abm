"""Household agent for the ABM.

Households supply labour, consume goods, accumulate savings, and make
housing decisions (rent vs. buy).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from companies_house_abm.abm.base import EconomyAgent
from companies_house_abm.abm.config import MONTHS_PER_PERIOD
from companies_house_abm.abm.rules import FlatTax

if TYPE_CHECKING:
    from typing import Any

    from companies_house_abm.abm.agents.firm import Firm
    from companies_house_abm.abm.assets.mortgage import Mortgage
    from companies_house_abm.abm.base import ConfiguredModel
    from companies_house_abm.abm.config import ModelConfig
    from companies_house_abm.abm.rules import Tax


class Household(EconomyAgent):
    """A household agent.

    Attributes:
        income: Current period income (wages, transfers and payments to owners).
        dividends: Profits and rents received since the last period.
        housing_payment: Rent, or mortgage interest and repayment, this period.
        rent_and_interest: The part of it that is not repayment.
        wealth: Accumulated savings / deposits.
        consumption: Spending on goods this period.
        employed: Whether the household is employed.
        employer: The firm that employs it, if any.
        wage: Current wage rate.
        mpc: Marginal propensity to consume.
    """

    def __init__(
        self,
        model: ConfiguredModel[ModelConfig],
        *,
        income: float = 0.0,
        wealth: float = 0.0,
        mpc: float = 0.8,
        employed: bool = False,
        employer: Firm | None = None,
        wage: float = 0.0,
    ) -> None:
        super().__init__(model)
        self.income = income
        self.wealth = wealth
        self.mpc = mpc
        self.employed = employed
        self.employer = employer
        self.wage = wage
        self.consumption: float = 0.0
        self.savings: float = 0.0
        self.transfer_income: float = 0.0
        self.dividends: float = 0.0
        self.housing_payment: float = 0.0
        self.rent_and_interest: float = 0.0

        # Bounded rationality: adaptive expectations (Dosi et al. 2010)
        # Initialised to the agent's starting income as the first expectation.
        self.expected_income: float = income
        #: Share of income to set aside for the tax due at the end of the period
        self.income_tax: Tax = FlatTax(0.0)
        # Housing state
        self.tenure: str = "renter"  # "owner_occupier", "renter", "homeless"
        self.property_id: str | None = None
        self.mortgage: Mortgage | None = None
        self.rent: float = 0.0  # monthly rent payment
        self.housing_wealth: float = 0.0  # property value - mortgage outstanding
        self.wants_to_buy: bool = False
        self.wants_to_sell: bool = False
        self.months_searching: int = 0

    # ------------------------------------------------------------------
    # Step logic
    # ------------------------------------------------------------------

    def step(self) -> None:
        """Execute one period of household behaviour.

        1. Receive income (wage if employed, transfers if not).
        2. Make housing payment (rent or mortgage).
        3. Decide consumption from remaining disposable income.
        4. Save the remainder.
        """
        self._receive_income()
        self._make_housing_payment()
        self._consume()
        self._save()

    def _receive_income(self) -> None:
        """Calculate total income and update expected income via EMA.

        Households form adaptive expectations (Dosi et al. 2010): the
        expected income is an exponential moving average of realised income,
        with adaptation speed ``expectation_adaptation_speed``.
        """
        wage_income = self.wage if self.employed else 0.0
        self.income = wage_income + self.transfer_income + self.dividends
        self.dividends = 0.0
        self._update_expected_income()

    def _update_expected_income(self) -> None:
        alpha = self.config.household_behavior.expectation_adaptation_speed
        self.expected_income += alpha * (self.income - self.expected_income)

    @property
    def housing_costs(self) -> float:
        """Rent, or mortgage interest and repayment, that is due in a period."""
        if self.tenure == "renter":
            return MONTHS_PER_PERIOD * self.rent
        if self.mortgage is not None:
            return MONTHS_PER_PERIOD * self.mortgage.monthly_payment
        return 0.0

    def _make_housing_payment(self) -> None:
        """Deduct housing costs from income.

        For owner-occupiers with a mortgage, amortize the mortgage and
        deduct the payment.  For renters, deduct rent.  If the household
        cannot afford the payment, the mortgage enters arrears.
        """
        self.housing_payment = self.rent_and_interest = 0.0
        due = self.housing_costs
        if self.tenure == "renter":
            self.housing_payment = max(min(due, self.income + self.wealth), 0.0)
            self.rent_and_interest = self.housing_payment
        elif self.mortgage is not None:
            owed = self.mortgage.outstanding
            if self.income + self.wealth < due:
                self.mortgage.record_missed_payment()
                return
            self.mortgage.record_payment_made()
            self.housing_payment = sum(
                self.mortgage.amortize() for _ in range(MONTHS_PER_PERIOD)
            )
            repaid = owed - self.mortgage.outstanding
            self.rent_and_interest = self.housing_payment - repaid
        self.income -= self.housing_payment

    def _consume(self) -> None:
        """Determine consumption spending.

        Households spend a share of the income that they expect to have left after
        tax and housing costs, and a little of their wealth.
        Consuming from expected rather than realised income introduces
        consumption smoothing: a temporarily unemployed household does not
        immediately cut spending to zero if it expects to be re-employed soon.
        """
        tax = self.income_tax.due(self.income + self.housing_payment)
        desired = self.spending_from_income() + self.spending_from_wealth()
        # Cannot consume more than actual income + wealth
        self.consumption = max(0.0, min(desired, self.income + self.wealth - tax))

    def spending_from_income(self) -> float:
        """Spending out of the income that is left after tax and housing costs."""
        expected = self.expected_income - self.income_tax.due(self.expected_income)
        return self.mpc * max(expected - self.housing_payment, 0.0)

    def spending_from_wealth(self) -> float:
        """Spending out of savings: a little of them each quarter."""
        smoothing = self.config.household_behavior.consumption_smoothing
        return (1 - smoothing) * 0.04 * self.wealth

    def _save(self) -> None:
        """Save unspent income."""
        self.savings = self.income - self.consumption
        self.wealth += self.savings

    def refund(self, amount: float) -> None:
        """Take back money for goods that the household could not buy."""
        self.consumption -= amount
        self.savings += amount
        self.wealth += amount

    # ------------------------------------------------------------------
    # Housing decisions (used by the housing market)
    # ------------------------------------------------------------------

    def decide_buy_or_rent(
        self,
        average_price: float,
        average_rent: float,
        mortgage_rate: float,
        maintenance_cost: float = 0.01,
        expected_growth: float = 0.0,
        max_ltv: float = 0.90,
    ) -> None:
        """Decide whether to look for a home to buy.

        A renter wants to buy if a year in the average home would cost less as an
        owner than as a tenant.  Owners pay interest on what they have to borrow,
        and maintenance, and gain from the growth in prices that they expect.
        Renters with more savings borrow less, so they still want to buy when
        rates are too high for others.

        Args:
            average_price: Average value of a home.
            average_rent: Average rent for a month.
            mortgage_rate: Yearly interest rate on a new mortgage.
            maintenance_cost: Yearly maintenance as a share of the value.
            expected_growth: Yearly growth in prices that people expect.
            max_ltv: Largest loan as a share of the value.
        """
        # Banks ask for proof of income, and for earlier mortgages to be paid off
        can_borrow = self.employed and self.mortgage is None
        if self.tenure != "renter" or not can_borrow or average_price <= 0:
            self.wants_to_buy = False
            return
        borrowed = min(max(1.0 - self.wealth / average_price, 0.0), max_ltv)
        cost = borrowed * mortgage_rate + maintenance_cost - expected_growth
        self.wants_to_buy = cost * average_price < 12.0 * average_rent

    def update_housing_wealth(self, property_value: float) -> None:
        """Recalculate housing wealth from current property value."""
        if self.tenure == "owner_occupier" and self.mortgage is not None:
            self.housing_wealth = property_value - self.mortgage.outstanding
        elif self.tenure == "owner_occupier":
            self.housing_wealth = property_value
        else:
            self.housing_wealth = 0.0

    # ------------------------------------------------------------------
    # Employment interface used by the labor market
    # ------------------------------------------------------------------

    def become_employed(self, employer: Firm, wage: float) -> None:
        """Transition to employment.

        Args:
            employer: The hiring firm.
            wage: The wage rate offered.
        """
        self.employed = True
        self.employer = employer
        self.wage = wage

    def become_unemployed(self) -> None:
        """Transition to unemployment."""
        self.employed = False
        self.employer = None
        self.wage = 0.0

    def is_searching(self, rng: Any = None) -> bool:
        """Return whether the household is searching for a job.

        Args:
            rng: Optional numpy random generator.

        Returns:
            True if the household should search this period.
        """
        if self.employed:
            return False
        intensity = self.config.household_behavior.job_search_intensity
        if rng is not None:
            return bool(rng.random() < intensity)
        return True  # deterministic when no rng

    # ------------------------------------------------------------------
    # State reporting
    # ------------------------------------------------------------------

    def get_state(self) -> dict[str, Any]:
        """Return a snapshot of the household's state."""
        return {
            "unique_id": self.unique_id,
            "agent_type": type(self).__name__.lower(),
            "income": self.income,
            "expected_income": self.expected_income,
            "wealth": self.wealth,
            "consumption": self.consumption,
            "savings": self.savings,
            "employed": self.employed,
            "employer_id": self.employer.unique_id if self.employer else None,
            "wage": self.wage,
            "mpc": self.mpc,
            "tenure": self.tenure,
            "property_id": self.property_id,
            "rent": self.rent,
            "housing_wealth": self.housing_wealth,
            "has_mortgage": self.mortgage is not None,
        }
