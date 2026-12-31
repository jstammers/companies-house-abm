"""What the Mesa models have in common.

Agents read settings from their model, and each period leaves a record behind.
"""

from __future__ import annotations

from dataclasses import fields
from typing import TYPE_CHECKING, Any

import numpy as np
from mesa import Agent, Model

from companies_house_abm.abm.config import ModelConfig

if TYPE_CHECKING:
    from collections.abc import Sequence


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


def as_series(records: Sequence[Any]) -> dict[str, np.ndarray]:
    """Turn the records of a run, one dataclass per period, into one array per field."""
    return {
        field.name: np.array([getattr(record, field.name) for record in records])
        for field in fields(records[0])
    }
