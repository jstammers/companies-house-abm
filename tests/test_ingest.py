"""Tests for the XBRL ingestion ETL pipeline."""

from __future__ import annotations

import datetime
from contextlib import contextmanager
from decimal import Decimal
from typing import TYPE_CHECKING
from unittest.mock import patch
from zipfile import ZipFile

import polars as pl
from typer.testing import CliRunner

if TYPE_CHECKING:
    from pathlib import Path

import io
import io as _io
import zipfile
from unittest.mock import MagicMock

import pytest

from companies_house.cli import app
from companies_house.ingest.xbrl import (
    _TailBuffer,
    build_dataset,
    check_company_in_zip,
    deduplicate,
    fetch_zip_index,
    find_archives,
    get_ingested_zip_basenames,
    infer_start_date,
    ingest_from_archive_dir,
    ingest_from_stream,
    ingest_from_zips,
    merge_and_write,
)
from companies_house.schema import COMPANIES_HOUSE_SCHEMA, DEDUP_COLUMNS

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


@contextmanager
def _mock_official_files(tmp_path: Path, *days: str):
    """Pretend that Companies House offers a daily file for each of *days*."""
    downloaded: list[str] = []

    def download(url: str) -> Path:
        downloaded.append(url)
        return _write_zip(tmp_path / f"download{len(downloaded)}.zip", "00000001")

    files = [
        (datetime.date.fromisoformat(day), f"https://ch.test/Accounts_Bulk_Data-{day}")
        for day in days
    ]
    with (
        patch("companies_house.ingest.xbrl.accounts_files", return_value=files),
        patch("companies_house.ingest.xbrl.download_accounts_file", download),
    ):
        yield downloaded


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
# TestDeduplicate
# ---------------------------------------------------------------------------


class TestDeduplicate:
    def test_exact_duplicates_removed(self):
        row = _make_row()
        df = _make_df([row, row])
        result = deduplicate(df)
        assert len(result) == 1

    def test_keep_last_on_key_collision(self):
        row_old = _make_row(entity_current_legal_name="Old Name")
        row_new = _make_row(entity_current_legal_name="New Name")
        df = _make_df([row_old, row_new])
        result = deduplicate(df)
        assert len(result) == 1
        assert result["entity_current_legal_name"][0] == "New Name"

    def test_unique_rows_preserved(self):
        row_a = _make_row(company_id="A")
        row_b = _make_row(company_id="B")
        df = _make_df([row_a, row_b])
        result = deduplicate(df)
        assert len(result) == 2

    def test_empty_dataframe(self):
        df = pl.DataFrame(schema=COMPANIES_HOUSE_SCHEMA)
        result = deduplicate(df)
        assert len(result) == 0
        assert result.schema == df.schema


# ---------------------------------------------------------------------------
# TestInferStartDate
# ---------------------------------------------------------------------------


class TestInferStartDate:
    def test_max_date_from_parquet(self, tmp_path: Path):
        dates = [datetime.date(2024, 1, 1), datetime.date(2024, 6, 15)]
        rows = [_make_row(date=d) for d in dates]
        df = _make_df(rows)
        path = tmp_path / "data.parquet"
        df.write_parquet(path)
        assert infer_start_date(path) == datetime.date(2024, 6, 15)

    def test_prefers_publication_date(self, tmp_path: Path):
        names = [
            "/archive/Accounts_Monthly_Data-November2023.zip",
            "https://ch.test/Accounts_Bulk_Data-2023-12-05.zip",
        ]
        path = tmp_path / "data.parquet"
        _make_df([_make_row(zip_url=name) for name in names]).write_parquet(path)
        assert infer_start_date(path) == datetime.date(2023, 12, 5)

    def test_missing_file_returns_none(self, tmp_path: Path):
        assert infer_start_date(tmp_path / "nonexistent.parquet") is None

    def test_empty_parquet_returns_none(self, tmp_path: Path):
        df = pl.DataFrame(schema=COMPANIES_HOUSE_SCHEMA)
        path = tmp_path / "empty.parquet"
        df.write_parquet(path)
        assert infer_start_date(path) is None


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
# TestIngestFromZips
# ---------------------------------------------------------------------------


