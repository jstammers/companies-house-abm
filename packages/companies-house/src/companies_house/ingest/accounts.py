"""Read one set of company accounts (iXBRL or XBRL) into schema rows.

Every figure in a filing points at a *context*, which gives its date and any
*dimensions* that narrow what it measures. ``Equity`` with no dimensions is the
company's equity, while ``Equity`` for the ``ShareCapital`` member is only its
share capital. The names filers give their contexts carry no meaning, so this
module always goes by the dimensions.

Filings from about 2017 onwards use dimensions for creditors, share capital and
reserves. Older ones have a separate tag for each. Both are covered here.
"""

from __future__ import annotations

import calendar
import datetime
import re
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, NamedTuple

from lxml import etree  # ty: ignore[missing-module-member]

from companies_house.schema import COMPANIES_HOUSE_SCHEMA

if TYPE_CHECKING:
    from collections.abc import Iterator

type Row = tuple[Any, ...]
type Dimensions = frozenset[tuple[str, str]]

# ---------------------------------------------------------------------------
# Which tags fill which column
# ---------------------------------------------------------------------------

_PLAIN: Dimensions = frozenset()

_MATURITY = "MaturitiesOrExpirationPeriodsDimension"
_CURRENT = "FinancialInstrumentCurrentNon-currentDimension"
_EQUITY = "EquityClassesDimension"

_WITHIN = ((_MATURITY, "WithinOneYear"), (_CURRENT, "CurrentFinancialInstruments"))
_AFTER = ((_MATURITY, "AfterOneYear"), (_CURRENT, "Non-currentFinancialInstruments"))


def _any_of(*members: tuple[str, str]) -> tuple[Dimensions, ...]:
    """All members together, then each alone: filers use either or both."""
    return (frozenset(members), *(frozenset({member}) for member in members))


_SHARE_CAPITAL = (
    frozenset({(_EQUITY, "ShareCapital")}),
    frozenset({(_EQUITY, "ShareCapitalOrdinaryShares")}),
)
_RETAINED = (frozenset({(_EQUITY, "RetainedEarningsAccumulatedLosses")}),)

