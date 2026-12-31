"""Tests for the housing market mechanism."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from companies_house_abm.abm.agents.bank import Bank
from companies_house_abm.abm.agents.household import Household
from companies_house_abm.abm.assets.property import Property
from companies_house_abm.abm.base import ConfiguredModel
from companies_house_abm.abm.config import (
    HousingMarketConfig,
    ModelConfig,
    MortgageConfig,
)
from companies_house_abm.abm.markets.housing import HousingMarket


def _model(**settings: Any) -> ConfiguredModel[ModelConfig]:
    """A model without agents, to give the settings."""
    return ConfiguredModel(ModelConfig(**settings))


def _make_bank(
    capital: float = 10_000_000.0,
    reserves: float = 1_000_000.0,
    loans: float = 50_000_000.0,
    deposits: float = 60_000_000.0,
    mortgage: MortgageConfig | None = None,
) -> Bank:
    bank = Bank(
        _model(mortgage=mortgage or MortgageConfig()),
        capital=capital,
        reserves=reserves,
        loans=loans,
        deposits=deposits,
    )
    bank.mortgage_rate = 0.04
    return bank


def _make_buyer(wealth=50_000.0, wage=3_000.0, employed=True):
    hh = Household(_model(), income=wage, wealth=wealth, mpc=0.8)
    hh.employed = employed
    hh.wage = wage
    hh.tenure = "renter"
    hh.wants_to_buy = True
    return hh


def _make_owner(property_id="p1", wealth=20_000.0, wage=3_000.0):
    hh = Household(_model(), income=wage, wealth=wealth)
    hh.employed = True
    hh.wage = wage
    hh.tenure = "owner_occupier"
    hh.property_id = property_id
    return hh


def _make_listed_property(
    price: float = 200_000.0,
    owner_id: str | None = None,
) -> Property:
    return Property(
        market_value=price,
        on_market=True,
        asking_price=price * 1.05,
        owner_id=owner_id,
    )


class TestHousingMarketBasics:
    def test_default_state(self):
        hm = HousingMarket(_model())
        state = hm.get_state()
        assert "average_price" in state
        assert "transactions" in state
        assert "homeownership_rate" in state

    def test_set_agents(self):
        hm = HousingMarket(_model())
        hm.set_agents([], [], [], [])
        assert hm._properties == []

    def test_clear_empty_market(self):
        hm = HousingMarket(_model())
        hm.set_agents([], [], [], [])
        result = hm.clear()
        assert result["transactions"] == 0

    def test_clear_no_buyers(self):
        hm = HousingMarket(_model())
        props = [_make_listed_property()]
        hh = Household(_model())  # renter but doesn't want to buy
        hm.set_agents(props, [hh], [_make_bank()], [])
        result = hm.clear()
        assert result["transactions"] == 0


class TestAspirationLevelPricing:
    def test_price_reduces_each_period(self):
        hm = HousingMarket(
            _model(housing_market=HousingMarketConfig(price_reduction_rate=0.10))
        )
        prop = _make_listed_property(price=200_000.0)
        prop.months_listed = 3  # already been listed for a quarter
        hm.set_agents([prop], [], [], [])
        hm.clear()
        # After clearing, price should have been reduced
        assert prop.asking_price < 200_000.0 * 1.05

    def test_delist_after_max_months(self):
        hm = HousingMarket(
            _model(housing_market=HousingMarketConfig(max_months_listed=3))
        )
        prop = _make_listed_property()
        prop.months_listed = 3  # at the threshold
        owner = _make_owner(property_id=prop.property_id)
        prop.owner_id = str(owner.unique_id)
        owner.wants_to_sell = True
        hm.set_agents([prop], [owner], [], [])
        hm.clear()
        assert prop.on_market is False

    def test_owner_gives_up_after_six_months(self):
        prop = _make_listed_property()
        owner = _make_owner(property_id=prop.property_id)
        prop.owner_id = str(owner.unique_id)
        hm = HousingMarket(_model())
        hm.set_agents([prop], [owner], [], [])
        asked = []
        while prop.on_market:
            hm.clear()
            asked.append(prop.asking_price)
        assert asked == pytest.approx([210_000.0, 189_000.0, 0.0])

    def test_empty_home_stays_on_the_market(self):
        prop = _make_listed_property()
        hm = HousingMarket(_model())
        hm.set_agents([prop], [], [], [])
        for _ in range(5):
            hm.clear()
        assert prop.on_market


def _clear(buyer, homes, *others, config=None, **settings):
    """Run one period in which *buyer* looks for a home."""
    settings = {"search_share": 1.0, "transaction_cost": 0.0, **settings}
    # Unless a test is about it, buyers will pay all that they can
    settings = {"desired_price_to_income": 1e6, **settings}
    market = HousingMarket(_model(housing_market=HousingMarketConfig(**settings)))
    mortgages = [h.mortgage for h in others if h.mortgage]
    bank = _make_bank(mortgage=config)
    rng = np.random.default_rng(42)
    market.set_agents(homes, [buyer, *others], [bank], mortgages, rng=rng)
    market.set_period(1)
    market.clear()
    return market


class TestPrices:
    def test_all_homes_follow_the_prices_paid(self):
        cheap = _make_listed_property(price=100_000.0)  # asks 105,000
        other = Property(market_value=300_000.0)
        market = _clear(_make_buyer(wage=10_000.0), [cheap, other])
        assert (cheap.market_value, other.market_value) == pytest.approx(
            (105_000.0, 315_000.0)
        )
        assert market.average_price == pytest.approx(210_000.0)
        assert market.house_price_inflation == pytest.approx(0.05)

    def test_it_does_not_matter_which_homes_are_sold(self):
        cheap = Property(market_value=100_000.0, on_market=True, asking_price=100_000.0)
        homes = [cheap, Property(market_value=300_000.0)]
        market = _clear(_make_buyer(wage=10_000.0), homes)
        assert market.transactions == 1
        assert market.average_price == pytest.approx(200_000.0)

    def test_expected_growth_follows_the_trend(self):
        market = HousingMarket(
            _model(housing_market=HousingMarketConfig(expectation_lookback=4))
        )
        market._price_history = [100.0] * 5
        steady = market.expected_growth
        market._price_history = [100.0, 102.0, 105.0, 107.0, 110.0]  # 10% in a year
        assert steady == pytest.approx(0.35 * 0.02)
        assert market.expected_growth == pytest.approx(0.65 * 0.10 + 0.35 * 0.02)


class TestBudget:
    @pytest.mark.parametrize(("price", "sales"), [(229_000.0, 1), (231_000.0, 0)])
    def test_income_is_four_quarterly_wages(self, price: float, sales: int):
        # 4.5 x 40,000 a year, and savings of 50,000
        buyer = _make_buyer(wealth=50_000.0, wage=10_000.0)
        home = Property(market_value=price, on_market=True, asking_price=price)
        assert _clear(buyer, [home]).transactions == sales

    @pytest.mark.parametrize(("price", "sales"), [(99_000.0, 1), (101_000.0, 0)])
    def test_savings_must_cover_the_deposit(self, price: float, sales: int):
        buyer = _make_buyer(wealth=10_000.0, wage=10_000.0)
        home = Property(market_value=price, on_market=True, asking_price=price)
        assert _clear(buyer, [home]).transactions == sales

    @pytest.mark.parametrize(("price", "sales"), [(179_000.0, 1), (181_000.0, 0)])
    def test_buyers_have_a_price_in_mind(self, price: float, sales: int):
        buyer = _make_buyer(wealth=500_000.0, wage=10_000.0)
        home = Property(market_value=price, on_market=True, asking_price=price)
        market = _clear(
            buyer, [home], desired_price_to_income=4.5, desired_price_spread=0.0
        )
        assert market.transactions == sales

    def test_transaction_costs_are_paid_on_top(self):
        buyer = _make_buyer(wealth=300_000.0, wage=10_000.0)
        home = Property(market_value=2e5, on_market=True, asking_price=2e5)
        market = _clear(buyer, [home], transaction_cost=0.05)
        assert buyer.mortgage is None
        assert buyer.wealth == pytest.approx(90_000.0)
        assert market.transaction_costs == pytest.approx(10_000.0)

    def test_buyers_take_the_best_home_they_can_afford(self):
        prices = (100_000.0, 200_000.0, 900_000.0)
        homes = [
            Property(market_value=p, on_market=True, asking_price=p) for p in prices
        ]
        buyer = _make_buyer(wealth=50_000.0, wage=10_000.0)
        _clear(buyer, homes)
        assert buyer.property_id == homes[1].property_id


class TestBilateralMatching:
    def test_successful_transaction(self):
        model = _model()
        buyer, seller = (
            Household(model, income=9_000.0, wealth=50_000.0),
            Household(model, wealth=1_000.0),
        )
        buyer.become_employed("firm", 9_000.0)
        buyer.wants_to_buy, buyer.rent = True, 700.0
        prop = Property(market_value=2e5, on_market=True, asking_price=2e5)
        prop.owner_id = str(seller.unique_id)
        seller.tenure, seller.property_id = "owner_occupier", prop.property_id

        assert _clear(buyer, [prop], seller).transactions == 1
        assert (buyer.tenure, seller.tenure) == ("owner_occupier", "renter")
        assert prop.owner_id == str(buyer.unique_id)
        assert buyer.mortgage is not None
        assert buyer.mortgage.outstanding == pytest.approx(150_000.0)
        assert (buyer.wealth, seller.wealth) == pytest.approx((0.0, 201_000.0))
        assert (buyer.rent, seller.rent) == (0.0, 700.0)

    def test_buyer_cannot_afford(self):
        hm = HousingMarket(_model(housing_market=HousingMarketConfig()))
        rng = np.random.default_rng(42)

        bank = _make_bank()
        # Very poor buyer
        buyer = _make_buyer(wealth=100.0, wage=500.0)
        prop = _make_listed_property(price=500_000.0)

        hm.set_agents([prop], [buyer], [bank], [], rng=rng)
        hm.set_period(1)
        result = hm.clear()

        assert result["transactions"] == 0

    def test_mortgage_denied(self):
        """Bank rejects mortgage when LTV too high."""
        hm = HousingMarket(_model(housing_market=HousingMarketConfig()))
        rng = np.random.default_rng(42)

        # Very strict bank
        bank = _make_bank(mortgage=MortgageConfig(max_ltv=0.50))
        # Buyer with small deposit relative to price
        buyer = _make_buyer(wealth=10_000.0, wage=4_000.0)
        prop = _make_listed_property(price=200_000.0)

        hm.set_agents([prop], [buyer], [bank], [], rng=rng)
        hm.set_period(1)
        result = hm.clear()

        assert result["transactions"] == 0


class TestStatistics:
    def test_homeownership_rate(self):
        hm = HousingMarket(_model())
        owner = _make_owner()
        renter = Household(_model())
        renter.tenure = "renter"
        hm.set_agents([], [owner, renter], [], [])
        hm.clear()
        assert hm.homeownership_rate == 0.5

    def test_price_history_grows(self):
        hm = HousingMarket(_model())
        hm.set_agents([], [], [], [])
        # price_history is pre-seeded with expectation_lookback entries so
        # that the backward-trend expectation has a stable baseline from period 1.
        initial_len = len(hm.price_history)
        hm.clear()
        hm.clear()
        assert len(hm.price_history) == initial_len + 2

    def test_get_state_keys(self):
        hm = HousingMarket(_model())
        state = hm.get_state()
        expected = {
            "average_price",
            "transactions",
            "listings",
            "months_supply",
            "price_to_income",
            "house_price_inflation",
            "total_mortgage_lending",
            "transaction_costs",
            "foreclosures",
            "homeownership_rate",
        }
        assert set(state.keys()) == expected
