"""The configured simulation must keep its accounts and must not collapse."""

from __future__ import annotations

import statistics
from dataclasses import replace

import pytest

from companies_house_abm.abm.config import load_config
from companies_house_abm.abm.model import Simulation


def _money(simulation: Simulation) -> float:
    """Return money held in the economy, less the borrowing that created it."""
    households = sum(h.wealth + h.dividends for h in simulation.households)
    # Firms book the sales of a quarter at the start of the next one
    firms = sum(
        f.cash - f.debt + (0.0 if f.bankrupt else f.turnover) for f in simulation.firms
    )
    mortgages = sum(m.outstanding for m in simulation.mortgages)
    return households + firms - mortgages - simulation.government.debt


def _goods_sold(simulation: Simulation) -> float:
    return sum(f.turnover / f.price for f in simulation.firms if not f.bankrupt)


@pytest.mark.parametrize("seed", [1, 2])
def test_economy_is_stable_and_accounts_balance(seed: int) -> None:
    config = load_config()
    config = replace(config, simulation=replace(config.simulation, seed=seed))
    simulation = Simulation(config)
    simulation.initialize_agents()
    start = sum(firm.output for firm in simulation.firms)

    for quarter in range(1, 41):
        before = _money(simulation)
        simulation.step()
        record = simulation.latest_record
        assert record.gdp == simulation.goods_market.total_sales
        assert _goods_sold(simulation) > 0.85 * start

        wages = sum(h.wage for h in simulation.households if h.employed)
        assert wages == pytest.approx(sum(f.wage_bill for f in simulation.firms))
        # Firms pay for a quarter before they hire, and households are paid after,
        # so the accounts differ by the change in the workforce.
        if quarter > 2:
            change = abs(_money(simulation) - before)
            assert change < 0.01 * record.gdp


def test_failed_firms_employ_nobody() -> None:
    simulation = Simulation.from_config()
    simulation.initialize_agents()
    for firm in simulation.firms[:50]:
        firm.bankrupt = True
    simulation.step()
    failed = {str(firm.unique_id) for firm in simulation.firms[:50]}
    assert not any(h.employer_id in failed for h in simulation.households)


def test_seller_of_a_home_is_paid() -> None:
    simulation = Simulation.from_config()
    simulation.initialize_agents()
    market = simulation.housing_market
    home = next(p for p in simulation.properties if p.owner_id)
    home.list_for_sale(initial_markup=0.0)
    seller = market._find_household(home.owner_id)
    buyer = next(h for h in simulation.households if h.tenure == "renter")
    assert seller is not None
    buyer.wealth, had = 10 * home.asking_price, seller.wealth
    price = home.asking_price

    loan = market._attempt_transaction(buyer, home, annual_income=price)
    assert loan is not None
    assert seller.wealth == pytest.approx(had + price)
    assert (seller.tenure, buyer.tenure) == ("renter", "owner_occupier")


def test_repossessed_home_is_sold_to_repay_the_bank() -> None:
    simulation = Simulation.from_config()
    simulation.initialize_agents()
    home = next(p for p in simulation.properties if p.owner_id)
    owner = simulation.housing_market._find_household(home.owner_id)
    assert owner is not None
    mortgage = simulation.banks[0].originate_mortgage(
        borrower_id=str(owner.unique_id),
        property_id=home.property_id,
        loan_amount=100_000.0,
        property_value=200_000.0,
        annual_income=50_000.0,
        period=0,
    )
    owner.mortgage = mortgage
    simulation.mortgages.append(mortgage)
    mortgage.record_missed_payment()  # three months

    assert simulation._process_foreclosures() == 1
    assert simulation._process_foreclosures() == 0  # not twice
    assert (owner.tenure, owner.property_id) == ("renter", None)
    assert home.on_market

    buyer = next(h for h in simulation.households if h.rent > 0 and h.employed)
    buyer.wealth, had, price = 10 * home.asking_price, owner.wealth, home.asking_price
    simulation.housing_market._attempt_transaction(buyer, home, annual_income=price)
    assert owner.wealth == pytest.approx(had + price - 100_000.0)
    assert owner.mortgage is None
    assert simulation.mortgages == []


def _house_price(rate: float, pay: float = 1.0) -> float:
    """Return the average price after five years, over a few runs."""
    prices = []
    for seed in (1, 2, 3):
        config = load_config()
        config = replace(config, simulation=replace(config.simulation, seed=seed))
        simulation = Simulation(config)
        simulation.initialize_agents()
        for bank in simulation.banks:
            bank.observed_mortgage_rate = rate
        for household in simulation.households:
            household.wage *= pay
        for firm in simulation.firms:
            firm.wage_rate *= pay
            firm.wage_bill *= pay
        prices.append(simulation.run(periods=20).records[-1].average_house_price)
    return statistics.mean(prices)


def test_house_prices_follow_pay_and_mortgage_rates() -> None:
    usual = _house_price(0.035)
    assert _house_price(0.035, pay=1.3) > 1.05 * usual
    assert _house_price(0.08) < 0.95 * usual


def test_buyers_pay_transaction_costs_to_the_government() -> None:
    simulation = Simulation.from_config()
    simulation.initialize_agents()
    for _ in range(3):
        simulation.step()
    market = simulation.housing_market
    assert market.transaction_costs > 0
    gross = sum(h.income + h.housing_payment for h in simulation.households)
    taxes = 0.20 * gross + market.transaction_costs
    assert simulation.government.tax_revenue > 0.999 * taxes


def test_banks_know_what_borrowers_still_owe() -> None:
    simulation = Simulation.from_config()
    simulation.initialize_agents()
    for _ in range(8):
        simulation.step()
    simulation._update_mortgages()
    owed = sum(m.outstanding for m in simulation.mortgages)
    lent = sum(m.principal for m in simulation.mortgages)
    assert 0 < owed < lent
    assert sum(b.mortgage_book for b in simulation.banks) == pytest.approx(owed)