# Column -> (tag, accepted dimensions), best source first.
_AMOUNT_SOURCES: dict[str, tuple[tuple[str, tuple[Dimensions, ...]], ...]] = {
    # Total fixed assets where given, else the tangible part. Most small
    # companies only report the total.
    "tangible_fixed_assets": (
        ("FixedAssets", (_PLAIN,)),
        ("TangibleFixedAssets", (_PLAIN,)),
        ("PropertyPlantEquipment", (_PLAIN,)),
    ),
    "debtors": (("Debtors", (_PLAIN, *_any_of(*_WITHIN))),),
    "cash_bank_in_hand": (
        ("CashBankInHand", (_PLAIN,)),
        ("CashBankOnHand", (_PLAIN,)),
    ),
    "current_assets": (("CurrentAssets", (_PLAIN,)),),
    "creditors_due_within_one_year": (
        ("CreditorsDueWithinOneYear", (_PLAIN,)),
        ("CreditorsDueWithinOneYearTotalCurrentLiabilities", (_PLAIN,)),
        ("Creditors", _any_of(*_WITHIN)),
    ),
    "creditors_due_after_one_year": (
        ("CreditorsDueAfterOneYear", (_PLAIN,)),
        ("CreditorsDueAfterOneYearTotalNoncurrentLiabilities", (_PLAIN,)),
        ("Creditors", _any_of(*_AFTER)),
    ),
    "net_current_assets_liabilities": (("NetCurrentAssetsLiabilities", (_PLAIN,)),),
    "total_assets_less_current_liabilities": (
        ("TotalAssetsLessCurrentLiabilities", (_PLAIN,)),
    ),
    "net_assets_liabilities_including_pension_asset_liability": (
        ("NetAssetsLiabilitiesIncludingPensionAssetLiability", (_PLAIN,)),
        ("NetAssetsLiabilities", (_PLAIN,)),
    ),
    "called_up_share_capital": (
        ("CalledUpShareCapital", (_PLAIN,)),
        ("Equity", _SHARE_CAPITAL),
    ),
    "profit_loss_account_reserve": (
        ("ProfitLossAccountReserve", (_PLAIN,)),
        ("Equity", _RETAINED),
    ),
    # Equity equals net assets, so the latter fills in when equity is untagged.
    "shareholder_funds": (
        ("ShareholderFunds", (_PLAIN,)),
        ("Equity", (_PLAIN,)),
        ("NetAssetsLiabilitiesIncludingPensionAssetLiability", (_PLAIN,)),
        ("NetAssetsLiabilities", (_PLAIN,)),
    ),
    "turnover_gross_operating_revenue": (
        ("TurnoverGrossOperatingRevenue", (_PLAIN,)),
        ("TurnoverRevenue", (_PLAIN,)),
    ),
    "other_operating_income": (
        ("OtherOperatingIncome", (_PLAIN,)),
        ("OtherOperatingIncomeFormat1", (_PLAIN,)),
        ("OtherOperatingIncomeFormat2", (_PLAIN,)),
    ),
    "cost_sales": (("CostSales", (_PLAIN,)),),
    "gross_profit_loss": (("GrossProfitLoss", (_PLAIN,)),),
    "administrative_expenses": (("AdministrativeExpenses", (_PLAIN,)),),
    "raw_materials_consumables": (
        ("RawMaterialsConsumables", (_PLAIN,)),
        ("RawMaterialsConsumablesUsed", (_PLAIN,)),
    ),
    "staff_costs": (
        ("StaffCosts", (_PLAIN,)),
        ("StaffCostsEmployeeBenefitsExpense", (_PLAIN,)),
    ),
    "depreciation_other_amounts_written_off_tangible_intangible_fixed_assets": (
        ("DepreciationOtherAmountsWrittenOffTangibleIntangibleFixedAssets", (_PLAIN,)),
        ("DepreciationAmortisationImpairmentExpense", (_PLAIN,)),
    ),
    "other_operating_charges_format2": (
        ("OtherOperatingChargesFormat2", (_PLAIN,)),
        ("OtherOperatingExpensesFormat2", (_PLAIN,)),
    ),
    "operating_profit_loss": (("OperatingProfitLoss", (_PLAIN,)),),
    "profit_loss_on_ordinary_activities_before_tax": (
        ("ProfitLossOnOrdinaryActivitiesBeforeTax", (_PLAIN,)),
    ),
    "tax_on_profit_or_loss_on_ordinary_activities": (
        ("TaxOnProfitOrLossOnOrdinaryActivities", (_PLAIN,)),
        ("TaxTaxCreditOnProfitOrLossOnOrdinaryActivities", (_PLAIN,)),
    ),
    # The whole profit goes to retained earnings, so that member is the same
    # figure, taken from the statement of changes in equity.
    "profit_loss_for_period": (
        ("ProfitLoss", (_PLAIN,)),
        ("ProfitLossForPeriod", (_PLAIN,)),
        ("ProfitLoss", _RETAINED),
    ),
}

# (tag, dimensions) -> [(position of the column, rank of this source)]
_AMOUNT_COLUMNS = tuple(_AMOUNT_SOURCES)
_AMOUNT_LOOKUP: dict[tuple[str, Dimensions], list[tuple[int, int]]] = {}
for _position, _sources in enumerate(_AMOUNT_SOURCES.values()):
    _ranked = [(tag, dims) for tag, accepted in _sources for dims in accepted]
    for _rank, _key in enumerate(_ranked):
        _AMOUNT_LOOKUP.setdefault(_key, []).append((_position, _rank))
_AMOUNT_TAGS = frozenset(tag for tag, _ in _AMOUNT_LOOKUP)

_NUMBER_TAGS = ("UKCompaniesHouseRegisteredNumber", "CompaniesHouseRegisteredNumber")
_NAME_TAGS = ("EntityCurrentLegalOrRegisteredName", "EntityCurrentLegalName")
_DORMANT_TAGS = (
    "EntityDormantTruefalse",
    "EntityDormant",
    "CompanyDormant",
    "CompanyNotDormant",
)
_EMPLOYEE_TAGS = ("AverageNumberEmployeesDuringPeriod", "EmployeesTotal")
_BALANCE_DATE_TAG = "BalanceSheetDate"
_GENERAL_TAGS = frozenset(
    (*_NUMBER_TAGS, *_NAME_TAGS, *_DORMANT_TAGS, *_EMPLOYEE_TAGS, _BALANCE_DATE_TAG)
)

# These say which version of a figure it is, not what it measures. Many filers
# put "Original" on everything, and some mark last year's column as restated.
# Lower numbers are preferred where a filing gives several versions.
_UNMARKED = 1
_VERSIONS = {
    ("OriginalRevisedDataDimension", "Revised"): 0,
    ("OriginalRevisedDataDimension", "Original"): 2,
    ("RestatementsFirstTimeAdoptionDimension", "RestatedAmount"): 3,
    ("RestatementsDimension", "RestatedAmount"): 3,
}

