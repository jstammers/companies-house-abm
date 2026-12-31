"""What the Mesa models have in common: settings, policies and agents that read them."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from mesa import Agent, Model

from companies_house_abm.abm.config import ModelConfig
from companies_house_abm.abm.policy import check_policies, settings_in

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from companies_house_abm.abm.policy import Policy


class ConfiguredModel[C](Model):
    """A Mesa model with settings that policies can change during a run.

    Agents and markets read ``config`` whenever they need a setting and never keep a
    copy, so a change reaches all of them. A subclass calls :meth:`apply_policies` at
    the start of its ``step``.

    Attributes:
        config: The settings in force.
        policies: The changes that the run will make to them.
        fixed_settings: Settings, or whole sections, that are not read during a run.
        shared_names: Full names of the settings that other models have, too.
    """

    fixed_settings: ClassVar[frozenset[str]] = frozenset()
    shared_names: ClassVar[Mapping[str, str]] = {}

    def __init__(
        self, config: C, policies: Iterable[Policy] = (), seed: int | None = None
    ) -> None:
        super().__init__(rng=seed)
        self.config = self._starting_config = config
        self.policies = check_policies(
            policies, config, self.fixed_settings, self.shared_names
        )

    def apply_policies(self) -> None:
        """Update the settings for the period that is starting."""
        if self.policies:
            self.config = settings_in(
                self._starting_config, self.policies, self.steps - 1
            )


class EconomyAgent(Agent[ConfiguredModel[ModelConfig]]):
    """An agent that reads its settings from its model."""

    @property
    def config(self) -> ModelConfig:
        """The settings in force."""
        return self.model.config
