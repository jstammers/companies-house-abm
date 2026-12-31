"""XBRL ingestion pipeline for Companies House bulk data.

Reads both old-style XML (UK GAAP, pre-2014) and modern inline iXBRL archives.
:mod:`companies_house.ingest.accounts` reads each filing. This module runs it over
whole archives, in several processes, and puts the results together.
"""

from __future__ import annotations

import calendar
import datetime
import functools
import io
import logging
import multiprocessing
import os
import re
import urllib.error
import urllib.request
import zipfile
import zlib
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING

import polars as pl
import pyarrow.parquet as pq

from companies_house.ingest.accounts import parse_file_name, read_accounts
from companies_house.schema import COMPANIES_HOUSE_SCHEMA, DEDUP_COLUMNS
from uk_data.adapters.companies_house import accounts_files, download_accounts_file

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from concurrent.futures import Future
    from datetime import date

logger = logging.getLogger(__name__)

_USER_AGENT = (
    "companies-house/ingest (+https://github.com/jstammers/companies-house-abm)"
)
# Byte ranges used when fetching just the ZIP central directory via HTTP Range.
_INITIAL_RANGE_BYTES = 33_554_432  # 32 MB
_RETRY_RANGE_BYTES = 67_108_864  # 64 MB


# ---------------------------------------------------------------------------
# Core helpers
# ---------------------------------------------------------------------------


def infer_start_date(parquet_path: Path) -> date | None:
    """Return when the newest archive in a Parquet file was published.

    Falls back to the latest accounting date if the archives' names do not say.
    Returns None if the file is missing or empty.
    """
    if not parquet_path.exists():
        return None
    try:
        data = pl.scan_parquet(parquet_path)
        archives = data.select(pl.col("zip_url").drop_nulls().unique()).collect()
        published = [_published(Path(url))[0] for url in archives["zip_url"]]
        newest = max(published, default=datetime.date.min)
        if newest > datetime.date.min:
            return newest
        return data.select(pl.col("date").max()).collect().item()
    except Exception:
        logger.warning("Could not read parquet at %s", parquet_path, exc_info=True)
        return None


def deduplicate(df: pl.DataFrame) -> pl.DataFrame:
    """Remove duplicate rows, keeping the last occurrence."""
    return df.unique(subset=DEDUP_COLUMNS, keep="last", maintain_order=True)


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


def ingest_from_zips(
    zip_paths: Sequence[Path], *, workers: int | None = None
) -> pl.DataFrame:
    """Read local ZIP files into one table, held in memory.

    Corrupt or unreadable ZIPs are logged and skipped. For more than a few
    monthly archives use :func:`build_dataset`, which works from disk.
    """
    frames = []
    for zip_path, frame in iter_archives(zip_paths, workers=workers):
        logger.info("Ingested %d rows from %s", len(frame), zip_path)
        frames.append(frame)
    return _concat(frames)


def ingest_from_stream(*, start_date: date | None = None) -> pl.DataFrame:
    """Download and read the daily files that Companies House offers.

    Its website only keeps about the last week. If *start_date* is provided,
    only files published after that date are used.
    """
    frames = []
    for published, url in accounts_files():
        if start_date is not None and published <= start_date:
            continue
        zip_path = download_accounts_file(url)
        try:
            frame = ingest_from_zips([zip_path])
        finally:
            zip_path.unlink(missing_ok=True)
        logger.info("Ingested %d rows for %s", len(frame), published)
        frames.append(frame.with_columns(zip_url=pl.lit(url)))
    return _concat(frames)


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
        _write_whole(frame, parts[zip_path])
        logger.info(
            "%d/%d: %d rows from %s", done, len(pending), len(frame), zip_path.name
        )
    return merge_parts([part for part in parts.values() if part.exists()], output_path)


def _write_whole(frame: pl.DataFrame, path: Path) -> None:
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
        _write_whole(_concat([]), output_path)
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


