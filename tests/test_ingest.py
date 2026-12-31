"""Tests for building, searching and adding to the accounts file."""

from __future__ import annotations

import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import httpx
import polars as pl
import pytest
from typer.testing import CliRunner

from companies_house.cli import app
from companies_house.ingest.xbrl import (
    build_dataset,
    download_daily_files,
    find_archives,
    iter_archives,
)
from companies_house.schema import COMPANIES_HOUSE_SCHEMA, DEDUP_COLUMNS
from companies_house.storage import (
    add_accounts,
    default_accounts_path,
    merge_parts,
    query_accounts,
)
from uk_data.api.client import CompaniesHouseClient

# NO_COLOR=1 prevents ANSI colour codes. FORCE_COLOR=None *deletes* the key
# from os.environ during each test invocation (Click CliRunner treats a None
# value as "unset this variable"). This is necessary because CI sets
# FORCE_COLOR=1 globally; when FORCE_COLOR is merely set to "" Rich still sees
# the key present in os.environ via `if "FORCE_COLOR" in os.environ`, which
# some code paths use to force colour output regardless of the value, splitting
# option names like --zip-dir across ANSI escape sequences and breaking
# substring assertions such as `"zip-dir" in result.stdout`.
runner = CliRunner(env={"NO_COLOR": "1", "FORCE_COLOR": None})

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_COLUMNS = tuple(COMPANIES_HOUSE_SCHEMA.keys())


def _make_row(**overrides: object) -> tuple:
    """Build a row tuple with sensible defaults, applying overrides by column name."""
    defaults: dict[str, object] = {
        "run_code": "R001",
        "company_id": "00000001",
        "date": datetime.date(2024, 1, 15),
        "file_type": "html",
        "taxonomy": "uk-gaap",
        "balance_sheet_date": datetime.date(2023, 12, 31),
        "companies_house_registered_number": "00000001",
        "entity_current_legal_name": "Test Co",
        "company_dormant": False,
        "average_number_employees_during_period": Decimal("10.00"),
        "period_start": datetime.date(2023, 1, 1),
        "period_end": datetime.date(2023, 12, 31),
        "tangible_fixed_assets": Decimal("1000.00"),
        "debtors": Decimal("500.00"),
        "cash_bank_in_hand": Decimal("200.00"),
        "current_assets": Decimal("700.00"),
        "creditors_due_within_one_year": Decimal("300.00"),
        "creditors_due_after_one_year": Decimal("100.00"),
        "net_current_assets_liabilities": Decimal("400.00"),
        "total_assets_less_current_liabilities": Decimal("1400.00"),
        "net_assets_liabilities_including_pension_asset_liability": Decimal("1300.00"),
        "called_up_share_capital": Decimal("100.00"),
        "profit_loss_account_reserve": Decimal("1200.00"),
        "shareholder_funds": Decimal("1300.00"),
        "turnover_gross_operating_revenue": Decimal("5000.00"),
        "other_operating_income": Decimal("0.00"),
        "cost_sales": Decimal("2000.00"),
        "gross_profit_loss": Decimal("3000.00"),
        "administrative_expenses": Decimal("500.00"),
        "raw_materials_consumables": Decimal("0.00"),
        "staff_costs": Decimal("1000.00"),
        "depreciation_other_amounts_written_off_tangible_intangible_fixed_assets": Decimal(  # noqa: E501
            "200.00"
        ),
        "other_operating_charges_format2": Decimal("0.00"),
        "operating_profit_loss": Decimal("1300.00"),
        "profit_loss_on_ordinary_activities_before_tax": Decimal("1300.00"),
        "tax_on_profit_or_loss_on_ordinary_activities": Decimal("260.00"),
        "profit_loss_for_period": Decimal("1040.00"),
        "error": None,
        "zip_url": "http://example.com/test.zip",
    }
    defaults.update(overrides)
    return tuple(defaults[col] for col in _COLUMNS)


def _make_df(rows: list[tuple]) -> pl.DataFrame:
    """Build a DataFrame from row tuples using the standard schema."""
    return pl.DataFrame(rows, orient="row", schema=COMPANIES_HOUSE_SCHEMA)


def _filing(shareholder_funds: int = 100, date: str = "2023-12-31") -> str:
    """A minimal old-style filing that the real reader understands."""
    return (
        '<xbrl xmlns:pt="http://www.xbrl.org/uk/fr/gaap/pt/2004-12-01">'
        f'<context id="c"><period><instant>{date}</instant></period></context>'
        f'<pt:BalanceSheetDate contextRef="c">{date}</pt:BalanceSheetDate>'
        f'<pt:ShareholderFunds contextRef="c">{shareholder_funds}</pt:ShareholderFunds>'
        "</xbrl>"
    )


