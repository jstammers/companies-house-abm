"""Command-line interface for the companies-house package."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated

import httpx
import typer

from companies_house import __version__
from companies_house.storage import (
    add_accounts,
    default_accounts_path,
    query_accounts,
)

app = typer.Typer(
    name="companies-house",
    help="Build, search and analyse a file of UK company accounts.",
    add_completion=False,
    no_args_is_help=True,
)

AccountsFile = Annotated[
    Path | None,
    typer.Option(
        "--parquet",
        "-p",
        help="Accounts file (default: data/companies_house_accounts.parquet).",
    ),
]


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"companies-house version: {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    _version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-v",
            help="Show version and exit.",
            callback=_show_version,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Build, search and analyse a file of UK company accounts."""


@app.command()
def build(
    output: Annotated[
        Path, typer.Option("--output", "-o", help="Parquet file to write.")
    ],
    folders: Annotated[
        list[Path] | None,
        typer.Argument(
            help="Folders of Companies House accounts ZIPs.",
            exists=True,
            file_okay=False,
        ),
    ] = None,
    download: Annotated[
        Path | None,
        typer.Option(
            help="Save the latest daily ZIPs in this folder first, and read it too."
        ),
    ] = None,
    workers: Annotated[
        int | None, typer.Option("--workers", "-w", min=1, help="Processes to use.")
    ] = None,
) -> None:
    """Read folders of accounts ZIPs into one Parquet file.

    Works from disk, so it suits the full archive. Each ZIP's rows are kept in
    a ".parts" folder beside the output, so a stopped run can be started again
    and new ZIPs added later.
    """
    from companies_house.ingest.xbrl import (
        build_dataset,
        download_daily_files,
        find_archives,
    )

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    sources = {folder.resolve() for folder in folders or []}
    if download is not None:
        download_daily_files(download)
        sources.add(download.resolve())
    zip_paths = find_archives(*sources)
    if not zip_paths:
        typer.echo("Error: no ZIP files found.", err=True)
        raise typer.Exit(code=1)
    parts_dir = output.with_suffix(".parts")
    count = build_dataset(zip_paths, output, parts_dir, workers=workers)
    typer.echo(f"Done. {count} rows in {output}.")


@app.command()
def fetch(
    company_number: Annotated[str, typer.Argument(help="Company number.")],
    api_key: Annotated[
        str,
        typer.Option(
            "--api-key",
            "-k",
            envvar="COMPANIES_HOUSE_API_KEY",
            show_envvar=True,
            help="Companies House API key.",
        ),
    ],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Parquet file to add the accounts to."),
    ] = Path("fetched_accounts.parquet"),
    model: Annotated[
        str | None,
        typer.Option("--model", "-m", help="Language model for reading PDFs."),
    ] = None,
) -> None:
    """Fetch one company's accounts from the Companies House API.

    Tagged accounts are read directly. Others are PDFs, which need kreuzberg,
    litellm and a key for the language model.
    """
    from companies_house.ingest.api import read_filing
    from uk_data.api.client import APIConfig, CompaniesHouseClient
    from uk_data.api.filings import get_account_filings

    client = CompaniesHouseClient(APIConfig(api_key=api_key))
    try:
        filings = get_account_filings(client, company_number)
    except httpx.HTTPStatusError as exc:
        reason = exc.response.reason_phrase
        if exc.response.status_code == 401:
            reason = "it does not accept this API key"
        typer.echo(f"Error from Companies House: {reason}.", err=True)
        raise typer.Exit(code=1) from exc
    saved = failed = 0
    for filing in filings:
        if filing.document_id is None:
            continue
        try:
            rows = read_filing(client, company_number, filing, model=model)
        except Exception as exc:
            typer.echo(f"  {filing.date}  failed: {exc}", err=True)
            failed += 1
            continue
        add_accounts(rows, output)
        typer.echo(f"  {filing.date}  {rows['file_type'][0]}, {len(rows)} rows")
        saved += 1
    typer.echo(f"Done. {saved} filings added to {output}, {failed} failed.")
    if not saved:
        raise typer.Exit(code=1)


@app.command()
def query(
    sql: Annotated[str, typer.Argument(help='SQL to run on the table "accounts".')],
    parquet: AccountsFile = None,
) -> None:
    """Search the accounts file with SQL."""
    result = query_accounts(sql, parquet or default_accounts_path())
    if result is not None:
        typer.echo(str(result))


@app.command()
def report(
    company_name_or_id: Annotated[str, typer.Argument(help="Company name or ID.")],
    parquet: AccountsFile = None,
    sic_path: Annotated[
        Path | None, typer.Option("--sic", help="SIC code lookup file.")
    ] = None,
    forecast_horizon: Annotated[
        int, typer.Option("--horizon", help="Years to forecast.")
    ] = 3,
) -> None:
    """Write a financial analysis of one company."""
    from companies_house.analysis.reports import generate_report

    typer.echo(
        generate_report(
            company_name_or_id,
            parquet_path=parquet,
            forecast_horizon=forecast_horizon,
            sic_path=sic_path,
        )
    )


if __name__ == "__main__":
    app()
