"""Tests for the sector-representative one-firm-per-sector ABM."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from typer.testing import CliRunner

from companies_house_abm.abm.agents.firm import Firm
from companies_house_abm.abm.agents.household import Household
from companies_house_abm.abm.sector_model import (
    SECTOR_PROFILES,
    UK_EMPLOYMENT,
    UK_GDP_QUARTERLY,
    SectorGoodsMarket,
    SectorProfile,
    SectorSimulation,
    create_sector_representative_simulation,
    get_sector_profiles,
)
from companies_house_abm.abm.timeline import Timeline
from companies_house_abm.cli import app

# ---------------------------------------------------------------------------
# SectorProfile
# ---------------------------------------------------------------------------


class TestSectorProfile:
    def test_quarterly_turnover(self) -> None:
        p = SectorProfile(
            name="test",
            gdp_share=0.10,
            employment_share=0.10,
            capital_output_ratio=2.0,
        )
        assert p.quarterly_turnover == pytest.approx(UK_GDP_QUARTERLY * 0.10)

    def test_employees(self) -> None:
        p = SectorProfile(
            name="test",
            gdp_share=0.10,
            employment_share=0.10,
            capital_output_ratio=2.0,
        )
        assert p.employees == pytest.approx(UK_EMPLOYMENT * 0.10, rel=0.01)

    def test_capital_is_cor_times_annual_output(self) -> None:
        p = SectorProfile(
            name="test",
            gdp_share=0.10,
            employment_share=0.10,
            capital_output_ratio=3.0,
        )
        assert p.capital == pytest.approx(3.0 * p.quarterly_turnover * 4)

    def test_equity_positive(self) -> None:
        for profile in SECTOR_PROFILES.values():
            assert profile.equity > 0


# ---------------------------------------------------------------------------
# SECTOR_PROFILES constant
# ---------------------------------------------------------------------------


class TestSectorProfilesConstant:
    def test_all_13_sectors_present(self) -> None:
        expected = {
            "agriculture",
            "manufacturing",
            "construction",
            "wholesale_retail",
            "transport",
            "hospitality",
            "information_communication",
            "financial",
            "professional_services",
            "public_admin",
            "education",
            "health",
            "other_services",
        }
        assert set(SECTOR_PROFILES.keys()) == expected

    def test_gdp_shares_are_positive(self) -> None:
        for name, profile in SECTOR_PROFILES.items():
            assert profile.gdp_share > 0, f"{name}: gdp_share must be positive"

    def test_employment_shares_are_positive(self) -> None:
        for name, profile in SECTOR_PROFILES.items():
            assert profile.employment_share > 0, f"{name}: employment_share positive"

    def test_get_sector_profiles_returns_copy(self) -> None:
        p1 = get_sector_profiles()
        p2 = get_sector_profiles()
        assert p1 is not p2
        assert set(p1.keys()) == set(p2.keys())


# ---------------------------------------------------------------------------
# create_sector_representative_simulation
# ---------------------------------------------------------------------------


class TestCreateSectorRepresentativeSimulation:
    def test_creates_13_firms(self) -> None:
        sim = create_sector_representative_simulation(
            n_households=100, n_banks=2, seed=0, periods=5
        )
        assert len(sim.firms) == 13

    def test_one_firm_per_sector(self) -> None:
        sim = create_sector_representative_simulation(
            n_households=100, n_banks=2, seed=0, periods=5
        )
        sectors = [f.sector for f in sim.firms]
        assert len(set(sectors)) == 13  # all unique

    def test_n_households_respected(self) -> None:
        sim = create_sector_representative_simulation(
            n_households=200, n_banks=2, seed=0, periods=5
        )
        assert len(sim.households) == 200

    def test_n_banks_respected(self) -> None:
        sim = create_sector_representative_simulation(
            n_households=100, n_banks=3, seed=0, periods=5
        )
        assert len(sim.banks) == 3

    def test_firms_are_scaled_to_the_households(self) -> None:
        sim = create_sector_representative_simulation(n_households=5_000, seed=0)
        jobs = sum(firm.employees for firm in sim.firms)
        assert jobs == pytest.approx(len(sim.households), abs=5)
        staff = Counter(h.employer_id for h in sim.households if h.employed)
        sales = sum(firm.turnover for firm in sim.firms)
        gdp = sum(p.gdp_share for p in SECTOR_PROFILES.values())
        workforce = sum(p.employment_share for p in SECTOR_PROFILES.values())
        for firm in sim.firms:
            assert firm.employees == staff[str(firm.unique_id)]
            profile = SECTOR_PROFILES[firm.sector]
            share = profile.employment_share / workforce
            assert firm.employees == pytest.approx(share * jobs, abs=1)
            # Farms make less than the average pay, so they charge a little more
            share = profile.gdp_share / gdp
            assert firm.turnover == pytest.approx(share * sales, rel=0.05)

    def test_a_tiny_model_has_a_worker_in_each_sector(self) -> None:
        sim = create_sector_representative_simulation(n_households=50, seed=0)
        assert min(firm.employees for firm in sim.firms) == 1

    def test_markets_wired(self) -> None:
        sim = create_sector_representative_simulation(
            n_households=100, n_banks=2, seed=0, periods=5
        )
        # Markets should be set up (no AttributeError when accessing agents)
        assert sim.goods_market is not None
        assert sim.labor_market is not None
        assert sim.credit_market is not None

    def test_simulation_runs(self) -> None:
        sim = create_sector_representative_simulation(
            n_households=100, n_banks=2, seed=42, periods=5
        )
        result = sim.run(periods=5)
        assert len(result.records) == 5
        for r in result.records:
            assert r.gdp >= 0


# ---------------------------------------------------------------------------
# How the economy develops
# ---------------------------------------------------------------------------


class TestSectorEconomy:
    def test_everything_made_in_the_first_quarter_is_wanted(self) -> None:
        """Otherwise output falls until it matches what people buy."""
        sim = create_sector_representative_simulation(n_households=2_000, seed=0)
        made = sum(firm.turnover for firm in sim.firms)
        records = sim.run(periods=4).records
        for record in records:
            assert record.gdp == pytest.approx(made, rel=0.02)
        deficit = -sum(r.government_deficit for r in records)
        target = sim.config.fiscal_rule.deficit_target
        assert deficit / sum(r.gdp for r in records) == pytest.approx(target, abs=0.01)

    @pytest.mark.parametrize("seed", [1, 2, 3])
    def test_no_sector_disappears(self, seed: int) -> None:
        sim = create_sector_representative_simulation(n_households=2_000, seed=seed)
        before = [(firm.turnover, firm.employees) for firm in sim.firms]
        records = sim.run(periods=60).records
        assert max(r.unemployment_rate for r in records) < 0.06
        sales = sum(firm.turnover for firm in sim.firms)
        for firm, (turnover, employees) in zip(sim.firms, before, strict=True):
            share = turnover / sum(t for t, _ in before)
            assert firm.turnover / sales == pytest.approx(share, rel=0.15)
            assert firm.employees == pytest.approx(employees, rel=0.35)

    def test_it_recovers_from_a_shock(self) -> None:
        cut = Timeline(0.40).during(4, 8, 0.30)
        sim = create_sector_representative_simulation(
            n_households=2_000, seed=1, public_spending=cut
        )
        unemployed = [r.unemployment_rate for r in sim.run(periods=40).records]
        assert max(unemployed[4:12]) > 0.08
        assert max(unemployed[-8:]) < 0.06


class TestSectorGoodsMarket:
    @staticmethod
    def _sales(prices: list[float], stock: list[float]) -> list[float]:
        """Return what two sectors sell to people with 1,000 to spend."""
        model = SectorSimulation()
        firms = [Firm(model, turnover=turnover) for turnover in (300.0, 100.0)]
        for firm, price, goods in zip(firms, prices, stock, strict=True):
            firm.price, firm.inventory = price, goods / price
        buyer = Household(model)
        buyer.consumption = 1_000.0
        market = SectorGoodsMarket(model)
        market.set_agents(firms, [buyer])
        market.clear()
        assert buyer.consumption == pytest.approx(market.total_sales)
        assert all(0 < firm.markup < 1 for firm in firms)
        return [firm.turnover for firm in firms]

    def test_buyers_do_not_leave_a_dearer_sector(self) -> None:
        sales = self._sales(prices=[5.0, 1.0], stock=[2_000.0, 2_000.0])
        assert sales == pytest.approx([750.0, 250.0])

    def test_they_spend_elsewhere_if_it_is_sold_out(self) -> None:
        assert self._sales([1.0, 1.0], [600.0, 2_000.0]) == pytest.approx([600, 400])
        # An empty stock does not send the price through the roof
        assert self._sales([1.0, 1.0], [0.0, 2_000.0]) == pytest.approx([0, 1_000])


# ---------------------------------------------------------------------------
# CLI integration: run-sector-model command
# ---------------------------------------------------------------------------


class TestRunSectorModelCli:
    def test_creates_csv_output(self, tmp_path: Path) -> None:

        runner = CliRunner()
        result = runner.invoke(
            app,
            [
                "run-sector-model",
                "--output",
                str(tmp_path),
                "--periods",
                "5",
                "--households",
                "50",
                "--banks",
                "2",
                "--no-evaluate",
            ],
        )
        assert result.exit_code == 0, result.output
        csv_file = tmp_path / "sector_model_results.csv"
        assert csv_file.exists()
        lines = csv_file.read_text().splitlines()
        assert len(lines) == 6  # header + 5 periods

    def test_sector_summary_in_output(self, tmp_path: Path) -> None:

        runner = CliRunner()
        result = runner.invoke(
            app,
            [
                "run-sector-model",
                "--output",
                str(tmp_path),
                "--periods",
                "3",
                "--households",
                "50",
                "--banks",
                "2",
                "--no-evaluate",
            ],
        )
        assert result.exit_code == 0, result.output
        assert "manufacturing" in result.output
        assert "financial" in result.output

    def test_evaluate_writes_report(self, tmp_path: Path) -> None:

        runner = CliRunner()
        result = runner.invoke(
            app,
            [
                "run-sector-model",
                "--output",
                str(tmp_path),
                "--periods",
                "5",
                "--households",
                "50",
                "--banks",
                "2",
                "--evaluate",
                "--warm-up",
                "0",
            ],
        )
        assert result.exit_code == 0, result.output
        report_file = tmp_path / "sector_evaluation_report.json"
        assert report_file.exists()
        assert "Evaluation Report" in result.output
