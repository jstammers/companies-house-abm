"""Central bank agent for the ABM.

The central bank sets monetary policy using a Taylor rule and acts as
lender of last resort.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from companies_house_abm.abm.base import EconomyAgent

if TYPE_CHECKING:
    from typing import Any

    from companies_house_abm.abm.base import ConfiguredModel
    from companies_house_abm.abm.config import ModelConfig


class CentralBank(EconomyAgent):
    """The central bank agent.

    Attributes:
        policy_rate: Current base interest rate.
        current_inflation: Most recent observed inflation.
        output_gap: Deviation of output from potential.
        reserves_supplied: Total reserves injected into banking system.
    """

    def __init__(self, model: ConfiguredModel[ModelConfig]) -> None:
        super().__init__(model)
        self.policy_rate: float = self.inflation_target
        self.current_inflation: float = self.inflation_target
        self.output_gap: float = 0.0
        self.reserves_supplied: float = 0.0

    @property
    def inflation_target(self) -> float:
        """Target annual inflation rate."""
        return self.config.taylor_rule.inflation_target

    # ------------------------------------------------------------------
    # Step logic
    # ------------------------------------------------------------------

    def step(self) -> None:
        """Set the policy rate with a Taylor rule, unless a setting overrides it."""
        override = self.config.taylor_rule.rate_override
        if override is not None:
            self.policy_rate = override
        else:
            self._set_policy_rate()

    def update_observations(self, inflation: float, output_gap: float) -> None:
        """Update the central bank's view of the economy.

        Args:
            inflation: Current period inflation rate.
            output_gap: Current period output gap.
        """
        self.current_inflation = inflation
        self.output_gap = output_gap

    def _set_policy_rate(self) -> None:
        """Apply the Taylor rule to determine the policy rate."""
        rule = self.config.taylor_rule
        if not rule.active:
            return

        # Standard Taylor rule
        inflation_gap = self.current_inflation - self.inflation_target
        target_rate = (
            self.inflation_target
            + rule.inflation_coefficient * inflation_gap
            + rule.output_gap_coefficient * self.output_gap
        )

        # Interest-rate smoothing
        smoothing = rule.interest_rate_smoothing
        smoothed = smoothing * self.policy_rate + (1 - smoothing) * target_rate
        self.policy_rate = max(min(smoothed, rule.upper_bound), rule.lower_bound)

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
            "inflation_target": self.inflation_target,
            "current_inflation": self.current_inflation,
            "output_gap": self.output_gap,
            "reserves_supplied": self.reserves_supplied,
        }
