"""Company accounts kept as Parquet files.

DuckDB can search a Parquet file directly, so there is no database to keep in step.
"""

from __future__ import annotations

import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import duckdb
import polars as pl

from companies_house.schema import COMPANIES_HOUSE_SCHEMA, DEDUP_COLUMNS

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = logging.getLogger(__name__)

_ACCOUNTS_FILE = Path("data") / "companies_house_accounts.parquet"


def default_accounts_path() -> Path:
    """Find the project's accounts file, looking up from the current folder."""
    for folder in (Path.cwd(), *Path.cwd().parents):
        if (folder / _ACCOUNTS_FILE).exists():
            return folder / _ACCOUNTS_FILE
    return _ACCOUNTS_FILE


def query_accounts(sql: str, path: Path) -> duckdb.DuckDBPyRelation | None:
    """Run SQL in which the table ``accounts`` is the Parquet file at *path*.

    Returns None for statements with no result.
    """
    connection = duckdb.connect()
    connection.read_parquet(str(path)).create_view("accounts")
    return connection.sql(sql)


def write_whole(frame: pl.DataFrame, path: Path) -> None:
    """Write a file so that it is never seen half finished."""
    partial = path.with_suffix(".partial")
    frame.write_parquet(partial)
    partial.replace(path)


def merge_parts(parts: Sequence[Path], output_path: Path) -> int:
    """Join Parquet files, keeping the last row for each company and period.

    The result is sorted by company. A search for one company can then skip almost
    all of the file, and similar values next to each other take up less space.
    """
    if not parts:
        write_whole(pl.DataFrame(schema=COMPANIES_HOUSE_SCHEMA), output_path)
        return 0
    columns = ", ".join(COMPANIES_HOUSE_SCHEMA)
    keys = ", ".join(DEDUP_COLUMNS)
    partial = output_path.with_suffix(".partial")
    # DuckDB sorts on disk, in this folder, if the rows do not fit in memory.
    with (
        TemporaryDirectory(dir=output_path.parent) as folder,
        duckdb.connect(config={"temp_directory": folder}) as connection,
    ):
        written = connection.execute(
            f"""
            COPY (
                SELECT {columns}
                FROM read_parquet($parts, filename = true, file_row_number = true)
                QUALIFY row_number() OVER (
                    PARTITION BY {keys}
                    ORDER BY list_position($parts, filename) DESC, file_row_number DESC
                ) = 1
                ORDER BY {keys}
            ) TO '{str(partial).replace("'", "''")}' (FORMAT parquet, COMPRESSION zstd)
            """,
            {"parts": [str(part) for part in parts]},
        ).fetchone()
    partial.replace(output_path)
    total = written[0] if written else 0
    logger.info("Wrote %d rows to %s", total, output_path)
    return total


def add_accounts(rows: pl.DataFrame, path: Path) -> int:
    """Add rows to a Parquet file, making it if need be, and return its new length.

    New rows replace any for the same company and period.
    """
    with TemporaryDirectory() as folder:
        new = Path(folder) / "new.parquet"
        rows.write_parquet(new)
        return merge_parts([path, new] if path.exists() else [new], path)
