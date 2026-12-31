"""What the Mesa models have in common: agents that read settings from their model."""

from __future__ import annotations

from mesa import Agent, Model

from companies_house_abm.abm.config import ModelConfig


class ConfiguredModel[C](Model):
    """A Mesa model with settings.

    Agents and markets read ``config`` when they need a setting and do not keep a copy.
    The settings stay the same during a run. What can change is a rule, which the model
    hands to the agent or market that uses it.
    """

    def __init__(self, config: C, seed: int | None = None) -> None:
        super().__init__(rng=seed)
        self.config = config


class EconomyAgent(Agent[ConfiguredModel[ModelConfig]]):
    """An agent that reads its settings from its model."""

    @property
    def config(self) -> ModelConfig:
        """The settings of the model."""
        return self.model.config
