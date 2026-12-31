"""Command-line interface for companies_house_abm."""

import warnings
from pathlib import Path
from typing import Annotated

import typer

from companies_house_abm import __version__

app = typer.Typer(
    name="companies_house_abm",
    help="Agent-Based Modelling using Companies House Account Data",
    add_completion=False,
)


def version_callback(value: bool) -> None:
    """Print version and exit."""
    if value:
        typer.echo(f"companies_house_abm version: {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool | None = typer.Option(
        None,
        "--version",
        "-v",
        help="Show version and exit.",
        callback=version_callback,
        is_eager=True,
    ),
) -> None:
    """Agent-Based Modelling using Companies House Account Data."""


@app.command()
def hello(
    name: str = typer.Argument("World", help="Name to greet"),
) -> None:
    """Say hello to someone."""
    typer.echo(f"Hello, {name}!")


@app.command()
def calibrate(
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            "-o",
            help="Path for the calibrated model configuration (YAML).",
        ),
    ] = Path("data/model_parameters_calibrated.yml"),
    accounts: Annotated[
        Path,
        typer.Option(help="Company accounts, from ``companies-house build``."),
    ] = Path("data/companies_house_accounts.parquet"),
    sic_file: Annotated[
        Path,
        typer.Option(help="SIC codes of companies, from ``ukd fetch-data``."),
    ] = Path("data/sic_codes.parquet"),
) -> None:
    """Write a model configuration calibrated to current UK data.

    Uses Companies House accounts for firms, and ONS, Bank of England, HMRC and HM
    Land Registry data for the rest, with published fallback values where a source
    is unavailable. To save the raw data itself, use ``ukd fetch-data``.
    """
    from companies_house_abm.abm.config import save_config
    from companies_house_abm.calibration import calibrate_model

    typer.echo("Calibrating model parameters...")
    output.parent.mkdir(parents=True, exist_ok=True)
    save_config(calibrate_model(None, accounts, sic_file), output)
    typer.echo(f"Calibrated config written -> {output}")


def _write_json(path: Path, data: object) -> None:
    """Write *data* as pretty-printed JSON to *path*."""
    import json as _json

    path.write_text(_json.dumps(data, indent=2, default=str), encoding="utf-8")