_TAXONOMY = re.compile(
    r"http://(?:www\.xbrl\.org/uk/(?:fr/gaap/pt|gaap/core)/[\d-]+"
    r"|xbrl\.frc\.org\.uk/fr/[\d-]+/core)"
)

# ---------------------------------------------------------------------------
# File names
# ---------------------------------------------------------------------------

# A few files from April 2021 end in ".zip" but hold ordinary iXBRL.
_FILE_NAME = re.compile(
    r"(?P<run>Prod\d+_\d+)_(?P<company>[^_]+)_(?P<date>\d{8})"
    r"(?:_revised_(?P<revised>\d+))?\.(?P<type>html|xml|zip)"
)


class FilingName(NamedTuple):
    """What the name of a file in a bulk archive says about the filing."""

    run_code: str
    company_id: str
    date: datetime.date
    file_type: str
    revised: str


def parse_file_name(name: str) -> FilingName | None:
    """Split up a bulk archive file name, or return None if it is not a filing.

    ``revised`` is the time stamp of a revised filing, and empty otherwise.
    """
    match = _FILE_NAME.fullmatch(name.rpartition("/")[2])
    if match is None:
        return None
    date = _parse_date(match["date"])
    if date is None:
        return None
    return FilingName(
        match["run"], match["company"], date, match["type"], match["revised"] or ""
    )


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------

_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_abbr)}
_ISO_DATE = re.compile(r"(\d{4})-?(\d\d)-?(\d\d)(?:T.*)?")
_ORDINAL = re.compile(r"(?<=\d)\s*(?:st|nd|rd|th)(?![a-z])", re.IGNORECASE)
_DAY_MONTH_NAME_YEAR = re.compile(r"(\d{1,2})[^\da-z]*([a-z]{3,})[^\da-z]*(\d{4}|\d\d)")
_MONTH_NAME_DAY_YEAR = re.compile(r"([a-z]{3,})[^\da-z]*(\d{1,2})[^\da-z]+(\d{4}|\d\d)")
_DAY_MONTH_YEAR = re.compile(r"(\d{1,2})\D+(\d{1,2})\D+(\d{4}|\d\d)")
_CENT = Decimal("0.01")
_LARGEST = Decimal(10) ** 18
_ZERO_FORMATS = frozenset({"zerodash", "numdash", "fixedzero", "fixed-zero"})
_COMMA_DECIMAL_FORMATS = frozenset(
    {"numdotcomma", "numcommadecimal", "numspacecomma", "num-comma-decimal"}
)


def _parse_date(text: str) -> datetime.date | None:
    """Read a date written the UK way (day first) or as ISO 8601."""
    text = text.strip()
    if match := _ISO_DATE.fullmatch(text):
        year, month, day = (int(part) for part in match.groups())
    else:
        # Spaces can fall anywhere, even inside a number ("3 1 March 2023").
        lowered = _ORDINAL.sub("", text).lower()
        joined = "".join(lowered.split())
        if match := _DAY_MONTH_NAME_YEAR.search(joined):
            day, name, year = int(match[1]), match[2], int(match[3])
            month = _MONTHS.get(name[:3], 0)
        elif match := _MONTH_NAME_DAY_YEAR.search(joined):
            name, day, year = match[1], int(match[2]), int(match[3])
            month = _MONTHS.get(name[:3], 0)
        elif match := _DAY_MONTH_YEAR.search(lowered):
            day, month, year = (int(part) for part in match.groups())
        else:
            return None
        if year < 100:
            year += 2000
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def _parse_number(element: etree._Element, text: str) -> Decimal | None:
    """Read a number, applying iXBRL's format, sign and scale attributes."""
    number_format = element.get("format", "").rpartition(":")[2].lower()
    text = "".join(text.split())
    if number_format in _ZERO_FORMATS:
        return Decimal("0.00")
    if text in {"-", "\N{EN DASH}", "\N{EM DASH}"}:
        # A dash is only a number where its format says so.
        return None
    if number_format in _COMMA_DECIMAL_FORMATS:
        text = text.replace(".", "").replace(",", ".")
    text = text.replace(",", "").replace("£", "")
    bracketed = text.startswith("(") and text.endswith(")")
    try:
        value = Decimal(text.strip("()")).scaleb(int(element.get("scale") or 0))
        if abs(value) >= _LARGEST:
            return None
        value = value.quantize(_CENT)
    except (InvalidOperation, ValueError):
        return None
    return -value if element.get("sign") == "-" or bracketed else value


