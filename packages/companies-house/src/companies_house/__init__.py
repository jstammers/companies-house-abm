"""Companies House data ingestion, analysis, and API client."""

from importlib.metadata import version

from companies_house.schema import (
    COMPANIES_HOUSE_SCHEMA,
    DEDUP_COLUMNS,
    SIC_TO_SECTOR,
    CompanyFiling,
)

__version__ = version("companies-house")

__all__ = [
    "COMPANIES_HOUSE_SCHEMA",
    "DEDUP_COLUMNS",
    "SIC_TO_SECTOR",
    "CompanyFiling",
    "__version__",
]
