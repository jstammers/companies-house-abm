"""Configuration loading and validation for the ABM."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from companies_house_abm.abm.rules import (
    HeldRate,
    IncomeLimit,
    LoanLimit,
    RateRule,
    StressTest,
    Strictest,
    TaylorRule,
)

# The repository root. An installed wheel has no such folder, so load_config()
# then falls back to the dataclass defaults, which tests keep equal to the file.
_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[5] / "config"


@dataclass(frozen=True)
class SimulationConfig:
    """Top-level simulation settings."""

    periods: int = 400
    time_step: str = "quarter"
    seed: int = 42
    warm_up_periods: int = 40


#: Percentiles that describe a distribution in :class:`FirmProfile`.
PERCENTILES = (1, 10, 25, 50, 75, 90, 99, 99.9)


@dataclass(frozen=True)
class FirmProfile:
    """The firms of one sector, as measured from company accounts.

    Attributes:
        sector: Name of the sector.
        share: Share of all firms that are in the sector.
        employees: Employees per firm, at each of the :data:`PERCENTILES`.
        cash: Cash per employee (GBP), at each of the :data:`PERCENTILES`.
    """

    sector: str
    share: float = 1.0
    employees: tuple[float, ...] = (2, 2, 2, 4, 7, 16, 100, 700)
    cash: tuple[float, ...] = (1, 200, 1_500, 6_500, 20_000, 50_000, 300_000, 1e6)


@dataclass(frozen=True)
class FirmConfig:
    """Configuration for firm agents.

    ``profiles`` describes the firms that the model starts with. The measured ones are
    kept in ``config/model_parameters.yml`` only. Without any, firms are spread evenly
    over ``sectors``.
    """

    sample_size: int = 50_000
    sampling_strategy: str = "stratified"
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
    entry_rate: float = 0.02
    exit_threshold: float = -0.5
    profiles: tuple[FirmProfile, ...] = ()


@dataclass(frozen=True)
class FirmBehaviorConfig:
    """Behavioral parameters for firms."""

    price_markup: float = 0.15
    markup_adjustment_speed: float = 0.1
    inventory_target_ratio: float = 0.2
    capacity_utilization_target: float = 0.85
    investment_sensitivity: float = 2.0
    wage_adjustment_speed: float = 0.05
    # Bounded rationality: satisficing markup heuristic (Simon 1955)
    satisficing_aspiration_rate: float = 0.5
    satisficing_window: int = 4
    markup_noise_std: float = 0.0


@dataclass(frozen=True)
class HouseholdConfig:
    """Configuration for household agents."""

    count: int = 10_000
    income_distribution: str = "lognormal"
    income_mean: float = 35_000.0
    income_std: float = 15_000.0
    wealth_distribution: str = "pareto"
    wealth_shape: float = 1.5
    mpc_mean: float = 0.8
    mpc_std: float = 0.1


@dataclass(frozen=True)
class HouseholdBehaviorConfig:
    """Behavioral parameters for households."""

    job_search_intensity: float = 0.7
    reservation_wage_ratio: float = 0.9
    consumption_smoothing: float = 0.7
    # Bounded rationality: adaptive expectations (Dosi et al. 2010)
    expectation_adaptation_speed: float = 0.3


@dataclass(frozen=True)
class BankConfig:
    """Configuration for bank agents."""

    count: int = 10
    capital_requirement: float = 0.10
    reserve_requirement: float = 0.01
    risk_weight: float = 1.0


@dataclass(frozen=True)
class BankBehaviorConfig:
    """Behavioral parameters for banks."""

    base_interest_markup: float = 0.02
    risk_premium_sensitivity: float = 0.05
    lending_threshold: float = 0.3
    capital_buffer: float = 0.02
    running_costs: float = 0.54
    # Bounded rationality: noisy composite credit scoring (Gabaix 2014)
    credit_score_noise_std: float = 0.0


@dataclass(frozen=True)
class TaylorRuleConfig:
    """Taylor rule configuration for central bank."""

    active: bool = True
    inflation_target: float = 0.02
    inflation_coefficient: float = 1.5
    output_gap_coefficient: float = 0.5
    interest_rate_smoothing: float = 0.8
    lower_bound: float = 0.001
    upper_bound: float = 0.15


@dataclass(frozen=True)
class FiscalRuleConfig:
    """Fiscal rule configuration for government."""

    active: bool = True
    spending_gdp_ratio: float = 0.40
    tax_rate_corporate: float = 0.19
    tax_rate_income_base: float = 0.20
    tax_progressivity: float = 0.1
    deficit_target: float = 0.03
    deficit_adjustment_speed: float = 0.1


@dataclass(frozen=True)
class TransfersConfig:
    """Transfer payment configuration."""

    unemployment_benefit_ratio: float = 0.4
    pension_ratio: float = 0.3


@dataclass(frozen=True)
class GoodsMarketConfig:
    """Configuration for the goods market."""

    market_structure: str = "monopolistic_competition"
    price_adjustment_speed: float = 0.1
    quantity_adjustment_speed: float = 0.3
    search_intensity: float = 0.5


@dataclass(frozen=True)
class LaborMarketConfig:
    """Configuration for the labor market."""

    wage_stickiness: float = 0.8
    matching_efficiency: float = 0.6
    separation_rate: float = 0.025  # ≈ 10 % annual at quarterly frequency
    phillips_curve_slope: float = -0.5
    pay_growth: float = 0.005  # per quarter, in line with the inflation target


@dataclass(frozen=True)
class CreditMarketConfig:
    """Configuration for the credit market."""

    rationing: bool = True
    collateral_requirement: float = 0.5


#: One period of the simulation is a quarter; rents and mortgages are monthly
MONTHS_PER_PERIOD = 3
PERIODS_PER_YEAR = 4


@dataclass(frozen=True)
class PropertyConfig:
    """Configuration for the housing stock."""

    count: int = 12_000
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
    types: tuple[str, ...] = ("detached", "semi_detached", "terraced", "flat")
    type_shares: tuple[float, ...] = (0.16, 0.24, 0.28, 0.32)
    average_price: float = 285_000.0


@dataclass(frozen=True)
class HousingMarketConfig:
    """Configuration for the housing market mechanism.

    The housing market uses bilateral matching with aspiration-level pricing,
    following the Farmer/Geanakoplos approach (Farmer 2025).
    """

    search_intensity: int = 10
    initial_markup: float = 0.05
    price_reduction_rate: float = 0.10
    max_months_listed: int = 6
    backward_expectation_weight: float = 0.65
    expectation_lookback: int = 12
    transaction_cost: float = 0.05
    maintenance_cost: float = 0.01
    rental_yield: float = 0.045
    # Share of the households that want to buy who look for a home in a period
    search_share: float = 0.05
    # Price that buyers have in mind, in years of household income, and the spread
    # (standard deviation of its logarithm) between buyers: Baptista et al. (2016)
    desired_price_to_income: float = 4.5
    desired_price_spread: float = 0.5


@dataclass(frozen=True)
class MortgageConfig:
    """Configuration for mortgage lending (FPC macroprudential toolkit)."""

    max_ltv: float = 0.90
    max_dti: float = 4.5
    stress_test_buffer: float = 0.03
    default_term_months: int = 300
    fixed_rate_share: float = 0.75
    fixed_rate_period: int = 24
    mortgage_risk_weight: float = 0.35
    foreclosure_threshold: int = 3
    mortgage_spread: float = 0.015
    # Mortgages at the start: share of owners who have one, and its size when new
    initial_holders: float = 0.46
    initial_loan_to_income: float = 3.3


@dataclass(frozen=True)
class RiskyAssetConfig:
    """Configuration for the financial-crash module's asset universe."""

    count: int = 8
    classes: tuple[str, ...] = ("equity", "gilt", "corporate_bond")
    fundamental_drift: float = 0.0002  # per day
    fundamental_vol: float = 0.01  # per day
    common_factor_share: float = 0.5
    initial_price: float = 100.0
    initial_daily_volume: float = 20_000.0
    volatility_ewma_lambda: float = 0.94
    # Floor under which realised volatility cannot decay: price impact (M4)
    # scales with it, so zero volatility would mean infinite market depth.
    volatility_floor: float = 0.001


