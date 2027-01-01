"""Tests for the settings of the models."""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from companies_house_abm.abm import config as config_module
from companies_house_abm.abm.config import (
    DEFAULT_CONFIG_PATH,
    PERCENTILES,
    FirmProfile,
    ModelConfig,
    PropertyConfig,
    load_config,
    save_config,
)
from companies_house_abm.abm.uk_economy import UKEconomyConfig


@pytest.fixture
def write(tmp_path: Path):
    """Write settings to a file and return its path."""

    def _write(settings: object) -> Path:
        path = tmp_path / "settings.yml"
        path.write_text(yaml.safe_dump(settings))
        return path

    return _write


class TestUsualValues:
    def test_a_profile_has_a_value_at_every_percentile(self):
        profile = FirmProfile("health")
        assert len(profile.employees) == len(profile.cash) == len(PERCENTILES)

    def test_every_type_of_home_has_a_share(self):
        homes = PropertyConfig()
        assert len(homes.types) == len(homes.type_shares)
        assert sum(homes.type_shares) == pytest.approx(1)


class TestLoadConfig:
    def test_the_default_file_only_adds_the_measured_firms(self):
        config = load_config()
        assert config == load_config(DEFAULT_CONFIG_PATH)
        assert config.firms.profiles
        firms = dataclasses.replace(config.firms, profiles=())
        assert dataclasses.replace(config, firms=firms) == ModelConfig()

    def test_an_installed_package_has_the_usual_values(self, monkeypatch, tmp_path):
        monkeypatch.setattr(config_module, "DEFAULT_CONFIG_PATH", tmp_path / "none.yml")
        assert load_config() == ModelConfig()

    def test_a_file_only_needs_what_differs(self, write):
        settings = {
            "firms": {"sample_size": 500},
            "properties": {"types": ["flat"], "type_shares": [1]},
            "financial_market": {"margin": {"haircut_min": 0.1}},
        }
        config = load_config(write(settings))
        assert config.firms.sample_size == 500
        assert config.properties.types == ("flat",)
        assert config.financial_market.margin.haircut_min == 0.1

        usual = ModelConfig()
        assert config.firms.exit_threshold == usual.firms.exit_threshold
        assert config.households == usual.households

    def test_an_empty_file_gives_the_usual_values(self, write):
        assert load_config(write(None)) == ModelConfig()

    def test_a_file_that_does_not_exist_is_an_error(self, tmp_path: Path):
        with pytest.raises(FileNotFoundError):
            load_config(tmp_path / "nonexistent.yml")

    @pytest.mark.parametrize(
        ("settings", "name"),
        [
            ({"frims": {}}, "frims"),
            ({"firms": {"sample_sizes": 5}}, "firms.sample_sizes"),
            ({"firms": {"sample_size": "many"}}, "firms.sample_size"),
            (
                {"financial_market": {"assets": {"counts": 5}}},
                "financial_market.assets.counts",
            ),
        ],
    )
    def test_a_mistake_is_reported_by_name(self, write, settings, name):
        with pytest.raises(ValidationError, match=f"\n{name}\n"):
            load_config(write(settings))

    def test_saved_config_loads_back_unchanged(self, tmp_path: Path):
        """Every setting is changed, so one that is lost on the way shows up."""

        def change(value):
            if dataclasses.is_dataclass(value):
                changes = {
                    f.name: change(getattr(value, f.name))
                    for f in dataclasses.fields(value)
                }
                return dataclasses.replace(value, **changes)
            if isinstance(value, bool):
                return not value
            if isinstance(value, int | float):
                return value + 1
            if isinstance(value, tuple):
                return tuple(change(item) for item in value)
            return f"{value}_changed"

        config = change(load_config())
        path = tmp_path / "saved.yml"
        save_config(config, path)
        assert load_config(path) == config


def _names(settings: object) -> set[str]:
    """Return the name of every setting, without the names of the sections."""
    names = set()
    for field in dataclasses.fields(settings):
        value = getattr(settings, field.name)
        names |= _names(value) if dataclasses.is_dataclass(value) else {field.name}
    return names


def test_every_setting_is_used() -> None:
    """A setting that nothing reads looks as if it did something."""
    package = Path(config_module.__file__).parent
    read = {
        node.attr
        for path in package.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Attribute)
    }
    assert _names(ModelConfig()) - read == set()
    assert _names(UKEconomyConfig()) - read == set()
