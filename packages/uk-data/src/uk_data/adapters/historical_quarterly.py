"""Quarterly UK history: housing, interest rates and national accounts.

Every series is fetched live where its publisher allows it. When a fetch fails,
the reason is logged and the values stored in ``data/historical_fallbacks.json``
are used instead; :func:`fetch_history` says which of the two you received.
``scripts/refresh_historical_data.py`` updates the stored values.

Sources:

- **HM Land Registry UK HPI**: average house price and completed sales.
- **Bank Rate**: the Bank of England database (``IUMABEDR``), which refuses many
  automated requests. The OECD overnight rate is then used to work out Bank Rate,
  see :func:`_bank_rate_from_overnight`.
- **Bank of England**: mortgage rate (``IUMTLMV``) and mortgage approvals
  (``LPQAUYN``). There is no second source, so these stay on stored values
  whenever the Bank refuses the request.
- **ONS**: earnings, national accounts, prices and the labour market.

ONS and Land Registry data are Crown Copyright under the Open Government Licence.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import urllib.parse
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache, partial
from importlib import resources
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from uk_data.adapters.boe import (
    _BANK_RATE_SERIES,
    _HOUSEHOLD_LENDING_SERIES,
    _build_iadb_url,
    _parse_iadb_csv,
)
from uk_data.adapters.ons import _ONS_API
from uk_data.utils.http import get_json, get_text

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

Quality = Literal["live", "derived", "fallback"]

_MORTGAGE_APPROVALS_SERIES = "LPQAUYN"
_DEFAULT_START = "2013Q1"
_TIMEOUT = 30  # seconds; the statistical services are slow to start

_BOE_MONTHS = {date(2000, month, 1).strftime("%b"): month for month in range(1, 13)}

#: Monthly observations as ``{(year, month): value}``.
Monthly = dict[tuple[int, int], float]

# ---------------------------------------------------------------------------
# Quarters
# ---------------------------------------------------------------------------


def _to_quarter_label(year: int, month: int) -> str:
    """Convert (year, month) to ``'YYYYQn'``; empty string if month unknown."""
    return f"{year}Q{(month - 1) // 3 + 1}" if 1 <= month <= 12 else ""


def _quarter_end(monthly: Monthly) -> dict[str, float]:
    """Take the last month of each quarter, ignoring unfinished quarters."""
    return {
        _to_quarter_label(year, month): value
        for (year, month), value in sorted(monthly.items())
        if month % 3 == 0
    }


def _quarter_sum(monthly: Monthly) -> dict[str, float]:
    """Add up each quarter, ignoring quarters without all three months."""
    groups: defaultdict[str, list[float]] = defaultdict(list)
    for (year, month), value in sorted(monthly.items()):
        groups[_to_quarter_label(year, month)].append(value)
    return {quarter: sum(v) for quarter, v in groups.items() if len(v) == 3}


# ---------------------------------------------------------------------------
# Live sources: each returns {quarter: value} or raises
# ---------------------------------------------------------------------------


def _parse_boe_date(date_str: str) -> tuple[int, int]:
    """Parse a BoE IADB date string like '01 Jan 2024' into (year, month)."""
    parts = date_str.strip().split()
    if len(parts) != 3:
        return 0, 0
    return int(parts[2]), _BOE_MONTHS.get(parts[1], 0)


def _boe_monthly(series: str) -> Monthly:
    text = get_text(_build_iadb_url(series, from_year=2013), timeout=_TIMEOUT)
    monthly: Monthly = {}
    for row in _parse_iadb_csv(text):
        year, month = _parse_boe_date(row["date"])
        try:
            value = float(row["value"])
        except ValueError:
            continue
        if month:
            monthly[year, month] = value
    return monthly


def _boe_quarter_end(series: str) -> dict[str, float]:
    return _quarter_end(_boe_monthly(series))


def _boe_quarter_sum(series: str) -> dict[str, float]:
    return _quarter_sum(_boe_monthly(series))


_OECD_OVERNIGHT_URL = (
    "https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_FINMARK,4.0"
    "/GBR.M.IRSTCI.PA.....?startPeriod=1997-01&format=csvfile"
)
_OVERNIGHT_SPREAD = 0.05  # the overnight rate sits about 5bp under Bank Rate
_BANK_RATE_LEVELS = [0.10] + [0.25 * step for step in range(1, 81)]


def _overnight_monthly() -> Monthly:
    monthly: Monthly = {}
    for row in csv.DictReader(
        io.StringIO(get_text(_OECD_OVERNIGHT_URL, timeout=_TIMEOUT))
    ):
        year, month = map(int, row["TIME_PERIOD"].split("-"))
        monthly[year, month] = float(row["OBS_VALUE"])
    return monthly


def _overnight_rate() -> dict[str, float]:
    """Average overnight interbank rate in each complete quarter."""
    totals = _quarter_sum(_overnight_monthly())
    return {quarter: total / 3 for quarter, total in totals.items()}


def _bank_rate_from_overnight() -> dict[str, float]:
    """Work out end-of-quarter Bank Rate from the OECD overnight interbank rate.

    The Monetary Policy Committee does not normally meet in January, April, July
    or October, so the average overnight rate in those months reveals where Bank
    Rate stood when the previous quarter ended. The result is rounded to the
    levels the Committee uses. This gives the published Bank Rate in every quarter
    from 2013Q1 to 2024Q4. Earlier quarters are left out: the Committee then met
    every month and often changed the rate.
    """
    rates: dict[str, float] = {}
    for (year, month), overnight in _overnight_monthly().items():
        if month % 3 != 1 or (year, month) <= (2013, 1):
            continue
        implied = overnight + _OVERNIGHT_SPREAD
        previous = (year, month - 1) if month > 1 else (year - 1, 12)
        rates[_to_quarter_label(*previous)] = min(
            _BANK_RATE_LEVELS, key=lambda level: abs(level - implied)
        )
    return rates


def _land_registry(measure: str) -> Monthly:
    query = f"""
    PREFIX ukhpi: <http://landregistry.data.gov.uk/def/ukhpi/>
    SELECT ?period ?value WHERE {{
        ?obs ukhpi:refRegion
                 <http://landregistry.data.gov.uk/id/region/united-kingdom> ;
             ukhpi:refMonth ?period ;
             ukhpi:{measure} ?value .
    }}
    ORDER BY ?period
    """
    url = (
        "https://landregistry.data.gov.uk/landregistry/query"
        f"?query={urllib.parse.quote(query.strip())}&output=json"
    )
    monthly: Monthly = {}
    for row in get_json(url, timeout=_TIMEOUT)["results"]["bindings"]:
        year, month = map(int, row["period"]["value"].split("-")[:2])
        monthly[year, month] = float(row["value"]["value"])
    return monthly


def _house_prices() -> dict[str, float]:
    return _quarter_end(_land_registry("averagePrice"))


def _house_sales() -> dict[str, float]:
    return _quarter_sum(_land_registry("salesVolume"))


def _ons(path: str) -> dict[str, float]:
    """Fetch the quarterly values of an ONS time series page."""
    data = get_json(f"{_ONS_API}/data?uri={urllib.parse.quote(path)}", timeout=_TIMEOUT)
    return {
        row["date"].replace(" ", ""): float(row["value"])
        for row in data["quarters"]
        if row["value"]
    }


def _earnings_index() -> dict[str, float]:
    """Average weekly earnings, rebased so that the 2015 average is 100."""
    pounds = _ons(_LABOUR + "peopleinwork/earningsandworkinghours/timeseries/kab9/lms")
    base = sum(pounds[f"2015Q{q}"] for q in range(1, 5)) / 4
    return {quarter: 100 * value / base for quarter, value in pounds.items()}


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Series:
    name: str
    units: str
    live: Callable[[], dict[str, float]]
    derived: Callable[[], dict[str, float]] | None = None
    seasonally_adjusted: bool = False


_LABOUR = "/employmentandlabourmarket/"
_GDP = "/economy/grossdomesticproductgdp/timeseries/"
_ACCOUNTS = "/economy/nationalaccounts/"


def _ons_series(name: str, units: str, path: str, *, sa: bool = True) -> _Series:
    return _Series(name, units, partial(_ons, path), seasonally_adjusted=sa)


_HOUSING: dict[str, _Series] = {
    "hpi": _Series("UK average house price", "GBP", _house_prices),
    "bank_rate": _Series(
        "Bank Rate at the end of the quarter",
        "%",
        partial(_boe_quarter_end, _BANK_RATE_SERIES),
        derived=_bank_rate_from_overnight,
    ),
    "mortgage_rate": _Series(
        "Quarterly mortgage rate",
        "%",
        partial(_boe_quarter_end, _HOUSEHOLD_LENDING_SERIES),
    ),
    "earnings_index": _Series(
        "Average weekly earnings (2015 = 100)",
        "index",
        _earnings_index,
        seasonally_adjusted=True,
    ),
    "transactions": _Series("Completed residential sales", "count", _house_sales),
    "mortgage_approvals": _Series(
        "Quarterly mortgage approvals",
        "count",
        partial(_boe_quarter_sum, _MORTGAGE_APPROVALS_SERIES),
    ),
}

_MACRO: dict[str, _Series] = {
    "gdp_real": _ons_series("GDP, chained volume", "GBP_M", _GDP + "abmi/ukea"),
    "gdp_nominal": _ons_series("GDP, current prices", "GBP_M", _GDP + "ybha/ukea"),
    "consumption_real": _ons_series(
        "Household consumption, chained volume",
        "GBP_M",
        _ACCOUNTS + "satelliteaccounts/timeseries/abjr/ukea",
    ),
    "consumption_nominal": _ons_series(
        "Household consumption, current prices",
        "GBP_M",
        _ACCOUNTS + "satelliteaccounts/timeseries/abjq/ukea",
    ),
    "government_real": _ons_series(
        "Government consumption, chained volume", "GBP_M", _GDP + "nmry/ukea"
    ),
    "government_nominal": _ons_series(
        "Government consumption, current prices", "GBP_M", _GDP + "nmrp/ukea"
    ),
    "investment_real": _ons_series(
        "Gross fixed capital formation, chained volume", "GBP_M", _GDP + "npqt/ukea"
    ),
    "investment_nominal": _ons_series(
        "Gross fixed capital formation, current prices", "GBP_M", _GDP + "npqs/ukea"
    ),
    "exports_nominal": _ons_series(
        "Exports, current prices",
        "GBP_M",
        _ACCOUNTS + "balanceofpayments/timeseries/ikbh/ukea",
    ),
    "imports_nominal": _ons_series(
        "Imports, current prices",
        "GBP_M",
        _ACCOUNTS + "balanceofpayments/timeseries/ikbi/ukea",
    ),
    "employee_compensation": _ons_series(
        "Compensation of employees", "GBP_M", _GDP + "dtwm/ukea"
    ),
    "corporate_surplus": _ons_series(
        "Gross operating surplus of corporations", "GBP_M", _GDP + "cgbz/ukea"
    ),
    "household_income": _ons_series(
        "Household gross disposable income", "GBP_M", _GDP + "rphq/ukea"
    ),
    "saving_ratio": _ons_series("Household saving ratio", "%", _GDP + "nrjs/ukea"),
    "cpi": _ons_series(
        "Consumer prices (2015 = 100)",
        "index",
        "/economy/inflationandpriceindices/timeseries/d7bt/mm23",
        sa=False,
    ),
    "public_debt": _ons_series(
        "Public sector net debt excluding banks, share of GDP",
        "%",
        "/economy/governmentpublicsectorandtaxes/publicsectorfinance"
        "/timeseries/hf6x/pusf",
        sa=False,
    ),
    "overnight_rate": _Series("Overnight interbank rate", "%", _overnight_rate),
    "unemployment": _ons_series(
        "Unemployment rate",
        "%",
        _LABOUR + "peoplenotinwork/unemployment/timeseries/mgsx/lms",
    ),
    "employment": _ons_series(
        "People in employment",
        "thousands",
        _LABOUR + "peopleinwork/employmentandemployeetypes/timeseries/mgrz/lms",
    ),
    "vacancies": _ons_series(
        "Vacancies",
        "thousands",
        _LABOUR + "peopleinwork/employmentandemployeetypes/timeseries/ap2y/lms",
    ),
}

_REGISTRY = _HOUSING | _MACRO
_HISTORICAL_SERIES_IDS = list(_REGISTRY)

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class History(NamedTuple):
    """Quarterly rows, and whether they are live, derived or stored values."""

    rows: list[dict[str, Any]]
    quality: Quality


@lru_cache(maxsize=1)
def _fallbacks() -> dict[str, dict[str, float]]:
    """Load the stored values for every historical series (cached)."""
    path = resources.files("uk_data.data").joinpath("historical_fallbacks.json")
    return json.loads(path.read_text(encoding="utf-8"))


def _slice(
    by_quarter: dict[str, float], start: str, end: str | None
) -> list[dict[str, Any]]:
    return [
        {"quarter": quarter, "value": by_quarter[quarter]}
        for quarter in sorted(by_quarter)
        if quarter >= start and (end is None or quarter <= end)
    ]


def fetch_history(
    series: str, start: str = _DEFAULT_START, end: str | None = None
) -> History:
    """Fetch one quarterly series and say where the values came from.

    Args:
        series: A key of the registry, such as ``"hpi"`` or ``"gdp_real"``.
        start: First quarter to include, e.g. ``"2013Q1"``.
        end: Last quarter to include. Defaults to the latest complete quarter.

    Returns:
        The rows, with quality ``"live"``, ``"derived"`` (worked out from a
        related live series) or ``"fallback"`` (stored values).
    """
    spec = _REGISTRY[series]
    attempts: list[tuple[Quality, Callable[[], dict[str, float]] | None]] = [
        ("live", spec.live),
        ("derived", spec.derived),
    ]
    for quality, fetch in attempts:
        if fetch is None:
            continue
        try:
            rows = _slice(fetch(), start, end)
        except Exception as exc:
            logger.warning("Could not fetch %s data for %s: %s", quality, series, exc)
            continue
        if rows:
            return History(rows, quality)
        logger.warning("No %s data for %s in the period requested", quality, series)
    logger.warning("Using stored values for %s", series)
    return History(_slice(_fallbacks()[series], start, end), "fallback")


def fetch_hpi_quarterly(
    start: str = _DEFAULT_START, end: str | None = None
) -> list[dict[str, Any]]:
    """Fetch UK average house prices at the end of each quarter."""
    return fetch_history("hpi", start, end).rows


def fetch_bank_rate_quarterly(
    start: str = _DEFAULT_START, end: str | None = None
) -> list[dict[str, Any]]:
    """Fetch end-of-quarter Bank Rate (as a percentage)."""
    return fetch_history("bank_rate", start, end).rows


def fetch_mortgage_rate_quarterly(
    start: str = _DEFAULT_START, end: str | None = None
) -> list[dict[str, Any]]:
    """Fetch the quarterly mortgage rate (as a percentage)."""
    return fetch_history("mortgage_rate", start, end).rows


def fetch_earnings_index_quarterly(
    start: str = _DEFAULT_START, end: str | None = None
) -> list[dict[str, Any]]:
    """Fetch average weekly earnings as an index (2015 = 100)."""
    return fetch_history("earnings_index", start, end).rows


def fetch_transactions_quarterly(
    start: str = _DEFAULT_START, end: str | None = None
) -> list[dict[str, Any]]:
    """Fetch completed residential sales per quarter.

    The Land Registry keeps adding late registrations, so the most recent
    quarters rise in later releases.
    """
    return fetch_history("transactions", start, end).rows


def fetch_mortgage_approvals_quarterly(
    start: str = _DEFAULT_START, end: str | None = None
) -> list[dict[str, Any]]:
    """Fetch quarterly mortgage approvals for house purchase."""
    return fetch_history("mortgage_approvals", start, end).rows


def fetch_all_historical(
    start: str = _DEFAULT_START, end: str | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Fetch every historical series."""
    return {key: fetch_history(key, start, end).rows for key in _REGISTRY}