class TestIngestFromZips:
    def test_processes_zip_files(self, tmp_path: Path):
        zip_path = _write_zip(tmp_path / "test.zip", "A", "B")
        result = ingest_from_zips([zip_path])
        assert result["company_id"].to_list() == ["A", "B"]
        assert result["shareholder_funds"].to_list() == [100, 100]
        assert set(result["zip_url"]) == {str(zip_path)}
        assert result.schema == COMPANIES_HOUSE_SCHEMA

    def test_corrupt_zip_skipped(self, tmp_path: Path):
        bad = tmp_path / "bad.zip"
        bad.write_bytes(b"not a zip")
        good = _write_zip(tmp_path / "good.zip", "A")
        assert len(ingest_from_zips([bad, good])) == 1
        assert ingest_from_zips([bad]).schema == COMPANIES_HOUSE_SCHEMA

    def test_damaged_member_skipped(self, tmp_path: Path):
        zip_path = _write_zip(tmp_path / "test.zip", "A", "B")
        content = zip_path.read_bytes()
        zip_path.write_bytes(content.replace(b">100<", b">999<", 1))
        assert ingest_from_zips([zip_path])["company_id"].to_list() == ["B"]

    def test_other_files_ignored(self, tmp_path: Path):
        zip_path = _write_zip(tmp_path / "test.zip", "A", readme="hello")
        assert len(ingest_from_zips([zip_path])) == 1

    def test_empty_list_returns_empty_df(self):
        result = ingest_from_zips([])
        assert len(result) == 0
        assert result.schema == COMPANIES_HOUSE_SCHEMA

    def test_same_rows_from_several_processes(self, tmp_path: Path):
        paths = [
            _write_zip(tmp_path / f"{n}.zip", *(f"{n}{i}" for i in range(25)))
            for n in range(3)
        ]
        with patch("companies_house.ingest.xbrl._BATCH_SIZE", 10):
            several = ingest_from_zips(paths, workers=2)
        assert several.equals(ingest_from_zips(paths, workers=1))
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
        result = runner.invoke(app, ["build-dataset", str(tmp_path), "-o", str(output)])
        assert result.exit_code == 0, result.output
        assert "Done. 1 rows" in result.stdout

    def test_command_without_archives(self, tmp_path: Path):
        output = str(tmp_path / "out.parquet")
        for directory in (tmp_path, tmp_path / "missing"):
            result = runner.invoke(app, ["build-dataset", str(directory), "-o", output])
            assert result.exit_code == 1


# ---------------------------------------------------------------------------
# TestIngestFromStream
# ---------------------------------------------------------------------------


class TestIngestFromStream:
    def test_reads_every_file(self, tmp_path: Path):
        with _mock_official_files(tmp_path, "2026-12-29", "2026-12-30") as downloaded:
            result = ingest_from_stream()
        assert result["zip_url"].to_list() == downloaded
        assert len(downloaded) == 2

    def test_only_after_start_date(self, tmp_path: Path):
        with _mock_official_files(tmp_path, "2026-12-29", "2026-12-30") as downloaded:
            ingest_from_stream(start_date=datetime.date(2026, 12, 29))
        assert [url[-10:] for url in downloaded] == ["2026-12-30"]

    def test_downloads_removed(self, tmp_path: Path):
        with _mock_official_files(tmp_path, "2026-12-30"):
            ingest_from_stream()
        assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# TestMergeAndWrite
# ---------------------------------------------------------------------------