@app.command(name="profile-firms")
def profile_firms(
    parquet: Annotated[
        Path,
        typer.Option(
            "--parquet",
            "-p",
            help="Path to Companies House accounts parquet file.",
        ),
    ] = Path("data/companies_house_accounts.parquet"),
    sic_file: Annotated[
        Path | None,
        typer.Option(
            "--sic-file",
            "-s",
            help=(
                "Path to SIC code lookup (parquet or CSV) with columns "
                "'companies_house_registered_number' and 'sic_code'."
            ),
        ),
    ] = None,
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            "-o",
            help="Output file for fitted distribution parameters.",
        ),
    ] = Path("data/firm_distribution_parameters.yml"),
    output_format: Annotated[
        str,
        typer.Option(
            "--format",
            "-f",
            help="Output format: yaml or json.",
        ),
    ] = "yaml",
    sample: Annotated[
        float | None,
        typer.Option(
            "--sample",
            help=(
                "Fraction of data to sample (e.g. 0.01 for 1%%)."
                " Useful for large datasets."
            ),
        ),
    ] = None,
) -> None:
    """Profile firm financial data and fit statistical distributions.

    Analyses Companies House accounts data to generate per-sector,
    per-financial-year distribution parameters suitable for initialising
    firm agents in the ABM simulation.

    Examples:

    \\b
        # Profile all data (may be slow for large datasets)
        companies_house_abm profile-firms

    \\b
        # Profile a 1%% sample with SIC code lookup
        companies_house_abm profile-firms --sample 0.01 --sic-file data/sic_codes.csv

    \\b
        # Output as JSON
        companies_house_abm profile-firms --format json -o data/params.json
    """
    from companies_house_abm.calibration.firm_profiles import (
        run_profile_pipeline,
    )

    if not parquet.exists():
        typer.echo(f"Error: parquet file not found: {parquet}", err=True)
        raise typer.Exit(code=1)

    if output_format not in ("yaml", "json"):
        typer.echo(f"Error: unsupported format '{output_format}'", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Profiling firm data from {parquet}...")
    if sample is not None:
        typer.echo(f"  Sampling {sample:.1%} of data")
    if sic_file is not None:
        typer.echo(f"  Using SIC codes from {sic_file}")

    summary = run_profile_pipeline(
        parquet_path=parquet,
        sic_path=sic_file,
        output_path=output,
        output_format=output_format,
        sample_fraction=sample,
    )

    typer.echo(
        f"Done. Fitted {len(summary.parameters)} sector-year parameter sets"
        f" across {len(summary.sectors)} sectors"
        f" and {len(summary.financial_years)} financial years."
    )
    typer.echo(f"Parameters written to {output}")


@app.command(name="run-simulation")
def run_simulation(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            "-c",
            help=(
                "Path to model YAML config file. "
                "Defaults to config/model_parameters.yml."
            ),
        ),
    ] = None,
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            "-o",
            help="Directory to write results.",
        ),
    ] = Path("results"),
    periods: Annotated[
        int | None,
        typer.Option(
            "--periods",
            "-n",
            help="Number of periods to simulate. Overrides config value.",
        ),
    ] = None,
    output_format: Annotated[
        str,
        typer.Option(
            "--format",
            "-f",
            help="Output format for time-series data: csv, json, or parquet.",
        ),
    ] = "csv",
    evaluate: Annotated[
        bool,
        typer.Option(
            "--evaluate/--no-evaluate",
            help=(
                "Compare output to UK calibration targets "
                "and print an evaluation report."
            ),
        ),
    ] = False,
    warm_up: Annotated[
        int,
        typer.Option(
            "--warm-up",
            "-w",
            help=(
                "Number of leading periods to skip when computing "
                "evaluation statistics."
            ),
        ),
    ] = 0,
) -> None:
    """Run the ABM simulation and save results.

    Loads configuration from a YAML file (or built-in defaults), runs the
    simulation, and writes time-series results and optional evaluation reports
    to the output directory.

    Examples:

    \\b
        # Run with defaults and save CSV results
        companies_house_abm run-simulation

    \\b
        # Run for 40 quarters using a custom config
        companies_house_abm run-simulation --config calibrated.yml --periods 40

    \\b
        # Run and evaluate against calibration targets
        companies_house_abm run-simulation --periods 80 --evaluate --warm-up 20
    """
    from companies_house_abm.abm.config import load_config
    from companies_house_abm.abm.model import Simulation

    if output_format not in ("csv", "json", "parquet"):
        typer.echo(f"Error: unsupported format '{output_format}'", err=True)
        raise typer.Exit(code=1)

    typer.echo("Loading configuration...")
    cfg = load_config(config)
    n_periods = periods or cfg.simulation.periods
    typer.echo(
        f"Running simulation: {n_periods} periods, "
        f"{cfg.firms.sample_size} firms, "
        f"{cfg.households.count} households, "
        f"{cfg.banks.count} banks"
    )

    sim = Simulation(cfg)
    sim.initialize_agents()
    typer.echo(
        f"Agents initialised: {len(sim.firms)} firms, "
        f"{len(sim.households)} households, "
        f"{len(sim.banks)} banks"
    )

    result = sim.run(periods=n_periods)
    typer.echo(f"Simulation complete: {len(result.records)} periods recorded.")

    output.mkdir(parents=True, exist_ok=True)

    # ── Write time-series results ─────────────────────────────────────────
    import dataclasses

    records_data = [dataclasses.asdict(r) for r in result.records]

    if output_format == "json":
        _write_json(output / "simulation_results.json", records_data)
        typer.echo(f"  Results -> {output / 'simulation_results.json'}")
    elif output_format == "parquet":
        try:
            import polars as pl

            df = pl.DataFrame(records_data)
            df.write_parquet(output / "simulation_results.parquet")
            typer.echo(f"  Results -> {output / 'simulation_results.parquet'}")
        except ImportError:
            typer.echo(
                "polars is required for parquet output. Falling back to CSV.", err=True
            )
            output_format = "csv"

    if output_format == "csv":
        import csv

        csv_path = output / "simulation_results.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            if records_data:
                writer = csv.DictWriter(fh, fieldnames=records_data[0].keys())
                writer.writeheader()
                writer.writerows(records_data)
        typer.echo(f"  Results -> {csv_path}")

    # ── Evaluation ────────────────────────────────────────────────────────
    if evaluate:
        from companies_house_abm.reporting.evaluation import evaluate_simulation

        typer.echo("\nEvaluating against UK calibration targets...")
        report = evaluate_simulation(result, warm_up=warm_up)
        typer.echo(report.summary())

        _write_json(output / "evaluation_report.json", report.as_dict())
        typer.echo(f"\n  Evaluation report -> {output / 'evaluation_report.json'}")

    typer.echo("Done.")


