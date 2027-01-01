"""The settings of the models: what each one is called, means and usually holds.

A file with settings, like ``config/model_parameters.yml``, has the same names as
:class:`ModelConfig` and only needs the ones that differ from the usual values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ConfigDict, TypeAdapter

from companies_house_abm.abm.rules import (
    HeldRate,
    IncomeLimit,
    LoanLimit,
    RateRule,
    StressTest,
    Strictest,
    TaylorRule,
)

#: Settings of the repository. An installed package does not have this file, and uses
#: the usual values only.
DEFAULT_CONFIG_PATH = (
    Path(__file__).resolve().parents[5] / "config" / "model_parameters.yml"
)

#: One period of the simulation is a quarter; rents and mortgages are monthly
MONTHS_PER_PERIOD = 3
PERIODS_PER_YEAR = 4

#: Percentiles that describe a distribution in :class:`FirmProfile`.
PERCENTILES = (1, 10, 25, 50, 75, 90, 99, 99.9)


@dataclass(frozen=True)
class SimulationConfig:
    """How long to run, and with which random numbers."""

    periods: int = 400
    """Number of quarters."""
    seed: int = 42
    """Seed of the random numbers. The same seed gives the same results."""


@dataclass(frozen=True)
class FirmProfile:
    """The firms of one sector, as measured from company accounts."""

    sector: str
    """Name of the sector."""
    share: float = 1.0
    """Share of all firms that are in the sector."""
    employees: tuple[float, ...] = (2, 2, 2, 4, 7, 16, 100, 700)
    """Employees per firm, at each of the :data:`PERCENTILES`."""
    cash: tuple[float, ...] = (1, 200, 1_500, 6_500, 20_000, 50_000, 300_000, 1e6)
    """Cash per employee (GBP), at each of the :data:`PERCENTILES`."""


@dataclass(frozen=True)
class FirmConfig:
    """The firms that the model starts with."""

    sample_size: int = 1_000
    """Number of firms."""
    sectors: tuple[str, ...] = (
        "agriculture",
        "manufacturing",
        "construction",
        "wholesale_retail",
        "transport",
        "hospitality",
        "information_communication",
        "financial",
        "professional_services",
        "public_admin",
        "education",
        "health",
        "other_services",
    )
    """Names of the sectors. Firms are spread evenly over them if there are no
    ``profiles``."""
    exit_threshold: float = -0.85
    """A firm fails when its equity, as a share of its capital, falls below this."""
    profiles: tuple[FirmProfile, ...] = ()
    """The firms of each sector, as measured from company accounts. These are only in
    ``config/model_parameters.yml``."""


@dataclass(frozen=True)
class FirmBehaviorConfig:
    """How firms set prices and plan production."""

    price_markup: float = 0.15
    """Usual price on top of the wages in a product, as a share of them."""
    markup_adjustment_speed: float = 0.1
    """How strongly the markup responds to demand that a firm cannot meet."""
    inventory_target_ratio: float = 0.2
    """Stock that firms aim for, as a share of the sales that they expect."""
    capacity_utilization_target: float = 0.85
    """The most that a firm makes in a quarter, as a share of its capital."""
    satisficing_aspiration_rate: float = 0.5
    """Profit as a share of sales with which a firm is satisfied. It then changes its
    markup much less (Simon 1955)."""
    satisficing_window: int = 4
    """Quarters over which a firm looks at its profit."""
    markup_noise_std: float = 0.0
    """Random part of changes in the markup (standard deviation)."""


@dataclass(frozen=True)
class HouseholdConfig:
    """The households that the model starts with."""

    count: int = 5_000
    """Number of households."""
    income_mean: float = 35_000.0
    """Mean income per year (GBP)."""
    income_std: float = 15_000.0
    """Standard deviation of income per year (GBP)."""
    wealth_shape: float = 1.5
    """Shape of the Pareto distribution of savings. Lower means more unequal."""
    mpc_mean: float = 0.8
    """Mean share of their income that households spend."""
    mpc_std: float = 0.1
    """Standard deviation of that share between households."""


@dataclass(frozen=True)
class HouseholdBehaviorConfig:
    """How households look for work and spend."""

    job_search_intensity: float = 0.7
    """Share of the unemployed who look for work in a quarter."""
    consumption_smoothing: float = 0.7
    """How much households hold on to their savings. They spend ``1 - this`` times 4% of
    them in a quarter."""
    expectation_adaptation_speed: float = 0.3
    """Weight of the latest income in the income that a household expects (Dosi et al.
    2010)."""


@dataclass(frozen=True)
class BankConfig:
    """The banks, and the rules that they must follow."""

    count: int = 10
    """Number of banks."""
    capital_requirement: float = 0.10
    """Least capital of a bank, as a share of its risk-weighted loans (Basel III). With
    less, a bank cannot lend."""
    reserve_requirement: float = 0.01
    """Reserves of a bank at the start, as a share of its deposits."""
    risk_weight: float = 1.0
    """Weight of loans to firms in the risk-weighted loans."""


@dataclass(frozen=True)
class BankBehaviorConfig:
    """How banks set rates and decide on loans to firms."""

    base_interest_markup: float = 0.02
    """Rate on loans to firms on top of the policy rate."""
    risk_premium_sensitivity: float = 0.05
    """Rise in a bank's rates per unit of its loans that are not being paid."""
    lending_threshold: float = 0.3
    """Least sales of a firm, as a multiple of the interest on all of its debt."""
    capital_buffer: float = 0.02
    """Capital that banks aim for on top of the requirement."""
    running_costs: float = 0.54
    """Share of the interest margin that running a bank costs (UK banks, 2023-24)."""
    credit_score_noise_std: float = 0.0
    """Random part of a firm's credit score (standard deviation, Gabaix 2014). With 0,
    banks use fixed limits."""