class TestMergeAndWrite:
    def test_new_data_only(self, tmp_path: Path):
        output = tmp_path / "out.parquet"
        df = _make_df([_make_row(company_id="A")])
        result = merge_and_write(df, output)
        assert len(result) == 1
        assert output.exists()

    def test_merge_with_existing_dedup(self, tmp_path: Path):
        existing_path = tmp_path / "existing.parquet"
        output = tmp_path / "out.parquet"
        # Same row in both - should be deduped
        row = _make_row(company_id="A")
        _make_df([row]).write_parquet(existing_path)
        result = merge_and_write(_make_df([row]), output, existing_path=existing_path)
        assert len(result) == 1

    def test_merge_with_new_rows(self, tmp_path: Path):
        existing_path = tmp_path / "existing.parquet"
        output = tmp_path / "out.parquet"
        _make_df([_make_row(company_id="A")]).write_parquet(existing_path)
        result = merge_and_write(
            _make_df([_make_row(company_id="B")]),
            output,
            existing_path=existing_path,
        )
        assert len(result) == 2


# ---------------------------------------------------------------------------
# TestCLIIngest
# ---------------------------------------------------------------------------


class TestCLIIngest:
    def test_zip_mode(self, tmp_path: Path):
        _write_zip(tmp_path / "data.zip", "A")
        output = tmp_path / "out.parquet"

        result = runner.invoke(
            app,
            ["ingest", "-z", str(tmp_path), "-o", str(output)],
        )
        assert result.exit_code == 0, result.stdout
        assert "Done" in result.stdout

    def test_stream_mode(self, tmp_path: Path):
        output = tmp_path / "out.parquet"
        with _mock_official_files(tmp_path, "2026-12-30"):
            result = runner.invoke(
                app,
                ["ingest", "-o", str(output)],
            )
        assert result.exit_code == 0, result.stdout
        assert "Done" in result.stdout

    def test_invalid_dir(self, tmp_path: Path):
        result = runner.invoke(
            app,
            ["ingest", "-z", str(tmp_path / "nonexistent")],
        )
        assert result.exit_code != 0

    def test_explicit_start_date(self, tmp_path: Path):
        output = tmp_path / "out.parquet"
        with _mock_official_files(tmp_path, "2024-06-01", "2024-06-02") as downloaded:
            result = runner.invoke(
                app,
                ["ingest", "-o", str(output), "-s", "2024-06-01"],
            )
        assert result.exit_code == 0, result.stdout
        assert [url[-10:] for url in downloaded] == ["2024-06-02"]

    def test_help(self):
        result = runner.invoke(app, ["ingest", "--help"], color=False)
        assert result.exit_code == 0
        assert "output" in result.stdout
        assert "zip-dir" in result.stdout
        assert "start-date" in result.stdout

    def test_archive_dir_incremental(self, tmp_path: Path):
        """--archive-dir skips ZIPs already in parquet by default."""
        _write_zip(tmp_path / "data.zip", "A")
        output = tmp_path / "out.parquet"

        # First ingest to populate parquet with zip_url referencing data.zip
        result = runner.invoke(
            app,
            ["ingest", "-a", str(tmp_path), "-o", str(output)],
        )
        assert result.exit_code == 0, result.stdout

        # Second run: data.zip already in parquet → nothing new
        result2 = runner.invoke(
            app,
            ["ingest", "-a", str(tmp_path), "-o", str(output)],
        )
        assert result2.exit_code == 0, result2.stdout
        assert "Nothing new" in result2.stdout

    def test_archive_dir_no_incremental(self, tmp_path: Path):
        """--no-incremental re-processes all ZIPs even if already in parquet."""
        _write_zip(tmp_path / "data.zip", "A")
        output = tmp_path / "out.parquet"

        result = runner.invoke(
            app,
            ["ingest", "-a", str(tmp_path), "-o", str(output), "--no-incremental"],
        )
        assert result.exit_code == 0, result.stdout
        assert "Done" in result.stdout


# ---------------------------------------------------------------------------
# TestGetIngestedZipBasenames
# ---------------------------------------------------------------------------


