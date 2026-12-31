"""Bank agent for the ABM.

Banks accept deposits, extend credit to firms, originate mortgages,
and must satisfy regulatory capital and reserve requirements.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from companies_house_abm.abm.base import EconomyAgent

if TYPE_CHECKING:
    from typing import Any

    import numpy as np

    from companies_house_abm.abm.assets.mortgage import Mortgage
    from companies_house_abm.abm.base import ConfiguredModel
    from companies_house_abm.abm.config import ModelConfig


class Bank(EconomyAgent):
    """A bank agent.

    Attributes:
        capital: Bank equity / own funds.
        reserves: Central bank reserves held.
        loans: Total outstanding loans.
        deposits: Total deposits held.
        non_performing_loans: Loans in default.
        interest_rate: Rate charged on new loans.
        profit: Net income for the period.
    """

    def __init__(
        self,
        model: ConfiguredModel[ModelConfig],
        *,
        capital: float = 0.0,
        reserves: float = 0.0,
        loans: float = 0.0,
        deposits: float = 0.0,
    ) -> None:
        super().__init__(model)
        self.capital = capital
        self.reserves = reserves
        self.loans = loans
        self.deposits = deposits
        self.non_performing_loans: float = 0.0
        self.interest_rate: float = 0.05
        self._policy_rate: float = 0.05
        self.profit: float = 0.0
        self._interest_income: float = 0.0
        self._interest_expense: float = 0.0

        # Mortgage state
        self.mortgage_book: float = 0.0
        self.mortgage_npl: float = 0.0
        self.mortgage_rate: float = 0.04
        self.mortgage_count: int = 0

    # ------------------------------------------------------------------
    # Regulatory ratios
    # ------------------------------------------------------------------

    @property
    def capital_ratio(self) -> float:
        """Capital adequacy ratio (capital / risk-weighted assets)."""
        rw = self.config.banks.risk_weight
        mortgage_rw = self.config.mortgage.mortgage_risk_weight
        risk_weighted = self.loans * rw + self.mortgage_book * mortgage_rw
        if risk_weighted <= 0:
            return 1.0
        return self.capital / risk_weighted

    @property
    def reserve_ratio(self) -> float:
        """Reserve ratio (reserves / deposits)."""
        if self.deposits <= 0:
            return 1.0
        return self.reserves / self.deposits

    @property
    def meets_capital_requirement(self) -> bool:
        """Whether the bank satisfies the regulatory capital requirement."""
        req = self.config.banks.capital_requirement
        buffer = self.config.bank_behavior.capital_buffer
        return self.capital_ratio >= req + buffer

    # ------------------------------------------------------------------
    # Step logic
    # ------------------------------------------------------------------

    def step(self) -> None:
        """Execute one period of bank behaviour.

        1. Set lending rate based on policy rate and risk.
        2. Calculate interest income/expense.
        3. Update profit and capital.
        """
        self._set_lending_rate(policy_rate=self._policy_rate)
        self._calculate_income()
        self._update_capital()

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

    def _calculate_income(self) -> None:
        """Calculate interest income and expense for the period."""
        self._interest_income = self.interest_rate * self.loans
        deposit_rate = max(self.interest_rate - 0.02, 0.0)
        self._interest_expense = deposit_rate * self.deposits

    def _update_capital(self) -> None:
        """Update profit and capital after the period."""
        provisions = self.non_performing_loans * 0.5
        self.profit = self._interest_income - self._interest_expense - provisions
        self.capital += self.profit

    # ------------------------------------------------------------------
    # Lending interface used by the credit market
    # ------------------------------------------------------------------

    def evaluate_loan(
        self,
        amount: float,
        borrower_equity: float,
        borrower_revenue: float,
        rng: np.random.Generator | None = None,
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

        Returns:
            True if the loan is approved.
        """
        if not self.meets_capital_requirement:
            return False

        collateral_req = 0.5
        threshold = self.config.bank_behavior.lending_threshold
        noise_std = self.config.bank_behavior.credit_score_noise_std

        if borrower_revenue <= 0:
            return False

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
        self.loans += amount
        self.deposits += amount  # loan creates a deposit
        return self.interest_rate

    def record_default(self, amount: float) -> None:
        """Record a loan default.

        Args:
            amount: The defaulted loan amount.
        """
        self.non_performing_loans += amount

    def record_repayment(self, amount: float) -> None:
        """Record a loan repayment.

        Args:
            amount: The repayment amount.
        """
        self.loans = max(self.loans - amount, 0.0)

    # ------------------------------------------------------------------
    # Mortgage interface used by the housing market
    # ------------------------------------------------------------------

    def set_mortgage_rate(self, policy_rate: float) -> None:
        """Set the mortgage rate based on the policy rate.

        Args:
            policy_rate: Current central bank policy rate.  Not used if the setting
                ``mortgage.rate_override`` gives the mortgage rate.
        """
        override = self.config.mortgage.rate_override
        if override is not None:
            self.mortgage_rate = override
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

    @property
    def max_ltv(self) -> float:
        """Largest loan as a share of the value of the home."""
        return self.config.mortgage.max_ltv

    def max_loan(self, annual_income: float) -> float:
        """Return the largest mortgage that a borrower's income allows.

        It is limited by the debt-to-income cap, and by a stress test: payments at
        the current rate plus a buffer must stay below 40% of gross income.
        """
        max_dti = self.config.mortgage.max_dti
        stress_buffer = self.config.mortgage.stress_test_buffer
        stressed_rate = self.mortgage_rate + stress_buffer
        monthly_rate = stressed_rate / 12.0
        term = self.config.mortgage.default_term_months
        if monthly_rate > 0:
            factor = (1.0 + monthly_rate) ** term
            payment_per_pound = monthly_rate * factor / (factor - 1.0)
        else:
            payment_per_pound = 1.0 / term
        affordable = 0.40 * annual_income / 12.0 / payment_per_pound
        return max(min(max_dti * annual_income, affordable), 0.0)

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
        borrower_id: str,
        property_id: str,
        loan_amount: float,
        property_value: float,
        annual_income: float,
        period: int,
    ) -> Mortgage:
        """Create a new mortgage and update the bank's books.

        Args:
            borrower_id: Household agent_id.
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
            borrower_id=borrower_id,
            lender_id=str(self.unique_id),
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
        self.deposits += loan_amount  # loan creates deposit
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
