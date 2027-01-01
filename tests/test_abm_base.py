"""Tests for the model that all agent-based models build on."""

from __future__ import annotations

import pytest

from companies_house_abm.abm.agents.bank import Bank
from companies_house_abm.abm.agents.firm import Firm
from companies_house_abm.abm.agents.household import Household
from companies_house_abm.abm.base import ConfiguredModel
from companies_house_abm.abm.config import ModelConfig


class Shop(Firm):
    """A special type of firm."""


@pytest.fixture
def model() -> ConfiguredModel[ModelConfig]:
    return ConfiguredModel(ModelConfig(), seed=1)


class TestAgentsOfType:
    def test_finds_only_that_type(self, model) -> None:
        firms = Firm.create_agents(model, 3).to_list()
        Household.create_agents(model, 2)
        assert model.agents_of_type(Firm).to_list() == firms
        assert len(model.agents_of_type(Household)) == 2

    def test_includes_derived_types(self, model) -> None:
        firm, shop = Firm(model), Shop(model)
        assert model.agents_of_type(Firm).to_list() == [firm, shop]
        assert model.agents_of_type(Shop).to_list() == [shop]

    def test_is_empty_without_agents(self, model) -> None:
        Firm(model)
        assert model.agents_of_type(Bank).to_list() == []

    def test_follows_agents_that_come_and_go(self, model) -> None:
        firm = Firm(model)
        assert firm in model.agents_of_type(Firm)
        firm.remove()
        assert len(model.agents_of_type(Firm)) == 0