class TestGetIngestedZipBasenames:
    def test_returns_basenames(self, tmp_path: Path):

        rows = [
            _make_row(zip_url="http://example.com/January2024.zip"),
            _make_row(company_id="B", zip_url="/data/archive/February2024.zip"),
        ]
        df = _make_df(rows)
        path = tmp_path / "data.parquet"
        df.write_parquet(path)
        basenames = get_ingested_zip_basenames(path)
        assert "January2024.zip" in basenames
        assert "February2024.zip" in basenames

    def test_missing_file_returns_empty(self, tmp_path: Path):

        result = get_ingested_zip_basenames(tmp_path / "nonexistent.parquet")
        assert result == frozenset()

    def test_null_zip_urls_ignored(self, tmp_path: Path):

        rows = [_make_row(zip_url=None)]
        df = _make_df(rows)
        path = tmp_path / "data.parquet"
        df.write_parquet(path)
        result = get_ingested_zip_basenames(path)
        assert result == frozenset()


# ---------------------------------------------------------------------------
# TestIngestFromArchiveDir
# ---------------------------------------------------------------------------


class TestIngestFromArchiveDir:
    def test_ingests_all_zips_without_parquet(self, tmp_path: Path):
        _write_zip(tmp_path / "data.zip", "A", "B")
        result = ingest_from_archive_dir(tmp_path)
        assert len(result) == 2

    def test_skips_already_ingested_zips(self, tmp_path: Path):

        zip_path = _write_zip(tmp_path / "data.zip", "A")

        # Write parquet that already references data.zip
        rows = [_make_row(zip_url=str(zip_path))]
        parquet_path = tmp_path / "out.parquet"
        _make_df(rows).write_parquet(parquet_path)

        result = ingest_from_archive_dir(tmp_path, parquet_path=parquet_path)
        assert result.is_empty()

    def test_empty_directory_returns_empty(self, tmp_path: Path):

        result = ingest_from_archive_dir(tmp_path)
        assert result.is_empty()
        assert result.schema == COMPANIES_HOUSE_SCHEMA


# ---------------------------------------------------------------------------
# TestCheckCompanyInZip
# ---------------------------------------------------------------------------


class TestCheckCompanyInZip:
    def test_found_in_zip(self, tmp_path: Path):

        zip_path = tmp_path / "test.zip"
        with ZipFile(zip_path, "w") as zf:
            zf.writestr("Prod224_0012_01873499_20230131.html", "data")
        assert check_company_in_zip(zip_path, "01873499") is True

    def test_not_found_in_zip(self, tmp_path: Path):

        zip_path = tmp_path / "test.zip"
        with ZipFile(zip_path, "w") as zf:
            zf.writestr("Prod224_0012_99999999_20230131.html", "data")
        assert check_company_in_zip(zip_path, "01873499") is False

    def test_corrupt_zip_returns_false(self, tmp_path: Path):

        zip_path = tmp_path / "bad.zip"
        zip_path.write_bytes(b"not a zip")
        assert check_company_in_zip(zip_path, "01873499") is False

    def test_missing_file_returns_false(self, tmp_path: Path):

        assert check_company_in_zip(tmp_path / "nonexistent.zip", "01873499") is False


# ---------------------------------------------------------------------------
# TestTailBuffer
# ---------------------------------------------------------------------------


class TestTailBuffer:
    def test_seek_and_read_within_buffer(self):

        data = b"ABCDEFGH"
        total = 20
        buf = _TailBuffer(data, total)
        # tail_start = 20 - 8 = 12
        buf.seek(12)
        assert buf.read(4) == b"ABCD"
        assert buf.tell() == 16

    def test_read_before_buffer_raises(self):

        data = b"TAIL"
        total = 10
        buf = _TailBuffer(data, total)
        buf.seek(0)
        with pytest.raises(io.UnsupportedOperation):
            buf.read(6)  # starts at offset 0, before tail_start=6

    def test_seek_from_end(self):

        data = b"ABCD"
        buf = _TailBuffer(data, 10)
        pos = buf.seek(-4, 2)
        assert pos == 6  # 10 - 4 = 6 (= tail_start)

    def test_tell_updates_after_read(self):

        data = b"X" * 16
        buf = _TailBuffer(data, 16)
        buf.seek(0)
        buf.read(8)
        assert buf.tell() == 8

    def test_read_past_end_returns_empty(self):

        buf = _TailBuffer(b"data", 4)
        buf.seek(4)
        assert buf.read(10) == b""