@dataclass(frozen=True)
class InvestorConfig:
    """Configuration for leveraged-investor agents (financial-crash module)."""

    count: int = 200
    target_leverage_mean: float = 3.0
    target_leverage_std: float = 1.0
    portfolio_overlap: float = 0.6
    basket_size: int = 4
    rebalancing_speed: float = 0.25
    mispricing_sensitivity: float = 5.0


@dataclass(frozen=True)
class MarginConfig:
    """Margin/haircut configuration for the financial-crash module."""

    haircut_min: float = 0.05
    haircut_max: float = 0.50
    # 99% one-tailed VaR over a 10-day close-out: 2.33 * sqrt(10)
    var_multiplier: float = 7.4
    max_liquidation_rate: float = 0.25  # of position per day
    margin_call_multiple: float = 1.15  # slack above target before a call
    procyclical_haircuts: bool = True


@dataclass(frozen=True)
class MarketLiquidityConfig:
    """Market-depth/liquidity-supply configuration for the financial-crash module."""

    impact_coefficient: float = 0.75  # Y in the square-root law
    # Share of impact that only slow-moving capital reverses (Duffie 2010);
    # the rest recovers at ``resiliency``.
    persistent_impact_share: float = 0.7
    resiliency: float = 0.20  # fast flow digested per day
    slow_resiliency: float = 0.02  # slow flow digested per day
    dealer_count: int = 5
    dealer_capital_per_dealer: float = 5_000_000.0
    dealer_inventory_limit_ratio: float = 0.02  # of ADV
    slow_capital_replenishment: float = 0.05
    cascade_iterations: int = 5


