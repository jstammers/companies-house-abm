"""Central bank agent for the ABM.

The central bank sets the policy rate by a rule and acts as
lender of last resort.
"""

from __future__ import annotations

import math
from collections import deque
from typing import TYPE_CHECKING

from companies_house_abm.abm.base import EconomyAgent
from companies_house_abm.abm.config import PERIODS_PER_YEAR
from companies_house_abm.abm.rules import Economy

if TYPE_CHECKING:
    from typing import Any

    from companies_house_abm.abm.base import ConfiguredModel
    from companies_house_abm.abm.config import ModelConfig


class CentralBank(EconomyAgent):
    """The central bank agent.

    Attributes:
        rule: How it sets the rate.
        policy_rate: Current base interest rate.
        current_inflation: Inflation over the last year.
        output_gap: Deviation of output from potential.
        reserves_supplied: Total reserves injected into banking system.
    """

    def __init__(self, model: ConfiguredModel[ModelConfig]) -> None:
        super().__init__(model)
        self.rule = self.config.rate_rule
        target = self.config.taylor_rule.inflation_target
        self.policy_rate: float = target
        self.current_inflation: float = target
        # Before the first period, prices rose in line with the target
        usual = (1.0 + target) ** (1 / PERIODS_PER_YEAR) - 1.0
        self._recent = deque([usual] * PERIODS_PER_YEAR, maxlen=PERIODS_PER_YEAR)
        self.output_gap: float = 0.0
        self.reserves_supplied: float = 0.0

    # ------------------------------------------------------------------
    # Step logic
    # ------------------------------------------------------------------

    def step(self) -> None:
        """Set the policy rate."""
        seen = Economy(self.current_inflation, -self.output_gap, self.policy_rate)
        self.policy_rate = self.rule.rate(seen)

    def update_observations(self, inflation: float, output_gap: float) -> None:
        """Update the central bank's view of the economy.

        Args:
            inflation: Rise in prices over the period. The rule compares the rise over
                a year with its target.
            output_gap: Current period output gap.
        """
        self._recent.append(inflation)
        self.current_inflation = math.prod(1.0 + rise for rise in self._recent) - 1.0
        self.output_gap = output_gap

    # ------------------------------------------------------------------
    # Reserve operations
    # ------------------------------------------------------------------

    def supply_reserves(self, amount: float) -> None:
        """Inject reserves into the banking system.

        Args:
            amount: Reserve amount to supply.
        """
        self.reserves_supplied += amount

    # ------------------------------------------------------------------
    # State reporting
    # ------------------------------------------------------------------

    def get_state(self) -> dict[str, Any]:
        """Return a snapshot of the central bank's state."""
        return {
            "unique_id": self.unique_id,
            "agent_type": type(self).__name__.lower(),
            "policy_rate": self.policy_rate,
            "current_inflation": self.current_inflation,
            "output_gap": self.output_gap,
            "reserves_supplied": self.reserves_supplied,
        }
