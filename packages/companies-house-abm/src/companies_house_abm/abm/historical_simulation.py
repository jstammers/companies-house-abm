"""Historical simulation runner for the UK housing market ABM.

The :class:`HistoricalSimulation` runs the core :class:`Simulation` with the inputs
of a :class:`~companies_house_abm.abm.scenarios.HistoricalScenario`: Bank Rate,
mortgage rates, growth in pay, and the rules and taxes of the time.

Usage::

    from companies_house_abm.abm.historical_simulation import HistoricalSimulation
    from companies_house_abm.calibration import build_uk_2013_2024

    scenario = build_uk_2013_2024()
    hsim = HistoricalSimulation(scenario)
    result = hsim.run()
    print(f"Price correlation: {result.price_correlation():.3f}")
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Unpack

from companies_house_abm.abm.base import as_series
from companies_house_abm.abm.config import (
    ModelConfig,
    load_config,
)
from companies_house_abm.abm.model import PeriodRecord, Simulation
from companies_house_abm.abm.rules import HeldRate
from companies_house_abm.abm.timeline import Timeline

if TYPE_CHECKING:
    import numpy as np

    from companies_house_abm.abm.model import EconomyRules
    from companies_house_abm.abm.scenarios import HistoricalScenario


@dataclass
class HistoricalResult:
    """Simulation output paired with actual historical data for comparison.

    Attributes:
        scenario_name: Name of the scenario that was run.
        quarter_labels: Calendar quarter labels for each period.
        records: Per-period aggregate statistics from the simulation.
        actual_hpi: Actual UK house prices per quarter (from scenario).
        actual_transactions: Actual quarterly transactions (from scenario).
        bank_rate_input: Bank Rate path that was fed in.
        mortgage_rate_input: Mortgage rate path that was fed in.
    """

    scenario_name: str = ""
    quarter_labels: list[str] = field(default_factory=list)
    records: list[PeriodRecord] = field(default_factory=list)
    actual_hpi: list[float] = field(default_factory=list)
    actual_transactions: list[int] = field(default_factory=list)
    bank_rate_input: list[float] = field(default_factory=list)
    mortgage_rate_input: list[float] = field(default_factory=list)

    @property
    def simulated_prices(self) -> list[float]:
        """Simulated average house prices per period."""
        return [r.average_house_price for r in self.records]

    @property
    def simulated_transactions(self) -> list[int]:
        """Simulated housing transactions per period."""
        return [r.housing_transactions for r in self.records]

    def price_correlation(self) -> float:
        """Pearson correlation between simulated and actual house prices.

        Returns ``NaN`` if either series has zero variance or if the
        series lengths do not match.
        """
        sim = self.simulated_prices
        act = self.actual_hpi
        n = min(len(sim), len(act))
        if n < 2:
            return float("nan")
        sim, act = sim[:n], act[:n]
        return _pearson(sim, act)

    def price_rmse(self) -> float:
        """Root mean squared error between simulated and actual prices.

        Returns ``NaN`` if the series lengths do not match.
        """
        sim = self.simulated_prices
        act = self.actual_hpi
        n = min(len(sim), len(act))
        if n == 0:
            return float("nan")
        pairs = zip(sim[:n], act[:n], strict=True)
        mse = sum((s - a) ** 2 for s, a in pairs) / n
        return math.sqrt(mse)

    def price_rmse_pct(self) -> float:
        """RMSE as a percentage of the mean actual price.

        Returns ``NaN`` if the actual series is empty.
        """
        act = self.actual_hpi
        if not act:
            return float("nan")
        mean_act = sum(act) / len(act)
        if mean_act == 0:
            return float("nan")
        return self.price_rmse() / mean_act

    def directional_accuracy(self) -> float:
        """Fraction of quarters where simulated price direction matches actual.

        Direction is defined as the sign of the quarter-on-quarter change.
        Returns ``NaN`` if fewer than 2 periods are available.
        """
        sim = self.simulated_prices
        act = self.actual_hpi
        n = min(len(sim), len(act))
        if n < 2:
            return float("nan")
        correct = 0
        for i in range(1, n):
            sim_dir = sim[i] - sim[i - 1]
            act_dir = act[i] - act[i - 1]
            if (sim_dir >= 0) == (act_dir >= 0):
                correct += 1
        return correct / (n - 1)

    def summary(self) -> str:
        """Return a human-readable summary of the historical fit."""
        lines = [
            f"Historical Simulation: {self.scenario_name}",
            f"Periods: {len(self.records)}",
            f"Price correlation: {self.price_correlation():.3f}",
            f"Price RMSE: {self.price_rmse():,.0f}",
            f"Price RMSE (%): {self.price_rmse_pct():.1%}",
            f"Directional accuracy: {self.directional_accuracy():.1%}",
        ]
        if self.records:
            last = self.records[-1]
            lines.extend(
                [
                    f"Final simulated price: {last.average_house_price:,.0f}",
                    f"Homeownership rate: {last.homeownership_rate:.1%}",
                    f"Final policy rate: {last.policy_rate:.2%}",
                ]
            )
        return "\n".join(lines)


class HistoricalSimulation:
    """Run a simulation driven by historical exogenous data.

    This wrapper:

    1. Configures the :class:`Simulation` with initial conditions matching
       the scenario's start quarter.
    2. Gives it the Bank Rate, mortgage rates and pay growth of the time instead of
       those the model would work out.
    3. Gives it the taxes and lending rules of the time.

    Args:
        scenario: The historical scenario to run.
        base_config: Starting model configuration.  If ``None``, loads
            from the default YAML.
        **changed: Rules that replace those of the time, to see what would have
            happened with them.
    """

    def __init__(
        self,
        scenario: HistoricalScenario,
        base_config: ModelConfig | None = None,
        **changed: Unpack[EconomyRules],
    ) -> None:
        self.scenario = scenario
        config = self._calibrate_initial_conditions(base_config or load_config())
        bank_rate = [HeldRate(rate) for rate in scenario.bank_rate_path]
        rules: EconomyRules = {
            **scenario.rules(config),
            "rate_rule": Timeline(config.rate_rule).following(bank_rate),
            "mortgage_rate": Timeline(None).following(scenario.mortgage_rate_path),
            "pay_growth": Timeline(0.0).following(scenario.income_growth_path),
            **changed,
        }
        self._sim = Simulation(config, **rules)
        self._sim.initialize_agents()

    def _calibrate_initial_conditions(self, cfg: ModelConfig) -> ModelConfig:
        """Set initial config to match the scenario's start quarter."""
        scenario = self.scenario

        # Start from the house prices and the pay of the time
        props = replace(cfg.properties, average_price=scenario.initial_average_price)
        households = replace(
            cfg.households,
            income_mean=cfg.households.income_mean * scenario.initial_pay_level,
            income_std=cfg.households.income_std * scenario.initial_pay_level,
        )

        # Set initial mortgage spread to match the first-period mortgage rate.
        # At t=0, risk_premium ~ 0, so spread ~ mortgage_rate - bank_rate.
        initial_bank_rate = (
            scenario.bank_rate_path[0] if scenario.bank_rate_path else 0.005
        )
        initial_mortgage_rate = (
            scenario.mortgage_rate_path[0] if scenario.mortgage_rate_path else 0.034
        )
        implied_spread = max(initial_mortgage_rate - initial_bank_rate, 0.005)
        mortgage = replace(cfg.mortgage, mortgage_spread=implied_spread)

        return replace(
            cfg,
            properties=props,
            households=households,
            mortgage=mortgage,
        )

    def run(self) -> HistoricalResult:
        """Execute the full historical simulation.

        Returns:
            A :class:`HistoricalResult` with simulated and actual data.
        """
        scenario = self.scenario
        return HistoricalResult(
            scenario_name=scenario.name,
            quarter_labels=scenario.quarter_labels,
            records=self._sim.run(scenario.n_periods).records,
            actual_hpi=scenario.actual_hpi,
            actual_transactions=scenario.actual_transactions,
            bank_rate_input=scenario.bank_rate_path,
            mortgage_rate_input=scenario.mortgage_rate_path,
        )


def simulate(
    scenario: HistoricalScenario,
    config: ModelConfig | None = None,
    seed: int | None = None,
    **changed: Unpack[EconomyRules],
) -> dict[str, np.ndarray]:
    """Run the history and return each field of its records as an array.

    What is *changed* replaces the rules of the time. Without a *seed*, the one in the
    settings applies.
    """
    config = config or load_config()
    if seed is not None:
        config = replace(config, simulation=replace(config.simulation, seed=seed))
    return as_series(HistoricalSimulation(scenario, config, **changed).run().records)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pearson(x: list[float], y: list[float]) -> float:
    """Compute the Pearson correlation coefficient."""
    n = len(x)
    if n < 2:
        return float("nan")
    mx = sum(x) / n
    my = sum(y) / n
    cov = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y, strict=True))
    sx = math.sqrt(sum((xi - mx) ** 2 for xi in x))
    sy = math.sqrt(sum((yi - my) ** 2 for yi in y))
    if sx == 0 or sy == 0:
        return float("nan")
    return cov / (sx * sy)
