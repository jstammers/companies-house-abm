"""Reading Companies House filings (XBRL, PDF)."""

from companies_house.ingest.accounts import read_accounts
from companies_house.ingest.xbrl import (
    build_dataset,
    download_daily_files,
    find_archives,
    iter_archives,
)

__all__ = [
    "build_dataset",
    "download_daily_files",
    "find_archives",
    "iter_archives",
    "read_accounts",
]
