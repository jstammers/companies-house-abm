"""Base market class for the ABM."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Any

    from companies_house_abm.abm.base import ConfiguredModel


class BaseMarket[C](ABC):
    """Abstract base class for all markets.

    Markets match buyers and sellers, determine prices and quantities,
    and update agent states accordingly.  Like agents, they read their settings
    from the model.  They also find the agents that trade there, so a model with
    the right types of agents can use a market without any further setup.
    """

    def __init__(self, model: ConfiguredModel[C]) -> None:
        self.model = model

    @property
    def config(self) -> C:
        """The settings of the model."""
        return self.model.config

    @abstractmethod
    def clear(self) -> dict[str, Any]:
        """Execute the market clearing mechanism.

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
