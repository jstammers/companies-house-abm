"""Measure what a policy does, in any model that takes timelines."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

from companies_house_abm.abm.timeline import Timeline
from companies_house_abm.reporting.runs import Comparison, run_seeds

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from concurrent.futures import Executor

    from numpy.typing import ArrayLike


def policy_effect(
    simulate: Callable[..., Mapping[str, ArrayLike]],
    *,
    seeds: Iterable[int],
    pool: Executor | None = None,
    **rules: Timeline[Any],
) -> Comparison:
    """Run a model with and without the changes in *rules*, using the same seeds.

    Both versions have the usual value of every rule, so only the changes can make them
    differ. Write ``Timeline(old).since(0, new)`` for a change in the first period.

    Args:
        simulate: The model, ready to run apart from the seed and the *rules*.
        seeds: The random seeds.
        pool: Where to run; see :func:`~companies_house_abm.reporting.runs.run_seeds`.
        **rules: What the policy changes, by the names that the model uses.
    """
    if not rules:
        raise ValueError("give at least one rule to change")
    for name, timeline in rules.items():
        if not timeline.changes:
            raise ValueError(f"{name} never changes; use .since(0, ...) to start it")
    seeds = tuple(seeds)
    unchanged = {name: Timeline(timeline.usual) for name, timeline in rules.items()}
    return Comparison(
        run_seeds(partial(simulate, **unchanged), seeds, pool),
        run_seeds(partial(simulate, **rules), seeds, pool),
    )
