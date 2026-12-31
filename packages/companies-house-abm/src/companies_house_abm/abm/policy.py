"""Policies: dated changes to the settings of any model.

A model reads its settings from its config in every period. A :class:`Policy` says
which settings change, when, and for how long. The change ends by itself::

    Policy("Stamp duty holiday", start=30, periods=5,
           set={"housing_market.transaction_cost": 0.02})
    Policy("Income tax up 2 points", add={"income_tax": 0.02})

Settings go by their name in the config, with the section first if there is one. The
few that several models have in common also share a short name, such as
``income_tax``, so that the same policy can be tried in each of them.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence


@dataclass(frozen=True)
class Policy:
    """A change to one or more settings, for a while or for good.

    Attributes:
        name: What the policy is, for tables and charts.
        start: First period of the run in which it applies. A negative number means
            that it was already in force when the run began.
        periods: How many periods it lasts; ``None`` means for good.
        set: New values of settings.
        add: Amounts to add to settings, such as ``0.02`` for two percentage points.
    """

    name: str = ""
    start: int = 0
    periods: int | None = None
    set: Mapping[str, Any] = field(default_factory=dict)
    add: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.periods is not None and self.periods < 1:
            raise ValueError("a policy must last at least one period")

    def active(self, period: int) -> bool:
        """Return whether the policy applies in *period*."""
        end = float("inf") if self.periods is None else self.start + self.periods
        return self.start <= period < end

    def delayed(self, periods: int) -> Policy:
        """Return the same policy, starting *periods* later."""
        return dataclasses.replace(self, start=self.start + periods)


def follow(setting: str, values: Sequence[Any]) -> list[Policy]:
    """Return policies that give *setting* a new value in every period of a run."""
    return [
        Policy(start=period, periods=1, set={setting: value})
        for period, value in enumerate(values)
    ]


def settings_in[C](config: C, policies: Iterable[Policy], period: int) -> C:
    """Return *config* as the policies in force in *period* change it.

    Policies apply in the order given, so the last one to set a value wins.
    """
    for policy in policies:
        if policy.active(period):
            for name, value in policy.set.items():
                config = _with(config, name, value)
            for name, amount in policy.add.items():
                config = _with(config, name, _value(config, name) + amount)
    return config


def check_policies(
    policies: Iterable[Policy],
    config: object,
    fixed: Collection[str] = (),
    shared_names: Mapping[str, str] | None = None,
) -> tuple[Policy, ...]:
    """Check that policies can work, and write their settings by their full names.

    Args:
        policies: The policies for a run.
        config: The settings that the run starts with.
        fixed: Settings, or whole sections, that are not read during a run.
        shared_names: Full names of the settings that several models have in common.

    Raises:
        ValueError: If a setting does not exist, is not a number that can be added
            to, or could be changed without any effect.
    """
    names = shared_names or {}
    checked = []
    for policy in policies:
        changes = {
            kind: {names.get(name, name): value for name, value in given.items()}
            for kind, given in (("set", policy.set), ("add", policy.add))
        }
        for kind, given in changes.items():
            for name in given:
                try:
                    current = _value(config, name)
                except AttributeError:
                    raise ValueError(f"there is no setting {name!r}") from None
                if dataclasses.is_dataclass(current):
                    raise ValueError(f"{name!r} is a group of settings, not one")
                if name in fixed or name.partition(".")[0] in fixed:
                    raise ValueError(
                        f"a policy on {name!r} would have no effect: the model does "
                        "not read this setting during a run"
                    )
                number = isinstance(current, int | float)
                if kind == "add" and (isinstance(current, bool) or not number):
                    raise ValueError(f"{name!r} is not a number to add to")
        checked.append(dataclasses.replace(policy, **changes))
    return tuple(checked)


def _value(config: Any, name: str) -> Any:
    for part in name.split("."):
        config = getattr(config, part)
    return config


def _with(config: Any, name: str, value: Any) -> Any:
    first, _, rest = name.partition(".")
    if rest:
        value = _with(getattr(config, first), rest, value)
    return dataclasses.replace(config, **{first: value})
