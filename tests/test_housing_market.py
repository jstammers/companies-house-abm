"""Tests for the housing market mechanism."""

from __future__ import annotations

from typing import Any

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
    return ConfiguredModel(ModelConfig(**settings), seed=1)


def _eager(mortgage: MortgageConfig | None = None, **settings: Any):
    """A model in which everyone who wants to buy looks for a home, and can pay."""
    settings = {"search_share": 1.0, "transaction_cost": 0.0, **settings}
    # Unless a test is about it, buyers will pay all that they can
    settings = {"desired_price_to_income": 1e6, **settings}
    return _model(
        housing_market=HousingMarketConfig(**settings),
        mortgage=mortgage or MortgageConfig(),
    )


def _make_bank(model: ConfiguredModel[ModelConfig]) -> Bank:
    bank = Bank(model, capital=10_000_000.0, reserves=1_000_000.0, loans=50_000_000.0)
    bank.mortgage_rate = 0.04
    return bank


def _make_buyer(model, wealth=50_000.0, wage=3_000.0):
    hh = Household(model, income=wage, wealth=wealth, mpc=0.8)
    hh.employed = True
    hh.wage = wage
    hh.tenure = "renter"
    hh.wants_to_buy = True
    return hh


def _make_owner(model, prop: Property):
    hh = Household(model, income=3_000.0, wealth=20_000.0)
    hh.employed = True
    hh.wage = 3_000.0
    hh.tenure = "owner_occupier"
    hh.property_id = prop.property_id
    prop.owner = hh
    return hh


def _make_listed_property(price: float = 200_000.0) -> Property:
    return Property(market_value=price, on_market=True, asking_price=price * 1.05)


class TestHousingMarketBasics:
    def test_default_state(self):
        hm = HousingMarket(_model())
        state = hm.get_state()
        assert "average_price" in state
        assert "transactions" in state
        assert "homeownership_rate" in state

    def test_starts_from_the_prices_of_the_homes(self):
        homes = [Property(market_value=100_000.0), Property(market_value=300_000.0)]
        hm = HousingMarket(_model(), homes)
        assert hm.average_price == 200_000.0
        assert set(hm.price_history) == {200_000.0}

    def test_clear_empty_market(self):
        hm = HousingMarket(_model())
        result = hm.clear()
        assert result["transactions"] == 0

    def test_clear_no_buyers(self):
        model = _model()
        hm = HousingMarket(model, [_make_listed_property()])
        Household(model)  # renter but doesn't want to buy
        _make_bank(model)
        result = hm.clear()
        assert result["transactions"] == 0


class TestAspirationLevelPricing:
    def test_price_reduces_each_period(self):
        model = _model(housing_market=HousingMarketConfig(price_reduction_rate=0.10))
        prop = _make_listed_property(price=200_000.0)
        prop.months_listed = 3  # already been listed for a quarter
        HousingMarket(model, [prop]).clear()
        # After clearing, price should have been reduced
        assert prop.asking_price < 200_000.0 * 1.05

    def test_delist_after_max_months(self):
        model = _model(housing_market=HousingMarketConfig(max_months_listed=3))
        prop = _make_listed_property()
        prop.months_listed = 3  # at the threshold
        owner = _make_owner(model, prop)
        owner.wants_to_sell = True
        HousingMarket(model, [prop]).clear()
        assert prop.on_market is False

    def test_owner_gives_up_after_six_months(self):
        model, prop = _model(), _make_listed_property()
        _make_owner(model, prop)
        hm = HousingMarket(model, [prop])
        asked = []
        while prop.on_market:
            hm.clear()
            asked.append(prop.asking_price)
        assert asked == pytest.approx([210_000.0, 189_000.0, 0.0])

    def test_empty_home_stays_on_the_market(self):
        prop = _make_listed_property()
        hm = HousingMarket(_model(), [prop])
        for _ in range(5):
            hm.clear()
        assert prop.on_market


def _clear(model, homes):
    """Run one period in which the buyers of the model look for a home."""
    _make_bank(model)
    market = HousingMarket(model, homes)
    market.set_period(1)
    market.clear()
    return market


