"""The configured simulation must keep its accounts and must not collapse."""

from __future__ import annotations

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


def test_bank_forecloses_after_missed_payments() -> None:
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
    for _ in range(3):
        mortgage.record_missed_payment()

    assert simulation._process_foreclosures() == 1
    assert owner.tenure == "renter"
    assert home.owner_id is None
    assert simulation.housing_market._mortgages == []
