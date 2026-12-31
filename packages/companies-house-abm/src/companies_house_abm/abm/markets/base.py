"""Base market class for the ABM."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Any

    from numpy.random import Generator

    from companies_house_abm.abm.base import ConfiguredModel


class BaseMarket[C](ABC):
    """Abstract base class for all markets.

    Markets match buyers and sellers, determine prices and quantities,
    and update agent states accordingly.  Like agents, they read their settings
    from the model.
    """

    def __init__(self, model: ConfiguredModel[C]) -> None:
        self.model = model

    @property
    def config(self) -> C:
        """The settings of the model."""
        return self.model.config

    @abstractmethod
    def clear(self, rng: Generator | None = None) -> dict[str, Any]:
        """Execute the market clearing mechanism.

        Args:
            rng: Optional seeded numpy RNG for reproducible stochastic
                 decisions within the market.

        Returns:
            Dictionary of aggregate market outcomes (e.g. total volume,
            average price, excess demand).
        """

    @abstractmethod
    def get_state(self) -> dict[str, Any]:
        """Return the current state of the market.

        Returns:
            Dictionary of market statistics for logging/analysis.
        """
