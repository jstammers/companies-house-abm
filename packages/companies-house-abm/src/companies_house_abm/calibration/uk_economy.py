"""Measure the starting point of the toy UK economy, and fit its behaviour.

:func:`uk_history` collects the data, :func:`build_uk_economy` turns a period of it
into a :class:`~companies_house_abm.abm.uk_economy.UKEconomyConfig`, and
:func:`fit_behaviour` searches for the behavioural parameters whose simulations
look most like that period.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

import numpy as np

from companies_house_abm.abm.uk_economy import UKEconomyConfig, simulate
from companies_house_abm.reporting.runs import run_seeds
from companies_house_abm.reporting.stylised_facts import FACTS, measure
from uk_data.adapters.historical_quarterly import fetch_history

if TYPE_CHECKING:
    from collections.abc import Mapping

FIRST_QUARTER = "1997Q1"
#: The lockdowns and reopening. No macro model without a virus should match them.
PANDEMIC = ("2020Q1", "2021Q4")

_SERIES = (
    "gdp_real",
    "gdp_nominal",
    "consumption_real",
    "consumption_nominal",
    "government_nominal",
    "investment_real",
    "investment_nominal",
    "exports_nominal",
    "imports_nominal",
    "employee_compensation",
    "household_income",
    "cpi",
    "public_debt",
    "unemployment",
    "employment",
    "vacancies",
    "overnight_rate",
)

#: Behavioural parameters to fit, with the range searched for each.
SEARCH: dict[str, tuple[float, float]] = {
    "job_loss_rate": (0.015, 0.045),
    "demand_learning": (0.10, 0.60),
    "inventory_speed": (0.05, 0.50),
    "investment_speed": (0.01, 0.10),
    "investment_rate_response": (0.5, 6.0),
    "consumption_rate_response": (0.0, 1.5),
    "wealth_effect": (0.002, 0.020),
    "income_smoothing": (0.10, 0.80),
    "reprice_probability": (0.15, 0.70),
    "demand_pricing": (0.0, 0.40),
    "wage_slack_response": (0.05, 1.0),
    "expectation_anchor": (0.20, 0.95),
    "productivity_shock": (0.0, 0.008),
    "export_shock": (0.0, 0.040),
    "import_price_shock": (0.005, 0.050),
    "demand_shock": (0.0, 0.015),
    "shock_persistence": (0.50, 0.95),
}


def uk_history(
    start: str = FIRST_QUARTER, end: str | None = None
) -> tuple[list[str], dict[str, np.ndarray]]:
    """Return quarter labels and UK series named like the model's output.

    Quarters missing from a series are NaN.
    """
    raw = {
        key: {
            row["quarter"]: row["value"] for row in fetch_history(key, start, end).rows
        }
        for key in _SERIES
    }
    quarters = sorted(raw["gdp_real"])
    data = {
        key: np.array([values.get(q, np.nan) for q in quarters])
        for key, values in raw.items()
    }
    data["unemployment"] = data["unemployment"] / 100
    data["labour_force"] = data["employment"] / (1 - data["unemployment"])
    data["vacancies"] = data["vacancies"] / data["labour_force"]
    data["policy_rate"] = data.pop("overnight_rate") / 100
    data["public_debt"] = data["public_debt"] / 100
    data["inflation"] = np.full(len(quarters), np.nan)
    data["inflation"][4:] = data["cpi"][4:] / data["cpi"][:-4] - 1
    return quarters, data


def select(
    quarters: list[str],
    data: Mapping[str, np.ndarray],
    start: str,
    end: str,
    *,
    drop_pandemic: bool = True,
) -> dict[str, np.ndarray]:
    """Cut the data to a period, blanking the pandemic quarters by default."""
    keep = np.array([start <= q <= end for q in quarters])
    blank = np.array([PANDEMIC[0] <= q <= PANDEMIC[1] for q in quarters])
    period = {}
    for key, values in data.items():
        series = values.astype(float).copy()
        if drop_pandemic:
            series[blank] = np.nan
        period[key] = series[keep]
    return period


def build_uk_economy(
    period: Mapping[str, np.ndarray], base: UKEconomyConfig | None = None
) -> UKEconomyConfig:
    """Set the measured inputs of the model from a period of UK data.

    Spending shares, debt and rates are averages over the period. Company and
    mortgage debt, bank equity and tax rates are not in the ONS series used here,
    so they keep the approximate values in :class:`UKEconomyConfig`.
    """
    gdp = period["gdp_nominal"]
    real = period["gdp_real"]
    valid = np.flatnonzero(np.isfinite(real))
    span = valid[-1] - valid[0]
    trend = (real[valid[-1]] / real[valid[0]]) ** (1 / span) - 1

    def share(key: str) -> float:
        return float(np.nanmean(period[key] / gdp))

    # Borrowing is what the change in debt implies
    debt = period["public_debt"][valid] * 4 * gdp[valid]
    deficit = (debt[-1] - debt[0]) / span / np.nanmean(gdp)
    rate = float(np.nanmean(period["policy_rate"]))
    inflation = float(np.nanmean(period["inflation"]))
    return replace(
        base or UKEconomyConfig(),
        gdp=float(gdp[valid[-1]]),
        labour_force=float(period["labour_force"][valid[-1]]),
        government_share=share("government_nominal"),
        investment_share=share("investment_nominal"),
        export_share=share("exports_nominal"),
        import_share=share("imports_nominal"),
        wage_share=share("employee_compensation"),
        disposable_income_share=share("household_income"),
        unemployment=float(np.nanmean(period["unemployment"])),
        vacancy_rate=float(np.nanmean(period["vacancies"])),
        trend_growth=float(trend),
        public_debt=4 * float(np.nanmean(period["public_debt"])),
        deficit=float(deficit),
        policy_rate=max(rate, 0.001),
        neutral_real_rate=rate - inflation,
    )


def _facts(config: UKEconomyConfig, quarters: int, *, seed: int) -> dict[str, float]:
    return measure(simulate(config, quarters, seed))


def simulated_facts(
    config: UKEconomyConfig, seeds: range, quarters: int = 64
) -> Mapping[str, np.ndarray]:
    """Measure the facts in one simulation per seed."""
    return run_seeds(partial(_facts, config, quarters), seeds).results


def distance(
    simulated: Mapping[str, np.ndarray],
    observed: Mapping[str, float],
    scale: Mapping[str, float],
) -> float:
    """Average squared gap between model and data, in units of data uncertainty.

    Each gap is capped at 5, so that one hopeless fact cannot hide the others.
    """
    gaps = [
        min(abs(float(np.nanmean(simulated[name])) - observed[name]) / scale[name], 5.0)
        for name in FACTS
        if np.isfinite(observed[name])
    ]
    return float(np.mean(np.square(gaps)))


def _score(
    values: dict[str, float],
    base: UKEconomyConfig,
    observed: Mapping[str, float],
    scale: Mapping[str, float],
    seeds: range,
) -> float:
    try:
        with np.errstate(all="raise", under="ignore"):
            facts = simulated_facts(replace(base, **values), seeds)
    except (ArithmeticError, RuntimeError, ValueError):
        return float("inf")
    return distance(facts, observed, scale)


def fit_behaviour(
    base: UKEconomyConfig,
    observed: Mapping[str, float],
    scale: Mapping[str, float],
    *,
    rounds: int = 12,
    candidates: int = 160,
    elite: int = 16,
    seed: int = 0,
    workers: int = 8,
) -> tuple[UKEconomyConfig, list[float]]:
    """Fit the behavioural parameters by the cross-entropy method.

    Each round draws candidates, simulates them with fresh random numbers, and
    moves the search towards the best ones.

    Returns:
        The fitted configuration, and the median distance of each round's best.
    """
    rng = np.random.default_rng(seed)
    names = list(SEARCH)
    low, high = np.array([SEARCH[name] for name in names]).T
    centre, spread = np.full(len(names), 0.5), np.full(len(names), 0.35)
    history = []
    with ProcessPoolExecutor(workers) as pool:
        for turn in range(rounds):
            draws = np.clip(
                centre + spread * rng.standard_normal((candidates, len(names))), 0, 1
            )
            points = low + draws * (high - low)
            trials = [dict(zip(names, map(float, p), strict=True)) for p in points]
            seeds = range(1000 * (turn + 1), 1000 * (turn + 1) + 4)
            score = partial(
                _score, base=base, observed=observed, scale=scale, seeds=seeds
            )
            scores = np.array(list(pool.map(score, trials, chunksize=4)))
            best = np.argsort(scores)[:elite]
            centre = 0.7 * draws[best].mean(axis=0) + 0.3 * centre
            spread = 0.7 * draws[best].std(axis=0) + 0.3 * spread
            history.append(float(np.median(scores[best])))
    fitted = low + centre * (high - low)
    return replace(base, **dict(zip(names, map(float, fitted), strict=True))), history
