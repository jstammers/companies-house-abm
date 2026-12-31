"""Regional income, wealth, health, demographics and public spending.

Each ``fetch_*`` function returns a tidy Polars table from an official
spreadsheet. The files are large (up to 49 MB), so each is kept in *folder* and
downloaded only once.

English council areas have been reorganised several times since 2010.
:func:`fetch_council_areas` gives every authority an ``area`` whose boundary has
not changed, so that figures from different years can be compared.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import polars as pl

from uk_data.utils.http import get_bytes, get_json, retry

if TYPE_CHECKING:
    from pathlib import Path

_ONS = "https://www.ons.gov.uk/file?uri="
_GOV = "https://assets.publishing.service.gov.uk/media/"
_PEOPLE = "/peoplepopulationandcommunity/"
_MAPS = (
    "https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/"
    "Counties_and_Unitary_Authorities_December_2024_Boundaries_UK_BUC/"
    "FeatureServer/0/query?where=1%3D1&outFields=CTYUA24CD,CTYUA24NM"
    "&outSR=4326&f=geojson"
)
_CENSUS = (
    "https://www.nomisweb.co.uk/api/v01/dataset/{table}.data.csv?date=2011"
    "&geography=TYPE463&rural_urban=0&measures=20100&cell={cells}"
    "&select=geography_code,cell,obs_value"
)

_FILES = {
    "income.xlsx": _ONS + "/economy/regionalaccounts/grossdisposablehouseholdincome/"
    "datasets/regionalgrossdisposablehouseholdincomelocalauthorities/1997to2024/"
    "regionalgrossdisposablehouseholdincomelocalauthorities2024.xlsx",
    "wealth.xlsx": _ONS + _PEOPLE + "personalandhouseholdfinances/incomeandwealth/"
    "datasets/totalwealthwealthingreatbritain/"
    "july2006tojune2016andapril2014tomarch2022/totalwealthtables.xlsx",
    "healthy_life.xlsx": _ONS + _PEOPLE + "healthandsocialcare/"
    "healthandlifeexpectancies/datasets/healthstatelifeexpectancyallagesuk/current/"
    "healthylifeexpectancyuk.xlsx",
    "population.xlsx": _ONS + _PEOPLE + "populationandmigration/populationestimates/"
    "datasets/estimatesofthepopulationforenglandandwales/"
    "mid2011tomid2025detailedtimeseries/myebtablesenglandwales20112025.xlsx",
    "council_2010.xls": _GOV + "5a7507d9ed915d502d6ccf02/"
    "Revenue_Outturn_Summary__RS__data_2010-11_by_LA_-_27-Nov-2012-v2.xls",
    "council_2017_on.csv": _GOV + "6b1963d0aa474bcabefc4493/"
    "Revenue_Outturn_time_series_data_v4.1.csv",
    "public_2009.xlsx": _GOV + "5a7db53740f0b65d8b4e302a/"
    "CRA_2014_Combined_Database_for_Publication.xlsx",
    "public_2013.xlsx": _GOV + "5bfd558140f0b65ad612fd16/"
    "CRA_2018_Database_for_Publication_rvsd.xlsx",
    "public_2018.xlsx": _GOV + "65807c9023b70a0013234b6b/"
    "CRA_2023_Database_for_Publication.xlsx",
    "public_2021.xlsx": _GOV + "6afaf8f5740e16c0699ca8d5/"
    "CRA_2026_Database_with_population_estimates.xlsx",
    "boundaries.geojson": _MAPS,
    "census_education.csv": _CENSUS.format(table="NM_623_1", cells="0,6"),
    "census_birthplace.csv": _CENSUS.format(table="NM_611_1", cells="0,100"),
    "census_ethnicity.csv": _CENSUS.format(table="NM_608_1", cells="0,1"),
}

# Authorities given a new code after the 2011 Census.
_RECODED = {"E06000048": "E06000057", "E08000020": "E08000037"}

# Services both council files report. Left out: education (schools moved to
# academies, funded directly), public health (councils only took it on in 2013),
# and police and fire (mostly run by separate bodies).
_SERVICES = {
    "transport": ("Highways and transport services", ("trans",)),
    "social care": ("Social care", ("csc", "asc")),
    "housing": ("Housing services (GFRA only)", ("hous",)),
    "culture": ("Cultural and related services", ("cul",)),
    "environment": ("Environmental and regulatory services", ("env",)),
    "planning": ("Planning and development services", ("plan",)),
    "central": ("Central services", ("cen",)),
    "other": ("Other services", ("oth",)),
}

# New authorities, and the pre-2010 county each replaced all or part of.
_MERGED = {
    "E0402": "E04",  # Buckinghamshire
    "E0901": "E09",  # Cumberland
    "E0902": "E09",  # Westmorland and Furness
    "E1201": "E12",  # Poole
    "E1202": "E12",  # Bournemouth
    "E1203": "E12",  # Dorset
    "E1204": "E12",  # Bournemouth, Christchurch and Poole
    "E2702": "E27",  # North Yorkshire
    "E2801": "E28",  # North Northamptonshire
    "E2802": "E28",  # West Northamptonshire
    "E3301": "E33",  # Somerset
}
_TOO_SMALL = ("E4001", "E5010")  # Isles of Scilly, City of London

_REGIONS = {"East": "East of England", "Yorkshire and the Humber": "Yorkshire"}


def _file(name: str, folder: Path) -> Path:
    """Return the local copy of a source file, downloading it if needed."""
    path = folder / name
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        part.write_bytes(retry(get_bytes, _FILES[name], timeout=300))
        part.replace(path)
    return path


def _sheet(path: Path, sheet: str, first_cell: str) -> pl.DataFrame:
    """Read a sheet as text, taking column names from the row with *first_cell*."""
    raw = pl.read_excel(
        path, sheet_name=sheet, has_header=False, infer_schema_length=0
    ).cast(pl.String)
    rows = raw.rows()
    start = next(i for i, row in enumerate(rows) if first_cell in row)
    names = [
        name if name and name not in rows[start][:i] else f"column_{i}"
        for i, name in enumerate(rows[start])
    ]
    return raw[start + 1 :].rename(dict(zip(raw.columns, names, strict=True)))


def _number(column: str) -> pl.Expr:
    return pl.col(column).cast(pl.Float64, strict=False)


def _region(column: str) -> pl.Expr:
    """Give the English regions, Wales, Scotland and N. Ireland one spelling."""
    name = pl.col(column).str.strip_chars().str.replace("ENGLAND_", "")
    name = name.str.replace("&", "and").str.replace("The Humber", "the Humber")
    nations = {"WALES": "Wales", "SCOTLAND": "Scotland"} | {
        "NORTHERN IRELAND": "Northern Ireland"
    }
    return name.replace(_REGIONS | nations)


def fetch_prices() -> dict[int, float]:
    """Return the CPIH price index for each calendar year (2015 = 100)."""
    page = "/economy/inflationandpriceindices/timeseries/l522/mm23"
    data = get_json(f"https://www.ons.gov.uk{page}/data", timeout=60)
    return {int(row["date"]): float(row["value"]) for row in data["years"]}


def fetch_income(folder: Path) -> pl.DataFrame:
    """Return household income for each UK local authority from 1997.

    Columns: ``region``, ``code``, ``name``, ``year``, ``income``, ``benefits``
    (both £ million, not adjusted for inflation) and ``population``. ONS counts
    state and private pensions as benefits.
    """
    path = _file("income.xlsx", folder)
    keys = ["Region", "LAD code", "LAD name"]

    def long(table: pl.DataFrame, value: str) -> pl.DataFrame:
        years = [c for c in table.columns if c.isdigit()]
        return (
            table.filter(pl.col("LAD code").is_not_null())
            .unpivot(years, index=keys, variable_name="year", value_name=value)
            .with_columns(pl.col("year").cast(pl.Int64), _number(value))
        )

    parts = _sheet(path, "Table 7", "LAD code")
    received = parts["Transaction"].str.contains("Social benefits received")
    on = [*keys, "year"]
    return (
        long(_sheet(path, "Table 1", "LAD code"), "income")
        .join(long(_sheet(path, "Table 2", "LAD code"), "population"), on=on)
        .join(long(parts.filter(received), "benefits"), on=on)
        .with_columns(_region("Region"))
        .rename({"Region": "region", "LAD code": "code", "LAD name": "name"})
    )


def fetch_wealth(
    folder: Path,
) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    """Return household wealth by region, what it consists of, and its inequality.

    The first table has ``region``, ``period``, ``measure`` (``p25``, ``p50`` or
    ``p75``) and ``wealth``, in pounds of April 2020 to March 2022. The second has
    the mean per household for each ``part``, such as ``property``. The third has
    ``kind``, ``period`` and ``gini``. In the last period ONS changed how it
    values pensions, so it cannot be compared with earlier ones.
    """
    path = _file("wealth.xlsx", folder)
    prices = _sheet(path, "Table 2.15", "Deflator").drop_nulls("Deflator")
    # Wave 5 overlaps round 5, which starts the current series.
    periods = [
        " ".join(p.split()) for p in prices["Period"].to_list() if "June 2016" not in p
    ]
    deflators = dict(
        zip(
            (" ".join(p.split()) for p in prices["Period"].to_list()),
            prices["Deflator"].cast(pl.Float64).to_list(),
            strict=True,
        )
    )

    def table(sheet: str) -> pl.DataFrame:
        raw = pl.read_excel(
            path, sheet_name=sheet, has_header=False, infer_schema_length=0
        ).cast(pl.String)
        _label, name, *values = raw.columns
        rows = raw.filter(pl.col(name).is_not_null() & pl.col(values[-1]).is_not_null())
        return rows.rename(
            dict(zip(raw.columns, ["label", "name", *deflators], strict=True))
        ).with_columns(pl.col("label").forward_fill())

    def long(rows: pl.DataFrame, value: str) -> pl.DataFrame:
        return rows.unpivot(
            periods, index=["label", "name"], variable_name="period", value_name=value
        ).with_columns(_number(value))

    def real(value: str) -> pl.Expr:
        return pl.col(value) * pl.col("period").replace_strict(deflators)

    ranks = {"25th": "p25", "50th": "p50", "75th": "p75"}
    by_region = long(table("Table 2.8"), "wealth")
    regions = (
        by_region.with_columns(
            pl.col("label").str.extract(r"(25th|50th|75th)").replace(ranks),
            _region("name"),
            real("wealth"),
        )
        .drop_nulls()
        .rename({"label": "measure", "name": "region"})
    )
    households = by_region.filter(pl.col("label") == "Weighted Frequency").select(
        "name", "period", households="wealth"
    )
    parts = (
        long(table("Table 2.7"), "wealth")
        .filter(pl.col("label").str.contains("(£ millions)", literal=True))
        .join(households, on=["name", "period"])
        .select(
            _region("name").alias("region"),
            "period",
            part=pl.col("label").str.extract("Aggregate (.+?) wealth"),
            wealth=real("wealth") * 1e6 / pl.col("households"),
        )
    )
    gini = (
        long(table("Table 2.3"), "gini")
        .filter(pl.col("label").str.contains("Gini"), pl.col("gini") <= 1)
        .select(kind="name", period="period", gini="gini")
    )
    return regions, parts, gini


def fetch_healthy_life(folder: Path) -> pl.DataFrame:
    """Return healthy life expectancy at birth, in years.

    Columns: ``code``, ``name``, ``kind`` (such as ``Local Areas`` or ``Region``),
    ``sex``, ``period``, ``years`` and ``error`` (one standard error).
    """
    table = _sheet(_file("healthy_life.xlsx", folder), "1", "Area code")
    return table.filter(pl.col("Age group") == "<1").select(
        code="Area code",
        name="Area name",
        kind="Area type",
        sex="Sex",
        period="Period",
        years=_number("HLE"),
        error=(_number("UCI") - _number("LCI")) / (2 * 1.96),
    )


def fetch_population(folder: Path) -> pl.DataFrame:
    """Return population by age group for English and Welsh authorities.

    Columns: ``code``, ``year``, ``under_16``, ``working_age`` (16 to 64) and
    ``over_64``.
    """
    table = _sheet(_file("population.xlsx", folder), "MYEB1", "ladcode23")
    years = [c for c in table.columns if c.startswith("population_")]
    age = _number("age")

    def people(ages: pl.Expr) -> pl.Expr:
        return pl.col("people").filter(ages).sum()

    return (
        table.unpivot(
            years, index=["ladcode23", "age"], variable_name="year", value_name="people"
        )
        .with_columns(
            age, _number("people"), pl.col("year").str.extract(r"(\d+)").cast(pl.Int64)
        )
        .group_by(code="ladcode23", year="year")
        .agg(
            under_16=people(pl.col("age") < 16),
            working_age=people(pl.col("age").is_between(16, 64)),
            over_64=people(pl.col("age") > 64),
        )
        .sort("code", "year")
    )


def fetch_population_change(folder: Path) -> pl.DataFrame:
    """Return why the population of each authority changed, for years to June.

    Columns: ``code``, ``year``, ``natural`` (births minus deaths), ``within_uk``
    and ``abroad`` (people arriving minus people leaving). England and Wales.
    """
    table = _sheet(_file("population.xlsx", folder), "MYEB3", "ladcode23")
    causes = {
        "natchange": "natural",
        "internal_net": "within_uk",
        "international_net": "abroad",
    }
    columns = [c for c in table.columns if c.rpartition("_")[0] in causes]
    return (
        table.unpivot(columns, index="ladcode23", value_name="people")
        .select(
            code="ladcode23",
            year=pl.col("variable").str.tail(4).cast(pl.Int64),
            cause=pl.col("variable").str.head(-5).replace(causes),
            people=_number("people"),
        )
        .pivot("cause", index=["code", "year"], values="people")
        .sort("code", "year")
    )


def fetch_census(folder: Path) -> pl.DataFrame:
    """Return counts of people from the 2011 Census, for England and Wales.

    Columns: ``code`` (counties and unitary authorities), ``adults`` (aged 16 and
    over), ``graduates`` (adults with a degree or similar), ``residents``,
    ``born_abroad`` (outside the UK) and ``ethnic_minority`` (every group except
    White British).
    """

    def counts(name: str, everyone: str, part: str) -> pl.DataFrame:
        table = pl.read_csv(_file(f"census_{name}.csv", folder))
        return (
            table.with_columns(
                pl.when(pl.col("CELL") == 0)
                .then(pl.lit(everyone))
                .otherwise(pl.lit(part))
                .alias("CELL")
            )
            .pivot("CELL", index="GEOGRAPHY_CODE", values="OBS_VALUE")
            .rename({"GEOGRAPHY_CODE": "code"})
        )

    education = counts("education", "adults", "graduates")
    birthplace = counts("birthplace", "residents", "born_in_uk")
    ethnicity = counts("ethnicity", "everyone", "white_british")
    return (
        education.join(birthplace, on="code")
        .join(ethnicity, on="code")
        .select(
            pl.col("code").replace(_RECODED),
            "adults",
            "graduates",
            "residents",
            born_abroad=pl.col("residents") - pl.col("born_in_uk"),
            ethnic_minority=pl.col("everyone") - pl.col("white_british"),
        )
        .sort("code")
    )


def _later_council_file(folder: Path) -> pl.DataFrame:
    return pl.read_csv(
        _file("council_2017_on.csv", folder),
        infer_schema=False,
        encoding="utf8-lossy",
    )


def _area(code: str, county: pl.Expr) -> pl.Expr:
    """Map a council's finance code to an area with an unchanged boundary."""
    shire = pl.when(county).then(pl.col(code).str.head(3)).otherwise(pl.col(code))
    return shire.replace(_MERGED)