def _write_zip(path: Path, *companies: str, **filings: str) -> Path:
    """Write a ZIP with a filing for each company, plus any given by name."""
    with ZipFile(path, "w") as archive:
        for company in companies:
            archive.writestr(f"Prod224_0001_{company}_20231231.xml", _filing())
        for name, content in filings.items():
            archive.writestr(f"{name}.xml", content)
    return path


def _read(*zip_paths: Path, workers: int = 1) -> pl.DataFrame:
    """Read archives into one table."""
    frames = [frame for _, frame in iter_archives(zip_paths, workers=workers)]
    return pl.concat([pl.DataFrame(schema=COMPANIES_HOUSE_SCHEMA), *frames])


# ---------------------------------------------------------------------------
# TestSchema
# ---------------------------------------------------------------------------


class TestSchema:
    def test_column_count(self):
        assert len(COMPANIES_HOUSE_SCHEMA) == 39

    def test_date_columns_are_date_type(self):
        for col in ("date", "balance_sheet_date", "period_start", "period_end"):
            assert COMPANIES_HOUSE_SCHEMA[col] == pl.Date

    def test_dedup_columns_exist_in_schema(self):
        for col in DEDUP_COLUMNS:
            assert col in COMPANIES_HOUSE_SCHEMA


# ---------------------------------------------------------------------------
# TestFindArchives
# ---------------------------------------------------------------------------


class TestFindArchives:
    def test_ordered_by_publication(self, tmp_path: Path):
        monthly, daily = tmp_path / "monthly", tmp_path / "daily"
        expected = [
            monthly / "Accounts_Monthly_Data-JanToDec2008.zip",
            monthly / "Accounts_Monthly_Data-April2010.zip",
            monthly / "Accounts_Monthly_Data-July2023 .zip",
            monthly / "Accounts_Monthly_Data-November2023.zip",
            daily / "Accounts_Bulk_Data-2023-12-01.zip",
            daily / "Accounts_Bulk_Data-2024-01-03.zip",
        ]
        for path in reversed(expected):
            path.parent.mkdir(exist_ok=True)
            path.touch()
        assert find_archives(daily, monthly) == expected


# ---------------------------------------------------------------------------
# TestIterArchives
# ---------------------------------------------------------------------------


class TestIterArchives:
    def test_processes_zip_files(self, tmp_path: Path):
        zip_path = _write_zip(tmp_path / "test.zip", "A", "B")
        result = _read(zip_path)
        assert result["company_id"].to_list() == ["A", "B"]
        assert result["shareholder_funds"].to_list() == [100, 100]
        assert set(result["zip_url"]) == {str(zip_path)}
        assert result.schema == COMPANIES_HOUSE_SCHEMA

    def test_corrupt_zip_skipped(self, tmp_path: Path):
        bad = tmp_path / "bad.zip"
        bad.write_bytes(b"not a zip")
        good = _write_zip(tmp_path / "good.zip", "A")
        assert len(_read(bad, good)) == 1
        assert _read(bad).schema == COMPANIES_HOUSE_SCHEMA

    def test_damaged_member_skipped(self, tmp_path: Path):
        zip_path = _write_zip(tmp_path / "test.zip", "A", "B")
        content = zip_path.read_bytes()
        zip_path.write_bytes(content.replace(b">100<", b">999<", 1))
        assert _read(zip_path)["company_id"].to_list() == ["B"]

    def test_other_files_ignored(self, tmp_path: Path):
        zip_path = _write_zip(tmp_path / "test.zip", "A", readme="hello")
        assert len(_read(zip_path)) == 1

    def test_empty_list_returns_empty_df(self):
        result = _read()
        assert len(result) == 0
        assert result.schema == COMPANIES_HOUSE_SCHEMA

    def test_same_rows_from_several_processes(self, tmp_path: Path):
        paths = [
            _write_zip(tmp_path / f"{n}.zip", *(f"{n}{i}" for i in range(25)))
            for n in range(3)
        ]
        with patch("companies_house.ingest.xbrl._BATCH_SIZE", 10):
            several = _read(*paths, workers=2)
        assert several.equals(_read(*paths, workers=1))
        assert len(several) == 75


# ---------------------------------------------------------------------------
# TestBuildDataset
# ---------------------------------------------------------------------------