def merge_and_write(
    new_data: pl.DataFrame,
    output_path: Path,
    *,
    existing_path: Path | None = None,
) -> pl.DataFrame:
    """Concat with existing parquet, deduplicate, and write."""
    if existing_path is not None and existing_path.exists():
        existing = pl.read_parquet(existing_path)
        combined = pl.concat([existing, new_data])
    else:
        combined = new_data

    result = deduplicate(combined)
    result.write_parquet(output_path)
    logger.info("Wrote %d rows to %s", len(result), output_path)
    return result


# ---------------------------------------------------------------------------
# Archive-directory helpers
# ---------------------------------------------------------------------------


def get_ingested_zip_basenames(parquet_path: Path) -> frozenset[str]:
    """Return the set of ZIP basenames already recorded in *parquet_path*.

    Returns an empty frozenset if the file is missing, empty, or unreadable.
    """
    if not parquet_path.exists():
        return frozenset()
    try:
        urls = (
            pl.scan_parquet(parquet_path)
            .select(pl.col("zip_url").drop_nulls())
            .collect()["zip_url"]
            .to_list()
        )
        return frozenset(Path(u).name for u in urls)
    except Exception:
        logger.warning(
            "Could not read zip_url column from %s",
            parquet_path,
            exc_info=True,
        )
        return frozenset()


def ingest_from_archive_dir(
    archive_dir: Path,
    *,
    parquet_path: Path | None = None,
    progress: bool = True,
) -> pl.DataFrame:
    """Discover and ingest all ZIPs in *archive_dir*, skipping already-ingested.

    Parameters
    ----------
    archive_dir:
        Directory containing ``*.zip`` files from Companies House bulk download.
    parquet_path:
        If provided and the file exists, ZIP basenames already referenced in
        its ``zip_url`` column are skipped (incremental mode).
    progress:
        Emit ``logger.info`` messages about skip counts when ``True``.

    Returns
    -------
    pl.DataFrame
        Combined rows from all newly-processed ZIPs, or an empty
        schema-matching DataFrame if nothing new was found.
    """
    all_zips = find_archives(Path(archive_dir))
    total = len(all_zips)

    if parquet_path is not None:
        already = get_ingested_zip_basenames(parquet_path)
        pending = [z for z in all_zips if z.name not in already]
        skipped = total - len(pending)
        if progress and skipped:
            logger.info(
                "Skipping %d / %d ZIPs already in parquet; %d to process.",
                skipped,
                total,
                len(pending),
            )
    else:
        pending = all_zips

    if not pending:
        logger.info("No new ZIPs to process.")
        return pl.DataFrame(schema=COMPANIES_HOUSE_SCHEMA)

    logger.info("Processing %d ZIP file(s) from %s", len(pending), archive_dir)
    return ingest_from_zips(pending)


# ---------------------------------------------------------------------------
# Remote ZIP inspection
# ---------------------------------------------------------------------------


class _TailBuffer(io.RawIOBase):
    """Seekable file-like presenting the last N bytes of a larger file.

    Lets ``zipfile.ZipFile`` parse the ZIP central directory (at the end of
    the file) without downloading the entire archive.
    """

    def __init__(self, data: bytes, total_size: int) -> None:
        super().__init__()
        self._data = memoryview(data)
        self._total = total_size
        self._tail_start = total_size - len(data)
        self._pos = 0

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, pos: int, whence: int = 0) -> int:
        if whence == 0:
            new_pos = pos
        elif whence == 1:
            new_pos = self._pos + pos
        elif whence == 2:
            new_pos = self._total + pos
        else:
            raise ValueError(f"Invalid whence value: {whence}")
        self._pos = max(0, new_pos)
        return self._pos

    def read(self, n: int = -1) -> bytes:
        if self._pos >= self._total:
            return b""
        end = self._total if (n is None or n < 0) else min(self._pos + n, self._total)
        if self._pos < self._tail_start:
            # Returning zero bytes here would silently corrupt Zip64 EOCD parsing.
            # Raise instead so fetch_zip_index catches OSError and retries with a
            # larger range rather than misreading the archive structure.
            raise io.UnsupportedOperation(
                f"Read at offset {self._pos} is before the buffered tail "
                f"(tail starts at {self._tail_start}). "
                "Retry with a larger range."
            )
        buf_start = self._pos - self._tail_start
        buf_end = min(end - self._tail_start, len(self._data))
        result = bytes(self._data[buf_start:buf_end])
        self._pos = self._tail_start + buf_end
        return result

    def readinto(self, b: bytearray | memoryview) -> int:  # type: ignore[invalid-method-override]
        data = self.read(len(b))
        n = len(data)
        b[:n] = data
        return n


