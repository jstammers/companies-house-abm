"""Housing market with bilateral matching and aspiration-level pricing.

Implements the market mechanism described by Farmer (2025) and adapted
for the UK by Baptista et al. (2016) and Carro et al. (2022).  Unlike
the goods or labour markets, the housing market does **not** clear to
equilibrium.  Buyers and sellers are matched bilaterally, prices
adjust sluggishly through aspiration-level adaptation, and persistent
imbalances between supply and demand are the norm.

Sellers ask a little more than their home is worth and lower the price while it
does not sell.  After each period all homes are revalued by how far the sales were
above or below the values of the homes sold, like an index of house prices.  So
prices rise when homes sell quickly and fall when buyers cannot pay, and it does not
matter whether the homes sold were cheap or expensive ones.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from companies_house_abm.abm.config import (
    MONTHS_PER_PERIOD,
    PERIODS_PER_YEAR,
    ModelConfig,
)
from companies_house_abm.abm.markets.base import BaseMarket
from companies_house_abm.abm.rules import FlatTax, largest_purchase

if TYPE_CHECKING:
    from typing import Any

    from numpy.random import Generator

    from companies_house_abm.abm.agents.bank import Bank
    from companies_house_abm.abm.agents.household import Household
    from companies_house_abm.abm.assets.mortgage import Mortgage
    from companies_house_abm.abm.assets.property import Property
    from companies_house_abm.abm.base import ConfiguredModel
    from companies_house_abm.abm.rules import Tax

#: Yearly growth in house prices that people expect in the long run
_LONG_RUN_GROWTH = 0.02


class HousingMarket(BaseMarket[ModelConfig]):
    """UK housing market with bilateral matching.

    Each period the market:
    1. Updates asking prices for listed properties (aspiration-level
       adaptation).
    2. Collects potential buyers (households that want to buy).
    3. Matches buyers to listed properties via a search process.
    4. Processes transactions (mortgage origination, ownership transfer).
    5. Revalues all homes and records aggregate statistics.
    """

    def __init__(self, model: ConfiguredModel[ModelConfig]) -> None:
        super().__init__(model)

        #: What buyers pay on top of the price: stamp duty and other costs
        self.stamp_duty: Tax = FlatTax(self.config.housing_market.transaction_cost)
        #: Part of the households that want to buy which looks for a home in a period
        self.search_share: float = self.config.housing_market.search_share

        # Aggregate state
        self.average_price: float = 285_000.0
        self.transactions: int = 0
        self.listings: int = 0
        self.months_supply: float = 0.0
        self.price_to_income: float = 0.0
        self.house_price_inflation: float = 0.0
        self.total_mortgage_lending: float = 0.0
        self.transaction_costs: float = 0.0
        self.foreclosures: int = 0
        self.homeownership_rate: float = 0.0

        # People have seen steady prices before the first period
        lookback = self.config.housing_market.expectation_lookback
        self._price_history: list[float] = [self.average_price] * lookback

        # References (set via set_agents)
        self._properties: list[Property] = []
        self._households: list[Household] = []
        self._banks: list[Bank] = []
        self._mortgages: list[Mortgage] = []
        self._rng: np.random.Generator = np.random.default_rng(42)
        self._period: int = 0

    def set_agents(
        self,
        properties: list[Property],
        households: list[Household],
        banks: list[Bank],
        mortgages: list[Mortgage],
        rng: np.random.Generator | None = None,
    ) -> None:
        """Register agent populations with the market."""
        self._properties = properties
        self._households = households
        self._banks = banks
        self._mortgages = mortgages
        if rng is not None:
            self._rng = rng
        if properties:
            self.average_price = self._average_value()
            self._price_history = [self.average_price] * len(self._price_history)

    def set_period(self, period: int) -> None:
        """Update the current period counter."""
        self._period = period

    # ------------------------------------------------------------------
    # Market clearing
    # ------------------------------------------------------------------

    def clear(self, rng: Generator | None = None) -> dict[str, Any]:  # noqa: ARG002
        """Execute one period of the housing market.

        Returns:
            Dictionary of aggregate market outcomes.
        """
        self.transaction_costs = 0.0

        # Phase 1: Sellers update asking prices
        self._update_asking_prices()

        # Phase 2: Collect buyers.  Few of the households that want to buy look for a
        # home in the same period (moving costs, information, life events).
        willing = [hh for hh in self._households if hh.wants_to_buy and hh.wealth > 0]
        looking = self._rng.random(len(willing)) < self.search_share
        buyers = [hh for hh, looks in zip(willing, looking, strict=True) if looks]

        # Phase 3: Collect listings
        listed = [p for p in self._properties if p.on_market]

        # Phase 4: Bilateral matching
        period_transactions = 0
        period_lending = 0.0

        if buyers and listed:
            period_transactions, period_lending = self._match_buyers_sellers(
                buyers, listed
            )

        # Phase 5: Update statistics
        self._update_statistics(period_transactions, period_lending)

        return self.get_state()

    def _update_asking_prices(self) -> None:
        """Aspiration-level adaptation: reduce prices of unsold listings.

        Buyers see the first asking price for a full period before the seller
        concedes.  Owners who live in the home give up after a time.  Empty homes,
        such as repossessed ones, stay on the market.
        """
        for prop in self._properties:
            if not prop.on_market:
                continue
            if prop.months_listed == 0:
                prop.months_listed = MONTHS_PER_PERIOD
                continue
            if prop.months_listed >= self.config.housing_market.max_months_listed:
                owner = self._find_household(prop.owner_id)
                if owner and owner.property_id == prop.property_id:
                    prop.delist()
                    owner.wants_to_sell = False
                    continue
            prop.reduce_price(self.config.housing_market.price_reduction_rate)

    def _match_buyers_sellers(
        self,
        buyers: list[Household],
        listed: list[Property],
    ) -> tuple[int, float]:
        """Bilateral matching: buyers search, bid, transactions clear.

        Returns:
            (number of transactions, total mortgage lending)
        """
        transactions = 0
        lending = 0.0

        # Terms that the most generous bank offers, for each pound of income
        lenders = [bank for bank in self._banks if bank.meets_capital_requirement]
        loan_per_income = max((bank.max_loan(1.0) for bank in lenders), default=0.0)
        max_ltv = max((bank.max_ltv for bank in lenders), default=0.0)

        # Shuffle buyers for fairness
        buyer_indices = list(range(len(buyers)))
        self._rng.shuffle(buyer_indices)

        for idx in buyer_indices:
            buyer = buyers[idx]
            annual_income = buyer.wage * PERIODS_PER_YEAR if buyer.employed else 0.0
            budget = min(
                self._budget(buyer.wealth, loan_per_income * annual_income, max_ltv),
                self._desired_price(buyer),
            )
            affordable = [p for p in listed if p.on_market and p.asking_price <= budget]
            if not affordable:
                buyer.months_searching += MONTHS_PER_PERIOD
                continue

            n_visit = min(self.config.housing_market.search_intensity, len(affordable))
            visited = self._rng.choice(len(affordable), size=n_visit, replace=False)

            # Buyers take the best home that they can afford, not the best bargain
            best = max((affordable[i] for i in visited), key=lambda p: p.market_value)

            # Attempt to transact
            result = self._attempt_transaction(buyer, best, annual_income)
            if result is not None:
                transactions += 1
                lending += result
                buyer.wants_to_buy = False
                buyer.months_searching = 0

        return transactions, lending

    def _desired_price(self, buyer: Household) -> float:
        """Return the price that a buyer has in mind, whatever a bank would lend.

        Without it, people who sold a home would put all the money into the next one
        and borrow as much as they can on top, and prices would run away.
        """
        income = PERIODS_PER_YEAR * buyer.expected_income
        config = self.config.housing_market
        spread = self._rng.normal(0.0, config.desired_price_spread)
        return config.desired_price_to_income * income * float(np.exp(spread))

    def _budget(self, savings: float, max_loan: float, max_ltv: float) -> float:
        """Return the highest price that a buyer can pay.

        Savings must cover the transaction costs and the part of the price that
        banks do not lend.
        """
        from_income = largest_purchase(self.stamp_duty, savings + max_loan)
        from_savings = largest_purchase(self.stamp_duty, savings, 1.0 - max_ltv)
        return min(from_income, from_savings)

    def _attempt_transaction(
        self,
        buyer: Household,
        prop: Property,
        annual_income: float,
    ) -> float | None:
        """Try to complete a purchase.  Returns mortgage amount or None."""
        sale_price = prop.asking_price
        costs = self.stamp_duty.due(sale_price)
        deposit = min(buyer.wealth - costs, sale_price)
        loan_needed = sale_price - deposit

        if loan_needed > 0:
            # Find a bank willing to lend
            bank = self._find_lender(annual_income, deposit, sale_price)
            if bank is None:
                return None

            mortgage = bank.originate_mortgage(
                borrower_id=str(buyer.unique_id),
                property_id=prop.property_id,
                loan_amount=loan_needed,
                property_value=sale_price,
                annual_income=annual_income,
                period=self._period,
            )
            self._mortgages.append(mortgage)
            buyer.mortgage = mortgage

        seller = self._find_household(prop.owner_id)
        prop.sell(
            new_owner_id=str(buyer.unique_id),
            sale_price=sale_price,
            period=self._period,
        )

        # Update buyer state
        rent = buyer.rent
        buyer.wealth -= deposit + costs
        self.transaction_costs += costs
        buyer.tenure = "owner_occupier"
        buyer.property_id = prop.property_id
        buyer.rent = 0.0
        buyer.housing_wealth = deposit

        if seller:
            seller.wealth += sale_price
            seller.wants_to_sell = False
            if seller.property_id == prop.property_id:
                seller.property_id = None
                seller.tenure = "renter"
                seller.housing_wealth = 0.0
            if seller.rent == 0.0:
                seller.rent = rent  # moves into the home that the buyer left
            # The sale pays off the mortgage.  The seller owes any shortfall.
            if seller.mortgage and seller.mortgage.property_id == prop.property_id:
                seller.wealth -= seller.mortgage.outstanding
                self._mortgages.remove(seller.mortgage)
                seller.mortgage = None

        return loan_needed

    def _find_lender(
        self,
        annual_income: float,
        deposit: float,
        property_value: float,
    ) -> Bank | None:
        """Find a bank willing to approve a mortgage."""
        # Try banks in random order
        bank_indices = list(range(len(self._banks)))
        self._rng.shuffle(bank_indices)
        for idx in bank_indices:
            bank = self._banks[idx]
            if bank.evaluate_mortgage(annual_income, deposit, property_value):
                return bank
        return None

    def _find_household(self, agent_id: str | None) -> Household | None:
        """Look up a household by unique_id (as string)."""
        if agent_id is None:
            return None
        for hh in self._households:
            if str(hh.unique_id) == agent_id:
                return hh
        return None

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    def _update_statistics(self, transactions: int, lending: float) -> None:
        """Revalue all homes and update the statistics after clearing."""
        self.transactions = transactions
        self.total_mortgage_lending = lending

        # Listings
        listed = [p for p in self._properties if p.on_market]
        self.listings = len(listed)

        previous = self.average_price
        self._revalue()
        self._price_history.append(self.average_price)
        self.house_price_inflation = (
            self.average_price / previous - 1.0 if previous > 0 else 0.0
        )

        # Months that it would take to sell the homes on the market
        months = self.listings * MONTHS_PER_PERIOD
        self.months_supply = months / transactions if transactions else float(months)

        # Homeownership rate
        if self._households:
            owners = sum(1 for hh in self._households if hh.tenure == "owner_occupier")
            self.homeownership_rate = owners / len(self._households)

        # Price to income
        wages = [hh.wage for hh in self._households if hh.employed and hh.wage > 0]
        if wages:
            annual_income = PERIODS_PER_YEAR * sum(wages) / len(wages)
            self.price_to_income = self.average_price / annual_income

    def _average_value(self) -> float:
        return sum(p.market_value for p in self._properties) / len(self._properties)

    def _revalue(self) -> None:
        """Move the value of every home by the premium or discount in the sales."""
        sold = [
            p for p in self._properties if p.last_transaction_period == self._period
        ]
        if self.transactions == 0 or not sold:
            return
        paid = sum(p.last_transaction_price for p in sold)
        growth = paid / sum(p.market_value for p in sold)
        for prop in self._properties:
            prop.market_value *= growth
        self.average_price = self._average_value()

    @property
    def expected_growth(self) -> float:
        """Yearly growth in prices that people expect.

        It combines the recent trend with a steady long-run rate.
        """
        config = self.config.housing_market
        lookback = min(config.expectation_lookback, len(self._price_history) - 1)
        trend = 0.0
        if lookback > 0:
            change = self._price_history[-1] / self._price_history[-1 - lookback]
            trend = change ** (PERIODS_PER_YEAR / lookback) - 1.0
        weight = config.backward_expectation_weight
        return weight * trend + (1.0 - weight) * _LONG_RUN_GROWTH

    @property
    def price_history(self) -> list[float]:
        """Return the recorded price history."""
        return list(self._price_history)

    # ------------------------------------------------------------------
    # State reporting
    # ------------------------------------------------------------------

    def get_state(self) -> dict[str, Any]:
        """Return the current state of the housing market."""
        return {
            "average_price": self.average_price,
            "transactions": self.transactions,
            "listings": self.listings,
            "months_supply": self.months_supply,
            "price_to_income": self.price_to_income,
            "house_price_inflation": self.house_price_inflation,
            "total_mortgage_lending": self.total_mortgage_lending,
            "transaction_costs": self.transaction_costs,
            "foreclosures": self.foreclosures,
            "homeownership_rate": self.homeownership_rate,
        }
