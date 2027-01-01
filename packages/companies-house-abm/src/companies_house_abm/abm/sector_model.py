"""The whole economy with one firm per sector.

Each firm is a copy of a UK sector, scaled down to the households in the model, so the
sectors have their real shares of output and employment (ONS Blue Book 2023, Labour
Force Survey Q1 2023). All else works as in
:class:`~companies_house_abm.abm.model.Simulation`, except that buyers divide their
spending among the sectors instead of looking for the cheapest firm.

Usage::

    from companies_house_abm.abm.sector_model import (
        create_sector_representative_simulation,
    )

    sim = create_sector_representative_simulation()
    result = sim.run(periods=80)
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import TYPE_CHECKING, Unpack

import numpy as np

from companies_house_abm.abm.agents.firm import Firm
from companies_house_abm.abm.base import as_series
from companies_house_abm.abm.config import (
    MONTHS_PER_PERIOD,
    PERIODS_PER_YEAR,
    load_config,
)
from companies_house_abm.abm.markets.goods import GoodsMarket
from companies_house_abm.abm.model import Simulation

if TYPE_CHECKING:
    from pathlib import Path

    from companies_house_abm.abm.agents.government import Government
    from companies_house_abm.abm.agents.household import Household
    from companies_house_abm.abm.config import ModelConfig
    from companies_house_abm.abm.model import EconomyRules

# ---------------------------------------------------------------------------
# UK macroeconomic calibration constants (ONS, 2023)
# ---------------------------------------------------------------------------

#: UK quarterly GDP at basic prices (£, 2023).
UK_GDP_QUARTERLY: float = 600_000_000_000.0

#: UK total employment (persons, LFS Q1 2023).
UK_EMPLOYMENT: int = 31_000_000


# ---------------------------------------------------------------------------
# Sector profile data class
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SectorProfile:
    """Calibration data for one sector's representative firm.

    Attributes:
        name: Sector name (must match a value in :attr:`FirmConfig.sectors`).
        gdp_share: Fraction of total UK GDP produced by this sector.
        employment_share: Fraction of total UK employment in this sector.
        capital_output_ratio: Capital stock divided by annual output
            (higher = more capital-intensive).
    """

    name: str
    gdp_share: float
    employment_share: float
    capital_output_ratio: float

    @property
    def quarterly_turnover(self) -> float:
        """Quarterly revenue calibrated to UK GDP share (£)."""
        return self.gdp_share * UK_GDP_QUARTERLY

    @property
    def employees(self) -> int:
        """Number of employees calibrated to UK employment share."""
        return max(1, int(self.employment_share * UK_EMPLOYMENT))

    @property
    def capital(self) -> float:
        """Productive capital stock (£) = COR x annual output."""
        return self.capital_output_ratio * self.quarterly_turnover * 4

    @property
    def cash(self) -> float:
        """Initial liquid reserves (£) = one quarter of turnover."""
        return self.quarterly_turnover

    @property
    def equity(self) -> float:
        """Initial equity (£) ≈ capital + cash."""
        return self.capital + self.cash


# ---------------------------------------------------------------------------
# Sector profiles (ONS Blue Book 2023, LFS Q1 2023)
# ---------------------------------------------------------------------------

#: Sector calibration profiles.  GDP share and employment share are
#: approximate fractions of UK totals.  They intentionally do not sum to
#: exactly 1.0 because some sectors (mining, utilities, etc.) are not
#: modelled as separate agents.
SECTOR_PROFILES: dict[str, SectorProfile] = {
    "agriculture": SectorProfile(
        name="agriculture",
        gdp_share=0.007,
        employment_share=0.016,
        capital_output_ratio=3.5,
    ),
    "manufacturing": SectorProfile(
        name="manufacturing",
        gdp_share=0.100,
        employment_share=0.097,
        capital_output_ratio=2.0,
    ),
    "construction": SectorProfile(
        name="construction",
        gdp_share=0.060,
        employment_share=0.081,
        capital_output_ratio=1.5,
    ),
    "wholesale_retail": SectorProfile(
        name="wholesale_retail",
        gdp_share=0.110,
        employment_share=0.129,
        capital_output_ratio=1.0,
    ),
    "transport": SectorProfile(
        name="transport",
        gdp_share=0.050,
        employment_share=0.052,
        capital_output_ratio=2.5,
    ),
    "hospitality": SectorProfile(
        name="hospitality",
        gdp_share=0.030,
        employment_share=0.065,
        capital_output_ratio=1.0,
    ),
    "information_communication": SectorProfile(
        name="information_communication",
        gdp_share=0.060,
        employment_share=0.048,
        capital_output_ratio=1.5,
    ),
    "financial": SectorProfile(
        name="financial",
        gdp_share=0.080,
        employment_share=0.039,
        capital_output_ratio=2.0,
    ),
    "professional_services": SectorProfile(
        name="professional_services",
        gdp_share=0.120,
        employment_share=0.161,
        capital_output_ratio=1.0,
    ),
    "public_admin": SectorProfile(
        name="public_admin",
        gdp_share=0.050,
        employment_share=0.048,
        capital_output_ratio=2.0,
    ),
    "education": SectorProfile(
        name="education",
        gdp_share=0.060,
        employment_share=0.081,
        capital_output_ratio=2.5,
    ),
    "health": SectorProfile(
        name="health",
        gdp_share=0.070,
        employment_share=0.145,
        capital_output_ratio=2.0,
    ),
    "other_services": SectorProfile(
        name="other_services",
        gdp_share=0.060,
        employment_share=0.052,
        capital_output_ratio=1.5,
    ),
}


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------

#: Least margin of a sector at the start. Farms make less than the average pay per
#: worker, so without it their price would not cover their wages.
MIN_MARKUP: float = 0.01


class SectorGoodsMarket(GoodsMarket):
    """A goods market where buyers want something from every sector.

    They keep dividing their spending as at the start, whatever the sectors charge:
    nobody has a haircut instead of an operation because it is cheaper. Only when a
    sector is sold out do they spend the rest elsewhere.
    """

    def set_agents(
        self,
        firms: list[Firm],
        households: list[Household],
        government: Government | None = None,
    ) -> None:
        """Register the agents, and take the firms' sales as the wishes of buyers."""
        super().set_agents(firms, households, government)
        self._budget = {firm.unique_id: firm.turnover for firm in firms}

    def _preferences(self, firms: list[Firm]) -> np.ndarray:
        return np.array([self._budget[firm.unique_id] for firm in firms])


