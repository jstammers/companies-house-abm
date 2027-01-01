"""Tests for the Marimo notebooks in the notebooks/ directory.

These tests verify that:
- The notebook files parse correctly as Marimo apps
- The core simulation logic embedded in the notebooks runs without errors
  (using a small synthetic config to keep tests fast)
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from dataclasses import replace as dc_replace
from pathlib import Path
from unittest.mock import patch

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
import pytest

from companies_house_abm.abm.config import (
    HouseholdConfig,
    HousingMarketConfig,
    ModelConfig,
    PropertyConfig,
    SimulationConfig,
)
from companies_house_abm.abm.historical_simulation import HistoricalSimulation
from companies_house_abm.abm.scenarios import HistoricalScenario, usual_rules
from companies_house_abm.calibration.scenarios import build_uk_2013_2024
from companies_house_abm.reporting import Estimate

NOTEBOOKS_DIR = Path(__file__).parent.parent / "notebooks"


def _load(notebook: str):
    """Import a notebook and return its app."""
    path = NOTEBOOKS_DIR / f"{notebook}.py"
    spec = importlib.util.spec_from_file_location(f"_{notebook}_nb", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module.app


def test_marimo_finds_nothing_wrong() -> None:
    notebooks = [str(path) for path in sorted(NOTEBOOKS_DIR.glob("*.py"))]
    command = [sys.executable, "-m", "marimo", "check", "--strict", *notebooks]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "notebook",
    [
        "bank_agent",
        "ecosystem",
        "firm_agent",
        "household_agent",
        "housing_market",
        "policy_agents",
    ],
)
def test_notebook_runs(notebook: str) -> None:
    """The other notebooks need data, or have tests of their own below."""
    matplotlib.use("Agg")
    _load(notebook).run()
    plt.close("all")


class TestHistoricalSimulationNotebook:
    """Smoke-test the historical_simulation.py notebook."""

    def test_notebook_parses_as_marimo_app(self):
        """The notebook file should be importable as a Marimo app."""
        notebook_path = NOTEBOOKS_DIR / "historical_simulation.py"
        assert notebook_path.exists(), f"Notebook not found: {notebook_path}"

        spec = importlib.util.spec_from_file_location(
            "_historical_simulation_nb", notebook_path
        )
        assert spec is not None
        module = importlib.util.module_from_spec(spec)
        # Just loading the module validates top-level syntax and marimo decorators
        spec.loader.exec_module(module)  # type: ignore[union-attr]

        # The module should expose a marimo App
        assert hasattr(module, "app"), "Notebook must define a marimo `app`"

    def test_notebook_has_no_multiple_definition_errors(self):
        """After the fix, the notebook must not trigger MarIMO's
        MultipleDefinitionError on export."""

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "marimo",
                "export",
                "script",
                str(NOTEBOOKS_DIR / "historical_simulation.py"),
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"marimo export failed:\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}"
        )

    def test_notebook_core_logic_runs(self):
        """Run the core simulation steps that the notebook performs."""

        # Use a tiny offline scenario (all network calls mocked to fall back)
        with patch(
            "uk_data.adapters.historical_quarterly.get_json",
            side_effect=Exception("offline"),
        ):
            scenario = build_uk_2013_2024()

        # Use a small config so this runs in < 5 s
        config = ModelConfig(
            simulation=SimulationConfig(periods=4, seed=42),
            households=HouseholdConfig(count=100),
            properties=PropertyConfig(count=100, average_price=200_000.0),
            housing_market=HousingMarketConfig(
                backward_expectation_weight=0.65,
                search_intensity=10,
            ),
        )

        short_scenario = dc_replace(
            scenario,
            n_periods=4,
            bank_rate_path=scenario.bank_rate_path[:4],
            mortgage_rate_path=scenario.mortgage_rate_path[:4],
            income_growth_path=scenario.income_growth_path[:4],
            actual_hpi=scenario.actual_hpi[:4],
            actual_transactions=scenario.actual_transactions[:4],
            rules=usual_rules,
        )

        hsim = HistoricalSimulation(short_scenario, base_config=config)
        result = hsim.run()

        # Validate the outputs that the notebook displays
        assert len(result.records) == 4
        assert len(result.simulated_prices) == 4
        summary = result.summary()
        assert "Price correlation" in summary
        assert "Price RMSE" in summary

    def test_notebook_visualization_code_executes(self):
        """The matplotlib chart-building logic should not crash."""

        matplotlib.use("Agg")  # non-interactive backend for CI

        scenario = HistoricalScenario(
            name="notebook_viz_test",
            start_quarter="2020Q1",
            n_periods=4,
            initial_average_price=200_000.0,
            bank_rate_path=[0.001, 0.001, 0.001, 0.001],
            mortgage_rate_path=[0.025, 0.025, 0.025, 0.025],
            income_growth_path=[0.0, 0.005, 0.005, 0.005],
            actual_hpi=[200_000, 202_000, 205_000, 208_000],
        )

        config = ModelConfig(
            simulation=SimulationConfig(periods=4, seed=42),
            households=HouseholdConfig(count=100),
            properties=PropertyConfig(count=100, average_price=200_000.0),
        )

        hsim = HistoricalSimulation(scenario, base_config=config)
        result = hsim.run()

        # Replicate the key chart-building code from the notebook
        quarters = list(range(len(result.records)))
        sim_prices = result.simulated_prices
        act_prices = result.actual_hpi[: len(quarters)]

        fig, ax = plt.subplots(figsize=(10, 4))
        ax.plot(quarters, act_prices, "b-", label="Actual")
        ax.plot(quarters, sim_prices, "r--", label="Simulated")
        for _start, _ in scenario.events:
            if _start < len(quarters):
                ax.axvline(_start, color="grey", linestyle=":", alpha=0.4)
        ax.legend()
        plt.close(fig)  # prevent display in CI


@pytest.fixture(scope="module")
def simulator():
    """The simulator as a module, for the functions in it."""
    path = NOTEBOOKS_DIR / "simulator.py"
    spec = importlib.util.spec_from_file_location("_simulator_nb", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look themselves up here
    spec.loader.exec_module(module)
    yield module
    del sys.modules[spec.name]


@pytest.fixture(scope="module")
def opened(simulator):
    """What the simulator holds when somebody opens it."""
    _, held = simulator.app.run(defs={"pool": None})
    return held


@pytest.fixture
def run(simulator, opened):
    """Run the simulator for some choices, in this process."""

    def _run(model, policies=None, changed=None, usual=None, quarters=8, seeds=2):
        choices = {
            "economy": opened["MODELS"][model],
            "policies": policies or {},
            "changed_settings": changed or {},
            "usual_settings": usual or {},
            "quarters": quarters,
            "seeds": range(seeds),
        }
        _, held = simulator.app.run(defs={"pool": None, **choices})
        return held

    return _run


MODELS = ("Toy UK economy", "Whole economy", "One firm per sector")


class TestSimulatorNotebook:
    """Check simulator.py with every model, policy and kind of setting."""

    def test_every_model_is_tested(self, opened):
        assert tuple(opened["MODELS"]) == MODELS

    def test_opens_with_the_effect_of_a_tax_rise(self, opened):
        assert opened["policies"] == {"income_tax": (32, 1, 24)}
        gdp = opened["effect"].percent("GDP").over(4, 8)
        assert gdp.mean + 2 * gdp.error < 0

    @pytest.mark.parametrize("model", MODELS)
    def test_every_rule_of_a_model_is_offered(self, simulator, opened, model):
        economy = opened["MODELS"][model]
        rules = simulator.usual_rules(economy.start(economy.settings))
        # The banks set the mortgage rate, so it has no usual number to start from
        assert set(rules) - set(opened["LEVERS"]) <= {"mortgage_rate"}

    @pytest.mark.parametrize("model", MODELS)
    def test_a_rule_says_what_its_number_says(self, simulator, opened, model):
        economy = opened["MODELS"][model]
        rules = simulator.usual_rules(economy.start(economy.settings))
        for name in rules.keys() & opened["LEVERS"].keys() - {"rate_rule"}:
            lever = opened["LEVERS"][name]
            number = lever.read(rules[name]) + lever.step
            rule = lever.write(rules[name], number)
            assert lever.read(rule) == pytest.approx(number), name

    @pytest.mark.parametrize("model", MODELS)
    def test_all_policies_at_once(self, simulator, opened, run, model):
        economy = opened["MODELS"][model]
        rules = simulator.usual_rules(economy.start(economy.settings))
        policies = {
            name: (lever.read(rules[name]) + lever.step, 3, 6)
            for name, lever in opened["LEVERS"].items()
            if name in rules
        }
        effect = run(model, policies)["effect"]
        assert set(effect.usual.results) == set(economy.measures)
        gdp = effect.percent("GDP").by_seed
        assert (gdp[:, :2] == 0).all()  # nothing happens before the third quarter
        assert (gdp[:, 2:] != 0).any()

    def test_a_setting_can_differ_in_one_version_or_in_both(self, run):
        changed = {"reprice_probability": 0.9}
        one = run("Toy UK economy", changed=changed)["effect"]
        assert (one.difference("Inflation").by_seed != 0).any()
        assert run("Toy UK economy", changed=changed, usual=changed)["effect"] is None

        policy = {"public_spending": (22.0, 1, 8)}
        both = run("Toy UK economy", policy, changed, changed)["effect"]
        same = one.changed.results["Inflation"]
        np.testing.assert_array_equal(both.usual.results["Inflation"], same)

    @pytest.mark.parametrize(
        ("view", "unit"), [("Difference", "points"), ("Both versions", "%")]
    )
    def test_both_views_draw_every_measure(self, simulator, opened, view, unit):
        names = ("economy", "policies", "changed_settings", "usual_settings")
        choices = {name: opened[name] for name in names}
        shown = simulator.mo.ui.radio(["Difference", "Both versions"], value=view)
        _, held = simulator.app.run(
            defs={
                **choices,
                "pool": None,
                "quarters": 24,
                "seeds": range(2),
                "view": shown,
            }
        )
        charts = [ax for ax in held["figure"].axes if ax.get_visible()]
        measures = opened["economy"].measures
        assert [ax.get_title("left") for ax in charts] == list(measures)
        assert charts[list(measures).index("Unemployment")].texts[0].get_text() == unit

    def test_without_a_change_it_shows_the_economy(self, run):
        held = run("Whole economy")
        assert held["effect"] is None
        assert held["usual_runs"]["GDP"].mean.shape == (8,)

    def test_the_deficit_adds_to_the_debt(self, run):
        """The whole economy records income less spending. The notebook turns it."""
        for model in MODELS[:2]:
            runs = run(model, quarters=12)["usual_runs"]
            assert runs["Government deficit"].over(4, 12).mean > 0

    def test_a_number_that_the_model_refuses_is_explained(self, simulator, opened):
        outputs, _ = simulator.app.run(
            defs={
                "pool": None,
                "economy": opened["MODELS"]["Toy UK economy"],
                "policies": {},
                "changed_settings": {"unemployment": 0.9},
                "usual_settings": {},
                "quarters": 8,
                "seeds": range(2),
            }
        )
        shown = " ".join(output.text for output in outputs if hasattr(output, "text"))
        assert "unemployment must be a fraction" in shown

    def test_settings_come_from_the_model(self, simulator):
        config = ModelConfig()
        found = simulator.numbers(config)
        assert found["banks.capital_requirement"] == config.banks.capital_requirement
        assert found["taylor_rule.active"] is True
        assert "firms.sectors" not in found

        other = {"banks.capital_requirement": 0.2, "banks.count": 3}
        changed = simulator.with_numbers(config, other)
        assert simulator.numbers(changed) == found | other
        assert simulator.with_numbers(config, {}) == config

    @pytest.mark.parametrize(
        ("number", "text"),
        [(0.25, "0.25"), (9065, "9065"), (15_234, "15.23k"), (9.24e11, "924bn")],
    )
    def test_short_numbers(self, simulator, number, text):
        assert simulator.short(number) == text

    def test_a_change_from_zero_has_no_percentage(self, simulator):
        nothing = Estimate(np.array([np.nan, np.nan]))
        assert simulator.with_margin(nothing) == "n/a"
        assert simulator.with_margin(Estimate(np.array([1.0, 2.0])), "+") == (
            "+1.50 ± 1.00"
        )