@dataclass(frozen=True)
class TaylorRuleConfig:
    """How the central bank sets its rate."""

    active: bool = True
    """Whether the rate follows the rule. If not, it stays at ``inflation_target``."""
    inflation_target: float = 0.02
    """Inflation per year that the bank aims for."""
    inflation_coefficient: float = 1.5
    """Rise in the rate per unit of inflation above the target."""
    output_gap_coefficient: float = 0.5
    """Rise in the rate per unit of output above its normal level. The whole economy
    does not measure this gap yet, so there it has no effect."""
    interest_rate_smoothing: float = 0.8
    """Weight of the last rate in the next one."""
    lower_bound: float = 0.001
    """Lowest rate."""
    upper_bound: float = 0.15
    """Highest rate."""


@dataclass(frozen=True)
class FiscalRuleConfig:
    """What the government takes in and spends."""

    active: bool = True
    """Whether spending responds to the deficit."""
    spending_gdp_ratio: float = 0.40
    """Planned spending as a share of GDP."""
    tax_rate_corporate: float = 0.19
    """Tax on the profits of firms."""
    tax_rate_income_base: float = 0.20
    """Tax on the income of households."""
    deficit_target: float = 0.03
    """Deficit that the government aims for, as a share of GDP."""
    deficit_adjustment_speed: float = 0.1
    """How strongly spending responds to a deficit above the target."""


@dataclass(frozen=True)
class TransfersConfig:
    """What the government pays to people."""

    unemployment_benefit_ratio: float = 0.4
    """Unemployment benefit as a share of the average wage."""


@dataclass(frozen=True)
class LaborMarketConfig:
    """How people find and lose jobs."""

    wage_stickiness: float = 0.8
    """Weight of the average wage in the pay of a new worker. The rest is what the firm
    pays already."""
    matching_efficiency: float = 0.6
    """Share of the people looking for work who can find a vacancy in a quarter."""
    separation_rate: float = 0.025
    """Share of workers who lose their job in a quarter, whatever their firm does."""
    pay_growth: float = 0.005
    """Rise in all pay and rents per quarter. Four of them are the inflation target."""


