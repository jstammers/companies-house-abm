"""Measure what a policy does in the toy UK economy.

A policy is one or more rules that differ from the usual ones for some time. Each random
seed is run twice, with and without it, and meets the same
random events in both. The difference is the effect of the policy; averaging over
seeds gives its size and how sure we can be of it.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Unpack, cast

import numpy as np

from companies_house_abm.abm.uk_economy import UKEconomyConfig, simulate

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from companies_house_abm.abm.timeline import Timeline
    from companies_house_abm.abm.uk_economy import UKEconomyRules

#: Reported as a percentage of the run without the policy; the rest are
#: differences, in percentage points.
_PROPORTIONAL = (
    "gdp_real",
    "consumption_real",
    "investment_real",
    "cpi",
    "wage",
)
_DIFFERENCE = (
    "inflation",
    "unemployment",
    "policy_rate",
    "public_debt",
    "corporate_debt",
    "mortgage_debt",
)


@dataclass(frozen=True)
class PolicyEffect:
    """Average effect per quarter of the run, and its standard error."""

    effect: dict[str, np.ndarray]
    error: dict[str, np.ndarray]

    def year(self, series: str, year: int) -> tuple[float, float]:
        """Return the average effect and standard error in a year, counted from 1."""
        window = slice(4 * (year - 1), 4 * year)
        return (
            float(self.effect[series][window].mean()),
            float(self.error[series][window].mean()),
        )


def _difference(
    seed: int, config: UKEconomyConfig, quarters: int, rules: UKEconomyRules
) -> dict[str, np.ndarray]:
    without = simulate(config, quarters, seed=seed)
    treated = simulate(config, quarters, seed, **rules)
    result = {key: 100 * (treated[key] / without[key] - 1) for key in _PROPORTIONAL}
    result |= {key: 100 * (treated[key] - without[key]) for key in _DIFFERENCE}
    return result


def policy_effect(
    config: UKEconomyConfig,
    *,
    seeds: Sequence[int] = range(100),
    quarters: int = 24,
    workers: int = 1,
    **rules: Unpack[UKEconomyRules],
) -> PolicyEffect:
    """Estimate the effect of *rules* from runs of every seed with and without them.

    Quarter 0 is the first one measured. Write ``Timeline(old).since(0, new)`` for a
    rule that starts there. Without a change, the economy would have adapted to the rule
    before the first quarter, and little of its effect would be left to see.
    """
    for name, timeline in cast("Mapping[str, Timeline]", rules).items():
        if not timeline.changes:
            raise ValueError(f"{name} never changes; use .since(0, ...) to start it")
    run = partial(_difference, config=config, quarters=quarters, rules=rules)
    if workers > 1:
        with ProcessPoolExecutor(workers) as pool:
            runs = list(pool.map(run, seeds, chunksize=8))
    else:
        runs = [run(seed) for seed in seeds]
    stacked = {key: np.array([one[key] for one in runs]) for key in runs[0]}
    return PolicyEffect(
        effect={key: values.mean(axis=0) for key, values in stacked.items()},
        error={
            key: values.std(axis=0, ddof=1) / np.sqrt(len(runs))
            for key, values in stacked.items()
        },
    )