class TestPrices:
    def test_all_homes_follow_the_prices_paid(self):
        cheap = _make_listed_property(price=100_000.0)  # asks 105,000
        other = Property(market_value=300_000.0)
        model = _eager()
        _make_buyer(model, wage=10_000.0)
        market = _clear(model, [cheap, other])
        assert (cheap.market_value, other.market_value) == pytest.approx(
            (105_000.0, 315_000.0)
        )
        assert market.average_price == pytest.approx(210_000.0)
        assert market.house_price_inflation == pytest.approx(0.05)

    def test_it_does_not_matter_which_homes_are_sold(self):
        cheap = Property(market_value=100_000.0, on_market=True, asking_price=100_000.0)
        homes = [cheap, Property(market_value=300_000.0)]
        model = _eager()
        _make_buyer(model, wage=10_000.0)
        market = _clear(model, homes)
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
        model = _eager()
        _make_buyer(model, wealth=50_000.0, wage=10_000.0)
        home = Property(market_value=price, on_market=True, asking_price=price)
        assert _clear(model, [home]).transactions == sales

    @pytest.mark.parametrize(("price", "sales"), [(99_000.0, 1), (101_000.0, 0)])
    def test_savings_must_cover_the_deposit(self, price: float, sales: int):
        model = _eager()
        _make_buyer(model, wealth=10_000.0, wage=10_000.0)
        home = Property(market_value=price, on_market=True, asking_price=price)
        assert _clear(model, [home]).transactions == sales

    @pytest.mark.parametrize(("price", "sales"), [(179_000.0, 1), (181_000.0, 0)])
    def test_buyers_have_a_price_in_mind(self, price: float, sales: int):
        model = _eager(desired_price_to_income=4.5, desired_price_spread=0.0)
        _make_buyer(model, wealth=500_000.0, wage=10_000.0)
        home = Property(market_value=price, on_market=True, asking_price=price)
        assert _clear(model, [home]).transactions == sales

    def test_transaction_costs_are_paid_on_top(self):
        model = _eager(transaction_cost=0.05)
        buyer = _make_buyer(model, wealth=300_000.0, wage=10_000.0)
        home = Property(market_value=2e5, on_market=True, asking_price=2e5)
        market = _clear(model, [home])
        assert buyer.mortgage is None
        assert buyer.wealth == pytest.approx(90_000.0)
        assert market.transaction_costs == pytest.approx(10_000.0)

    def test_buyers_take_the_best_home_they_can_afford(self):
        prices = (100_000.0, 200_000.0, 900_000.0)
        homes = [
            Property(market_value=p, on_market=True, asking_price=p) for p in prices
        ]
        model = _eager()
        buyer = _make_buyer(model, wealth=50_000.0, wage=10_000.0)
        _clear(model, homes)
        assert buyer.property_id == homes[1].property_id


class TestBilateralMatching:
    def test_successful_transaction(self):
        model = _eager()
        buyer = _make_buyer(model, wealth=50_000.0, wage=9_000.0)
        buyer.rent = 700.0
        prop = Property(market_value=2e5, on_market=True, asking_price=2e5)
        seller = _make_owner(model, prop)
        seller.wealth = 1_000.0

        assert _clear(model, [prop]).transactions == 1
        assert (buyer.tenure, seller.tenure) == ("owner_occupier", "renter")
        assert prop.owner is buyer
        assert buyer.mortgage is not None
        assert buyer.mortgage.outstanding == pytest.approx(150_000.0)
        assert (buyer.wealth, seller.wealth) == pytest.approx((0.0, 201_000.0))
        assert (buyer.rent, seller.rent) == (0.0, 700.0)

    def test_buyer_cannot_afford(self):
        model = _eager()
        # Very poor buyer
        _make_buyer(model, wealth=100.0, wage=500.0)
        prop = _make_listed_property(price=500_000.0)
        assert _clear(model, [prop]).transactions == 0

    def test_mortgage_denied(self):
        """Bank rejects mortgage when LTV too high."""
        # The buyer earns enough, but has a small deposit for the price
        for max_ltv, sales in ((0.95, 1), (0.50, 0)):
            model = _eager(MortgageConfig(max_ltv=max_ltv))
            _make_buyer(model, wealth=20_000.0, wage=12_000.0)
            prop = _make_listed_property(price=200_000.0)
            assert _clear(model, [prop]).transactions == sales


class TestStatistics:
    def test_homeownership_rate(self):
        model = _model()
        _make_owner(model, Property())
        renter = Household(model)
        renter.tenure = "renter"
        hm = HousingMarket(model)
        hm.clear()
        assert hm.homeownership_rate == 0.5

    def test_price_history_grows(self):
        hm = HousingMarket(_model())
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