@app.command(name="run-sector-model")
def run_sector_model(
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            "-o",
            help="Directory to write results.",
        ),
    ] = Path("results/sector"),
    periods: Annotated[
        int,
        typer.Option(
            "--periods",
            "-n",
            help="Number of periods to simulate.",
        ),
    ] = 80,
    n_households: Annotated[
        int,
        typer.Option(
            "--households",
            help="Number of household agents.",
        ),
    ] = 1000,
    n_banks: Annotated[
        int,
        typer.Option(
            "--banks",
            help="Number of bank agents.",
        ),
    ] = 5,
    seed: Annotated[
        int,
        typer.Option(
            "--seed",
            help="Random seed.",
        ),
    ] = 42,
    evaluate: Annotated[
        bool,
        typer.Option(
            "--evaluate/--no-evaluate",
            help="Print evaluation report against UK calibration targets.",
        ),
    ] = True,
    warm_up: Annotated[
        int,
        typer.Option(
            "--warm-up",
            help="Periods to skip when computing evaluation statistics.",
        ),
    ] = 20,
) -> None:
    """Run the sector-representative ABM (one firm per sector).

    Creates a simplified simulation with exactly one representative firm per
    UK industry sector, calibrated to ONS Blue Book 2023 macroeconomic data.
    The aggregate of firm outputs approximates real UK GDP, employment and
    wage shares.

    Examples:

    \\b
        # Run 80 quarters and evaluate against UK targets
        companies_house_abm run-sector-model

    \\b
        # Run with a larger household population
        companies_house_abm run-sector-model --households 5000 --periods 120
    """
    import dataclasses

    from companies_house_abm.abm.sector_model import (
        SECTOR_PROFILES,
        create_sector_representative_simulation,
    )

    typer.echo(
        f"Creating sector-representative simulation: "
        f"{len(SECTOR_PROFILES)} sectors, "
        f"{n_households} households, {n_banks} banks"
    )

    sim = create_sector_representative_simulation(
        n_households=n_households,
        n_banks=n_banks,
        seed=seed,
        periods=periods,
    )

    typer.echo(
        f"Agents initialised: {len(sim.firms)} sector firms, "
        f"{len(sim.households)} households, {len(sim.banks)} banks"
    )

    # Print sector summary
    typer.echo("\nSector firms:")
    total_turnover = sum(f.turnover for f in sim.firms)
    for firm in sim.firms:
        share = firm.turnover / total_turnover if total_turnover > 0 else 0.0
        typer.echo(
            f"  {firm.sector:<30}  "
            f"turnover=£{firm.turnover / 1e9:.1f}B/q  "
            f"employees={firm.employees:,}  "
            f"share={share:.1%}"
        )
    typer.echo(f"  {'TOTAL':<30}  turnover=£{total_turnover / 1e9:.1f}B/q\n")

    result = sim.run(periods=periods)
    typer.echo(f"Simulation complete: {len(result.records)} periods.")

    output.mkdir(parents=True, exist_ok=True)

    # Write CSV results
    import csv

    records_data = [dataclasses.asdict(r) for r in result.records]
    csv_path = output / "sector_model_results.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        if records_data:
            writer = csv.DictWriter(fh, fieldnames=records_data[0].keys())
            writer.writeheader()
            writer.writerows(records_data)
    typer.echo(f"  Results -> {csv_path}")

    if evaluate:
        from companies_house_abm.reporting.evaluation import evaluate_simulation

        typer.echo("\nEvaluating against UK calibration targets...")
        report = evaluate_simulation(result, warm_up=warm_up)
        typer.echo(report.summary())
        _write_json(output / "sector_evaluation_report.json", report.as_dict())
        report_path = output / "sector_evaluation_report.json"
        typer.echo(f"\n  Evaluation report -> {report_path}")

    typer.echo("Done.")


