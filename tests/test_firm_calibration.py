"""Company accounts must reach the firms of the model, without their errors."""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import TYPE_CHECKING

import numpy as np
import polars as pl
import pytest
from typer.testing import CliRunner

from companies_house_abm.abm.config import (
    PERCENTILES,
    FirmConfig,
    FirmProfile,
    HouseholdConfig,
    ModelConfig,
    load_config,
)
from companies_house_abm.abm.model import Simulation
from companies_house_abm.calibration.firms import (
    ACCOUNTS_YEAR,
    UK_EMPLOYERS,
    calibrate_firms,
    firm_size_exponent,
    measure_firms,
)
from companies_house_abm.cli import app
from companies_house_abm.webapp.app import _config_to_params, _params_to_config

if TYPE_CHECKING:
    from pathlib import Path

_AMOUNTS = (
    "tangible_fixed_assets",
    "cash_bank_in_hand",
    "current_assets",
    "creditors_due_within_one_year",
    "creditors_due_after_one_year",
    "shareholder_funds",
    "staff_costs",
    "turnover_gross_operating_revenue",
    "profit_loss_for_period",
)


def _company(employees: float, sic: str = "62020", **amounts: float) -> dict:
    values = dict.fromkeys(_AMOUNTS) | {"shareholder_funds": 1000.5 * employees}
    return {"employees": employees, "sic": sic} | values | amounts


def _save(companies: list[dict], folder: Path) -> tuple[Path, Path]:
    """Write accounts and SIC codes for companies numbered from 00000000."""
    year_end = date(ACCOUNTS_YEAR, 12, 31)
    frame = pl.DataFrame(companies, infer_schema_length=None).with_columns(
        pl.col(_AMOUNTS).cast(pl.Float64),
        company_id=pl.Series([f"{i:08d}" for i in range(len(companies))]),
        balance_sheet_date=year_end,
        period_end=year_end,
        company_dormant=False,
        error=pl.lit(None, pl.Utf8),
    )
    accounts, codes = folder / "accounts.parquet", folder / "sic.parquet"
    frame.drop("sic").rename(
        {"employees": "average_number_employees_during_period"}
    ).write_parquet(accounts)
    frame.select(
        companies_house_registered_number="company_id", sic_code="sic"
    ).write_parquet(codes)
    return accounts, codes


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    builders = [_company(4, "41100", cash_bank_in_hand=4000)] * 30
    shops = [_company(20, "47110", cash_bank_in_hand=10_000)] * 5
    factories = [_company(n, "25620", cash_bank_in_hand=5 * n) for n in (100, 400)]
    return _save(builders + shops + factories, tmp_path)


class TestMeasureFirms:
    def test_size_bands_match_the_official_counts(self, files) -> None:
        firms = measure_firms(*files)
        weights = dict(firms.group_by("employees").agg(pl.sum("weight")).rows())
        assert weights == pytest.approx(
            dict(zip((4, 20, 100, 400), UK_EMPLOYERS.values(), strict=True))
        )

    @pytest.mark.parametrize(
        "mistake",
        [
            pytest.param(_company(833_000), id="multiplied by a thousand"),
            pytest.param(
                _company(361_699, current_assets=361_699), id="an amount of money"
            ),
            pytest.param(
                _company(14_431_364, shareholder_funds=37_020), id="company number"
            ),
            pytest.param(_company(1234, staff_costs=30_000), id="pay is too low"),
        ],
    )
    def test_impossible_employees_are_dropped(self, mistake, tmp_path: Path) -> None:
        real = _company(1235, staff_costs=30_000_000)
        firms = measure_firms(*_save([mistake, real], tmp_path))
        assert firms["employees"].to_list() == [1235]

    def test_a_director_alone_is_not_an_employer(self, tmp_path: Path) -> None:
        firms = measure_firms(*_save([_company(1), _company(2)], tmp_path))
        assert firms["employees"].to_list() == [2]

    def test_exponent_of_a_known_power_law(self) -> None:
        sizes = np.round(9.5 * (1 + np.random.default_rng(0).pareto(1.3, 50_000)))
        firms = pl.DataFrame({"employees": sizes, "weight": 1.0})
        assert firm_size_exponent(firms) == pytest.approx(1.3, abs=0.03)


class TestCalibrateFirms:
    def test_profiles_describe_each_sector(self, files) -> None:
        profiles = {p.sector: p for p in calibrate_firms(None, *files).profiles}
        assert set(profiles) == {"construction", "wholesale_retail", "manufacturing"}
        assert profiles["construction"].employees == (4.0,) * len(PERCENTILES)
        assert profiles["wholesale_retail"].cash == (500.0,) * len(PERCENTILES)
        assert profiles["construction"].share == pytest.approx(0.8145, abs=1e-3)

    def test_missing_files_leave_the_settings_alone(self, tmp_path: Path) -> None:
        base = FirmConfig(sample_size=7)
        nowhere = tmp_path / "nothing.parquet"
        assert calibrate_firms(base, nowhere, nowhere) == base

    def test_calibrate_command(self, files, tmp_path: Path) -> None:
        output = tmp_path / "calibrated.yml"
        accounts, codes = map(str, files)
        arguments = ["-o", str(output), "--accounts", accounts, "--sic-file", codes]
        result = CliRunner().invoke(app, ["calibrate", *arguments])
        assert result.exit_code == 0, result.output
        assert load_config(output).firms == calibrate_firms(load_config().firms, *files)


class TestFirmsInTheModel:
    @pytest.fixture(scope="class")
    @staticmethod
    def simulation() -> Simulation:
        return Simulation.from_config()

    def test_default_settings_hold_measured_firms(self) -> None:
        firms = load_config().firms
        assert [p.sector for p in firms.profiles] == list(firms.sectors)
        assert sum(p.share for p in firms.profiles) == pytest.approx(1, abs=0.001)
        for profile in firms.profiles:
            for values in (profile.employees, profile.cash):
                assert len(values) == len(PERCENTILES)
                assert list(values) == sorted(values)

    def test_used_without_any_settings(self) -> None:
        assert Simulation().config.firms.profiles

    def test_sectors_have_their_measured_share(self, simulation) -> None:
        firms = simulation.firms
        count = Counter(firm.sector for firm in firms)
        for profile in simulation.config.firms.profiles:
            expected = profile.share * len(firms)
            assert count[profile.sector] == pytest.approx(expected, abs=1)

    def test_there_is_a_job_for_everyone(self, simulation) -> None:
        jobs = [firm.employees for firm in simulation.firms]
        assert sum(jobs) == len(simulation.households)
        assert min(jobs) >= 1
        assert max(jobs) > 50  # a few large firms, as in the accounts

    def test_sizes_and_cash_come_from_the_profile(self) -> None:
        profile = FirmProfile("health", employees=(3,) * 8, cash=(100,) * 8)
        config = ModelConfig(
            firms=FirmConfig(sample_size=10, profiles=(profile,)),
            households=HouseholdConfig(count=1000),
        )
        simulation = Simulation(config)
        simulation.initialize_agents()
        for firm in simulation.firms:
            assert firm.sector == "health"
            assert firm.employees == pytest.approx(100, abs=40)
            assert firm.cash == pytest.approx(100 * firm.employees)

    def test_web_app_uses_measured_firms(self) -> None:
        config = load_config()
        params = _config_to_params(config)
        assert _params_to_config(params).firms.profiles == config.firms.profiles