def fetch_council_areas(folder: Path) -> pl.DataFrame:
    """Return the ``area`` that each English authority ``code`` belongs to.

    An area is a county with its districts, or a single unitary authority,
    metropolitan borough or London borough. Authorities formed or split since
    2010 share an area with those they replaced.
    """
    shire = pl.col("LA_class").is_in(["Shire County", "Shire District"])
    councils = [
        *("Shire County", "Shire District", "Unitary Authority"),
        *("Met District", "London"),
    ]
    return (
        _later_council_file(folder)
        .filter(
            pl.col("LA_class").is_in(councils),
            pl.col("status") == "submitted",
            ~pl.col("LA_LGF_code").is_in(_TOO_SMALL),
        )
        .select(code="ONS_code", area=_area("LA_LGF_code", shire))
        .unique()
        .sort("code")
    )


def fetch_council_spending(folder: Path) -> pl.DataFrame:
    """Return council spending on services for each English area.

    Columns: ``area``, ``year`` (the calendar year in which the financial year
    starts: 2010, then 2017 on), ``service`` and ``spending`` (£ million, after
    fees and charges, not adjusted for inflation).
    """
    first = _sheet(
        _file("council_2010.xls", folder), "RS LA Data 2010-11 (1)", "E-code"
    )
    before = first.filter(
        pl.col("E-code").is_not_null(), pl.col("Class") != "O"
    ).select(
        area=_area("E-code", pl.col("Class").is_in(["SC", "SD"])),
        year=pl.lit(2010, pl.Int64),
        **{name: _number(old) for name, (old, _) in _SERVICES.items()},
    )
    later = _later_council_file(folder).filter(
        pl.col("status") == "submitted",
        ~pl.col("LA_class").is_in(["Other", "Eng"]),
    )
    since = later.select(
        area=_area("LA_LGF_code", pl.col("LA_class").str.starts_with("Shire")),
        year=pl.col("year_ending").str.head(4).cast(pl.Int64) - 1,
        **{
            name: pl.sum_horizontal(_number(f"RS_{part}_net_exp") for part in new)
            for name, (_, new) in _SERVICES.items()
        },
    )
    return (
        pl.concat([before, since])
        .filter(~pl.col("area").is_in(_TOO_SMALL))
        .unpivot(
            list(_SERVICES),
            index=["area", "year"],
            variable_name="service",
            value_name="spending",
        )
        .group_by("area", "year", "service")
        .agg(pl.col("spending").sum() / 1000)
        .sort("area", "year", "service")
    )


