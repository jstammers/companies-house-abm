"""Bank agent for the ABM.

Banks accept deposits, extend credit to firms, originate mortgages,
and must satisfy regulatory capital and reserve requirements.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from companies_house_abm.abm.base import EconomyAgent
from companies_house_abm.abm.config import PERIODS_PER_YEAR

if TYPE_CHECKING:
    from typing import Any

    import numpy as np

    from companies_house_abm.abm.agents.household import Household
    from companies_house_abm.abm.assets.mortgage import Mortgage
    from companies_house_abm.abm.base import ConfiguredModel
    from companies_house_abm.abm.config import ModelConfig


class Bank(EconomyAgent):
    """A bank agent.

    Borrowers pay interest to the bank. It keeps a margin and passes the rest on to
    savers. The margin pays for its running costs and bad loans, and what is left is
    profit. The bank keeps profit until it has the capital that it aims for, and pays
    out the rest.

    Attributes:
        capital: Bank equity / own funds.
        reserves: Central bank reserves held.
        loans: What firms owe.
        non_performing_loans: What firms owed that failed in this period.
        interest_rate: Yearly rate charged on loans to firms.
        profit: Net income for the period.
        retained: Part of the interest that goes into capital or replaces bad loans.
            Savers, staff and owners get the rest.
    """

    def __init__(
        self,
        model: ConfiguredModel[ModelConfig],
        *,
        capital: float = 0.0,
        reserves: float = 0.0,
        loans: float = 0.0,
    ) -> None:
        super().__init__(model)
        self.capital = capital
        self.reserves = reserves
        self.loans = loans
        self.non_performing_loans: float = 0.0
        self.interest_rate: float = 0.05
        self._policy_rate: float = 0.05
        self.profit: float = 0.0
        self.retained: float = 0.0

        # Mortgage state
        self.mortgage_book: float = 0.0
        self.mortgage_npl: float = 0.0
        self.mortgage_rate: float = 0.04
        # Set by the regulator
        self.capital_requirement: float = self.config.banks.capital_requirement
        self.loan_limit = self.config.loan_limit
        self.max_ltv: float = self.config.mortgage.max_ltv
        self.mortgage_count: int = 0

    # ------------------------------------------------------------------
    # Regulatory ratios
    # ------------------------------------------------------------------

    @property
    def risk_weighted_assets(self) -> float:
        """What borrowers owe, counting safer loans for less."""
        return (
            self.loans * self.config.banks.risk_weight
            + self.mortgage_book * self.config.mortgage.mortgage_risk_weight
        )

    @property
    def capital_ratio(self) -> float:
        """Capital adequacy ratio (capital / risk-weighted assets)."""
        risk_weighted = self.risk_weighted_assets
        if risk_weighted <= 0:
            return 1.0
        return self.capital / risk_weighted

    @property
    def target_capital(self) -> float:
        """The capital that the bank aims for: what it must have, and a buffer."""
        buffer = self.config.bank_behavior.capital_buffer
        return (self.capital_requirement + buffer) * self.risk_weighted_assets

    @property
    def deposits(self) -> float:
        """What savers hold: loans and reserves, less the bank's own capital."""
        return self.loans + self.mortgage_book + self.reserves - self.capital

    @property
    def reserve_ratio(self) -> float:
        """Reserve ratio (reserves / deposits)."""
        if self.deposits <= 0:
            return 1.0
        return self.reserves / self.deposits

    @property
    def meets_capital_requirement(self) -> bool:
        """Whether the bank has the capital it must have. If not, it cannot lend."""
        return self.capital_ratio >= self.capital_requirement

    # ------------------------------------------------------------------
    # Step logic
    # ------------------------------------------------------------------

    def step(self) -> None:
        """Work out the profit of the period, and keep what the capital still needs.

        When a firm fails, the bank gets back the collateral that it asked for.
        """
        earned = self._margin() * (1.0 - self.config.bank_behavior.running_costs)
        lost = 1.0 - self.config.credit_market.collateral_requirement
        self.profit = earned - lost * self.non_performing_loans
        kept = min(self.profit, max(self.target_capital - self.capital, 0.0))
        self.capital += kept
        self.retained = kept + self.non_performing_loans

    def set_policy_rate(self, rate: float) -> None:
        """Update the lending rate using a new policy rate.

        Args:
            rate: The central bank policy rate.
        """
        self._policy_rate = rate
        self._set_lending_rate(rate)

    def _set_lending_rate(self, policy_rate: float) -> None:
        """Determine the interest rate for new loans."""
        markup = self.config.bank_behavior.base_interest_markup
        risk = self.config.bank_behavior.risk_premium_sensitivity
        npl_ratio = self.non_performing_loans / self.loans if self.loans > 0 else 0.0
        self.interest_rate = policy_rate + markup + risk * npl_ratio

    def _margin(self) -> float:
        """Return the part of the period's interest that does not go to savers.

        Banks insure themselves against changes in rates, so a fixed-rate mortgage
        earns the same margin after the policy rate has changed.
        """
        on_loans = (self.interest_rate - self._policy_rate) * self.loans
        paying = self.mortgage_book - self.mortgage_npl
        on_mortgages = self.config.mortgage.mortgage_spread * paying
        return (on_loans + on_mortgages) / PERIODS_PER_YEAR

    # ------------------------------------------------------------------
    # Lending interface used by the credit market
    # ------------------------------------------------------------------

    def evaluate_loan(
        self,
        amount: float,
        borrower_equity: float,
        borrower_revenue: float,
        rng: np.random.Generator | None = None,
        borrower_debt: float = 0.0,
    ) -> bool:
        """Decide whether to extend a loan.

        When ``credit_score_noise_std > 0`` and an RNG is provided, the
        decision uses a bounded-rationality composite credit score (Gabaix
        2014): each criterion is normalised to its threshold value and the
        weighted average is perturbed by Gaussian noise before comparing
        against a score of 1.0.  This models lender imprecision and produces
        realistic cross-sectional dispersion in credit outcomes.

        When ``credit_score_noise_std == 0`` or no RNG is given, the original
        deterministic hard-threshold decision rule is used.

        Args:
            amount: Requested loan amount.
            borrower_equity: Borrower's equity / net assets.
            borrower_revenue: Borrower's revenue.
            rng: Optional random number generator for noisy scoring.
            borrower_debt: What the borrower owes already. The equity and revenue have
                to be enough for all of it.

        Returns:
            True if the loan is approved.
        """
        if not self.meets_capital_requirement:
            return False

        collateral_req = self.config.credit_market.collateral_requirement
        threshold = self.config.bank_behavior.lending_threshold
        noise_std = self.config.bank_behavior.credit_score_noise_std

        if borrower_revenue <= 0:
            return False
        amount += borrower_debt

        if noise_std > 0 and rng is not None:
            # Bounded rationality: composite score with Gaussian noise
            # Each component is normalised so that 1.0 = exactly at threshold.
            collateral_score = borrower_equity / max(amount * collateral_req, 1e-9)
            coverage_score = (
                borrower_revenue / max(amount * self.interest_rate, 1e-9)
            ) / max(threshold, 1e-9)
            composite = 0.5 * collateral_score + 0.5 * coverage_score
            noise = float(rng.normal(0, noise_std))
            return composite + noise > 1.0

        # Deterministic hard-threshold rule (original behaviour)
        if borrower_equity < amount * collateral_req:
            return False
        debt_service_coverage = borrower_revenue / max(
            amount * self.interest_rate, 1e-9
        )
        return debt_service_coverage >= threshold

    def extend_loan(self, amount: float) -> float:
        """Extend a loan and return the interest rate charged.

        Args:
            amount: The loan principal.

        Returns:
            The interest rate on the loan.
        """
        self.loans += amount  # and with it, a deposit
        return self.interest_rate

    def write_off(self, amount: float) -> None:
        """Take the loans of firms that failed in this period off the books.

        Args:
            amount: What they owed.
        """
        self.non_performing_loans = amount
        self.loans = max(self.loans - amount, 0.0)

    def record_repayment(self, amount: float) -> None:
        """Record a loan repayment.

        Args:
            amount: The repayment amount.
        """
        self.loans = max(self.loans - amount, 0.0)

    # ------------------------------------------------------------------
    # Mortgage interface used by the housing market
    # ------------------------------------------------------------------

    def set_mortgage_rate(
        self, policy_rate: float, observed: float | None = None
    ) -> None:
        """Set the mortgage rate from the policy rate, a spread and unpaid loans.

        Args:
            policy_rate: Current central bank policy rate.
            observed: Rate to charge instead, for runs that follow real data.
        """
        if observed is not None:
            self.mortgage_rate = observed
            return
        spread = self.config.mortgage.mortgage_spread
        risk = self.config.bank_behavior.risk_premium_sensitivity
        npl_ratio = (
            self.mortgage_npl / self.mortgage_book if self.mortgage_book > 0 else 0.0
        )
        self.mortgage_rate = policy_rate + spread + risk * npl_ratio

    def evaluate_mortgage(
        self,
        annual_income: float,
        deposit: float,
        property_value: float,
    ) -> bool:
        """Decide whether to approve a mortgage application.

        Applies FPC macroprudential checks: LTV cap, DTI limit, and
        affordability stress test.

        Args:
            annual_income: Borrower's gross annual income.
            deposit: Cash deposit available.
            property_value: Value of the property to purchase.

        Returns:
            True if the mortgage is approved.
        """
        if not self.meets_capital_requirement:
            return False

        loan_amount = property_value - deposit
        if loan_amount <= 0:
            return True  # cash purchase, no mortgage needed

        if loan_amount > self.max_ltv * property_value:
            return False
        return loan_amount <= self.max_loan(annual_income)

    def max_loan(self, annual_income: float) -> float:
        """Return the largest mortgage that a borrower's income allows."""
        return max(self.loan_limit.multiple(self.mortgage_rate) * annual_income, 0.0)

    def reprice(self, mortgage: Mortgage) -> None:
        """Charge the current rate on a mortgage that is not in a fixed period."""
        fixed = self.config.mortgage.fixed_rate_period
        elapsed = mortgage.term_months - mortgage.remaining_months
        if mortgage.rate_type == "variable" or (elapsed > 0 and elapsed % fixed == 0):
            mortgage.reset_rate(self.mortgage_rate)

    def update_mortgages(self, mortgages: list[Mortgage]) -> None:
        """Bring the mortgage totals in line with what borrowers owe."""
        self.mortgage_book = sum(m.outstanding for m in mortgages)
        self.mortgage_npl = sum(m.outstanding for m in mortgages if m.in_arrears)
        self.mortgage_count = len(mortgages)

    def originate_mortgage(
        self,
        borrower: Household,
        property_id: str,
        loan_amount: float,
        property_value: float,
        annual_income: float,
        period: int,
    ) -> Mortgage:
        """Create a new mortgage and update the bank's books.

        Args:
            borrower: The household that takes it out.
            property_id: Property being purchased.
            loan_amount: Principal amount.
            property_value: Property value.
            annual_income: Borrower's annual income.
            period: Current simulation period.

        Returns:
            A new :class:`Mortgage` instance.
        """
        from companies_house_abm.abm.assets.mortgage import Mortgage

        term = self.config.mortgage.default_term_months
        fixed = self.random.random() < self.config.mortgage.fixed_rate_share

        mortgage = Mortgage(
            borrower=borrower,
            lender=self,
            property_id=property_id,
            principal=loan_amount,
            outstanding=loan_amount,
            interest_rate=self.mortgage_rate,
            rate_type="fixed" if fixed else "variable",
            term_months=term,
            remaining_months=term,
            ltv_at_origination=(
                loan_amount / property_value if property_value > 0 else 0
            ),
            dti_at_origination=(
                loan_amount / annual_income if annual_income > 0 else 0
            ),
            start_period=period,
        )

        self.mortgage_book += loan_amount
        self.mortgage_count += 1
        return mortgage

    def assess_foreclosure(self, mortgage: Mortgage) -> bool:
        """Decide whether to foreclose on a mortgage in arrears.

        Args:
            mortgage: The mortgage to assess.

        Returns:
            True if the bank decides to foreclose.
        """
        threshold = self.config.mortgage.foreclosure_threshold
        return mortgage.in_arrears and mortgage.arrears_months >= threshold

    # ------------------------------------------------------------------
    # State reporting
    # ------------------------------------------------------------------

    def get_state(self) -> dict[str, Any]:
        """Return a snapshot of the bank's state."""
        return {
            "unique_id": self.unique_id,
            "agent_type": type(self).__name__.lower(),
            "capital": self.capital,
            "reserves": self.reserves,
            "loans": self.loans,
            "deposits": self.deposits,
            "non_performing_loans": self.non_performing_loans,
            "interest_rate": self.interest_rate,
            "capital_ratio": self.capital_ratio,
            "profit": self.profit,
            "mortgage_book": self.mortgage_book,
            "mortgage_npl": self.mortgage_npl,
            "mortgage_rate": self.mortgage_rate,
            "mortgage_count": self.mortgage_count,
        }
