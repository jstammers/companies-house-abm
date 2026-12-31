"""Credit market for the ABM.

Firms apply for loans from banks.  Banks evaluate credit-worthiness
and set risk-based interest rates.  Credit rationing can occur when
banks' capital constraints are binding.
"""

from __future__ import annotations

from itertools import cycle
from typing import TYPE_CHECKING

from companies_house_abm.abm.config import PERIODS_PER_YEAR, ModelConfig
from companies_house_abm.abm.markets.base import BaseMarket

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Any

    import numpy as np
    from numpy.random import Generator

    from companies_house_abm.abm.agents.bank import Bank
    from companies_house_abm.abm.agents.firm import Firm
    from companies_house_abm.abm.base import ConfiguredModel


class CreditMarket(BaseMarket[ModelConfig]):
    """The credit market.

    Attributes:
        total_lending: New loans extended this period.
        total_applications: Number of loan applications.
        total_approvals: Number of approved applications.
        total_rejections: Number of rejected applications.
        average_rate: Average interest rate on new loans.
        total_defaults: Loan defaults this period.
        interest_paid: Interest that firms pay this period.
    """

    def __init__(self, model: ConfiguredModel[ModelConfig]) -> None:
        super().__init__(model)
        self.total_lending: float = 0.0
        self.total_applications: int = 0
        self.total_approvals: int = 0
        self.total_rejections: int = 0
        self.average_rate: float = 0.0
        self.total_defaults: int = 0
        self.interest_paid: float = 0.0

        self._firms: list[Firm] = []
        self._banks: list[Bank] = []
        self._rng: np.random.Generator | None = None

    def set_agents(
        self,
        firms: list[Firm],
        banks: list[Bank],
        rng: np.random.Generator | None = None,
    ) -> None:
        """Register participating agents.

        Args:
            firms: Firm agents that may demand credit.
            banks: Bank agents that supply credit.
            rng: Optional random number generator forwarded to
                :meth:`~companies_house_abm.abm.agents.bank.Bank.evaluate_loan`
                to enable stochastic credit scoring.
        """
        self._firms = firms
        self._banks = banks
        self._rng = rng

    def clear(self, rng: Generator | None = None) -> dict[str, Any]:  # noqa: ARG002
        """Clear the credit market.

        Each firm has one bank.

        1. Banks write off the loans of firms that failed in the last period.
        2. Firms owe interest on their loans, and repay what they have the cash for.
        3. Firms without cash ask for a loan, and banks grant or refuse it.

        Returns:
            Aggregate credit market outcomes.
        """
        self._reset_period()
        if self._banks:
            self._process_defaults()
            self._process_payments()
            self._process_applications()
        return self.get_state()

    def _reset_period(self) -> None:
        """Reset per-period counters."""
        self.total_lending = 0.0
        self.total_applications = 0
        self.total_approvals = 0
        self.total_rejections = 0
        self.total_defaults = 0
        self.average_rate = 0.0
        self.interest_paid = 0.0

    def _clients(self) -> Iterator[tuple[Firm, Bank]]:
        """Go through the firms, each with its bank."""
        return zip(self._firms, cycle(self._banks), strict=False)

    def _process_defaults(self) -> None:
        """Write off what firms owe that have failed."""
        lost = dict.fromkeys(self._banks, 0.0)
        for firm, bank in self._clients():
            if firm.bankrupt and firm.debt > 0:
                lost[bank] += firm.debt
                firm.debt = firm.interest = 0.0
                self.total_defaults += 1
        for bank, amount in lost.items():
            bank.write_off(amount)

    def _process_payments(self) -> None:
        """Charge firms interest on what they owe, and take back what they can repay."""
        for firm, bank in self._clients():
            if firm.bankrupt:
                continue
            firm.interest = firm.debt * bank.interest_rate / PERIODS_PER_YEAR
            self.interest_paid += firm.interest
            repaid = min(max(firm.cash, 0.0), firm.debt)
            if repaid > 0:
                firm.cash -= repaid
                firm.debt -= repaid
                bank.record_repayment(repaid)

    def _process_applications(self) -> None:
        """Let firms without cash ask their bank for a loan."""
        rates: list[float] = []

        for firm, bank in self._clients():
            if firm.bankrupt:
                continue

            # Firms with negative cash seek a loan
            if firm.cash >= 0:
                continue

            amount = abs(firm.cash)
            self.total_applications += 1

            approved = bank.evaluate_loan(
                amount,
                borrower_equity=firm.equity,
                borrower_revenue=firm.turnover,
                rng=self._rng,
                borrower_debt=firm.debt,
            )

            rationing = self.config.credit_market.rationing

            if approved or not rationing:
                rate = bank.extend_loan(amount)
                firm.cash += amount
                firm.debt += amount
                self.total_approvals += 1
                self.total_lending += amount
                rates.append(rate)
            else:
                self.total_rejections += 1

        if rates:
            self.average_rate = sum(rates) / len(rates)

    def get_state(self) -> dict[str, Any]:
        """Return credit market statistics."""
        return {
            "total_lending": self.total_lending,
            "total_applications": self.total_applications,
            "total_approvals": self.total_approvals,
            "total_rejections": self.total_rejections,
            "average_rate": self.average_rate,
            "total_defaults": self.total_defaults,
            "interest_paid": self.interest_paid,
        }
