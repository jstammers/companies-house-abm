"""Simulation model orchestrator for the ABM.

The :class:`Simulation` class owns all agents and markets and drives
the period-by-period execution loop described in the design document.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from itertools import chain, cycle
from typing import TYPE_CHECKING, TypedDict, Unpack

import numpy as np
from mesa.agent import AgentSet
from mesa.datacollection import DataCollector

from companies_house_abm.abm.agents.bank import Bank
from companies_house_abm.abm.agents.central_bank import CentralBank
from companies_house_abm.abm.agents.firm import Firm
from companies_house_abm.abm.agents.government import Government
from companies_house_abm.abm.agents.household import Household
from companies_house_abm.abm.assets.property import Property
from companies_house_abm.abm.base import ConfiguredModel, as_series
from companies_house_abm.abm.config import (
    MONTHS_PER_PERIOD,
    PERCENTILES,
    PERIODS_PER_YEAR,
    FirmProfile,
    ModelConfig,
    load_config,
)
from companies_house_abm.abm.markets.credit import CreditMarket
from companies_house_abm.abm.markets.goods import GoodsMarket
from companies_house_abm.abm.markets.housing import HousingMarket
from companies_house_abm.abm.markets.labor import LaborMarket
from companies_house_abm.abm.timeline import Timeline

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from companies_house_abm.abm.rules import LoanLimit, RateRule, Tax


@dataclass
class PeriodRecord:
    """Aggregate statistics recorded for a single period.

    ``gdp`` is the value of goods sold in the period.  Firms buy nothing from each
    other, so sales are also value added.
    """

    period: int = 0
    gdp: float = 0.0
    inflation: float = 0.0
    unemployment_rate: float = 0.0
    average_wage: float = 0.0
    policy_rate: float = 0.0
    government_deficit: float = 0.0
    government_debt: float = 0.0
    total_lending: float = 0.0
    firm_bankruptcies: int = 0
    total_employment: int = 0
    # Housing
    average_house_price: float = 0.0
    housing_transactions: int = 0
    housing_listings: int = 0
    homeownership_rate: float = 0.0
    house_price_inflation: float = 0.0
    total_mortgage_lending: float = 0.0
    foreclosures: int = 0


@dataclass
class SimulationResult:
    """Container for the full simulation output."""

    records: list[PeriodRecord] = field(default_factory=list)
    firm_states: list[list[dict[str, Any]]] = field(default_factory=list)
    household_states: list[list[dict[str, Any]]] = field(default_factory=list)

    @property
    def gdp_series(self) -> list[float]:
        """GDP values across all recorded periods."""
        return [r.gdp for r in self.records]

    @property
    def inflation_series(self) -> list[float]:
        """Inflation values across all recorded periods."""
        return [r.inflation for r in self.records]

    @property
    def unemployment_series(self) -> list[float]:
        """Unemployment rate values across all recorded periods."""
        return [r.unemployment_rate for r in self.records]

    @property
    def house_price_series(self) -> list[float]:
        """Average house price across all recorded periods."""
        return [r.average_house_price for r in self.records]

    @property
    def homeownership_series(self) -> list[float]:
        """Homeownership rate across all recorded periods."""
        return [r.homeownership_rate for r in self.records]


class SimulationDataCollector(DataCollector):
    """Mesa data collector configured for the simulation's macro metrics."""

    metric_names = tuple(field.name for field in fields(PeriodRecord))

    def __init__(self) -> None:
        super().__init__(
            model_reporters={
                name: self._model_metric_reporter(name) for name in self.metric_names
            }
        )

    @staticmethod
    def _model_metric_reporter(name: str):
        return lambda model: getattr(model.latest_record, name)


class EconomyRules(TypedDict, total=False):
    """What :class:`Simulation` accepts, for functions that pass it on."""

    income_tax: Timeline[Tax]
    profits_tax: Timeline[Tax]
    stamp_duty: Timeline[Tax]
    public_spending: Timeline[float]
    benefit_rate: Timeline[float]
    rate_rule: Timeline[RateRule]
    capital_requirement: Timeline[float]
    loan_limit: Timeline[LoanLimit]
    max_loan_to_value: Timeline[float]
    mortgage_rate: Timeline[float | None]
    pay_growth: Timeline[float]
    buyer_search: Timeline[float]