def _parse_employees(element: etree._Element, text: str) -> Decimal | None:
    # Some filers tag the label as well: "2017 - 2" means two employees.
    value = _parse_number(element, re.sub(r".*:|.+- ", "", text.strip()))
    return None if value is None else abs(value)


def _parse_flag(element: etree._Element, text: str) -> bool | None:
    # Newer formats give the answer themselves, whatever the visible text.
    number_format = element.get("format", "").rpartition(":")[2].lower()
    for answer in (number_format, text.strip().lower()):
        if answer in {"true", "booleantrue", "fixed-true"}:
            return True
        if answer in {"false", "booleanfalse", "fixed-false"}:
            return False
    return None


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------


class _Context(NamedTuple):
    start: datetime.date
    end: datetime.date
    dimensions: Dimensions
    version: int


def _local(name: object) -> str:
    """Drop the namespace from a tag. Comments and the like have no name."""
    return name.rpartition("}")[2] if isinstance(name, str) else ""


def _text(element: etree._Element) -> str:
    """All text in *element*, leaving out what iXBRL marks as excluded."""
    if not len(element):
        return element.text or ""
    parts = [element.text or ""]
    for child in element:
        if isinstance(child.tag, str) and _local(child.tag) != "exclude":
            parts.append(_text(child))
        elif isinstance(child, etree._Entity):
            parts.append(" ")
        parts.append(child.tail or "")
    return "".join(parts)


def _read_context(element: etree._Element) -> _Context | None:
    dates: dict[str, datetime.date] = {}
    dimensions: set[tuple[str, str]] = set()
    version = _UNMARKED
    for child in element.iter(etree.Element):
        tag = _local(child.tag)
        if tag in {"instant", "startDate", "endDate"}:
            date = _parse_date(child.text or "")
            if date is not None:
                dates[tag] = date
        elif tag in {"explicitMember", "typedMember"}:
            dimension = child.get("dimension", "").rpartition(":")[2]
            member = (child.text or "").strip().rpartition(":")[2]
            if (dimension, member) in _VERSIONS:
                version = _VERSIONS[dimension, member]
            else:
                dimensions.add((dimension, member))
    if "instant" in dates:
        start = end = dates["instant"]
    elif "startDate" in dates and "endDate" in dates:
        start, end = dates["startDate"], dates["endDate"]
    else:
        return None
    return _Context(start, end, frozenset(dimensions), version)


def _read_facts(
    root: etree._Element,
) -> Iterator[tuple[str, etree._Element, _Context | None]]:
    """Yield (tag, element, context) for each tagged value we may use."""
    contexts = {
        element.get("id"): _read_context(element) for element in root.iter("{*}context")
    }
    inline = _local(root.tag) != "xbrl"
    elements = (
        root.iter("{*}nonFraction", "{*}nonNumeric")
        if inline
        else root.iter(etree.Element)
    )
    for element in elements:
        tag = (
            element.get("name", "").rpartition(":")[2]
            if inline
            else _local(element.tag)
        )
        if tag in _AMOUNT_TAGS or tag in _GENERAL_TAGS:
            yield tag, element, contexts.get(element.get("contextRef"))