class TestBuildDataset:
    def test_later_filing_wins(self, tmp_path: Path):
        name = "Prod224_0001_A_20231231"
        first = _write_zip(tmp_path / "1.zip", "B", **{name: _filing(1)})
        second = _write_zip(tmp_path / "2.zip", **{name: _filing(2)})
        output = tmp_path / "out.parquet"
        assert build_dataset([first, second], output, tmp_path / "parts") == 2
        result = pl.read_parquet(output)
        assert result.schema == COMPANIES_HOUSE_SCHEMA
        funds = dict(result.select("company_id", "shareholder_funds").iter_rows())
        assert funds == {"A": 2, "B": 100}

    def test_revised_filing_wins(self, tmp_path: Path):
        name = "Prod223_0001_A_20231231"
        revised = f"{name}_revised_20240102030405"
        zip_path = _write_zip(
            tmp_path / "1.zip", **{revised: _filing(2), name: _filing(1)}
        )
        output = tmp_path / "out.parquet"
        build_dataset([zip_path], output, tmp_path / "parts")
        assert pl.read_parquet(output)["shareholder_funds"].to_list() == [2]

    def test_only_reads_new_archives(self, tmp_path: Path):
        output, parts = tmp_path / "out.parquet", tmp_path / "parts"
        first = _write_zip(tmp_path / "1.zip", "A")
        build_dataset([first], output, parts)
        first.write_bytes(b"would fail if read again")
        second = _write_zip(tmp_path / "2.zip", "B")
        assert build_dataset([first, second], output, parts) == 2

    def test_same_name_twice_is_an_error(self, tmp_path: Path):
        (tmp_path / "other").mkdir()
        paths = [_write_zip(tmp_path / d / "1.zip", "A") for d in (".", "other")]
        with pytest.raises(ValueError, match="same file name"):
            build_dataset(paths, tmp_path / "out.parquet", tmp_path / "parts")

    def test_nothing_readable(self, tmp_path: Path):
        bad = tmp_path / "bad.zip"
        bad.write_bytes(b"not a zip")
        output = tmp_path / "out.parquet"
        assert build_dataset([bad], output, tmp_path / "parts") == 0
        assert pl.read_parquet(output).schema == COMPANIES_HOUSE_SCHEMA

    def test_command(self, tmp_path: Path):
        _write_zip(tmp_path / "1.zip", "A")
        output = tmp_path / "out.parquet"
        result = runner.invoke(app, ["build", str(tmp_path), "-o", str(output)])
        assert result.exit_code == 0, result.output
        assert "Done. 1 rows" in result.stdout

    def test_command_without_archives(self, tmp_path: Path):
        output = str(tmp_path / "out.parquet")
        for directory in (tmp_path, tmp_path / "missing"):
            result = runner.invoke(app, ["build", str(directory), "-o", output])
            assert result.exit_code != 0

    def test_command_downloads_first(self, tmp_path: Path):
        folder, output = tmp_path / "daily", tmp_path / "out.parquet"
        with _official_files(tmp_path, "2026-12-30"):
            result = runner.invoke(
                app, ["build", "--download", str(folder), "-o", str(output)]
            )
        assert result.exit_code == 0, result.output
        assert pl.read_parquet(output)["company_id"].to_list() == ["00000001"]


# ---------------------------------------------------------------------------
# TestDownloadDailyFiles
# ---------------------------------------------------------------------------


def _official_files(tmp_path: Path, *days: str):
    """Pretend that Companies House offers a daily file for each of *days*."""
    base = "https://ch.test/Accounts_Bulk_Data-"
    files = [(datetime.date.fromisoformat(day), f"{base}{day}.zip") for day in days]
    return patch.multiple(
        "companies_house.ingest.xbrl",
        accounts_files=lambda: files,
        download_accounts_file=lambda _: _write_zip(tmp_path / "tmp.zip", "00000001"),
    )


class TestDownloadDailyFiles:
    def test_only_new_files(self, tmp_path: Path):
        folder = tmp_path / "daily"
        with _official_files(tmp_path, "2026-12-29"):
            download_daily_files(folder)
        with _official_files(tmp_path, "2026-12-29", "2026-12-30"):
            new = download_daily_files(folder)
        assert [path.name for path in new] == ["Accounts_Bulk_Data-2026-12-30.zip"]
        assert len(list(folder.iterdir())) == 2
        assert not (tmp_path / "tmp.zip").exists()


# ---------------------------------------------------------------------------
# TestStorage
# ---------------------------------------------------------------------------


