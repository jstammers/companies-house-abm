"""Run a model with many random seeds, and compare two versions of it.

A single run says little, because chance moves it as much as most policies do. This
module knows nothing about any model. It takes a function that returns named results for
a seed::

    usual = partial(simulate, config, quarters=24)
    before = run_seeds(usual, seeds=range(50))
    after = run_seeds(partial(usual, income_tax=rise), seeds=range(50))
    Comparison(before, after).percent("gdp_real").over(0, 4).mean
"""

from __future__ import annotations

from dataclasses import dataclass, is_dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from concurrent.futures import Executor

    from numpy.typing import ArrayLike


class Run(Protocol):
    """One run of a model: a function from a seed to named results."""

    def __call__(self, *, seed: int) -> Mapping[str, ArrayLike] | Any:
        """Return a series or a number for each name, in a mapping or a dataclass."""
        ...


@dataclass(frozen=True)
class Estimate:
    """What the runs say about one result.

    Attributes:
        by_seed: The result of each run. The first axis is the seed and the second, if
            there is one, the period.
    """

    by_seed: np.ndarray

    @property
    def mean(self) -> np.ndarray:
        """The average over the runs."""
        return self.by_seed.mean(axis=0)

    @property
    def error(self) -> np.ndarray:
        """The standard error of the average. It covers chance, not a wrong model."""
        return self.by_seed.std(axis=0, ddof=1) / np.sqrt(len(self.by_seed))

    def over(self, start: int, end: int) -> Estimate:
        """Return the average from period *start* up to, but not including, *end*."""
        periods = self.by_seed.shape[1]
        if not 0 <= start < end <= periods:
            raise ValueError(f"no periods {start} to {end} in a run of {periods}")
        return Estimate(self.by_seed[:, start:end].mean(axis=1))


@dataclass(frozen=True)
class Runs:
    """The results of one version of a model, for each seed."""

    seeds: tuple[int, ...]
    results: Mapping[str, np.ndarray]

    def __getitem__(self, name: str) -> Estimate:
        """Return what the runs say about the result called *name*."""
        return Estimate(self.results[name])


@dataclass(frozen=True)
class Comparison:
    """Two versions of a model, run with the same seeds.

    Each pair of runs meets the same random events, so most of the noise cancels out.
    """

    usual: Runs
    changed: Runs

    def __post_init__(self) -> None:
        """Refuse runs that do not form pairs."""
        if self.usual.seeds != self.changed.seeds:
            raise ValueError("both versions must run with the same seeds")

    def percent(self, name: str) -> Estimate:
        """Return the change as a percentage of the usual result."""
        usual, changed = self.usual.results[name], self.changed.results[name]
        return Estimate(100 * (changed / usual - 1))

    def points(self, name: str) -> Estimate:
        """Return the change in percentage points, for a rate or a share."""
        return Estimate(100 * self.difference(name).by_seed)

    def difference(self, name: str) -> Estimate:
        """Return the change in the unit of the result itself, such as a count."""
        return Estimate(self.changed.results[name] - self.usual.results[name])


def _run_one(run: Run, seed: int) -> dict[str, np.ndarray]:
    try:
        results = run(seed=seed)
        named = vars(results) if is_dataclass(results) else results
        return {name: np.asarray(values) for name, values in named.items()}
    except Exception as error:
        error.add_note(f"in the run with seed {seed}")
        raise


def run_seeds(run: Run, seeds: Iterable[int], pool: Executor | None = None) -> Runs:
    """Call *run* once with each of the *seeds*.

    Args:
        run: The model, ready to run apart from its seed. ``functools.partial`` makes
            one from a model's ``simulate`` function.
        seeds: The random seeds.
        pool: Where to run, such as a ``ProcessPoolExecutor``. Without one, the runs
            follow each other. Processes need a *run* that can be pickled: a
            ``partial`` of an imported function can, a ``lambda`` cannot.
    """
    seeds = tuple(seeds)
    if not seeds:
        raise ValueError("give at least one seed")
    each = map if pool is None else pool.map
    runs = list(each(partial(_run_one, run), seeds))
    results = {name: np.stack([one[name] for one in runs]) for name in runs[0]}
    return Runs(seeds, results)