class _Filing:
    """Collects the best value for each column while reading a document."""

    def __init__(self, filed_for: datetime.date) -> None:
        self._filed_for = filed_for
        self._general: dict[str, tuple[tuple[int, ...], Any]] = {}
        self._amounts: dict[
            tuple[datetime.date, datetime.date], dict[int, tuple[tuple[int, int], Any]]
        ] = {}

    def add(self, tag: str, element: etree._Element, context: _Context | None) -> None:
        if tag in _AMOUNT_TAGS and context is not None:
            self._add_amount(tag, element, context)
        if tag in _GENERAL_TAGS:
            self._add_general(tag, element, context)

    def _add_amount(self, tag: str, element: etree._Element, context: _Context) -> None:
        targets = _AMOUNT_LOOKUP.get((tag, context.dimensions))
        if targets is None:
            return
        value = _parse_number(element, _text(element))
        if value is None:
            return
        period = self._amounts.setdefault((context.start, context.end), {})
        for column, source in targets:
            rank = (source, context.version)
            if column not in period or rank < period[column][0]:
                period[column] = (rank, value)

    def _add_general(
        self, tag: str, element: etree._Element, context: _Context | None
    ) -> None:
        text = _text(element)
        value: Any
        if tag == _BALANCE_DATE_TAG:
            # The date in the file name settles it if several are tagged.
            value = _parse_date(text)
            self._offer("balance_sheet_date", (value != self._filed_for,), value)
        elif tag in _NUMBER_TAGS:
            value = " ".join(text.split()) or None
            self._offer("number", (_NUMBER_TAGS.index(tag),), value)
        elif tag in _NAME_TAGS:
            value = " ".join(text.replace('"', "").split()) or None
            self._offer("name", (_NAME_TAGS.index(tag),), value)
        elif tag in _DORMANT_TAGS:
            value = _parse_flag(element, text)
            if value is not None and tag == "CompanyNotDormant":
                value = not value
            self._offer("dormant", (_DORMANT_TAGS.index(tag),), value)
        elif context is not None and not context.dimensions:
            # The latest year's figure: accounts show last year's beside it.
            value = _parse_employees(element, text)
            rank = (
                -context.end.toordinal(),
                _EMPLOYEE_TAGS.index(tag),
                context.version,
            )
            self._offer("employees", rank, value)

    def _offer(self, column: str, rank: tuple[int, ...], value: Any) -> None:
        if value is None:
            return
        if column not in self._general or rank < self._general[column][0]:
            self._general[column] = (rank, value)

    def general(self) -> Row:
        columns = ("balance_sheet_date", "number", "name", "dormant", "employees")
        return tuple(self._general.get(column, (None, None))[1] for column in columns)

    def periods(self) -> Iterator[Row]:
        """Rows of period start, period end and amounts, latest first."""
        for (start, end), found in sorted(
            self._amounts.items(), key=lambda item: item[0], reverse=True
        ):
            amounts = (
                found[column][1] if column in found else None
                for column in range(len(_AMOUNT_COLUMNS))
            )
            yield (start, end, *amounts)


def read_accounts(name: str, content: bytes, source: str | None = None) -> list[Row]:
    """Read one file from a bulk archive. See :func:`read_document`.

    Files that are not filings give no rows.

    Args:
        name: File name within the bulk archive.
        content: The file itself.
        source: The archive it came from, recorded in ``zip_url``.
    """
    filing_name = parse_file_name(name)
    return [] if filing_name is None else read_document(filing_name, content, source)


def read_document(
    filing_name: FilingName, content: bytes, source: str | None = None
) -> list[Row]:
    """Turn one filing into rows laid out as ``COMPANIES_HOUSE_SCHEMA``.

    There is a row for each period the accounts give figures for, latest first.
    Balance sheet figures are at a single date, so their period starts and ends
    on it. The company's details, including the latest year's number of
    employees, are repeated on every row.

    A figure that cannot be read is left empty. A filing with no figures gives
    one row, and one that is not XBRL at all gives a row with ``error`` set.

    Args:
        filing_name: Which filing this is.
        content: The file itself.
        source: Where it came from, recorded in ``zip_url``.
    """
    # Entities are left alone so that a hostile file cannot expand them.
    parser = etree.XMLParser(recover=True, huge_tree=True, resolve_entities=False)
    try:
        # Some old files have stray bytes before the document.
        root = etree.fromstring(content[max(content.find(b"<"), 0) :], parser)
    except etree.XMLSyntaxError:
        root = None

    taxonomy = ""
    error = None
    filing = _Filing(filing_name.date)
    if root is None:
        error = "not a readable document" if content else "empty file"
    else:
        namespaces = {uri for uri in root.nsmap.values() if _TAXONOMY.fullmatch(uri)}
        taxonomy = ";".join(sorted(namespaces))
        tagged = False
        for fact in _read_facts(root):
            tagged = True
            filing.add(*fact)
        if not tagged:
            error = "no tagged figures"

    core = (
        filing_name.run_code,
        filing_name.company_id,
        filing_name.date,
        filing_name.file_type,
        taxonomy,
        *filing.general(),
    )
    empty = (None,) * (2 + len(_AMOUNT_COLUMNS))
    periods = list(filing.periods()) or [empty]
    return [(*core, *period, error, source) for period in periods]


assert tuple(COMPANIES_HOUSE_SCHEMA)[12:-2] == _AMOUNT_COLUMNS
