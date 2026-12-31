"""Measure the same business-cycle facts in UK data and in a simulation.

Both sides are dictionaries of quarterly series with the same names, such as
``gdp_real`` and ``unemployment``, so that one function measures them and any
difference comes from the economy and not from the arithmetic. Rates and shares
are fractions.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    Series = Mapping[str, np.ndarray]


def growth(level: np.ndarray, quarters: int = 1) -> np.ndarray:
    """Return growth over *quarters*, aligned to the end of the period."""
    result = np.full(len(level), np.nan)
    result[quarters:] = level[quarters:] / level[:-quarters] - 1
    return result


def _correlation(a: np.ndarray, b: np.ndarray) -> float:
    valid = np.isfinite(a) & np.isfinite(b)
    if valid.sum() < 6 or a[valid].std() == 0 or b[valid].std() == 0:
        return float("nan")
    return float(np.corrcoef(a[valid], b[valid])[0, 1])


def _persistence(x: np.ndarray) -> float:
    return _correlation(x[1:], x[:-1])


def _change(x: np.ndarray, quarters: int) -> np.ndarray:
    result = np.full(len(x), np.nan)
    result[quarters:] = x[quarters:] - x[:-quarters]
    return result


#: Name -> (description, how to measure it).
FACTS: dict[str, tuple[str, Callable[[Series], float]]] = {
    "growth_mean": (
        "GDP growth per quarter, average",
        lambda s: float(np.nanmean(growth(s["gdp_real"]))),
    ),
    "growth_sd": (
        "GDP growth per quarter, volatility",
        lambda s: float(np.nanstd(growth(s["gdp_real"]))),
    ),
    "growth_persistence": (
        "Annual GDP growth, persistence",
        lambda s: _persistence(growth(s["gdp_real"], 4)),
    ),
    "consumption_sd": (
        "Consumption growth over a year, volatility",
        lambda s: float(np.nanstd(growth(s["consumption_real"], 4))),
    ),
    "investment_sd": (
        "Investment growth over a year, volatility",
        lambda s: float(np.nanstd(growth(s["investment_real"], 4))),
    ),
    "consumption_comovement": (
        "Consumption moves with GDP (correlation)",
        lambda s: _correlation(
            growth(s["consumption_real"], 4), growth(s["gdp_real"], 4)
        ),
    ),
    "investment_comovement": (
        "Investment moves with GDP (correlation)",
        lambda s: _correlation(
            growth(s["investment_real"], 4), growth(s["gdp_real"], 4)
        ),
    ),
    "inflation_mean": (
        "Inflation, average",
        lambda s: float(np.nanmean(s["inflation"])),
    ),
    "inflation_sd": (
        "Inflation, volatility",
        lambda s: float(np.nanstd(s["inflation"])),
    ),
    "inflation_persistence": (
        "Inflation, persistence",
        lambda s: _persistence(s["inflation"]),
    ),
    "unemployment_mean": (
        "Unemployment, average",
        lambda s: float(np.nanmean(s["unemployment"])),
    ),
    "unemployment_sd": (
        "Unemployment, volatility",
        lambda s: float(np.nanstd(s["unemployment"])),
    ),
    "unemployment_persistence": (
        "Unemployment, persistence",
        lambda s: _persistence(s["unemployment"]),
    ),
    "okun": (
        "Unemployment falls when GDP grows (Okun, correlation)",
        lambda s: _correlation(_change(s["unemployment"], 4), growth(s["gdp_real"], 4)),
    ),
    "beveridge": (
        "Vacancies fall when unemployment rises (Beveridge, correlation)",
        lambda s: _correlation(s["unemployment"], s["vacancies"]),
    ),
    "rate_sd": (
        "Interest rate, volatility",
        lambda s: float(np.nanstd(s["policy_rate"])),
    ),
    "consumption_share": (
        "Consumption, share of GDP",
        lambda s: float(np.nanmean(s["consumption_nominal"] / s["gdp_nominal"])),
    ),
    "investment_share": (
        "Investment, share of GDP",
        lambda s: float(np.nanmean(s["investment_nominal"] / s["gdp_nominal"])),
    ),
    "wage_share": (
        "Pay of employees, share of GDP",
        lambda s: float(np.nanmean(s["employee_compensation"] / s["gdp_nominal"])),
    ),
}


_NEEDED = ("gdp_real", "inflation", "unemployment", "vacancies", "policy_rate")


def measure(series: Series) -> dict[str, float]:
    """Measure every fact; quarters set to NaN are left out."""
    return {name: compute(series) for name, (_, compute) in FACTS.items()}


def uncertainty(
    series: Series, draws: int = 200, block: int = 16, seed: int = 0
) -> dict[str, float]:
    """Return how far each fact would move in another history of the same length.

    Uses a block bootstrap: stretches of ``block`` quarters are drawn at random and
    joined, and the facts are measured again. Growth across a join is dropped.
    """
    rng = np.random.default_rng(seed)
    # Leave out blocks that are mostly blank, such as quarters before a series began
    length = len(series["gdp_real"])
    complete = np.isfinite(np.array([series[key] for key in _NEEDED])).all(axis=0)
    usable = [
        start
        for start in range(length - block + 1)
        if complete[start : start + block].mean() >= 0.75
    ]
    samples: dict[str, list[float]] = {name: [] for name in FACTS}
    for _ in range(draws):
        starts = rng.choice(usable, size=max(length // block, 1))
        pieces = [
            measure({k: v[start : start + block] for k, v in series.items()})
            for start in starts
        ]
        for name in FACTS:
            samples[name].append(float(np.nanmean([piece[name] for piece in pieces])))
    return {name: float(np.nanstd(values)) for name, values in samples.items()}


def tolerance(series: Series) -> dict[str, float]:
    """Return the gap that counts as one unit when a model is compared with *series*.

    This is the sampling uncertainty, or a tenth of the fact if that is larger:
    a toy model is not expected to come closer.
    """
    facts, errors = measure(series), uncertainty(series)
    return {name: max(errors[name], 0.1 * abs(facts[name]), 1e-4) for name in facts}
