"""Tests for the regional data adapter, using small stand-ins for each file."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import polars as pl
import pytest

from uk_data.adapters import regional

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def sheets(monkeypatch):
    """Serve spreadsheet rows from a dictionary instead of real files."""
    content: dict[str, list[list[str | None]]] = {}

    def read(_path, *, sheet_name=None, sheet_id=None, **_options):
        frames = {
            name: pl.DataFrame(
                rows, schema=[f"c{i}" for i in range(len(rows[0]))], orient="row"
            )
            for name, rows in content.items()
        }
        return frames if sheet_id == 0 else frames[sheet_name]

    monkeypatch.setattr(pl, "read_excel", read)
    monkeypatch.setattr(regional, "_file", lambda name, folder: folder / name)
    return content


def _write_councils(folder: Path) -> None:
    services = ["trans", "csc", "asc", "hous", "cul", "env", "plan", "cen", "oth"]
    header = ["year_ending", "ONS_code", "LA_LGF_code", "status", "LA_class"]
    header += [f"RS_{s}_net_exp" for s in services]
    councils = [
        ("E10000025", "E3120", "submitted", "Shire County", 1000),
        ("E07000177", "E3131", "submitted", "Shire District", 500),
        ("E09000002", "E5030", "submitted", "London", 2000),
        ("E06000063", "E0901", "submitted", "Unitary Authority", 3000),
        ("E06000064", "E0902", "submitted", "Unitary Authority", 4000),
        ("E09000001", "E5010", "submitted", "London", 9000),
        ("E92000001", "Eng", "total", "Eng", 99000),
    ]
    rows = [["202003", *c[:4], *([str(c[4])] * len(services))] for c in councils]
    lines = [",".join(r) for r in [header, *rows]]
    (folder / "council_2017_on.csv").write_text("\n".join(lines))


class TestDownload:
    def test_downloads_once(self, tmp_path):
        with patch.object(regional, "get_bytes", return_value=b"data") as get:
            first = regional._file("wealth.xlsx", tmp_path / "new")
            second = regional._file("wealth.xlsx", tmp_path / "new")
        assert first == second
        assert first.read_bytes() == b"data"
        assert get.call_count == 1
        assert [p.name for p in first.parent.iterdir()] == ["wealth.xlsx"]


class TestSheet:
    def test_skips_notes_and_names_repeated_columns(self, sheets, tmp_path):
        sheets["S"] = [
            ["A title", None, None, None],
            ["Code", "Interest", "Interest", None],
            ["E1", "1", "2", "3"],
        ]
        table = regional._sheet(tmp_path, "S", "Code")
        assert table.columns == ["Code", "Interest", "column_2", "column_3"]
        assert table.rows() == [("E1", "1", "2", "3")]


class TestIncome:
    def test_joins_income_people_and_benefits(self, sheets, tmp_path):
        keys = ["Region", "LAD code", "LAD name"]
        place = ["Yorkshire and The Humber", "E08000035", "Leeds"]
        note = ["Some notes", None, None, None, None]
        sheets["Table 1"] = [note[:4], [*keys, "1997"], [*place, "7000"]]
        sheets["Table 2"] = [note[:4], [*keys, "1997"], [*place, "700000"]]
        sheets["Table 7"] = [
            note,
            [*keys, "Transaction", "1997"],
            [*place, "Social contributions/Social benefits paid", "1"],
            [*place, "Imputed social contributions/Social benefits received", "900"],
        ]
        assert regional.fetch_income(tmp_path).to_dicts() == [
            {
                "region": "Yorkshire",
                "code": "E08000035",
                "name": "Leeds",
                "year": 1997,
                "income": 7000.0,
                "population": 700000.0,
                "benefits": 900.0,
            }
        ]


class TestWealth:
    def test_adjusts_for_inflation_and_drops_the_overlapping_wave(
        self, sheets, tmp_path
    ):
        sheets["Table 2.15"] = [
            ["Title", None, None],
            ["Wave", "Period", "Deflator"],
            ["Wave 1", "July 2006 - June 2008", "1.5"],
            ["Wave 5", "July 2014 - June 2016", "1.1"],
            ["Round 8", "April 2020 - March 2022", "1"],
            ["Source: ONS", None, None],
        ]
        sheets["Table 2.8"] = [
            [None, None, "2006", "2014", "2020"],
            ["Total Wealth\n50th percentile", "London", "100", "300", "400"],
            [None, "Yorkshire & the Humber", "10", "30", "40"],
            ["Weighted Frequency", "London", "5", "5", "5"],
        ]
        sheets["Table 2.7"] = [
            [None, None, "2006", "2014", "2020"],
            ["Aggregate property wealth (net)\n(£ millions)", "London", "1", "2", "3"],
            ["Aggregate property wealth (net)\n(%)", "London", "50", "50", "50"],
        ]
        sheets["Table 2.3"] = [
            ["Gini Coefficient (1)", "Total Wealth", "0.61", "0.63", "0.59"],
            ["Unweighted Frequency", "Total Wealth", "900", "900", "900"],
        ]
        wealth, parts, gini = regional.fetch_wealth(tmp_path)
        assert sorted(wealth.select("region", "measure", "wealth").rows()) == [
            ("London", "p50", 150.0),
            ("London", "p50", 400.0),
            ("Yorkshire", "p50", 15.0),
            ("Yorkshire", "p50", 40.0),
        ]
        assert parts.select("region", "part", "wealth").rows() == [
            ("London", "property", 300_000.0),
            ("London", "property", 600_000.0),
        ]
        assert gini["gini"].to_list() == [0.61, 0.59]


class TestHealthyLife:
    def test_keeps_birth_and_derives_the_error(self, sheets, tmp_path):
        header = ["Period", "Area type", "Area code", "Area name", "Sex"]
        header += ["Age group", "HLE", "LCI", "UCI"]
        area = ["2011 to 2013", "Local Areas", "E06000001", "Hartlepool", "Male"]
        sheets["1"] = [
            header,
            [*area, "<1", "56", "54.04", "57.96"],
            [*area, "01 to 04", "55", "54", "57"],
        ]
        table = regional.fetch_healthy_life(tmp_path)
        assert table["years"].to_list() == [56.0]
        assert table["error"][0] == pytest.approx(1.0)


class TestPopulation:
    def test_groups_ages(self, sheets, tmp_path):
        ages = [("15", "1"), ("16", "2"), ("64", "4"), ("65", "8"), ("90", "16")]
        sheets["MYEB1"] = [
            ["ladcode23", "age", "population_2011"],
            *(["E06000001", age, people] for age, people in ages),
        ]
        row = regional.fetch_population(tmp_path).row(0, named=True)
        assert (row["under_16"], row["working_age"], row["over_64"]) == (1, 6, 24)

    def test_reasons_for_change(self, sheets, tmp_path):
        sheets["MYEB3"] = [
            [
                *("ladcode23", "births_2012", "natchange_2012"),
                *("internal_net_2012", "international_net_2012"),
            ],
            ["E06000001", "1146", "235", "-2", "55"],
        ]
        assert regional.fetch_population_change(tmp_path).to_dicts() == [
            {
                "code": "E06000001",
                "year": 2012,
                "natural": 235.0,
                "within_uk": -2.0,
                "abroad": 55.0,
            }
        ]


class TestCensus:
    def test_counts_people_and_updates_old_codes(self, tmp_path):
        figures = {"education": (6, 30), "birthplace": (100, 90), "ethnicity": (1, 80)}
        for name, (cell, people) in figures.items():
            (tmp_path / f"census_{name}.csv").write_text(
                "GEOGRAPHY_CODE,CELL,OBS_VALUE\n"
                f"E06000048,0,100\nE06000048,{cell},{people}\n"
            )
        assert regional.fetch_census(tmp_path).to_dicts() == [
            {
                "code": "E06000057",
                "adults": 100,
                "graduates": 30,
                "residents": 100,
                "born_abroad": 10,
                "ethnic_minority": 20,
            }
        ]


class TestCouncils:
    @pytest.mark.usefixtures("sheets")
    def test_areas_join_counties_and_reorganised_councils(self, tmp_path):
        _write_councils(tmp_path)
        areas = dict(regional.fetch_council_areas(tmp_path).iter_rows())
        assert areas == {
            "E10000025": "E31",
            "E07000177": "E31",
            "E09000002": "E5030",  # a London borough, not a district
            "E06000063": "E09",
            "E06000064": "E09",
        }

    def test_spending_covers_both_files(self, sheets, tmp_path):
        _write_councils(tmp_path)
        names = [old for old, _ in regional._SERVICES.values()]
        sheets["RS LA Data 2010-11 (1)"] = [
            ["E-code", "Class", "Education services", *names],
            ["E0920", "SC", "1", *["6000"] * len(names)],
            ["E0931", "SD", "1", *["1000"] * len(names)],
            ["E6301", "O", "1", *["5000"] * len(names)],
            [None, None, "1", *["9000"] * len(names)],
        ]
        table = regional.fetch_council_spending(tmp_path)
        spending = {row[:3]: row[3] for row in table.iter_rows()}
        assert spending["E09", 2010, "housing"] == 7.0
        assert spending["E09", 2019, "housing"] == 7.0
        assert spending["E31", 2019, "social care"] == 3.0  # children and adults
        assert {area for area, *_ in spending} == {"E09", "E31", "E5030"}


class TestPublicSpending:
    def test_uses_the_newest_edition_for_each_year(self, monkeypatch, tmp_path):
        header = ["HMT Function", "ID/non-ID", "CAP or CUR", "ITL Region"]
        editions = {
            "public_2009.xlsx": (["2012-13", "2013-14"], "1000"),
            "public_2013.xlsx": (["2013-14", "2017-18"], "2000"),
            "public_2018.xlsx": (["2018-19", "2021-22"], "3000"),
            "public_2021.xlsx": (["2021-22", "2022-23"], "4000"),
        }

        def read(path, *, sheet_id=None, **_options):
            years, amount = editions[path.name]
            rows = [
                [*header, *years],
                ["7. Health", "ID", "TES_CAP", "ENGLAND_London", amount, amount],
                ["4. of which: transport", "ID", "CUR", "ENGLAND_East", "0", "0"],
                ["7. Health", "NON-ID", "CAP", "ENGLAND_London", amount, amount],
                ["7. Health", "ID", "CAP", "OUTSIDE UK", amount, amount],
            ]
            frame = pl.DataFrame(rows, schema=list("abcdef"), orient="row")
            return {"CRA database": frame} if sheet_id == 0 else frame

        monkeypatch.setattr(pl, "read_excel", read)
        monkeypatch.setattr(regional, "_file", lambda name, folder: folder / name)
        table = regional.fetch_public_spending(tmp_path)
        london = table.filter(pl.col("region") == "London")
        assert london.select("function", "kind").unique().rows() == [
            ("Health", "capital")
        ]
        assert dict(london.select("year", "spending").iter_rows()) == {
            2012: 1.0,
            2013: 2.0,
            2017: 2.0,
            2018: 3.0,
            2021: 4.0,
            2022: 4.0,
        }
        assert set(table["region"]) == {"London", "East of England"}


class TestPrices:
    def test_reads_years(self):
        page = {"years": [{"date": "2015", "value": "100.0"}]}
        with patch.object(regional, "get_json", return_value=page):
            assert regional.fetch_prices() == {2015: 100.0}