def _http_range_bytes(url: str, last_n: int, *, timeout: int) -> tuple[bytes, int]:
    """Fetch the last *last_n* bytes of *url* using HTTP Range."""
    req = urllib.request.Request(
        url,
        headers={
            "Range": f"bytes=-{last_n}",
            "User-Agent": _USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = resp.status
        data = resp.read()
        if status == 206:
            content_range = resp.headers.get("Content-Range", "")
            try:
                total_size = int(content_range.split("/")[-1])
            except (ValueError, IndexError):
                total_size = len(data)
        elif status == 200:
            total_size = len(data)
        else:
            raise ValueError(f"Unexpected HTTP status {status} fetching {url}")
    return data, total_size


def fetch_zip_index(url: str, *, timeout: int = 30) -> list[str]:
    """Return member filenames in a remote ZIP via HTTP Range requests.

    Downloads only the ZIP central directory (at the end of the file).
    """
    for range_bytes in (_INITIAL_RANGE_BYTES, _RETRY_RANGE_BYTES):
        try:
            data, total_size = _http_range_bytes(url, range_bytes, timeout=timeout)
        except urllib.error.URLError:
            raise

        buf = _TailBuffer(data, total_size)
        try:
            with zipfile.ZipFile(io.BufferedReader(buf)) as zf:
                return zf.namelist()
        except (zipfile.BadZipFile, OSError):
            # BadZipFile: central directory not in this tail range.
            # OSError (including io.UnsupportedOperation): _TailBuffer read
            # crossed into pre-buffer region (Zip64 EOCD locator read-back).
            if range_bytes == _RETRY_RANGE_BYTES:
                raise zipfile.BadZipFile(
                    f"Could not parse ZIP central directory from {url} "
                    f"within {_RETRY_RANGE_BYTES} bytes"
                ) from None
            logger.debug(
                "Central directory not within %d bytes of %s; retrying with %d bytes.",
                range_bytes,
                url,
                _RETRY_RANGE_BYTES,
            )

    # Unreachable, but keeps type checkers happy
    # pragma: no cover
    raise zipfile.BadZipFile("Could not locate ZIP central directory")


def check_company_in_zip(zip_path: Path, company_id: str) -> bool:
    """Return True if *company_id* is the third segment of any member filename.

    Companies House ZIPs use filenames like
    ``Prod224_0012_01873499_20230131.html`` where the 8-digit company number
    is the third underscore-separated segment (index 2).  Segment matching
    avoids false positives from company IDs that appear elsewhere in filenames.

    Returns False on any error (corrupt archive, missing file, etc.).
    """

    def _id_in_name(name: str, cid: str) -> bool:
        basename = name.rsplit("/", 1)[-1]
        parts = basename.split("_")
        return len(parts) >= 3 and parts[2] == cid

    try:
        with zipfile.ZipFile(Path(zip_path)) as zf:
            return any(_id_in_name(name, company_id) for name in zf.namelist())
    except Exception:
        logger.warning(
            "Could not inspect ZIP %s for company %s",
            zip_path,
            company_id,
            exc_info=True,
        )
        return False