class Simulation(ConfiguredModel[ModelConfig]):
    """The top-level simulation orchestrator.

    Usage::

        sim = Simulation.from_config()
        result = sim.run()

    Attributes:
        config: The settings.
        firms: List of firm agents.
        households: List of household agents.
        banks: List of bank agents.
        central_bank: The central bank agent.
        government: The government agent.
        goods_market: The goods market.
        labor_market: The labor market.
        credit_market: The credit market.
        current_period: The current simulation period.
    """

    def __init__(
        self,
        config: ModelConfig | None = None,
        *,
        income_tax: Timeline[Tax] | None = None,
        profits_tax: Timeline[Tax] | None = None,
        stamp_duty: Timeline[Tax] | None = None,
        public_spending: Timeline[float] | None = None,
        benefit_rate: Timeline[float] | None = None,
        rate_rule: Timeline[RateRule] | None = None,
        capital_requirement: Timeline[float] | None = None,
        loan_limit: Timeline[LoanLimit] | None = None,
        max_loan_to_value: Timeline[float] | None = None,
        mortgage_rate: Timeline[float | None] | None = None,
        pay_growth: Timeline[float] | None = None,
        buyer_search: Timeline[float] | None = None,
    ) -> None:
        """Create a simulation without firms, households and banks.

        The settings give the usual rules. Pass only the ones to change. Amounts are
        per quarter, so the bands of an income or profits tax are, too.

        Args:
            config: The settings.
            income_tax: Tax on the income of households.
            profits_tax: Tax on the profits of firms.
            stamp_duty: What buyers of homes pay on top of the price.
            public_spending: Planned government spending as a share of GDP.
            benefit_rate: Unemployment benefit as a share of the average wage.
            rate_rule: How the central bank sets its rate.
            capital_requirement: Least capital of a bank as a share of its loans.
            loan_limit: How much people can borrow for their income.
            max_loan_to_value: Largest mortgage as a share of the price.
            mortgage_rate: Mortgage rate from real data. With ``None``, banks set it.
            pay_growth: Rise in all pay and rents per quarter.
            buyer_search: Part of the households that want to buy which looks for a
                home in a quarter.
        """
        config = config or load_config()
        super().__init__(config, seed=config.simulation.seed)
        self.latest_record = PeriodRecord()
        self.datacollector = SimulationDataCollector()

        # Agents
        self.firms: list[Firm] = []
        self.households: list[Household] = []
        self.banks: list[Bank] = []
        self.central_bank = CentralBank(self)
        self.government = Government(self)

        # Housing assets
        self.properties: list[Property] = []
        self.mortgages: list = []  # list[Mortgage]

        # Markets
        self.goods_market = GoodsMarket(self)
        self.labor_market = LaborMarket(self)
        self.credit_market = CreditMarket(self)
        self.housing_market = HousingMarket(self)

        # Rules in every period. The usual ones are those the institutions start with.
        government = self.government
        self.income_tax = income_tax or Timeline(government.income_tax)
        self.profits_tax = profits_tax or Timeline(government.profits_tax)
        self.stamp_duty = stamp_duty or Timeline(self.housing_market.stamp_duty)
        self.public_spending = public_spending or Timeline(government.spending_ratio)
        self.benefit_rate = benefit_rate or Timeline(government.benefit_rate)
        self.rate_rule = rate_rule or Timeline(self.central_bank.rule)
        self.capital_requirement = capital_requirement or Timeline(
            config.banks.capital_requirement
        )
        self.loan_limit = loan_limit or Timeline(config.loan_limit)
        self.max_loan_to_value = max_loan_to_value or Timeline(config.mortgage.max_ltv)

        # Conditions from outside the model
        self.mortgage_rate = mortgage_rate or Timeline(None)
        self.pay_growth = pay_growth or Timeline(config.labor_market.pay_growth)
        self.buyer_search = buyer_search or Timeline(self.housing_market.search_share)

        self.current_period: int = 0

    def _attach_model(self, agent: Any) -> Any:
        """Attach and register an economic agent with the Mesa model."""
        agent.model = self
        self.register_agent(agent)
        return agent

    def _clear_registered_agents(self) -> None:
        """Remove existing registered agents before re-initialisation."""
        for agent in chain(self.firms, self.households, self.banks):
            if getattr(agent, "model", None) is self and hasattr(agent, "unique_id"):
                try:
                    self.deregister_agent(agent)
                except KeyError:
                    continue

    def _agent_set(self, agents: list[Any]) -> AgentSet:
        """Create a Mesa AgentSet from the current agent list."""
        return AgentSet(agents, random=self.random)

    @property
    def firm_agents(self) -> AgentSet:
        """Mesa AgentSet view over firm agents."""
        return self._agent_set(self.firms)

    @property
    def household_agents(self) -> AgentSet:
        """Mesa AgentSet view over household agents."""
        return self._agent_set(self.households)

    @property
    def bank_agents(self) -> AgentSet:
        """Mesa AgentSet view over bank agents."""
        return self._agent_set(self.banks)

    # ------------------------------------------------------------------
    # Factory methods
    # ------------------------------------------------------------------

    @classmethod
    def from_config(
        cls, path: Path | None = None, **rules: Unpack[EconomyRules]
    ) -> Simulation:
        """Create a simulation from a YAML configuration file.

        Args:
            path: Path to configuration YAML.  Uses defaults when *None*.
            **rules: Rules and conditions that differ from the settings.

        Returns:
            A configured :class:`Simulation` instance with initialised
            agents.
        """
        config = load_config(path)
        sim = cls(config, **rules)
        sim.initialize_agents()
        return sim

    # ------------------------------------------------------------------
    # Initialization
    # ------------------------------------------------------------------

    def initialize_agents(self) -> None:
        """Create the initial population of agents from configuration."""
        cfg = self.config
        self._clear_registered_agents()
        self.firms = []
        self.households = []
        self.banks = []
        self.properties = []
        self.mortgages = []
        self.latest_record = PeriodRecord()
        self.datacollector = SimulationDataCollector()

        # --- Firms ---
        n_firms = min(cfg.firms.sample_size, 1000)  # cap for prototype
        if n_firms > 0:
            # Every firm gets one worker and the rest are shared out in proportion
            # to the sizes drawn, so that there are as many jobs as households.
            # More jobs than that would mean wages paid to workers who do not exist.
            n_hh = min(cfg.households.count, 5000)
            sectors, sizes, cash_per_employee = self._draw_firms(n_firms)
            spare = max(n_hh - n_firms, 0)
            employees = 1 + self.rng.multinomial(spare, sizes / sizes.sum())
            pay = cfg.households.income_mean / PERIODS_PER_YEAR
            wage_rates = self.rng.lognormal(np.log(pay), 0.3, size=n_firms)
            # Calibrate turnover so the wage share is 35-70 % (UK SME range).
            # Drawing turnover independently can produce wage_share > 200 %,
            # causing immediate equity collapse and mass bankruptcy in period 1.
            wage_bills = employees * wage_rates
            wage_shares = np.clip(self.rng.normal(0.50, 0.10, size=n_firms), 0.35, 0.70)
            turnover = wage_bills / wage_shares
            # Capital set to ~2x quarterly turnover so the capacity constraint
            # (capital x utilisation_target) does not bind in period 1 and
            # prevent firms from producing enough to cover their wage bill.
            capital = self.rng.lognormal(np.log(np.maximum(turnover * 2.0, 1.0)), 0.4)
            cash = cash_per_employee * employees

            self.firms = [
                self._attach_model(
                    Firm(
                        self,
                        sector=sectors[i],
                        employees=int(employees[i]),
                        wage_bill=float(wage_bills[i]),
                        turnover=float(turnover[i]),
                        capital=float(capital[i]),
                        cash=float(cash[i]),
                        debt=0.0,
                        equity=float(capital[i] + cash[i]),
                    )
                )
                for i in range(n_firms)
            ]

        # --- Households ---
        n_hh = min(cfg.households.count, 5000)
        if n_hh > 0:
            incomes = self.rng.lognormal(
                np.log(cfg.households.income_mean),
                cfg.households.income_std / cfg.households.income_mean,
                size=n_hh,
            )
            wealths = self.rng.pareto(cfg.households.wealth_shape, size=n_hh) * incomes
            mpcs = np.clip(
                self.rng.normal(
                    cfg.households.mpc_mean, cfg.households.mpc_std, size=n_hh
                ),
                0.1,
                0.99,
            )
            self.households = [
                self._attach_model(
                    Household(
                        model=self,
                        income=float(incomes[i] / 4),  # quarterly
                        wealth=float(wealths[i]),
                        mpc=float(mpcs[i]),
                    )
                )
                for i in range(n_hh)
            ]

        # --- Banks ---
        self.banks = [self._attach_model(Bank(self)) for _ in range(cfg.banks.count)]

        # --- Initial employment: assign some households to firms ---
        self._initial_employment()

        # --- Initial housing: create properties, assign tenure and mortgages ---
        self._initial_housing()
        if self.banks:
            self._initial_mortgages()

        # --- Wire markets ---
        self.goods_market.set_agents(self.firms, self.households, self.government)
        self.labor_market.set_agents(self.firms, self.households, self.rng)
        self.credit_market.set_agents(self.firms, self.banks, self.rng)
        self.housing_market.set_agents(
            self.properties, self.households, self.banks, self.mortgages, rng=self.rng
        )

    def _draw_firms(self, n: int) -> tuple[list[str], np.ndarray, np.ndarray]:
        """Draw the sector, size and cash per employee of *n* firms.

        Sectors get their exact share of the firms. Size and cash are drawn
        separately, so any link between the two is lost.
        """
        firms = self.config.firms
        profiles = firms.profiles or tuple(FirmProfile(s) for s in firms.sectors)
        shares = np.cumsum([profile.share for profile in profiles])
        limits = np.rint(shares / shares[-1] * n)
        chosen = self.rng.permutation(
            np.searchsorted(limits, np.arange(n), side="right")
        )

        def draw(name: str) -> np.ndarray:
            points = 100 * self.rng.random(n)
            values = [
                np.interp(point, PERCENTILES, np.log1p(getattr(profiles[i], name)))
                for i, point in zip(chosen, points, strict=True)
            ]
            return np.expm1(values)

        sectors = [profiles[i].sector for i in chosen]
        return sectors, draw("employees"), draw("cash")

    def _initial_employment(self) -> None:
        """Assign households to firms for initial employment."""
        hh_idx = 0
        for firm in self.firms:
            for _ in range(firm.employees):
                if hh_idx >= len(self.households):
                    break
                hh = self.households[hh_idx]
                hh.become_employed(str(firm.unique_id), firm.wage_rate)
                hh_idx += 1
            if hh_idx >= len(self.households):
                break

        # Reconcile firm.employees and wage_bill to the actual number of
        # household agents assigned.  Random firm sizes and sequential
        # assignment can leave firms with more "employees" than household
        # agents, causing phantom wage payments that drive firms insolvent.
        actual: dict[str, int] = {str(f.unique_id): 0 for f in self.firms}
        for hh in self.households:
            if hh.employer_id and hh.employer_id in actual:
                actual[hh.employer_id] += 1
        for firm in self.firms:
            n = actual[str(firm.unique_id)]
            firm.employees = n
            firm.wage_bill = n * firm.wage_rate

    def _initial_housing(self) -> None:
        """Create the initial housing stock and assign tenure.

        Roughly 64% of households become owner-occupiers (matching the
        English Housing Survey).  The remaining households are renters.
        """
        cfg = self.config.properties
        # Size the housing stock to match the household count.  Using 2x
        # households creates ~50 % vacancy when agents are capped, which floods
        # the market on period 1 with thousands of cheap listings, crashing the
        # average price and inflating homeownership well above the 64% target.
        n_props = min(cfg.count, len(self.households))

        # Regional price multipliers (London ~1.8x, North East ~0.5x)
        region_price = {
            "london": 1.80,
            "south_east": 1.30,
            "east": 1.10,
            "south_west": 1.00,
            "west_midlands": 0.80,
            "east_midlands": 0.78,
            "north_west": 0.70,
            "north_east": 0.50,
            "yorkshire": 0.65,
            "scotland": 0.60,
            "wales": 0.60,
        }

        for i in range(n_props):
            region = cfg.regions[i % len(cfg.regions)]
            ptype_idx = self.rng.choice(len(cfg.types), p=cfg.type_shares)
            ptype = cfg.types[int(ptype_idx)]
            multiplier = region_price.get(region, 1.0)
            base_price = cfg.average_price * multiplier
            price = float(self.rng.lognormal(np.log(base_price), 0.3))
            rental_yield = self.config.housing_market.rental_yield
            monthly_rent = price * rental_yield / 12.0

            self.properties.append(
                Property(
                    property_id=f"prop_{i:05d}",
                    region=region,
                    property_type=ptype,
                    market_value=price,
                    last_transaction_price=price,
                    rental_value=monthly_rent,
                )
            )

        # The draws differ from the average that was asked for
        if self.properties:
            total = sum(prop.market_value for prop in self.properties)
            scale = cfg.average_price * n_props / total
            for prop in self.properties:
                prop.market_value *= scale
                prop.last_transaction_price *= scale
                prop.rental_value *= scale

        # Assign ~64% of households as owner-occupiers
        target_ownership = 0.64
        n_owners = int(len(self.households) * target_ownership)
        n_owners = min(n_owners, n_props)

        # Shuffle property indices for random assignment
        prop_indices = list(range(n_props))
        self.rng.shuffle(prop_indices)

        for i in range(n_owners):
            hh = self.households[i]
            prop = self.properties[prop_indices[i]]
            prop.owner_id = str(hh.unique_id)
            hh.tenure = "owner_occupier"
            hh.property_id = prop.property_id
            hh.housing_wealth = prop.market_value
            hh.rent = 0.0

        # Remaining households are renters
        for i in range(n_owners, len(self.households)):
            hh = self.households[i]
            hh.tenure = "renter"
            # Assign to a random property as tenant
            if n_props > n_owners:
                rental_idx = prop_indices[
                    n_owners + (i - n_owners) % (n_props - n_owners)
                ]
                rental_prop = self.properties[rental_idx]
                rental_prop.is_rented = True
                rental_prop.tenant_id = str(hh.unique_id)
                hh.rent = rental_prop.rental_value

        # List vacant (unowned, unrented) properties for sale
        markup = self.config.housing_market.initial_markup
        for prop in self.properties:
            if prop.owner_id is None and not prop.is_rented:
                prop.list_for_sale(initial_markup=markup)

    def _initial_mortgages(self) -> None:
        """Give some of the owners a mortgage, and banks the capital that they aim for.

        The owners took them out at any time within the last term, so some have
        repaid almost all of it.
        """
        cfg = self.config.mortgage
        homes = {prop.property_id: prop for prop in self.properties}
        owners = [hh for hh in self.households if hh.tenure == "owner_occupier"]
        holders = self.rng.permutation(len(owners))[
            : round(cfg.initial_holders * len(owners))
        ]
        ages = self.rng.integers(cfg.default_term_months, size=len(holders))
        for bank in self.banks:
            bank.set_mortgage_rate(
                self.central_bank.policy_rate, observed=self.mortgage_rate.at(0)
            )
        for i, age, bank in zip(holders, ages, cycle(self.banks), strict=False):
            owner = owners[i]
            home = homes[owner.property_id]
            income = PERIODS_PER_YEAR * owner.wage
            loan = min(
                cfg.initial_loan_to_income * income, cfg.max_ltv * home.market_value
            )
            if loan <= 0:
                continue
            owner.mortgage = bank.originate_mortgage(
                borrower_id=str(owner.unique_id),
                property_id=home.property_id,
                loan_amount=loan,
                property_value=home.market_value,
                annual_income=income,
                period=-int(age) // MONTHS_PER_PERIOD,
            )
            for _ in range(age):
                owner.mortgage.amortize()
            owner.update_housing_wealth(home.market_value)
            self.mortgages.append(owner.mortgage)
        self._update_mortgages()
        for bank in self.banks:
            bank.capital = bank.target_capital
            bank.reserves = self.config.banks.reserve_requirement * bank.deposits

    def _process_foreclosures(self) -> int:
        """Banks assess mortgages in arrears and foreclose if needed.

        Returns:
            Number of foreclosures this period.
        """
        count = 0
        banks_by_id = {str(bank.unique_id): bank for bank in self.banks}
        households_by_id = {
            str(household.unique_id): household for household in self.households
        }
        properties_by_id = {prop.property_id: prop for prop in self.properties}
        for mortgage in list(self.mortgages):
            if not mortgage.in_arrears:
                continue
            bank = banks_by_id.get(mortgage.lender_id)
            if bank is None:
                continue
            if not bank.assess_foreclosure(mortgage):
                continue

            borrower = households_by_id.get(mortgage.borrower_id)
            if borrower is None or borrower.property_id != mortgage.property_id:
                continue  # already repossessed, and waiting for a buyer

            # The household moves out and the home is sold.  The sale pays off the
            # mortgage, and the household gets what is left or owes the rest.
            borrower.tenure = "renter"
            borrower.property_id = None
            borrower.housing_wealth = 0.0
            property_ = properties_by_id.get(mortgage.property_id)
            if property_ and not property_.on_market:
                property_.list_for_sale(initial_markup=0.0)
            count += 1
        return count

    def _update_mortgages(self) -> None:
        """Drop the mortgages that are paid off and update the banks' totals."""
        for hh in self.households:
            if hh.mortgage is not None and hh.mortgage.outstanding <= 0:
                self.mortgages.remove(hh.mortgage)
                hh.mortgage = None
        by_lender: dict[str, list] = {str(bank.unique_id): [] for bank in self.banks}
        for mortgage in self.mortgages:
            by_lender[mortgage.lender_id].append(mortgage)
        for bank in self.banks:
            loans = by_lender[str(bank.unique_id)]
            bank.update_mortgages(loans)
            for mortgage in loans:
                bank.reprice(mortgage)

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def run(
        self,
        periods: int | None = None,
        collect_micro: bool = False,
    ) -> SimulationResult:
        """Run the simulation for the specified number of periods.

        Args:
            periods: Number of periods to run.  Defaults to the value in
                configuration.
            collect_micro: Whether to collect agent-level states each period.

        Returns:
            A :class:`SimulationResult` with aggregate and (optionally)
            micro data.
        """
        n = periods or self.config.simulation.periods
        result = SimulationResult()

        for _ in range(n):
            self.step()
            result.records.append(self.latest_record)

            if collect_micro:
                result.firm_states.append([f.get_state() for f in self.firms])
                result.household_states.append([h.get_state() for h in self.households])

        return result

    def step(self) -> None:
        """Execute a single simulation period using the Mesa model API."""
        self.current_period = self.steps
        self._begin_period(self.steps - 1)
        self.latest_record = self._period_step()
        self.datacollector.collect(self)

    def _begin_period(self, period: int) -> None:
        """Hand out the rules and conditions of the period that is starting."""
        self.government.income_tax = self.income_tax.at(period)
        self.government.profits_tax = self.profits_tax.at(period)
        self.government.benefit_rate = self.benefit_rate.at(period)
        self.government.plan_spending(self.public_spending.at(period))
        self.central_bank.rule = self.rate_rule.at(period)
        for bank in self.banks:
            bank.capital_requirement = self.capital_requirement.at(period)
            bank.loan_limit = self.loan_limit.at(period)
            bank.max_ltv = self.max_loan_to_value.at(period)
        self.housing_market.stamp_duty = self.stamp_duty.at(period)
        self.housing_market.search_share = self.buyer_search.at(period)
        self._raise_pay(self.pay_growth.at(period))

    def _raise_pay(self, growth: float) -> None:
        """Raise all pay, and rents with it.

        Income is worked out from pay during the step, so it follows.
        """
        if growth == 0:
            return
        for household in self.households:
            household.wage *= 1.0 + growth
            household.rent *= 1.0 + growth
        for prop in self.properties:
            prop.rental_value *= 1.0 + growth
        for firm in self.firms:
            firm.wage_rate *= 1.0 + growth
            firm.wage_bill *= 1.0 + growth
        self.labor_market.average_wage *= 1.0 + growth  # for offers to new workers

    def _period_step(self) -> PeriodRecord:
        """Execute a single period of the simulation.

        The within-period sequence follows the design document:

        1. Government begins period (reset flows).
        2. Central bank sets policy rate.
        3. Banks update lending rates and mortgage rates.
        4. Credit market clears.
        5. Firms step (plan, price, hire/fire, produce, financials).
        6. Labour market clears.
        7. Banks assess foreclosures.
        8. Households step (income, housing payment, consume, save).
        9. Households make buy/sell decisions.
        10. Housing market clears (bilateral matching).
        11. Government spending.
        12. Goods market clears.
        13. Banks work out their profit and what they keep of it.
        14. Tax collection, then profits, rents and interest are paid to owners.
        15. Government ends period (compute deficit/debt) and plans the next one.
        16. Central bank observes inflation, output gap, house prices.

        Returns:
            A :class:`PeriodRecord` for this period.
        """
        firms = self.firm_agents
        households = self.household_agents
        banks = self.bank_agents

        # 1. Government begins period
        self.government.begin_period()

        # 2. Central bank sets policy rate
        self.central_bank.step()

        # 3. Banks update lending rates and mortgage rates
        banks.do("set_policy_rate", self.central_bank.policy_rate)
        banks.do(
            "set_mortgage_rate",
            self.central_bank.policy_rate,
            observed=self.mortgage_rate.at(self.steps - 1),
        )

        # 4. Credit market clears
        self.credit_market.clear()

        # 5. Firms step
        firms.do("step")

        # 6. Labour market clears
        labor_state = self.labor_market.clear()

        # 7. Banks assess foreclosures
        foreclosures = self._process_foreclosures()

        # 8. Households step
        # First set transfer income for unemployed
        avg_wage = labor_state["average_wage"]
        unemployed = households.select(lambda household: not household.employed)
        if len(unemployed) > 0 and avg_wage > 0:
            benefit = self.government.pay_unemployment_benefit(
                avg_wage, len(unemployed)
            )
            per_hh = benefit / len(unemployed)
            unemployed.do(
                lambda household, transfer_income: setattr(
                    household, "transfer_income", transfer_income
                ),
                per_hh,
            )

        households.set("income_tax", self.government.income_tax)
        households.do("step")
        self._update_mortgages()

        # Reset transfer income after step
        households.do(lambda household: setattr(household, "transfer_income", 0.0))

        # 9. Households make buy/sell decisions
        mortgage_rate = self.banks[0].mortgage_rate if self.banks else 0.04
        housing = self.config.housing_market
        max_ltv = self.banks[0].max_ltv if self.banks else 0.0
        rents = [prop.rental_value for prop in self.properties]
        average_rent = sum(rents) / len(rents) if rents else 0.0
        expected_growth = self.housing_market.expected_growth
        properties_by_id = {prop.property_id: prop for prop in self.properties}
        for hh in self.households:
            hh.decide_buy_or_rent(
                average_price=self.housing_market.average_price,
                average_rent=average_rent,
                mortgage_rate=mortgage_rate,
                maintenance_cost=housing.maintenance_cost,
                expected_growth=expected_growth,
                max_ltv=max_ltv,
            )
            # Owners may decide to sell each quarter.
            # UK housing turnover ≈ 6 % of owner-occupied stock per year
            # (≈ 1.1 M transactions / 15 M owner-occupied homes).  At
            # quarterly frequency: 6 % / 4 = 1.5 % per quarter.  The
            # previous value of 4 %/quarter (≈ 16 % annual) was 2.5x too
            # high and caused a rapid listing build-up that crashed prices.
            if hh.tenure == "owner_occupier" and hh.property_id:
                sell_prob = 0.015
                if not hh.employed:
                    sell_prob = 0.04  # financial stress: ~16 % annual
                if float(self.rng.random()) < sell_prob:
                    hh.wants_to_sell = True
                    property_ = properties_by_id.get(hh.property_id)
                    if property_ and not property_.on_market:
                        property_.list_for_sale(housing.initial_markup)

        # 10. Housing market clears
        self.housing_market.set_period(self.current_period)
        housing_state = self.housing_market.clear()
        self.government.collect_transaction_tax(housing_state["transaction_costs"])

        # 11. Government spending
        last_sales = firms.select(lambda firm: not firm.bankrupt).get("turnover")
        self.government.gdp_estimate = sum(last_sales)
        self.government.calculate_spending()

        # 12. Goods market clears
        goods_state = self.goods_market.clear(rng=self.rng)
        gdp = goods_state["total_sales"]
        self.government.gdp_estimate = gdp

        # 13. Bank step
        banks.do("step")

        # 14. Tax collection
        paid_out = 0.0
        for firm in self.firms:
            if firm.profit > 0 and not firm.bankrupt:
                tax = self.government.collect_corporate_tax(firm.profit)
                paid_out += firm.pay_out_profit(tax)

        for hh in self.households:
            gross_income = hh.income + hh.housing_payment
            if gross_income > 0:
                hh.wealth -= self.government.collect_income_tax(gross_income)

        # The model does not say who owns firms, rented homes and banks, so every
        # household gets an equal part of their income, to spend next period.
        paid_out += sum(hh.rent_and_interest for hh in self.households)
        paid_out += self.credit_market.interest_paid
        paid_out -= sum(bank.retained for bank in self.banks)
        for hh in self.households:
            hh.dividends = paid_out / len(self.households)

        # 15. Government ends period
        self.government.end_period()
        self.government.step()

        # 16. Central bank observes
        self.central_bank.update_observations(
            inflation=goods_state["inflation"],
            output_gap=0.0,  # simplified: no potential GDP estimation yet
        )

        # Record
        bankruptcies = len(firms.select(lambda firm: firm.bankrupt))

        return PeriodRecord(
            period=self.current_period,
            gdp=gdp,
            inflation=goods_state["inflation"],
            unemployment_rate=labor_state["unemployment_rate"],
            average_wage=labor_state["average_wage"],
            policy_rate=self.central_bank.policy_rate,
            government_deficit=self.government.deficit,
            government_debt=self.government.debt,
            total_lending=self.credit_market.total_lending,
            firm_bankruptcies=bankruptcies,
            total_employment=labor_state["total_employed"],
            average_house_price=housing_state["average_price"],
            housing_transactions=housing_state["transactions"],
            housing_listings=housing_state["listings"],
            homeownership_rate=housing_state["homeownership_rate"],
            house_price_inflation=housing_state["house_price_inflation"],
            total_mortgage_lending=housing_state["total_mortgage_lending"],
            foreclosures=foreclosures,
        )


def simulate(
    config: ModelConfig | None = None,
    periods: int | None = None,
    seed: int | None = None,
    **rules: Unpack[EconomyRules],
) -> dict[str, np.ndarray]:
    """Run the economy and return each field of :class:`PeriodRecord` as an array.

    Without *periods* or a *seed*, those in the settings apply.
    """
    config = config or load_config()
    if seed is not None:
        config = replace(config, simulation=replace(config.simulation, seed=seed))
    simulation = Simulation(config, **rules)
    simulation.initialize_agents()
    return as_series(simulation.run(periods).records)
