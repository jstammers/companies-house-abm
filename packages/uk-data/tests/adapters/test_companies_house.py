"""Unit tests for CompaniesHouseAdapter."""

from __future__ import annotations

from datetime import date

import pytest

from uk_data.adapters import companies_house
from uk_data.adapters.companies_house import CompaniesHouseAdapter


class TestCompaniesHouseAdapterFetchSeries:
    def test_fetch_series_always_raises(self) -> None:
        adapter = CompaniesHouseAdapter()
        with pytest.raises(ValueError, match="Unsupported Companies House series"):
            adapter.fetch_series("any_series")

    def test_available_series_is_empty(self) -> None:
        adapter = CompaniesHouseAdapter()
        assert adapter.available_series() == []


class TestCompaniesHouseAdapterEntityEventTypes:
    def test_entity_types_contains_company(self) -> None:
        assert "company" in CompaniesHouseAdapter().available_entity_types()

    def test_event_types_contains_filing(self) -> None:
        assert "filing" in CompaniesHouseAdapter().available_event_types()

    def test_entity_types_is_list_of_strings(self) -> None:
        types = CompaniesHouseAdapter().available_entity_types()
        assert all(isinstance(t, str) for t in types)

    def test_event_types_is_list_of_strings(self) -> None:
        types = CompaniesHouseAdapter().available_event_types()
        assert all(isinstance(t, str) for t in types)


class TestAccountsFiles:
    def test_lists_daily_files_oldest_first(self, monkeypatch) -> None:
        page = """
            <a href="Accounts_Bulk_Data-2026-12-30.zip">Accounts  (169.6MiB)</a>
            <a href="Accounts_Bulk_Data-2026-12-29.zip">Accounts  (125.8MiB)</a>
            <a href="en_output.html">Something else</a>
        """
        monkeypatch.setattr(companies_house, "get_text", lambda *_a, **_k: page)
        base = "https://download.companieshouse.gov.uk/Accounts_Bulk_Data-"
        assert companies_house.accounts_files() == [
            (date(2026, 12, 29), f"{base}2026-12-29.zip"),
            (date(2026, 12, 30), f"{base}2026-12-30.zip"),
        ]

    def test_download_returns_the_file(self, monkeypatch, tmp_path) -> None:
        saved = str(tmp_path / "file.zip")
        monkeypatch.setattr(companies_house, "_stream_to_tempfile", lambda _url: saved)
        path = companies_house.download_accounts_file("https://ch.test/file.zip")
        assert path == tmp_path / "file.zip"