def fetch_public_spending(folder: Path) -> pl.DataFrame:
    """Return all public spending by UK region, from 2009.

    Columns: ``region``, ``year`` (in which the financial year starts),
    ``function`` (such as ``Health``), ``kind`` (``capital`` or ``current``) and
    ``spending`` (£ million, not adjusted for inflation). Only spending that the
    Treasury can place in a region is included. New accounting rules raised
    capital spending from 2013, so earlier years are not comparable.
    """
    tables = []
    editions = [int(n[7:11]) for n in _FILES if n.startswith("public_")]
    for first, following in zip(editions, [*editions[1:], 9999], strict=True):
        path = _file(f"public_{first}.xlsx", folder)
        sheets = pl.read_excel(
            path, sheet_id=0, has_header=False, infer_schema_length=0
        )
        sheet = next(name for name in sheets if name.endswith("database"))
        table = _sheet(path, sheet, "HMT Function")
        years = {
            c: int(c[:4])
            for c in table.columns
            if c[:4].isdigit() and int(c[:4]) < following
        }
        place = next(c for c in table.columns if c.endswith("Region"))
        tables.append(
            table.filter(
                pl.col("ID/non-ID").str.to_uppercase() == "ID",
                pl.col(place) != "OUTSIDE UK",
            )
            .select(
                region=_region(place),
                function=pl.col("HMT Function")
                .str.replace(r"^[\d. ]+(of which: )?", "")
                .str.to_lowercase()
                .str.to_titlecase(),
                kind=pl.when(pl.col("CAP or CUR").str.ends_with("CAP"))
                .then(pl.lit("capital"))
                .otherwise(pl.lit("current")),
                **{c: _number(c) for c in years},
            )
            .unpivot(
                list(years),
                index=["region", "function", "kind"],
                variable_name="year",
                value_name="spending",
            )
            .with_columns(pl.col("year").replace_strict(years, return_dtype=pl.Int64))
        )
    return (
        pl.concat(tables)
        .group_by("region", "year", "function", "kind")
        .agg(pl.col("spending").sum() / 1000)
        .sort("region", "year", "function", "kind")
    )


def fetch_boundaries(folder: Path) -> dict:
    """Return council boundaries as GeoJSON, simplified to about 500 metres."""
    return json.loads(_file("boundaries.geojson", folder).read_bytes())