class TestStorage:
    def test_add_replaces_same_period(self, tmp_path: Path):
        path = tmp_path / "accounts.parquet"
        assert add_accounts(_make_df([_make_row(), _make_row(company_id="2")]), path)
        assert add_accounts(_make_df([_make_row(debtors=Decimal(7))]), path) == 2
        debtors = dict(pl.read_parquet(path).select("company_id", "debtors").rows())
        assert debtors == {"00000001": Decimal(7), "2": Decimal(500)}

    def test_sorted_by_company_with_the_last_row_kept(self, tmp_path: Path):
        folder = tmp_path / "it's here"
        folder.mkdir()
        parts = [folder / "z.parquet", folder / "a.parquet"]
        companies = [("3", 5), ("1", 5), ("3", 6)], [("2", 5), ("1", 7)]
        for part, rows in zip(parts, companies, strict=True):
            _make_df(
                [_make_row(company_id=c, debtors=Decimal(d)) for c, d in rows]
            ).write_parquet(part)
        assert merge_parts(parts, folder / "all.parquet") == 3
        merged = pl.read_parquet(folder / "all.parquet")
        assert merged.schema == pl.Schema(COMPANIES_HOUSE_SCHEMA)
        assert merged.select("company_id", "debtors").rows() == [
            ("1", Decimal(7)),
            ("2", Decimal(5)),
            ("3", Decimal(6)),
        ]
        assert len(list(folder.iterdir())) == 3  # nothing temporary left behind

    def test_query(self, tmp_path: Path):
        path = tmp_path / "accounts.parquet"
        add_accounts(_make_df([_make_row()]), path)
        result = query_accounts("SELECT company_id FROM accounts", path)
        assert result is not None
        assert result.fetchall() == [("00000001",)]

    def test_query_command(self, tmp_path: Path):
        path = tmp_path / "accounts.parquet"
        add_accounts(_make_df([_make_row()]), path)
        sql = "SELECT entity_current_legal_name FROM accounts"
        result = runner.invoke(app, ["query", sql, "-p", str(path)])
        assert result.exit_code == 0, result.output
        assert "Test Co" in result.stdout

    def test_default_path_found_from_subfolder(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        assert default_accounts_path() == Path("data/companies_house_accounts.parquet")
        expected = tmp_path / "data" / "companies_house_accounts.parquet"
        (tmp_path / "data" / "deeper").mkdir(parents=True)
        expected.touch()
        monkeypatch.chdir(tmp_path / "data" / "deeper")
        assert default_accounts_path().samefile(expected)


# ---------------------------------------------------------------------------
# TestFetch
# ---------------------------------------------------------------------------

_EXEL = Path(__file__).parent / "fixtures" / "Prod224_0012_01873499_20230131.html"


def _companies_house_api(types: dict[str, bytes]):
    """Stand in for the API, offering one filing in each of the given types."""
    filing = {
        "date": "2023-04-20",
        "links": {"document_metadata": "https://document-api.test/document/abc"},
        "description_values": {"made_up_date": "2023-01-31"},
    }

    def request(_client, path: str, *, accept: str = "", raw: bool = False, **_):
        if raw:
            return types[accept]
        if path.startswith("/document/"):
            return {"resources": {kind: {} for kind in types}}
        return {"items": [filing]}

    return patch.object(CompaniesHouseClient, "request", request)


class TestFetch:
    def _run(self, output: Path):
        args = ["fetch", "01873499", "--api-key", "test", "-o", str(output)]
        return runner.invoke(app, args)

    def test_saves_tagged_accounts(self, tmp_path: Path):
        output = tmp_path / "out.parquet"
        with _companies_house_api({"application/xhtml+xml": _EXEL.read_bytes()}):
            result = self._run(output)
        assert result.exit_code == 0, result.output
        saved = pl.read_parquet(output)
        assert set(saved["company_id"]) == {"01873499"}
        assert set(saved["date"]) == {datetime.date(2023, 1, 31)}
        turnover = saved["turnover_gross_operating_revenue"].to_list()
        assert Decimal("9281499.00") in turnover

    def test_reads_pdf_when_not_tagged(self, tmp_path: Path):
        output = tmp_path / "out.parquet"
        rows = _make_df([_make_row(file_type="pdf")])
        with (
            _companies_house_api({"application/pdf": b"%PDF"}),
            patch("companies_house.ingest.api.ingest_pdf_bytes", return_value=rows),
        ):
            assert self._run(output).exit_code == 0
        assert pl.read_parquet(output)["file_type"].to_list() == ["pdf"]

    def test_failure_is_reported(self, tmp_path: Path):
        output = tmp_path / "out.parquet"
        with (
            _companies_house_api({"application/pdf": b"%PDF"}),
            patch(
                "companies_house.ingest.api.ingest_pdf_bytes",
                side_effect=ImportError("litellm is required"),
            ),
        ):
            result = self._run(output)
        assert result.exit_code == 1
        assert "litellm is required" in result.output
        assert not output.exists()

    def test_rejected_key(self, tmp_path: Path):
        response = httpx.Response(401, request=httpx.Request("GET", "https://ch.test"))
        with patch("httpx.get", return_value=response):
            result = self._run(tmp_path / "out.parquet")
        assert result.exit_code == 1
        assert "does not accept this API key" in result.output

    def test_needs_a_key(self):
        env = {"COMPANIES_HOUSE_API_KEY": None}
        assert runner.invoke(app, ["fetch", "01873499"], env=env).exit_code == 2