@app.command()
def serve(
    host: str = typer.Option(
        "127.0.0.1", "--host", "-H", help="Host to bind the server to."
    ),
    port: int = typer.Option(8000, "--port", "-p", help="Port to bind the server to."),
    reload: bool = typer.Option(
        False, "--reload", help="Enable auto-reload for development."
    ),
) -> None:
    """Launch the deprecated FastAPI economy simulator web application."""
    message = (
        "The FastAPI `serve` command is deprecated and will be removed in a future "
        "release as the project moves toward Mesa-native simulation tooling."
    )
    warnings.warn(message, DeprecationWarning, stacklevel=2)
    typer.echo(f"Deprecation warning: {message}")
    try:
        import uvicorn
    except ImportError:
        typer.echo(
            "uvicorn is not installed. Install the ABM extras:\n  uv sync --all-groups",
            err=True,
        )
        raise typer.Exit(code=1) from None

    typer.echo(f"Starting economy simulator at http://{host}:{port}")
    uvicorn.run(
        "companies_house_abm.webapp.app:app",
        host=host,
        port=port,
        reload=reload,
    )


# ---------------------------------------------------------------------------
# Housing sub-app
# ---------------------------------------------------------------------------

housing_app = typer.Typer(
    name="housing",
    help="Housing market simulation commands.",
)
app.add_typer(housing_app, name="housing")