@dataclass(frozen=True)
class CreditMarketConfig:
    """How firms get loans."""

    rationing: bool = True
    """Whether banks can refuse a loan."""
    collateral_requirement: float = 0.5
    """Least equity of a firm as a share of its debt. When a firm fails, its
    bank gets back this share of the loan."""


@dataclass(frozen=True)
class PropertyConfig:
    """The homes."""

    count: int = 12_000
    """Number of homes. The model never has more of them than households."""
    regions: tuple[str, ...] = (
        "london",
        "south_east",
        "east",
        "south_west",
        "west_midlands",
        "east_midlands",
        "north_west",
        "north_east",
        "yorkshire",
        "scotland",
        "wales",
    )
    """Names of the regions."""
    types: tuple[str, ...] = ("detached", "semi_detached", "terraced", "flat")
    """Names of the types of homes."""
    type_shares: tuple[float, ...] = (0.16, 0.24, 0.28, 0.32)
    """Share of each type."""
    average_price: float = 285_000.0
    """Average price at the start (GBP, 2024)."""


@dataclass(frozen=True)
class HousingMarketConfig:
    """How homes are sold: sellers ask a price, and lower it if nobody buys.

    The market follows Farmer and Geanakoplos (Farmer 2025).
    """

    search_intensity: int = 10
    """Homes that a buyer visits in a quarter."""
    initial_markup: float = 0.05
    """Price that sellers ask at first, on top of the value of the home."""
    price_reduction_rate: float = 0.10
    """Cut in the price asked for each quarter without a sale."""
    max_months_listed: int = 6
    """Months after which an owner gives up."""
    backward_expectation_weight: float = 0.65
    """Weight of the past growth in prices in what people expect. The rest is the
    long-run growth."""
    expectation_lookback: int = 12
    """Quarters of past prices that they look at."""
    transaction_cost: float = 0.05
    """What buyers pay to the government, as a share of the price."""
    maintenance_cost: float = 0.01
    """Cost of maintenance per year, as a share of the value."""
    rental_yield: float = 0.045
    """Rent per year, as a share of the value."""
    search_share: float = 0.05
    """Share of the households that want to buy who look for a home in a quarter."""
    desired_price_to_income: float = 4.5
    """Price that buyers have in mind, in years of household income (Baptista et al.
    2016)."""
    desired_price_spread: float = 0.5
    """Spread of that price between buyers (standard deviation of its logarithm)."""


@dataclass(frozen=True)
class MortgageConfig:
    """Mortgages, and the limits on them."""

    max_ltv: float = 0.90
    """Largest mortgage as a share of the value of the home."""
    max_dti: float = 4.5
    """Largest mortgage as a multiple of income per year."""
    stress_test_buffer: float = 0.03
    """Rise in the rate that borrowers must be able to afford."""
    default_term_months: int = 300
    """Length of a mortgage in months."""
    fixed_rate_share: float = 0.75
    """Share of new mortgages with a fixed rate."""
    fixed_rate_period: int = 24
    """Months until a fixed rate changes to the current one."""
    mortgage_risk_weight: float = 0.35
    """Weight of mortgages in the risk-weighted loans of a bank (Basel III)."""
    foreclosure_threshold: int = 3
    """Months of missed payments after which the bank takes the home."""
    mortgage_spread: float = 0.015
    """Mortgage rate on top of the policy rate."""
    initial_holders: float = 0.46
    """Share of owners with a mortgage at the start (English Housing Survey 2023-24)."""
    initial_loan_to_income: float = 3.3
    """Size of those mortgages when they were new, in years of income (ONS, 2024)."""


