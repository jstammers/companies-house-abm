"""Mortgage asset class for the housing market."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from companies_house_abm.abm.config import MONTHS_PER_PERIOD

if TYPE_CHECKING:
    from companies_house_abm.abm.agents.bank import Bank
    from companies_house_abm.abm.agents.household import Household


@dataclass
class Mortgage:
    """A mortgage loan linking a borrower (household) to a lender (bank).

    The household holds it, as its ``mortgage``, until it is paid off or the home is
    sold.
    """

    # Identity
    mortgage_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    borrower: Household | None = field(default=None, repr=False)
    lender: Bank | None = field(default=None, repr=False)
    property_id: str = ""

    # Loan terms
    principal: float = 0.0  # original loan amount
    outstanding: float = 0.0  # current outstanding balance
    interest_rate: float = 0.04  # annual rate
    rate_type: str = "fixed"  # "fixed" or "variable"
    term_months: int = 300  # 25 years
    remaining_months: int = 300
    monthly_payment: float = 0.0  # required monthly payment

    # Risk metrics at origination
    ltv_at_origination: float = 0.0  # loan-to-value
    dti_at_origination: float = 0.0  # debt-to-income multiple

    # Arrears tracking
    in_arrears: bool = False
    arrears_months: int = 0

    # Timing
    start_period: int = 0

    def __post_init__(self) -> None:
        """Calculate monthly payment if not already set."""
        if self.monthly_payment == 0.0 and self.principal > 0:
            self.monthly_payment = self._calculate_monthly_payment()

    def _calculate_monthly_payment(self) -> float:
        """Standard annuity formula for monthly mortgage payment."""
        return self._annuity(self.principal, self.term_months)

    def _annuity(self, balance: float, months: int) -> float:
        if months <= 0:
            return 0.0
        monthly_rate = self.interest_rate / 12.0
        if monthly_rate == 0.0:
            return balance / months
        factor = (1.0 + monthly_rate) ** months
        return balance * monthly_rate * factor / (factor - 1.0)

    def reset_rate(self, interest_rate: float) -> None:
        """Charge a new rate, and spread the balance over the months left."""
        self.interest_rate = interest_rate
        self.monthly_payment = self._annuity(self.outstanding, self.remaining_months)

    def current_ltv(self, property_value: float) -> float:
        """Current loan-to-value ratio."""
        if property_value <= 0:
            return float("inf")
        return self.outstanding / property_value

    def amortize(self) -> float:
        """Process one month of the mortgage.

        Returns the monthly payment amount.  Reduces the outstanding
        balance by the principal portion.
        """
        if self.remaining_months <= 0 or self.outstanding <= 0:
            return 0.0

        monthly_rate = self.interest_rate / 12.0
        interest_portion = self.outstanding * monthly_rate
        principal_portion = self.monthly_payment - interest_portion

        self.outstanding = max(0.0, self.outstanding - principal_portion)
        self.remaining_months -= 1
        return self.monthly_payment

    def record_missed_payment(self) -> None:
        """Record that the payments of a period were missed."""
        self.in_arrears = True
        self.arrears_months += MONTHS_PER_PERIOD

    def record_payment_made(self) -> None:
        """Record a successful mortgage payment, resetting arrears counter."""
        self.in_arrears = False
        self.arrears_months = 0

    def get_state(self) -> dict[str, object]:
        """Return mortgage state for logging/analysis."""
        return {
            "mortgage_id": self.mortgage_id,
            "borrower_id": self.borrower.unique_id if self.borrower else None,
            "lender_id": self.lender.unique_id if self.lender else None,
            "property_id": self.property_id,
            "outstanding": self.outstanding,
            "interest_rate": self.interest_rate,
            "rate_type": self.rate_type,
            "remaining_months": self.remaining_months,
            "monthly_payment": self.monthly_payment,
            "ltv_at_origination": self.ltv_at_origination,
            "in_arrears": self.in_arrears,
            "arrears_months": self.arrears_months,
        }
