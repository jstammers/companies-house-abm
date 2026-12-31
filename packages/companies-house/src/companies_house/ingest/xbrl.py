"""XBRL ingestion pipeline for Companies House bulk data.

Reads both old-style XML (UK GAAP, pre-2014) and modern inline iXBRL archives.
:mod:`companies_house.ingest.accounts` reads each filing. This module runs it over
whole archives, in several processes, and puts the results together.
"""

from __future__ import annotations

import calendar
import datetime
import functools
import logging
import multiprocessing
import os
import re
import shutil
import zipfile
import zlib
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from itertools import batched
from typing import TYPE_CHECKING

import polars as pl

from companies_house.ingest.accounts import parse_file_name, read_accounts
from companies_house.schema import COMPANIES_HOUSE_SCHEMA
from companies_house.storage import merge_parts, write_whole
from uk_data.adapters.companies_house import accounts_files, download_accounts_file

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from concurrent.futures import Future
    from datetime import date
    from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Reading archives
# ---------------------------------------------------------------------------

# Filings handed to a process at a time. Archives smaller than this are read
# directly, which is quicker than starting other processes.
_BATCH_SIZE = 1000

_MONTHLY_NAME = re.compile(r"Accounts_Monthly_Data-(?:.*To)?([A-Za-z]+)\s*(\d{4})")
_DAILY_NAME = re.compile(r"Accounts_Bulk_Data-(\d{4}-\d\d-\d\d)")


def _published(zip_path: Path) -> tuple[date, str]:
    """Sort key putting archives in the order they were published."""
    name = zip_path.name
    try:
        if match := _DAILY_NAME.match(name):
            return datetime.date.fromisoformat(match[1]), name
        if match := _MONTHLY_NAME.match(name):
            month = datetime.datetime.strptime(match[1][:3], "%b").month
            year = int(match[2])
            last_day = calendar.monthrange(year, month)[1]
            return datetime.date(year, month, last_day), name
    except ValueError:
        pass
    return datetime.date.min, name


def find_archives(*directories: Path) -> list[Path]:
    """Return the ZIPs in *directories* in the order they were published.

    Order matters where a company files twice for the same date, since the
    later filing is the one kept.
    """
    found = [path for directory in directories for path in directory.glob("*.zip")]
    return sorted(found, key=_published)


def _filing_names(zip_path: Path) -> list[str]:
    """Names of the filings in a ZIP, with revised ones last."""
    with zipfile.ZipFile(zip_path) as archive:
        names = [(parse_file_name(name), name) for name in archive.namelist()]
    skipped = sum(parsed is None for parsed, _ in names)
    if skipped:
        logger.warning("%d files in %s are not filings", skipped, zip_path)
    filings = [(parsed.revised, name) for parsed, name in names if parsed is not None]
    return [name for _, name in sorted(filings, key=lambda filing: filing[0])]


@functools.lru_cache(maxsize=2)
def _open_zip(zip_path: Path) -> zipfile.ZipFile:
    """Keep an archive open between batches: listing a big one takes a while."""
    return zipfile.ZipFile(zip_path)


def _read_batch(zip_path: Path, names: Sequence[str]) -> pl.DataFrame:
    archive = _open_zip(zip_path)
    rows = []
    for name in names:
        try:
            content = archive.read(name)
        except (zipfile.BadZipFile, zlib.error, EOFError):
            logger.warning("Skipping damaged file %s in %s", name, zip_path)
            continue
        rows += read_accounts(name, content, str(zip_path))
    return pl.DataFrame(rows, orient="row", schema=COMPANIES_HOUSE_SCHEMA)


