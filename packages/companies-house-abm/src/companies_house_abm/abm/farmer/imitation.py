"""Business cycles from copying the neighbours (Asano, Kolb, Heitzig and Farmer, 2021).

Households earn wages and a return on their capital, and save a fixed share of
income. Now and then each one looks at the others and copies the savings rate of
whoever is consuming most. If they look often, they copy people who are consuming
too much, and the economy falls into poverty. If they look rarely, above a critical
interval, saving has time to pay off: the economy then settles near the best
possible average savings rate, split into rich savers and poor spenders, and output
moves in long irregular cycles without any outside shock.

Equation numbers refer to "Emergent inequality and business cycles in a simple
behavioral macroeconomic model", PNAS 118(27) (arXiv:1907.02155).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ImitationConfig:
    """Parameters; the defaults are the paper's main simulations.

    The paper does not state the initial savings rates, so they are drawn uniformly
    between 0 and 1. Copied rates are kept within 0 and 1.
    """

    n_households: int = 100
    interaction_time: float = 300.0  # tau, mean time between looking at others
    capital_share: float = 0.5  # alpha
    depreciation: float = 0.05  # delta, per time step
    copying_error: float = 0.01  # epsilon, uniform between plus and minus this
    link_probability: float = 1.0  # 1 is a complete network
    labour: float = 1.0  # total labour, split equally
    simultaneous: bool = False  # everyone looks at once, every interaction_time


@dataclass(frozen=True)
class ImitationResult:
    """Aggregate paths, with every household's final savings rate and capital."""

    output: np.ndarray
    consumption: np.ndarray
    capital: np.ndarray
    savings_rate: np.ndarray
    final_savings_rates: np.ndarray
    final_capital: np.ndarray


def predicted_savings_rate(interaction_time: float, depreciation: float) -> float:
    """Return the paper's approximation below the critical time (equation 4).

    It is derived for households that all look at each other at the same moment, and
    ``simultaneous=True`` reproduces it closely. With the paper's own random timing
    the simulated savings rate settles 5 to 9 percentage points lower.
    """
    decay = np.exp(-depreciation * interaction_time / 2)
    return float((1 - decay) / (2 - decay))


def simulate(
    config: ImitationConfig | None = None, steps: int = 50_000, seed: int = 0
) -> ImitationResult:
    """Simulate the model with unit time steps."""
    config = config or ImitationConfig()
    rng = np.random.default_rng(seed)
    n, alpha = config.n_households, config.capital_share
    complete = config.link_probability >= 1
    if not complete:
        upper = np.triu(rng.random((n, n)) < config.link_probability, k=1)
        neighbours = upper | upper.T

    capital = np.ones(n)
    savings = rng.random(n)
    paths = np.empty((4, steps))
    for t in range(steps):
        total = capital.sum()
        output = total**alpha * config.labour ** (1 - alpha)
        # Equation 1: capital and labour are paid their marginal products
        income = alpha * output / total * capital + (1 - alpha) * output / n
        consumption = (1 - savings) * income
        paths[:, t] = output, consumption.sum(), total, (savings @ income) / output
        # Equation 2
        capital = capital + savings * income - config.depreciation * capital
        # Equation 3: updates arrive at random, at rate 1/tau for each household
        if config.simultaneous:
            looking = np.full(n, (t + 1) % round(config.interaction_time) == 0)
        else:
            looking = rng.random(n) < 1 / config.interaction_time
        copied = savings.copy()
        for i in np.flatnonzero(looking):
            if complete:
                best = int(consumption.argmax())
            else:
                around = np.flatnonzero(neighbours[i])
                if not around.size:
                    continue
                best = int(around[consumption[around].argmax()])
            if consumption[best] > consumption[i]:
                error = rng.uniform(-config.copying_error, config.copying_error)
                savings[i] = min(max(copied[best] + error, 0.0), 1.0)
    return ImitationResult(*paths, savings, capital)