@housing_app.command(name="simulate-historical")
def simulate_historical(
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            "-o",
            help="Directory to write results.",
        ),
    ] = Path("results/historical"),
    start: Annotated[
        str,
        typer.Option(
            "--start",
            help="Start quarter (e.g. 2013Q1).",
        ),
    ] = "2013Q1",
    end: Annotated[
        str,
        typer.Option(
            "--end",
            help="End quarter (e.g. 2024Q4).",
        ),
    ] = "2024Q4",
    output_format: Annotated[
        str,
        typer.Option(
            "--format",
            "-f",
            help="Output format: csv, json, or parquet.",
        ),
    ] = "csv",
    evaluate: Annotated[
        bool,
        typer.Option(
            "--evaluate/--no-evaluate",
            help="Compare against actual UK housing data.",
        ),
    ] = False,
) -> None:
    """Run a historical UK housing market simulation.

    Drives the ABM with actual Bank Rate, mortgage rate, and income
    data from the specified period, applying regulatory events
    (MMR, stamp duty changes, COVID measures) at their historical
    dates.  Compares simulated house prices against actual UK HPI.

    Examples:

    \\b
        # Run full 2013-2024 simulation
        companies_house_abm housing simulate-historical

    \\b
        # Run 2015-2024 with evaluation
        companies_house_abm housing simulate-historical \\
            --start 2015Q1 --evaluate

    \\b
        # Save as JSON
        companies_house_abm housing simulate-historical \\
            --format json --output results/historical
    """
    from companies_house_abm.abm.historical_simulation import HistoricalSimulation
    from companies_house_abm.calibration import build_uk_2013_2024

    if output_format not in ("csv", "json", "parquet"):
        typer.echo(f"Error: unsupported format '{output_format}'", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Building UK housing scenario ({start} to {end})...")
    scenario = build_uk_2013_2024()

    # Trim scenario to requested window
    labels = scenario.quarter_labels
    if start != "2013Q1" or end != "2024Q4":
        try:
            s_idx = labels.index(start)
        except ValueError:
            typer.echo(f"Error: invalid start quarter '{start}'", err=True)
            raise typer.Exit(code=1) from None
        try:
            e_idx = labels.index(end)
        except ValueError:
            typer.echo(f"Error: invalid end quarter '{end}'", err=True)
            raise typer.Exit(code=1) from None

        from dataclasses import replace as dc_replace

        n = e_idx - s_idx + 1
        scenario = dc_replace(
            scenario,
            start_quarter=start,
            n_periods=n,
            initial_average_price=scenario.actual_hpi[s_idx],
            bank_rate_path=scenario.bank_rate_path[s_idx : e_idx + 1],
            mortgage_rate_path=scenario.mortgage_rate_path[s_idx : e_idx + 1],
            income_growth_path=scenario.income_growth_path[s_idx : e_idx + 1],
            regulatory_events=[
                dc_replace(e, period=e.period - s_idx)
                for e in scenario.regulatory_events
                if s_idx <= e.period <= e_idx
            ],
            actual_hpi=scenario.actual_hpi[s_idx : e_idx + 1],
            actual_transactions=scenario.actual_transactions[s_idx : e_idx + 1],
        )

    typer.echo(
        f"Scenario: {scenario.n_periods} periods, "
        f"{len(scenario.regulatory_events)} regulatory events"
    )

    typer.echo("Running historical simulation...")
    hsim = HistoricalSimulation(scenario)
    result = hsim.run()

    typer.echo(f"Simulation complete: {len(result.records)} periods.")
    typer.echo(result.summary())

    # ── Write results ────────────────────────────────────────────────
    output.mkdir(parents=True, exist_ok=True)

    import dataclasses

    records_data = [dataclasses.asdict(r) for r in result.records]

    # Add quarter labels and actual data
    for i, rec in enumerate(records_data):
        if i < len(result.quarter_labels):
            rec["quarter"] = result.quarter_labels[i]
        if i < len(result.actual_hpi):
            rec["actual_house_price"] = result.actual_hpi[i]
        if i < len(result.actual_transactions):
            rec["actual_transactions"] = result.actual_transactions[i]

    if output_format == "json":
        _write_json(output / "historical_results.json", records_data)
        typer.echo(f"  Results -> {output / 'historical_results.json'}")
    elif output_format == "parquet":
        try:
            import polars as pl

            df = pl.DataFrame(records_data)
            df.write_parquet(output / "historical_results.parquet")
            typer.echo(f"  Results -> {output / 'historical_results.parquet'}")
        except ImportError:
            typer.echo(
                "polars required for parquet. Falling back to CSV.",
                err=True,
            )
            output_format = "csv"

    if output_format == "csv":
        import csv

        csv_path = output / "historical_results.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            if records_data:
                writer = csv.DictWriter(fh, fieldnames=records_data[0].keys())
                writer.writeheader()
                writer.writerows(records_data)
        typer.echo(f"  Results -> {csv_path}")

    # ── Evaluation ───────────────────────────────────────────────────
    if evaluate:
        from companies_house_abm.reporting.evaluation import evaluate_historical

        typer.echo("\nEvaluating against actual UK housing data...")
        report = evaluate_historical(result, warm_up=4)
        typer.echo(report.summary())
        _write_json(output / "historical_evaluation.json", report.as_dict())
        typer.echo(f"  Report -> {output / 'historical_evaluation.json'}")

    typer.echo("Done.")


if __name__ == "__main__":
    app()