def iter_archives(
    zip_paths: Iterable[Path], *, workers: int | None = None
) -> Iterator[tuple[Path, pl.DataFrame]]:
    """Read ZIPs one after another, yielding each with its rows.

    Archives that cannot be opened are logged and skipped.

    Args:
        zip_paths: The archives to read.
        workers: Processes to use. Defaults to the number of cores, less two.
    """
    if workers is None:
        workers = max(1, (os.process_cpu_count() or 1) - 2)

    def batches() -> Iterator[tuple[Path, list[tuple[str, ...]]]]:
        for zip_path in zip_paths:
            try:
                names = _filing_names(zip_path)
            except (zipfile.BadZipFile, OSError):
                logger.warning("Skipping unreadable ZIP: %s", zip_path, exc_info=True)
                continue
            yield zip_path, list(batched(names, _BATCH_SIZE, strict=False))

    pool: ProcessPoolExecutor | None = None
    # Archives being read. Looking ahead keeps every process busy while the
    # last batches of an archive finish.
    waiting: deque[tuple[Path, list[Future[pl.DataFrame]]]] = deque()
    unfinished = 0

    def finish() -> tuple[Path, pl.DataFrame]:
        nonlocal unfinished
        zip_path, futures = waiting.popleft()
        unfinished -= len(futures)
        return zip_path, _concat([future.result() for future in futures])

    try:
        for zip_path, parts in batches():
            if workers == 1 or (pool is None and len(parts) <= 1):
                yield zip_path, _concat([_read_batch(zip_path, p) for p in parts])
                continue
            if pool is None:
                # "spawn" because polars can hang in a forked process.
                context = multiprocessing.get_context("spawn")
                pool = ProcessPoolExecutor(workers, mp_context=context)
            waiting.append(
                (zip_path, [pool.submit(_read_batch, zip_path, p) for p in parts])
            )
            unfinished += len(parts)
            while unfinished > 2 * workers and len(waiting) > 1:
                yield finish()
        while waiting:
            yield finish()
    finally:
        if pool is not None:
            pool.shutdown(cancel_futures=True)
        _open_zip.cache_clear()


def _concat(frames: list[pl.DataFrame]) -> pl.DataFrame:
    return pl.concat(frames) if frames else pl.DataFrame(schema=COMPANIES_HOUSE_SCHEMA)


def download_daily_files(folder: Path) -> list[Path]:
    """Save the daily files that Companies House offers, and return the new ones.

    Its website only keeps about the last week, so run this at least that often.
    Files already in *folder* are not downloaded again.
    """
    folder.mkdir(parents=True, exist_ok=True)
    new = []
    for _, url in accounts_files():
        path = folder / url.rpartition("/")[2]
        if path.exists():
            continue
        partial = path.with_suffix(".partial")
        shutil.move(download_accounts_file(url), partial)
        partial.replace(path)
        logger.info("Downloaded %s", path.name)
        new.append(path)
    return new


# ---------------------------------------------------------------------------
# Building the full dataset
# ---------------------------------------------------------------------------


def build_dataset(
    zip_paths: Sequence[Path],
    output_path: Path,
    parts_dir: Path,
    *,
    workers: int | None = None,
) -> int:
    """Read any number of ZIPs into one de-duplicated Parquet file.

    Each ZIP's rows are first saved in *parts_dir*. A ZIP already there is not
    read again, so a stopped run carries on where it left off and new archives
    can be added later. Delete the folder to read everything afresh.

    Args:
        zip_paths: Archives, oldest first. Where filings cover the same company
            and dates, the last one is kept.
        output_path: The Parquet file to write.
        parts_dir: Folder for the rows of each ZIP.
        workers: Processes to use. Defaults to the number of cores, less two.

    Returns:
        The number of rows written.
    """
    parts_dir.mkdir(parents=True, exist_ok=True)
    parts = {path: parts_dir / f"{path.stem}.parquet" for path in zip_paths}
    if len(set(parts.values())) < len(parts):
        msg = "Two archives have the same file name"
        raise ValueError(msg)
    pending = [path for path, part in parts.items() if not part.exists()]
    logger.info("%d of %d ZIPs still to read", len(pending), len(parts))
    for done, (zip_path, frame) in enumerate(
        iter_archives(pending, workers=workers), start=1
    ):
        write_whole(frame, parts[zip_path])
        logger.info(
            "%d/%d: %d rows from %s", done, len(pending), len(frame), zip_path.name
        )
    return merge_parts([part for part in parts.values() if part.exists()], output_path)