class SectorSimulation(Simulation):
    """The whole economy with one firm per sector."""

    def __init__(
        self, config: ModelConfig | None = None, **rules: Unpack[EconomyRules]
    ) -> None:
        """Create a simulation without agents. See :class:`Simulation`."""
        super().__init__(config, **rules)
        self.goods_market = SectorGoodsMarket(self)

    def initialize_agents(self) -> None:
        """Create the agents, with accounts that match each other."""
        super().initialize_agents()
        self._balance_accounts()

    def _initial_firms(self) -> list[Firm]:
        """Scale the sectors down to as many jobs as there are households.

        Firms buy nothing from each other, so the margin of each is all of its output
        that is not pay.
        """
        households = self.config.households
        pay = households.income_mean / PERIODS_PER_YEAR
        workforce = sum(profile.employees for profile in SECTOR_PROFILES.values())
        firms = []
        for profile in SECTOR_PROFILES.values():
            share = profile.employees / workforce
            employees = max(round(households.count * share), 1)
            scale = employees / profile.employees
            wage_bill = employees * pay
            markup = scale * profile.quarterly_turnover / wage_bill - 1
            markup = max(markup, MIN_MARKUP)
            firms.append(
                Firm(
                    self,
                    sector=profile.name,
                    employees=employees,
                    wage_bill=wage_bill,
                    turnover=wage_bill * (1 + markup),
                    capital=scale * profile.capital,
                    cash=scale * profile.cash,
                    equity=scale * profile.equity,
                    markup=markup,
                )
            )
        return firms

    def _balance_accounts(self) -> None:
        """Let households and the government buy exactly what the firms make.

        Households start with their part of profits, rents and interest. Spending by
        the government meets its deficit target, and households have the savings with
        which they buy the rest. In the long run, the accounts settle there anyway. To
        start elsewhere means years of falling output or rising prices first.
        """
        government = self.government
        output = sum(firm.turnover for firm in self.firms)
        profits = [firm.turnover - firm.wage_bill for firm in self.firms]
        taxes = sum(government.profits_tax.due(profit) for profit in profits)

        rents = sum(hh.housing_costs for hh in self.households if hh.tenure == "renter")
        interest = sum(
            MONTHS_PER_PERIOD * loan.outstanding * loan.interest_rate / 12
            for loan in self.mortgages
        )
        paid_out = sum(profits) - taxes + rents + interest
        for household in self.households:
            household.dividends = paid_out / len(self.households)
            household.expected_income = household.wage + household.dividends
            household.housing_payment = household.housing_costs
            household.income_tax = government.income_tax
            taxes += government.income_tax.due(household.expected_income)

        spending = taxes + self.config.fiscal_rule.deficit_target * output
        government.spending_ratio = spending / output
        out_of_income = sum(hh.spending_from_income() for hh in self.households)
        out_of_wealth = sum(hh.spending_from_wealth() for hh in self.households)
        scale = max(output - spending - out_of_income, 0.0) / out_of_wealth
        for household in self.households:
            household.wealth *= scale


