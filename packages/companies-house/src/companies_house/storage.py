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
import pyarrow.parquet as pq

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

    Only the columns that identify a row are held in memory together, so the
    result can be larger than memory.
    """
    if not parts:
        write_whole(pl.DataFrame(schema=COMPANIES_HOUSE_SCHEMA), output_path)
        return 0
    keys = [
        pl.scan_parquet(part)
        .select(DEDUP_COLUMNS)
        .with_columns(part=pl.lit(number, dtype=pl.UInt32))
        .with_row_index("row")
        for number, part in enumerate(parts)
    ]
    kept = (
        pl.concat(keys)
        .collect()
        .unique(subset=DEDUP_COLUMNS, keep="last", maintain_order=True)
        .select("part", "row")
        .partition_by("part", as_dict=True, include_key=False)
    )
    schema = pl.DataFrame(schema=COMPANIES_HOUSE_SCHEMA).to_arrow().schema
    partial = output_path.with_suffix(".partial")
    total = 0
    with pq.ParquetWriter(partial, schema, compression="zstd") as writer:
        for number, part in enumerate(parts):
            if (number,) not in kept:
                continue
            frame = pl.read_parquet(part)[kept[number,]["row"]]
            writer.write_table(frame.to_arrow().cast(schema))
            total += len(frame)
    partial.replace(output_path)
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
