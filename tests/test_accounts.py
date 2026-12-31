"""Tests for reading a single set of accounts.

The filings are made up, each just big enough to show one thing. Context ids are
deliberately meaningless, as they are in most real filings.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest

from companies_house.ingest.accounts import (
    _parse_date,
    parse_file_name,
    read_accounts,
)
from companies_house.schema import COMPANIES_HOUSE_SCHEMA

NAME = "Prod224_0001_01234567_20231231.html"
NOW = "2023-12-31"
BEFORE = "2022-12-31"

MATURITY = "core:MaturitiesOrExpirationPeriodsDimension"
CURRENT = "core:FinancialInstrumentCurrentNon-currentDimension"
EQUITY = "core:EquityClassesDimension"
REVISION = "bus:OriginalRevisedDataDimension"
RESTATED = "core:RestatementsFirstTimeAdoptionDimension"


def context(name: str, when: str | tuple[str, str] = NOW, **members: str) -> str:
    """An XBRL context. Members are given as ``DIMENSION="Member"``."""
    dimensions = "".join(
        f'<xbrldi:explicitMember dimension="{globals()[dimension]}">'
        f"core:{member}</xbrldi:explicitMember>"
        for dimension, member in members.items()
    )
    period = (
        f"<xbrli:instant>{when}</xbrli:instant>"
        if isinstance(when, str)
        else f"<xbrli:startDate>{when[0]}</xbrli:startDate>"
        f"<xbrli:endDate>{when[1]}</xbrli:endDate>"
    )
    return (
        f'<xbrli:context id="{name}"><xbrli:entity><xbrli:segment>{dimensions}'
        f"</xbrli:segment></xbrli:entity><xbrli:period>{period}</xbrli:period>"
        "</xbrli:context>"
    )


def number(tag: str, where: str, text: str, kind: str = "", **extra: str) -> str:
    attributes = "".join(f' {key}="{value}"' for key, value in extra.items())
    number_format = f' format="ixt:{kind}"' if kind else ""
    return (
        f'<ix:nonFraction name="core:{tag}" contextRef="{where}"'
        f"{number_format}{attributes}>{text}</ix:nonFraction>"
    )


def words(tag: str, text: str, kind: str = "") -> str:
    number_format = f' format="ixt:{kind}"' if kind else ""
    return (
        f'<ix:nonNumeric name="bus:{tag}" contextRef="c1"{number_format}>'
        f"{text}</ix:nonNumeric>"
    )


def read(*parts: str, name: str = NAME) -> list[dict[str, object]]:
    document = (
        '<html xmlns="http://www.w3.org/1999/xhtml"'
        ' xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"'
        ' xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2015-02-26"'
        ' xmlns:xbrli="http://www.xbrl.org/2003/instance"'
        ' xmlns:xbrldi="http://xbrl.org/2006/xbrldi"'
        ' xmlns:bus="http://xbrl.frc.org.uk/cd/2023-01-01/business"'
        ' xmlns:core="http://xbrl.frc.org.uk/fr/2023-01-01/core">'
        f"<body>{''.join(parts)}</body></html>"
    )
    rows = read_accounts(name, document.encode(), "some.zip")
    return [dict(zip(COMPANIES_HOUSE_SCHEMA, row, strict=True)) for row in rows]


class TestDimensions:
    def test_equity_is_not_share_capital(self):
        """Share capital often comes first, with nothing in its id to say so."""
        [row] = read(
            context("c1", EQUITY="ShareCapital"),
            context("c2", EQUITY="RetainedEarningsAccumulatedLosses"),
            context("c3", EQUITY="RevaluationReserve"),
            context("c4"),
            number("Equity", "c1", "2"),
            number("Equity", "c2", "101,246"),
            number("Equity", "c3", "7"),
            number("Equity", "c4", "101,255"),
        )
        assert row["shareholder_funds"] == 101_255
        assert row["called_up_share_capital"] == 2
        assert row["profit_loss_account_reserve"] == 101_246

    def test_part_of_equity_is_never_used_as_the_total(self):
        [row] = read(context("c1", EQUITY="ShareCapital"), number("Equity", "c1", "2"))
        assert row["shareholder_funds"] is None

    @pytest.mark.parametrize(
        "tag",
        ["NetAssetsLiabilities", "NetAssetsLiabilitiesIncludingPensionAssetLiability"],
    )
    def test_equity_falls_back_to_net_assets(self, tag):
        [row] = read(context("c1"), number(tag, "c1", "50"))
        assert row["shareholder_funds"] == 50

    @pytest.mark.parametrize(
        ("within", "after"),
        [
            ({"MATURITY": "WithinOneYear"}, {"MATURITY": "AfterOneYear"}),
            (
                {"CURRENT": "CurrentFinancialInstruments"},
                {"CURRENT": "Non-currentFinancialInstruments"},
            ),
            (
                {"MATURITY": "WithinOneYear", "CURRENT": "CurrentFinancialInstruments"},
                {
                    "MATURITY": "AfterOneYear",
                    "CURRENT": "Non-currentFinancialInstruments",
                },
            ),
        ],
        ids=["maturity", "current", "both"],
    )
    def test_creditors_split_by_when_due(self, within, after):
        [row] = read(
            context("c1", **after),
            context("c2", **within),
            number("Creditors", "c1", "900"),
            number("Creditors", "c2", "300"),
        )
        assert row["creditors_due_within_one_year"] == 300
        assert row["creditors_due_after_one_year"] == 900

    def test_undated_creditors_are_left_out(self):
        [row] = read(context("c1"), number("Creditors", "c1", "300"))
        assert row["creditors_due_within_one_year"] is None
        assert row["creditors_due_after_one_year"] is None

    def test_one_class_of_asset_is_not_the_total(self):
        [row] = read(
            context("c1", MATURITY="WithinOneYear"),
            context("c2"),
            number("CashBankOnHand", "c1", "5"),
            number("CashBankOnHand", "c2", "80"),
        )
        assert row["cash_bank_in_hand"] == 80


class TestVersions:
    def test_label_saying_original_is_ignored(self):
        [row] = read(
            context("c1", REVISION="Original"),
            context("c2", REVISION="Original", MATURITY="WithinOneYear"),
            number("Equity", "c1", "10"),
            number("Creditors", "c2", "20"),
        )
        assert row["shareholder_funds"] == 10
        assert row["creditors_due_within_one_year"] == 20

    def test_revised_figure_wins(self):
        [row] = read(
            context("c1", REVISION="Original"),
            context("c2", REVISION="Revised"),
            number("Equity", "c1", "10"),
            number("Equity", "c2", "12"),
        )
        assert row["shareholder_funds"] == 12

    def test_restated_figure_used_if_it_is_the_only_one(self):
        [now, before] = read(
            context("c1"),
            context("c2", RESTATED="RestatedAmount"),
            context("c3", BEFORE, RESTATED="RestatedAmount"),
            context("c4", BEFORE, RESTATED="PreviouslyStatedAmount"),
            number("Equity", "c2", "11"),
            number("Equity", "c1", "10"),
            number("Equity", "c4", "8"),
            number("Equity", "c3", "9"),
        )
        assert now["shareholder_funds"] == 10
        assert before["shareholder_funds"] == 9


class TestPeriods:
    def test_a_row_for_each_period_latest_first(self):
        rows = read(
            context("c1", BEFORE),
            context("c2"),
            context("c3", ("2023-01-01", NOW)),
            context("c4", "2020-12-31"),
            number("Equity", "c1", "1"),
            number("Equity", "c2", "2"),
            number("TurnoverRevenue", "c3", "3"),
        )
        assert [(str(r["period_start"]), str(r["period_end"])) for r in rows] == [
            (NOW, NOW),
            ("2023-01-01", NOW),
            (BEFORE, BEFORE),
        ]
        assert rows[1]["turnover_gross_operating_revenue"] == 3
        assert rows[1]["shareholder_funds"] is None

    def test_employees_are_this_years(self):
        """Last year's figure comes second, and must not replace this year's."""
        rows = read(
            context("c1", ("2023-01-01", NOW)),
            context("c2", ("2022-01-01", BEFORE)),
            context("c3"),
            number("AverageNumberEmployeesDuringPeriod", "c1", "8"),
            number("AverageNumberEmployeesDuringPeriod", "c2", "4"),
            number("Equity", "c3", "1"),
        )
        assert [row["average_number_employees_during_period"] for row in rows] == [8]

    def test_first_of_repeated_figures_is_used(self):
        [row] = read(
            context("c1"),
            number("Debtors", "c1", "1,234"),
            number("Debtors", "c1", "1,200"),
        )
        assert row["debtors"] == 1234

    def test_older_tag_preferred(self):
        [row] = read(
            context("c1"),
            number("PropertyPlantEquipment", "c1", "3"),
            number("FixedAssets", "c1", "4"),
        )
        assert row["tangible_fixed_assets"] == 4


class TestNumbers:
    @pytest.mark.parametrize(
        ("text", "kind", "extra", "expected"),
        [
            ("1,234.5", "numdotdecimal", {}, "1234.50"),
            ("1.234,5", "numdotcomma", {}, "1234.50"),
            ("1 234", "numspacedot", {}, "1234"),
            ("1&#160;234", "numspacedot", {}, "1234"),
            ("12", "numcommadot", {"sign": "-"}, "-12"),
            ("12", "numcommadot", {"scale": "3"}, "12000"),
            ("1250", "", {"scale": "-2"}, "12.50"),
            ("-", "zerodash", {}, "0"),
            ("-", "numdash", {}, "0"),
            ("(12)", "", {}, "-12"),
            ("£12", "numcommadot", {}, "12"),
            ("1<ix:exclude>,</ix:exclude>2", "", {}, "12"),
            ("<span>1</span>2", "", {}, "12"),
        ],
    )
    def test_formats(self, text, kind, extra, expected):
        [row] = read(context("c1"), number("Debtors", "c1", text, kind, **extra))
        assert row["debtors"] == Decimal(expected)

    @pytest.mark.parametrize("text", ["", "-", "see note 4", "1e30", "NaN", "Infinity"])
    def test_unreadable_figure_only_loses_itself(self, text):
        [row] = read(
            context("c1"),
            number("Debtors", "c1", text),
            number("Equity", "c1", "5"),
        )
        assert row["debtors"] is None
        assert row["shareholder_funds"] == 5
        assert row["error"] is None

    def test_employees_with_their_label(self):
        [row] = read(
            context("c1"),
            number("AverageNumberEmployeesDuringPeriod", "c1", "2023 - 2"),
        )
        assert row["average_number_employees_during_period"] == 2


class TestDetails:
    def test_company_details(self):
        [row] = read(
            context("c1"),
            words("UKCompaniesHouseRegisteredNumber", "01234567"),
            words("EntityCurrentLegalOrRegisteredName", "ACME <b>&amp;\n SONS</b> LTD"),
            words("EntityDormantTruefalse", "false"),
            words("BalanceSheetDate", "30 December 2023", "datedaymonthyearen"),
            words("BalanceSheetDate", "31 December 2023", "datedaymonthyearen"),
        )
        assert row["run_code"] == "Prod224_0001"
        assert row["company_id"] == "01234567"
        assert row["companies_house_registered_number"] == "01234567"
        assert row["entity_current_legal_name"] == "ACME & SONS LTD"
        assert row["company_dormant"] is False
        assert row["balance_sheet_date"] == datetime.date(2023, 12, 31)
        assert row["taxonomy"] == "http://xbrl.frc.org.uk/fr/2023-01-01/core"
        assert row["zip_url"] == "some.zip"

    @pytest.mark.parametrize(
        ("text", "kind", "expected"),
        [
            ("true", "", True),
            ("", "booleanfalse", False),
            ("dormant", "fixed-true", True),
            ("perhaps", "", None),
        ],
    )
    def test_dormant(self, text, kind, expected):
        [row] = read(context("c1"), words("EntityDormantTruefalse", text, kind))
        assert row["company_dormant"] is expected

    @pytest.mark.parametrize(
        "text",
        [
            "2023-03-01",
            "2023-03-01T00:00:00",
            "20230301",
            "1 March 2023",
            "1st March 2023",
            "0 1 March 20 23",
            "01 MAR 23",
            "March 1, 2023",
            "1.3.23",
            "01/03/2023",
            "01 03 2023",
        ],
    )
    def test_dates(self, text):
        assert _parse_date(text) == datetime.date(2023, 3, 1)

    @pytest.mark.parametrize("text", ["", "31 February 2023", "31 Smarch 2023", "2023"])
    def test_impossible_dates(self, text):
        assert _parse_date(text) is None


class TestOldFormat:
    def test_old_tags(self):
        document = b"""\xef\xbb\xbf
            <xbrl xmlns:pt="http://www.xbrl.org/uk/fr/gaap/pt/2004-12-01">
              <context id="x"><period><instant>2010-03-31</instant></period></context>
              <pt:CompanyNotDormant contextRef="x">true</pt:CompanyNotDormant>
              <pt:CreditorsDueWithinOneYearTotalCurrentLiabilities contextRef="x"
                >40</pt:CreditorsDueWithinOneYearTotalCurrentLiabilities>
              <pt:CreditorsDueAfterOneYearTotalNoncurrentLiabilities contextRef="x"
                >50</pt:CreditorsDueAfterOneYearTotalNoncurrentLiabilities>
              <pt:ShareholderFunds contextRef="x">-60</pt:ShareholderFunds>
            </xbrl>"""
        [row] = read_accounts("Prod224_9953_00003006_20100331.xml", document)
        values = dict(zip(COMPANIES_HOUSE_SCHEMA, row, strict=True))
        assert values["creditors_due_within_one_year"] == 40
        assert values["creditors_due_after_one_year"] == 50
        assert values["shareholder_funds"] == -60
        assert values["company_dormant"] is False
        assert values["taxonomy"] == "http://www.xbrl.org/uk/fr/gaap/pt/2004-12-01"


class TestFiles:
    def test_names(self):
        plain = parse_file_name("folder/Prod223_4381_SC123456_20250331.html")
        assert plain is not None
        assert plain.run_code == "Prod223_4381"
        assert plain.company_id == "SC123456"
        assert plain.date == datetime.date(2025, 3, 31)
        assert plain.revised == ""
        revised = parse_file_name(
            "Prod223_4381_SC123456_20250331_revised_20261225025819.html"
        )
        assert revised == plain._replace(revised="20261225025819")

    @pytest.mark.parametrize(
        "name",
        ["readme.txt", "Prod223_4381_1_20250230.html", "x_Prod1_1_1_20250101.xml"],
    )
    def test_other_files_give_no_rows(self, name):
        assert read_accounts(name, b"<xbrl/>") == []

    def test_no_figures_gives_one_empty_row(self):
        [row] = read(context("c1"), words("EntityDormantTruefalse", "true"))
        assert row["company_dormant"] is True
        assert row["period_start"] is None
        assert row["error"] is None

    @pytest.mark.parametrize(
        "content", [b"", b"%PDF-1.4", b"<html><p>hello</p></html>"]
    )
    def test_not_xbrl_is_an_error(self, content):
        [row] = read_accounts(NAME, content)
        values = dict(zip(COMPANIES_HOUSE_SCHEMA, row, strict=True))
        assert values["error"]
        assert values["company_id"] == "01234567"

    def test_entities_are_not_expanded(self):
        document = (
            '<!DOCTYPE x [<!ENTITY a "9"><!ENTITY b "&a;&a;">]>'
            '<xbrl><context id="c"><period><instant>2023-12-31</instant></period>'
            '</context><Debtors contextRef="c">&b;</Debtors></xbrl>'
        )
        [row] = read_accounts(NAME, document.encode())
        assert dict(zip(COMPANIES_HOUSE_SCHEMA, row, strict=True))["debtors"] is None