@dataclass(frozen=True)
class RiskyAssetConfig:
    """The assets of the market crash model."""

    count: int = 8
    """Number of assets."""
    classes: tuple[str, ...] = ("equity", "gilt", "corporate_bond")
    """Names of the classes of assets, which take turns."""
    fundamental_drift: float = 0.0002
    """Growth of the fundamental value per day."""
    fundamental_vol: float = 0.01
    """Volatility of the fundamental value per day."""
    common_factor_share: float = 0.5
    """Share of that volatility that all assets have in common."""
    initial_price: float = 100.0
    """Price at the start."""
    initial_daily_volume: float = 20_000.0
    """Trade per day at the start."""
    volatility_ewma_lambda: float = 0.94
    """Weight of the past in the volatility that lenders see."""
    volatility_floor: float = 0.001
    """Lowest volatility. The effect of trades on prices scales with it, so without
    volatility the market could absorb any trade."""


@dataclass(frozen=True)
class InvestorConfig:
    """The investors of the market crash model, who borrow to buy."""

    count: int = 200
    """Number of investors."""
    target_leverage_mean: float = 3.0
    """Mean leverage that investors aim for."""
    target_leverage_std: float = 1.0
    """Standard deviation of that leverage between investors."""
    portfolio_overlap: float = 0.6
    """Share of each portfolio that comes from assets that all investors hold."""
    basket_size: int = 4
    """Number of assets in a portfolio."""
    rebalancing_speed: float = 0.25
    """Share of the way to their target that investors trade in a day."""
    mispricing_sensitivity: float = 5.0
    """How strongly investors buy when a price is below its fundamental value."""


@dataclass(frozen=True)
class MarginConfig:
    """What lenders ask of investors in the market crash model."""

    haircut_min: float = 0.05
    """Smallest haircut."""
    haircut_max: float = 0.50
    """Largest haircut."""
    var_multiplier: float = 7.4
    """Haircut per unit of daily volatility. The usual value covers 99% of losses in the
    ten days that it takes to sell: 2.33 times the square root of 10."""
    max_liquidation_rate: float = 0.25
    """Largest share of a position that an investor trades in a day."""
    margin_call_multiple: float = 1.15
    """Leverage at which lenders make a margin call, as a multiple of its target."""
    procyclical_haircuts: bool = True
    """Whether haircuts rise with volatility. If not, they stay at ``haircut_min``."""


@dataclass(frozen=True)
class MarketLiquidityConfig:
    """How well the market of the crash model absorbs trades."""

    impact_coefficient: float = 0.75
    """Strength of the effect of a trade on the price (the Y in the square-root law)."""
    persistent_impact_share: float = 0.7
    """Share of that effect that only slow capital reverses (Duffie 2010). The rest
    recovers at ``resiliency``."""
    resiliency: float = 0.20
    """Share of fast trade that the market absorbs in a day."""
    slow_resiliency: float = 0.02
    """Share of slow trade that the market absorbs in a day."""
    dealer_count: int = 5
    """Number of dealers."""
    dealer_capital_per_dealer: float = 5_000_000.0
    """Capital of each dealer."""
    dealer_inventory_limit_ratio: float = 0.02
    """Largest stock of dealers, as a share of the trade in a day."""
    slow_capital_replenishment: float = 0.05
    """Share of lost dealer capital that comes back in a day."""
    cascade_iterations: int = 5
    """Rounds of forced sales in a day."""


@dataclass(frozen=True)
class FinancialMarketConfig:
    """The market crash model, which runs in days and on its own.

    See ``docs/financial-market-crash.md``.
    """

    days: int = 1000
    """Number of trading days."""
    seed: int = 42
    """Seed of the random numbers."""
    assets: RiskyAssetConfig = field(default_factory=RiskyAssetConfig)
    """The assets."""
    investors: InvestorConfig = field(default_factory=InvestorConfig)
    """The investors."""
    margin: MarginConfig = field(default_factory=MarginConfig)
    """What lenders ask of investors."""
    liquidity: MarketLiquidityConfig = field(default_factory=MarketLiquidityConfig)
    """How well the market absorbs trades."""