@dataclass(frozen=True)
class FinancialMarketConfig:
    """Top-level configuration for the standalone financial-crash module.

    See ``docs/financial-market-crash.md`` for the design.  This module runs
    on a daily clock, independent of the quarterly real-economy ``Simulation``
    (Phase 1 of the roadmap: standalone before coupling).
    """

    days: int = 1000
    seed: int = 42
    assets: RiskyAssetConfig = field(default_factory=RiskyAssetConfig)
    investors: InvestorConfig = field(default_factory=InvestorConfig)
    margin: MarginConfig = field(default_factory=MarginConfig)
    liquidity: MarketLiquidityConfig = field(default_factory=MarketLiquidityConfig)


@dataclass(frozen=True)
class ModelConfig:
    """Complete model configuration."""

    simulation: SimulationConfig = field(default_factory=SimulationConfig)
    firms: FirmConfig = field(default_factory=FirmConfig)
    firm_behavior: FirmBehaviorConfig = field(default_factory=FirmBehaviorConfig)
    households: HouseholdConfig = field(default_factory=HouseholdConfig)
    household_behavior: HouseholdBehaviorConfig = field(
        default_factory=HouseholdBehaviorConfig
    )
    banks: BankConfig = field(default_factory=BankConfig)
    bank_behavior: BankBehaviorConfig = field(default_factory=BankBehaviorConfig)
    taylor_rule: TaylorRuleConfig = field(default_factory=TaylorRuleConfig)
    fiscal_rule: FiscalRuleConfig = field(default_factory=FiscalRuleConfig)
    transfers: TransfersConfig = field(default_factory=TransfersConfig)
    goods_market: GoodsMarketConfig = field(default_factory=GoodsMarketConfig)
    labor_market: LaborMarketConfig = field(default_factory=LaborMarketConfig)
    credit_market: CreditMarketConfig = field(default_factory=CreditMarketConfig)
    properties: PropertyConfig = field(default_factory=PropertyConfig)
    housing_market: HousingMarketConfig = field(default_factory=HousingMarketConfig)
    mortgage: MortgageConfig = field(default_factory=MortgageConfig)
    financial_market: FinancialMarketConfig = field(
        default_factory=FinancialMarketConfig
    )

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


def _extract(raw: dict[str, Any], section: str, *keys: str) -> dict[str, Any]:
    """Walk a nested dict using *keys* and return the sub-dict, or ``{}``."""
    node = raw.get(section, {})
    for k in keys:
        node = node.get(k, {}) if isinstance(node, dict) else {}
    return node if isinstance(node, dict) else {}