# ---------------------------------------------------------------------------
# TestFetchZipIndex (unit — mocks HTTP)
# ---------------------------------------------------------------------------


class TestFetchZipIndex:
    def test_returns_filenames_from_zip(self):
        """Build a real in-memory ZIP, mock HTTP to return its tail, check namelist."""

        # Build a small real ZIP in memory
        buf = _io.BytesIO()
        with ZipFile(buf, "w") as zf:
            zf.writestr("file_01873499_test.html", "data")
            zf.writestr("other_file.html", "data")
        zip_bytes = buf.getvalue()
        total_size = len(zip_bytes)
        content_range = f"bytes 0-{total_size - 1}/{total_size}"

        def fake_urlopen(req, timeout=30):
            resp = MagicMock()
            resp.__enter__ = lambda s: s
            resp.__exit__ = MagicMock(return_value=False)
            resp.status = 206
            resp.read.return_value = zip_bytes  # return full zip as "tail"
            resp.headers = MagicMock()
            resp.headers.get = lambda k, d="": (
                content_range if k == "Content-Range" else d
            )
            return resp

        with patch("urllib.request.urlopen", fake_urlopen):
            names = fetch_zip_index("https://example.com/test.zip")

        assert "file_01873499_test.html" in names
        assert "other_file.html" in names

    def test_bad_zip_raises(self):
        """Server returns garbage → BadZipFile after both range attempts."""

        def fake_urlopen(req, timeout=30):
            resp = MagicMock()
            resp.__enter__ = lambda s: s
            resp.__exit__ = MagicMock(return_value=False)
            resp.status = 206
            resp.read.return_value = b"not a zip at all"
            resp.headers = MagicMock()
            resp.headers.get = lambda k, d="": (
                "bytes 0-15/16" if k == "Content-Range" else d
            )
            return resp

        with (
            patch("urllib.request.urlopen", fake_urlopen),
            pytest.raises(zipfile.BadZipFile),
        ):
            fetch_zip_index("https://example.com/bad.zip")


# ---------------------------------------------------------------------------
# TestCLICheckCompany
# ---------------------------------------------------------------------------


class TestCLICheckCompany:
    def test_no_zip_source_exits_error(self):
        result = runner.invoke(app, ["check-company", "01873499"])
        assert result.exit_code == 2

    def test_found_in_local_zip(self, tmp_path: Path):
        zip_path = tmp_path / "test.zip"
        with ZipFile(zip_path, "w") as zf:
            zf.writestr("Prod224_0012_01873499_20230131.html", "data")
        result = runner.invoke(app, ["check-company", "01873499", "-z", str(zip_path)])
        assert result.exit_code == 0
        assert "FOUND" in result.stdout

    def test_not_found_in_local_zip(self, tmp_path: Path):
        zip_path = tmp_path / "test.zip"
        with ZipFile(zip_path, "w") as zf:
            zf.writestr("other_company.html", "data")
        result = runner.invoke(app, ["check-company", "01873499", "-z", str(zip_path)])
        assert result.exit_code == 1
        assert "NOT FOUND" in result.stdout

    def test_corrupt_zip_exits_error(self, tmp_path: Path):
        zip_path = tmp_path / "bad.zip"
        zip_path.write_bytes(b"not a zip")
        result = runner.invoke(app, ["check-company", "01873499", "-z", str(zip_path)])
        # check_company_in_zip returns False (doesn't raise), so exit=1 (not found)
        assert result.exit_code == 1

    def test_check_company_help(self):
        result = runner.invoke(app, ["check-company", "--help"])
        assert result.exit_code == 0
        assert "zip-source" in result.stdout
