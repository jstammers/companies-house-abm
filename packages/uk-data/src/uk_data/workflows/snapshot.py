"""Save a snapshot of every public data source to local files."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import TYPE_CHECKING

from uk_data.adapters.companies_house import fetch_sic_codes
from uk_data.adapters.historical_quarterly import _REGISTRY, fetch_history
from uk_data.adapters.hmrc import (
    effective_tax_wedge,
    get_corporation_tax_rate,
    get_income_tax_bands,
    get_national_insurance_rates,
    get_vat_rate,
)
from uk_data.adapters.land_registry import (
    fetch_regional_prices,
    fetch_uk_average_price,
)
from uk_data.workflows.boe import (
    fetch_bank_rate_current,
    fetch_lending_rates,
    get_aggregate_capital_ratio,
)
from uk_data.workflows.ons import (
    fetch_affordability_ratio,
    fetch_gdp,
    fetch_household_income,
    fetch_labour_market,
    fetch_rental_growth,
    fetch_savings_ratio,
    fetch_tenure_distribution,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def save_ons(output: Path) -> list[str]:
    """Save GDP, income, savings, labour market and housing data."""
    gdp = fetch_gdp(limit=20)
    income = fetch_household_income(limit=20)
    savings = fetch_savings_ratio(limit=20)
    labour = fetch_labour_market()
    housing = {
        "tenure_distribution": fetch_tenure_distribution(),
        "affordability_ratio": fetch_affordability_ratio(),
        "rental_growth": fetch_rental_growth(),
    }
    _write_json(output / "ons_gdp.json", gdp)
    _write_json(output / "ons_household_income.json", income)
    _write_json(output / "ons_savings_ratio.json", savings)
    _write_json(output / "ons_labour_market.json", labour)
    _write_json(output / "ons_housing.json", housing)
    return [
        f"GDP: {len(gdp)} observations -> ons_gdp.json",
        f"Household income: {len(income)} observations -> ons_household_income.json",
        f"Savings ratio: {len(savings)} observations -> ons_savings_ratio.json",
        f"Labour market: unemployment={labour['unemployment_rate']}%"
        " -> ons_labour_market.json",
        f"Housing: affordability={housing['affordability_ratio']:.1f}x,"
        f" rental growth={housing['rental_growth']:.1%} -> ons_housing.json",
    ]


def save_boe(output: Path) -> list[str]:
    """Save Bank Rate, lending rates and the aggregate capital ratio."""
    bank_rate = fetch_bank_rate_current()
    cet1 = get_aggregate_capital_ratio()
    data = {
        "bank_rate": bank_rate,
        "lending_rates": fetch_lending_rates(),
        "aggregate_cet1_ratio": cet1,
    }
    _write_json(output / "boe_rates.json", data)
    return [f"Bank Rate: {bank_rate:.2%}, CET1: {cet1:.1%} -> boe_rates.json"]


def save_hmrc(output: Path) -> list[str]:
    """Save income tax, National Insurance, corporation tax and VAT rates."""
    corp_tax = get_corporation_tax_rate()
    vat = get_vat_rate()
    # Illustrative tax wedge at mean income
    wedge = effective_tax_wedge(35_000.0)
    data = {
        "income_tax_bands": [asdict(band) for band in get_income_tax_bands()],
        "national_insurance": asdict(get_national_insurance_rates()),
        "corporation_tax_main_rate": corp_tax,
        "vat_standard_rate": vat,
        "tax_wedge_at_35k": wedge,
    }
    _write_json(output / "hmrc_tax.json", data)
    return [
        f"Corp tax: {corp_tax:.0%}, VAT: {vat:.0%}, effective wedge at 35k:"
        f" {wedge['effective_rate']:.1%} -> hmrc_tax.json"
    ]


def save_sic(output: Path) -> list[str]:
    """Save company SIC codes from the Companies House bulk file (~400 MB)."""
    path = output / "sic_codes.parquet"
    try:
        codes = fetch_sic_codes(output_path=path)
    except RuntimeError as exc:
        return [f"Warning: could not fetch SIC codes: {exc}"]
    return [f"SIC codes: {len(codes):,} companies -> {path.name}"]


def save_historical(output: Path) -> list[str]:
    """Save the quarterly housing and rate history."""
    history = {key: fetch_history(key) for key in _REGISTRY}
    _write_json(
        output / "historical_quarterly.json",
        {key: series.rows for key, series in history.items()},
    )
    lines = [f"Historical data: {len(history)} series -> historical_quarterly.json"]
    stored = [key for key, series in history.items() if series.quality == "fallback"]
    if stored:
        lines.append(f"Warning: stored values used for {', '.join(stored)}")
    return lines


def save_land_registry(output: Path) -> list[str]:
    """Save UK and regional average house prices."""
    uk_average = fetch_uk_average_price()
    regional = fetch_regional_prices()
    data = {"uk_average_price": uk_average, "regional_prices": regional}
    _write_json(output / "land_registry_prices.json", data)
    return [
        f"Land Registry: UK avg £{uk_average:,.0f}, {len(regional)} regions"
        " -> land_registry_prices.json"
    ]


#: Source name -> (description, function that saves it and returns summary lines).
SNAPSHOT_SOURCES: dict[str, tuple[str, Callable[[Path], list[str]]]] = {
    "ons": ("ONS data", save_ons),
    "boe": ("Bank of England data", save_boe),
    "hmrc": ("HMRC tax data", save_hmrc),
    "sic": ("Companies House SIC codes (bulk download ~400 MB)", save_sic),
    "historical": ("historical quarterly time-series data", save_historical),
    "land-registry": ("HM Land Registry house price data", save_land_registry),
}