# ---------------------------------------------------------------------------
# Factory function
# ---------------------------------------------------------------------------


def create_sector_representative_simulation(
    config_path: Path | None = None,
    *,
    n_households: int = 10_000,
    n_banks: int = 5,
    seed: int = 42,
    periods: int = 80,
    **rules: Unpack[EconomyRules],
) -> SectorSimulation:
    """Create a simulation with one representative firm per sector.

    Args:
        config_path: Optional path to a YAML model config.  When *None* the
            default ``config/model_parameters.yml`` is used for behavioral
            parameters; agent counts are overridden.
        n_households: Number of household agents.  The firms are scaled to them.
        n_banks: Number of bank agents.
        seed: Random seed.
        periods: Number of periods in the simulation.
        **rules: Rules and conditions that differ from the settings.

    Returns:
        A :class:`SectorSimulation`, ready to run.

    Example::

        from companies_house_abm.abm.sector_model import (
            create_sector_representative_simulation,
        )

        sim = create_sector_representative_simulation(periods=80)
        result = sim.run()
    """
    # Start from the YAML config for behavioral parameters
    base_cfg = load_config(config_path)

    # Override population settings for the one-firm-per-sector mode
    sectors = tuple(SECTOR_PROFILES.keys())
    cfg = dataclasses.replace(
        base_cfg,
        simulation=dataclasses.replace(
            base_cfg.simulation,
            periods=periods,
            seed=seed,
        ),
        firms=dataclasses.replace(
            base_cfg.firms,
            sample_size=len(sectors),
            sectors=sectors,
        ),
        households=dataclasses.replace(
            base_cfg.households,
            count=n_households,
        ),
        banks=dataclasses.replace(
            base_cfg.banks,
            count=n_banks,
        ),
    )

    sim = SectorSimulation(cfg, **rules)
    sim.initialize_agents()
    return sim


def simulate(
    config_path: Path | None = None,
    periods: int = 80,
    seed: int = 42,
    *,
    n_households: int = 10_000,
    n_banks: int = 5,
    **rules: Unpack[EconomyRules],
) -> dict[str, np.ndarray]:
    """Run the sector model and return each field of its records as an array."""
    simulation = create_sector_representative_simulation(
        config_path,
        n_households=n_households,
        n_banks=n_banks,
        seed=seed,
        periods=periods,
        **rules,
    )
    return as_series(simulation.run().records)


def get_sector_profiles() -> dict[str, SectorProfile]:
    """Return the default sector calibration profiles.

    Returns:
        Dictionary mapping sector name to :class:`SectorProfile`.
    """
    return dict(SECTOR_PROFILES)
