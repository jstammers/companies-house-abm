"""Measure UK firms from Companies House accounts.

The accounts cover most small employers but few large ones: 8 in 10 of those with fewer
than 10 people, and 1 in 5 of those with 250 or more. Each company is therefore given a
weight, so that every size band counts for as much as it does in the official business
population.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

from companies_house_abm.abm.config import PERCENTILES, FirmConfig, FirmProfile
from companies_house_abm.calibration.firm_profiles import (
    FIRM_FIELD_MAP,
    assign_sectors,
    load_accounts,
)

logger = logging.getLogger(__name__)

ACCOUNTS_PATH = Path("data/companies_house_accounts.parquet")
SIC_PATH = Path("data/sic_codes.parquet")

#: Year of the accounts to use, chosen to match :data:`UK_EMPLOYERS`.
ACCOUNTS_YEAR = 2025
#: Private sector employers at the start of 2026, by the smallest number of employees
#: in the size band. A company whose only employee is its director is not an employer.
#: Source: Table C of
#: https://www.gov.uk/government/statistics/business-population-estimates-2026
UK_EMPLOYERS = {2: 1_198_870, 10: 225_215, 50: 39_220, 250: 8_355}


def measure_firms(
    accounts_path: Path = ACCOUNTS_PATH,
    sic_path: Path = SIC_PATH,
    *,
    year: int = ACCOUNTS_YEAR,
) -> pl.DataFrame:
    """Return the employers in one year's accounts, weighted to match the UK.

    Some companies enter an amount of money or their company number as the number of
    employees, and some that report in thousands have their employees multiplied by a
    thousand too. Counts of 50 or more are therefore dropped if they are whole
    thousands, if they appear elsewhere in the accounts, or if they imply less than
    £500 of assets or debts, or less than £1,000 of pay, per employee.

    Returns:
        One row per company: ``company_id``, ``sector``, ``employees``, ``cash`` per
        employee (null if not reported) and ``weight``.
    """
    employees = pl.col(FIRM_FIELD_MAP["employees"])
    amounts = pl.col(
        "tangible_fixed_assets",
        "current_assets",
        "cash_bank_in_hand",
        "creditors_due_within_one_year",
        "creditors_due_after_one_year",
        "shareholder_funds",
    ).fill_null(0)
    believable = (
        (employees % 1000 != 0)
        & ~pl.any_horizontal(amounts == employees)
        & (pl.max_horizontal(amounts.abs()) / employees >= 500)
        & (pl.col("staff_costs") / employees >= 1000).fill_null(True)
    )
    band = pl.max_horizontal(
        pl.when(pl.col("employees") >= size).then(size) for size in UK_EMPLOYERS
    )
    accounts = load_accounts(accounts_path).filter(
        pl.col("balance_sheet_date").dt.year() == year,
        employees >= min(UK_EMPLOYERS),
        (employees < 50) | believable,
    )
    return (
        assign_sectors(accounts, sic_path)
        .sort("company_id", "balance_sheet_date")
        .unique("company_id", keep="last", maintain_order=True)
        .select(
            "company_id",
            "sector",
            employees=employees,
            cash=pl.col(FIRM_FIELD_MAP["cash"]) / employees,
        )
        .with_columns(
            weight=band.replace_strict(UK_EMPLOYERS, return_dtype=pl.Float64)
            / pl.len().over(band)
        )
        .collect()
    )


def _percentiles(values: pl.Series, weights: pl.Series) -> tuple[float, ...]:
    """Return the weighted :data:`PERCENTILES`, to three significant figures."""
    order = values.arg_sort()
    reached = weights[order].cum_sum() / weights.sum() * 100
    rows = np.searchsorted(reached.to_numpy(), PERCENTILES)
    return tuple(float(f"{x:.3g}") for x in values[order][rows.tolist()])


def firm_size_exponent(firms: pl.DataFrame, smallest: int = 10) -> float:
    """Return the exponent of the power law followed by the sizes of firms.

    With an exponent of 1, firms ten times as large are ten times as rare. This is
    the maximum likelihood estimate for firms with at least *smallest* employees,
    allowing for whole numbers. Smaller firms do not follow the power law closely.
    """
    firms = firms.filter(pl.col("employees") >= smallest)
    excess = (firms["employees"] / (smallest - 0.5)).log()
    return float(firms["weight"].sum()) / float((excess * firms["weight"]).sum())


def calibrate_firms(
    base: FirmConfig | None = None,
    accounts_path: Path = ACCOUNTS_PATH,
    sic_path: Path = SIC_PATH,
) -> FirmConfig:
    """Set the sectors, sizes and cash of firms from Companies House accounts.

    Returns *base* unchanged if either file is missing.
    """
    base = base or FirmConfig()
    missing = [str(p) for p in (accounts_path, sic_path) if not p.exists()]
    if missing:
        logger.warning("Firms not calibrated: %s not found", " and ".join(missing))
        return base
    firms = measure_firms(accounts_path, sic_path)
    logger.info(
        "Measured %d employers; size exponent %.2f",
        len(firms),
        firm_size_exponent(firms),
    )
    total = float(firms["weight"].sum())
    profiles = []
    for sector in base.sectors:
        group = firms.filter(pl.col("sector") == sector)
        with_cash = group.drop_nulls("cash")
        if with_cash.is_empty():
            continue
        profiles.append(
            FirmProfile(
                sector=sector,
                share=round(float(group["weight"].sum()) / total, 4),
                employees=_percentiles(group["employees"], group["weight"]),
                cash=_percentiles(with_cash["cash"], with_cash["weight"]),
            )
        )
    return replace(base, profiles=tuple(profiles))