@dataclass(frozen=True)
class ModelConfig:
    """All settings."""

    # A name that is not a setting is a mistake, here and in the classes above
    __pydantic_config__ = ConfigDict(extra="forbid")

    simulation: SimulationConfig = field(default_factory=SimulationConfig)
    """How long to run, and with which random numbers."""
    firms: FirmConfig = field(default_factory=FirmConfig)
    """The firms at the start."""
    firm_behavior: FirmBehaviorConfig = field(default_factory=FirmBehaviorConfig)
    """How firms set prices and plan production."""
    households: HouseholdConfig = field(default_factory=HouseholdConfig)
    """The households at the start."""
    household_behavior: HouseholdBehaviorConfig = field(
        default_factory=HouseholdBehaviorConfig
    )
    """How households look for work and spend."""
    banks: BankConfig = field(default_factory=BankConfig)
    """The banks, and the rules that they must follow."""
    bank_behavior: BankBehaviorConfig = field(default_factory=BankBehaviorConfig)
    """How banks set rates and decide on loans to firms."""
    taylor_rule: TaylorRuleConfig = field(default_factory=TaylorRuleConfig)
    """How the central bank sets its rate."""
    fiscal_rule: FiscalRuleConfig = field(default_factory=FiscalRuleConfig)
    """What the government takes in and spends."""
    transfers: TransfersConfig = field(default_factory=TransfersConfig)
    """What the government pays to people."""
    labor_market: LaborMarketConfig = field(default_factory=LaborMarketConfig)
    """How people find and lose jobs."""
    credit_market: CreditMarketConfig = field(default_factory=CreditMarketConfig)
    """How firms get loans."""
    properties: PropertyConfig = field(default_factory=PropertyConfig)
    """The homes."""
    housing_market: HousingMarketConfig = field(default_factory=HousingMarketConfig)
    """How homes are sold."""
    mortgage: MortgageConfig = field(default_factory=MortgageConfig)
    """Mortgages, and the limits on them."""
    financial_market: FinancialMarketConfig = field(
        default_factory=FinancialMarketConfig
    )
    """The market crash model, which runs on its own."""

    @property
    def rate_rule(self) -> RateRule:
        """How the central bank sets its rate."""
        taylor = self.taylor_rule
        if not taylor.active:
            return HeldRate(taylor.inflation_target)
        return TaylorRule(
            target=taylor.inflation_target,
            on_inflation=taylor.inflation_coefficient,
            on_slack=taylor.output_gap_coefficient,
            smoothing=taylor.interest_rate_smoothing,
            floor=taylor.lower_bound,
            ceiling=taylor.upper_bound,
        )

    @property
    def loan_limit(self) -> LoanLimit:
        """How much people can borrow to buy a home."""
        mortgage = self.mortgage
        test = StressTest(
            margin=mortgage.stress_test_buffer, months=mortgage.default_term_months
        )
        return Strictest((IncomeLimit(mortgage.max_dti), test))


#: Reads and writes settings as plain values
_PLAIN = TypeAdapter(ModelConfig)


def load_config(path: Path | None = None) -> ModelConfig:
    """Read the settings from a file. Those that are not in it have their usual values.

    Args:
        path: A YAML file. By default, :data:`DEFAULT_CONFIG_PATH` if it exists.

    Raises:
        FileNotFoundError: There is no file at *path*.
        pydantic.ValidationError: The file has a name that is not a setting, or a value
            of the wrong type.
    """
    if path is None:
        if not DEFAULT_CONFIG_PATH.exists():
            return ModelConfig()
        path = DEFAULT_CONFIG_PATH
    values = yaml.safe_load(path.read_text(encoding="utf-8"))
    return _PLAIN.validate_python(values or {})


def save_config(config: ModelConfig, path: Path) -> None:
    """Write all settings to a YAML file, for :func:`load_config` to read."""
    values = _PLAIN.dump_python(config, mode="json")
    path.write_text(
        yaml.safe_dump(values, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
