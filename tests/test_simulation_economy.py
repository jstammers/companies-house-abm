"""The configured simulation must keep its accounts and must not collapse."""

from __future__ import annotations

import statistics
from dataclasses import replace

import pytest

from companies_house_abm.abm.config import PERIODS_PER_YEAR, load_config
from companies_house_abm.abm.model import Simulation
from companies_house_abm.abm.sector_model import SectorSimulation
from companies_house_abm.abm.timeline import Timeline


def _money(simulation: Simulation) -> float:
    """Return money held in the economy, less the borrowing that created it."""
    households = sum(h.wealth + h.dividends for h in simulation.households)
    # Firms book the sales of a quarter at the start of the next one
    firms = sum(
        f.cash - f.debt + (0.0 if f.bankrupt else f.turnover) for f in simulation.firms
    )
    # Banks keep some of the interest that borrowers pay
    banks = sum(b.capital for b in simulation.banks)
    mortgages = sum(m.outstanding for m in simulation.mortgages)
    return households + firms + banks - mortgages - simulation.government.debt


def _pay(simulation: Simulation) -> float:
    return sum(h.wage for h in simulation.households if h.employed)


def _goods_sold(simulation: Simulation) -> float:
    return sum(f.turnover / f.price for f in simulation.firms if not f.bankrupt)


@pytest.mark.parametrize("seed", [1, 2])
@pytest.mark.parametrize("economy", [Simulation, SectorSimulation])
def test_economy_is_stable_and_accounts_balance(
    economy: type[Simulation], seed: int
) -> None:
    config = load_config()
    config = replace(config, simulation=replace(config.simulation, seed=seed))
    simulation = economy(config)
    simulation.initialize_agents()
    start = sum(firm.output for firm in simulation.firms)

    for quarter in range(1, 41):
        before = _money(simulation)
        pay = _pay(simulation) * (1 + config.labor_market.pay_growth)
        simulation.step()
        record = simulation.latest_record
        assert record.gdp == simulation.goods_market.total_sales
        assert _goods_sold(simulation) > 0.85 * start

        wages = sum(f.wage_bill for f in simulation.firms)
        assert _pay(simulation) == pytest.approx(wages)
        # Firms pay for a quarter before they hire, and households are paid after,
        # so the accounts differ by the change in the workforce, and by nothing else.
        if quarter > 2:
            change = _money(simulation) - before - (_pay(simulation) - pay)
            assert abs(change) < 1e-6 * record.gdp


def test_banks_start_with_loans_and_the_capital_for_them() -> None:
    simulation = Simulation.from_config()
    config = simulation.config
    owners = [h for h in simulation.households if h.tenure == "owner_occupier"]
    borrowers = [h for h in owners if h.mortgage is not None]
    assert len(borrowers) == round(config.mortgage.initial_holders * len(owners))
    assert len(borrowers) == len(simulation.mortgages)

    gdp = sum(PERIODS_PER_YEAR * h.wage for h in simulation.households)
    assert 0.4 < sum(b.mortgage_book for b in simulation.banks) / gdp < 0.8
    aim = config.banks.capital_requirement + config.bank_behavior.capital_buffer
    for bank in simulation.banks:
        assert bank.capital_ratio == pytest.approx(aim)

    # Payments go on from where each borrower stands
    loan = next(m for m in simulation.mortgages if m.remaining_months > 3)
    months = loan.remaining_months
    while loan.remaining_months > 0:
        loan.amortize()
    assert months < config.mortgage.default_term_months
    assert loan.outstanding == pytest.approx(0.0, abs=1.0)


def test_banks_keep_their_capital_and_the_rate_follows_inflation() -> None:
    simulation = Simulation.from_config()
    rates, inflation = [], []
    for _ in range(40):
        simulation.step()
        rates.append(simulation.latest_record.policy_rate)
        inflation.append(simulation.central_bank.current_inflation)
    assets = sum(b.risk_weighted_assets for b in simulation.banks)
    ratio = sum(b.capital for b in simulation.banks) / assets
    assert 0.11 < ratio < 0.13
    # Above the floor while prices rise, and higher after higher inflation
    assert min(rates[:20]) > 0.01
    assert max(rates[:20]) > 0.03
    assert statistics.correlation(inflation[:-4], rates[4:]) > 0.5


def test_a_higher_capital_requirement_stops_lending() -> None:
    requirement = Timeline(load_config().banks.capital_requirement)
    lending = []
    for rule in (requirement, requirement.since(4, 0.14)):
        simulation = Simulation(load_config(), capital_requirement=rule)
        simulation.initialize_agents()
        records = simulation.run(periods=8).records
        lending.append([r.total_mortgage_lending for r in records])
    assert lending[0][:4] == lending[1][:4]
    assert sum(lending[1][4:]) < 0.2 * sum(lending[0][4:])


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
    owed = seller.mortgage.outstanding if seller.mortgage else 0.0
    buyer.wealth, had = 10 * home.asking_price, seller.wealth
    price = home.asking_price

    loan = market._attempt_transaction(buyer, home, annual_income=price)
    assert loan is not None
    assert seller.wealth == pytest.approx(had + price - owed)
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
    assert mortgage not in simulation.mortgages


def _house_price(rate: float, pay: float = 1.0) -> float:
    """Return the average price after five years, over a few runs."""
    prices = []
    for seed in (1, 2, 3):
        config = load_config()
        config = replace(config, simulation=replace(config.simulation, seed=seed))
        simulation = Simulation(
            config,
            mortgage_rate=Timeline(rate),
            pay_growth=Timeline(0.0).during(0, 1, pay - 1),
        )
        simulation.initialize_agents()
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
