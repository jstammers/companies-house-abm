"""Rules by which lenders set haircuts in the financial-crash module (M2)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

import numpy as np

if TYPE_CHECKING:
    from companies_house_abm.abm.config import MarginConfig


class HaircutRule(Protocol):
    """Says which haircuts lenders ask for."""

    def haircuts(self, volatility: np.ndarray, current: np.ndarray) -> np.ndarray:
        """Return a haircut per asset, given its volatility and *current* haircut."""
        ...


@dataclass(frozen=True)
class RiskBasedHaircuts:
    """A VaR-style multiple of realised volatility, within limits.

    It is procyclical: haircuts rise in a crash and force more sales (M2; Geanakoplos
    2010; Brunnermeier & Pedersen 2009; CGFS 2010).
    """

    multiplier: float
    lowest: float
    highest: float

    def haircuts(self, volatility: np.ndarray, current: np.ndarray) -> np.ndarray:  # noqa: ARG002
        return np.clip(self.multiplier * volatility, self.lowest, self.highest)


@dataclass(frozen=True)
class FixedHaircuts:
    """The same haircut whatever happens.

    The counterfactual that tests whether the amplifier is doing the work
    (docs/financial-market-crash.md §7, Tier 3).
    """

    level: float

    def haircuts(self, volatility: np.ndarray, current: np.ndarray) -> np.ndarray:  # noqa: ARG002
        return np.full_like(volatility, self.level)


@dataclass(frozen=True)
class HeldHaircuts:
    """Haircuts stay where they are, so that two runs can share a history up to then."""

    def haircuts(self, volatility: np.ndarray, current: np.ndarray) -> np.ndarray:  # noqa: ARG002
        return current


def usual_haircuts(margin: MarginConfig) -> HaircutRule:
    """Return the rule that the settings describe."""
    if not margin.procyclical_haircuts:
        return FixedHaircuts(margin.haircut_min)
    return RiskBasedHaircuts(
        margin.var_multiplier, margin.haircut_min, margin.haircut_max
    )
