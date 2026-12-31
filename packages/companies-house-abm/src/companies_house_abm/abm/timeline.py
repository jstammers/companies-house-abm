"""When something applies: a tax, an interest rate rule, a price, or anything else.

A timeline knows nothing about what it holds or who asks for it::

    Timeline(FlatTax(0.05)).during(30, 35, FlatTax(0.02))
    Timeline(0.0).since(8, 0.20)

Periods count from 0, the first one of a run.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


@dataclass(frozen=True)
class Change[T]:
    """A value from *start* up to, but not including, *end*."""

    start: int
    end: float
    value: T
    note: str = ""


@dataclass(frozen=True)
class Timeline[T]:
    """A value that differs in some periods.

    Attributes:
        usual: The value in all other periods.
        changes: The exceptions. Where they overlap, the last one added applies.
    """

    usual: T
    changes: tuple[Change[T], ...] = ()

    def at(self, period: int) -> T:
        """Return the value in *period*."""
        for change in reversed(self.changes):
            if change.start <= period < change.end:
                return change.value
        return self.usual

    def during[U](
        self, start: int, end: float, value: U, note: str = ""
    ) -> Timeline[T | U]:
        """Return a timeline with *value* from *start* up to, but not including, *end*.

        The *note* says what happened, for tables and charts.
        """
        if end <= start:
            raise ValueError(f"a change must end after it starts, not {start} to {end}")
        return Timeline(self.usual, (*self.changes, Change(start, end, value, note)))

    def since[U](self, start: int, value: U, note: str = "") -> Timeline[T | U]:
        """Return a timeline with *value* from *start* for good."""
        return self.during(start, float("inf"), value, note)

    def following[U](self, values: Sequence[U]) -> Timeline[T | U]:
        """Return a timeline with one of *values* in each period from the first."""
        timeline: Timeline[T | U] = Timeline(self.usual, self.changes)
        path = tuple(Change(t, t + 1, value) for t, value in enumerate(values))
        return replace(timeline, changes=(*self.changes, *path))

    def delayed(self, periods: int) -> Timeline[T]:
        """Return a timeline with every change *periods* later.

        A negative number makes them earlier. A change that then starts before period 0
        was already in force when the run began.
        """
        moved = (
            replace(change, start=change.start + periods, end=change.end + periods)
            for change in self.changes
        )
        return Timeline(self.usual, tuple(moved))


def delay_all[R](timelines: R, periods: int) -> R:
    """Return a dict of timelines, each with its changes *periods* later."""
    items = cast("Mapping[str, Timeline]", timelines).items()
    return cast("R", {name: timeline.delayed(periods) for name, timeline in items})