def load_config(path: Path | None = None) -> ModelConfig:
    """Load model configuration from a YAML file.

    Args:
        path: Path to a YAML config file.  When *None* the repository's
              ``config/model_parameters.yml`` is used.

    Returns:
        A fully-populated :class:`ModelConfig` instance.
    """
    if path is None:
        path = _DEFAULT_CONFIG_PATH / "model_parameters.yml"

    raw: dict[str, Any] = {}
    if path.exists():
        with path.open() as fh:
            loaded = yaml.safe_load(fh)
            if isinstance(loaded, dict):
                raw = loaded

    agents = raw.get("agents", {})
    behavior = raw.get("behavior", {})
    markets = raw.get("markets", {})
    policy = raw.get("policy", {})

    sim_raw = raw.get("simulation", {})
    firms_raw = agents.get("firms", {})
    hh_raw = agents.get("households", {})
    banks_raw = agents.get("banks", {})

    # Sectors arrive as a list; convert to tuple for the frozen dataclass
    firms_raw_d: dict[str, Any] = dict(firms_raw)
    if "sectors" in firms_raw_d and isinstance(firms_raw_d["sectors"], list):
        firms_raw_d["sectors"] = tuple(firms_raw_d["sectors"])
    firms_raw_d.pop("size_classes", None)
    firms_raw_d["profiles"] = tuple(
        FirmProfile(
            **{k: tuple(v) if isinstance(v, list) else v for k, v in profile.items()}
        )
        for profile in firms_raw_d.get("profiles", ())
    )

    # Housing: properties, housing market, and mortgage config
    properties_raw_d: dict[str, Any] = dict(agents.get("properties", {}))
    if "regions" in properties_raw_d and isinstance(properties_raw_d["regions"], list):
        properties_raw_d["regions"] = tuple(properties_raw_d["regions"])
    if "types" in properties_raw_d and isinstance(properties_raw_d["types"], list):
        properties_raw_d["types"] = tuple(properties_raw_d["types"])
    if "type_shares" in properties_raw_d and isinstance(
        properties_raw_d["type_shares"], list
    ):
        properties_raw_d["type_shares"] = tuple(properties_raw_d["type_shares"])

    mortgage_raw = _extract(behavior, "banks", "mortgage")

    # Financial-crash module: standalone `financial:` top-level block
    financial_raw = raw.get("financial", {})
    assets_raw: dict[str, Any] = dict(financial_raw.get("assets", {}))
    if "classes" in assets_raw and isinstance(assets_raw["classes"], list):
        assets_raw["classes"] = tuple(assets_raw["classes"])
    financial_market = FinancialMarketConfig(
        days=financial_raw.get("days", FinancialMarketConfig().days),
        seed=financial_raw.get("seed", FinancialMarketConfig().seed),
        assets=RiskyAssetConfig(**assets_raw),
        investors=InvestorConfig(**financial_raw.get("investors", {})),
        margin=MarginConfig(**financial_raw.get("margin", {})),
        liquidity=MarketLiquidityConfig(**financial_raw.get("liquidity", {})),
    )

    return ModelConfig(
        simulation=SimulationConfig(**sim_raw),
        firms=FirmConfig(**firms_raw_d),
        firm_behavior=FirmBehaviorConfig(**behavior.get("firms", {})),
        households=HouseholdConfig(**hh_raw),
        household_behavior=HouseholdBehaviorConfig(**behavior.get("households", {})),
        banks=BankConfig(**banks_raw),
        bank_behavior=BankBehaviorConfig(
            **{k: v for k, v in behavior.get("banks", {}).items() if k != "mortgage"}
        ),
        taylor_rule=TaylorRuleConfig(**_extract(policy, "central_bank", "taylor_rule")),
        fiscal_rule=FiscalRuleConfig(**_extract(policy, "government", "fiscal_rule")),
        transfers=TransfersConfig(**_extract(policy, "government", "transfers")),
        goods_market=GoodsMarketConfig(**markets.get("goods", {})),
        labor_market=LaborMarketConfig(**markets.get("labor", {})),
        credit_market=CreditMarketConfig(**markets.get("credit", {})),
        properties=PropertyConfig(**properties_raw_d),
        housing_market=HousingMarketConfig(**markets.get("housing", {})),
        mortgage=MortgageConfig(**mortgage_raw),
        financial_market=financial_market,
    )


#: Where :func:`load_config` looks for each :class:`ModelConfig` section.
_YAML_PATHS: dict[str, tuple[str, ...]] = {
    "simulation": ("simulation",),
    "firms": ("agents", "firms"),
    "households": ("agents", "households"),
    "banks": ("agents", "banks"),
    "properties": ("agents", "properties"),
    "firm_behavior": ("behavior", "firms"),
    "household_behavior": ("behavior", "households"),
    "bank_behavior": ("behavior", "banks"),
    "mortgage": ("behavior", "banks", "mortgage"),
    "goods_market": ("markets", "goods"),
    "labor_market": ("markets", "labor"),
    "credit_market": ("markets", "credit"),
    "housing_market": ("markets", "housing"),
    "taylor_rule": ("policy", "central_bank", "taylor_rule"),
    "fiscal_rule": ("policy", "government", "fiscal_rule"),
    "transfers": ("policy", "government", "transfers"),
    "financial_market": ("financial",),
}


def config_to_dict(config: ModelConfig) -> dict[str, Any]:
    """Convert a :class:`ModelConfig` to the YAML layout :func:`load_config` reads.

    Nested config dataclasses become nested dicts and tuples become lists, so
    saving a config and loading it again gives back the same config.
    """

    def _convert(obj: object) -> Any:
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            return {
                f.name: _convert(getattr(obj, f.name)) for f in dataclasses.fields(obj)
            }
        if isinstance(obj, tuple):
            return [_convert(item) for item in obj]
        return obj

    result: dict[str, Any] = {}
    for f in dataclasses.fields(config):
        node = result
        for key in _YAML_PATHS[f.name]:
            node = node.setdefault(key, {})
        node.update(_convert(getattr(config, f.name)))
    return result


def save_config(config: ModelConfig, path: Path) -> None:
    """Write a :class:`ModelConfig` to *path* as a YAML file."""
    path.write_text(
        yaml.dump(
            config_to_dict(config),
            default_flow_style=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
