# Architecture

This is a **uv workspace monorepo** following the [uv recommended workspace
layout](https://docs.astral.sh/uv/concepts/projects/workspaces/). Packages live
under `packages/`, each with its own `pyproject.toml` and `src/<name>/` source
tree.

## Packages

1. **`companies-house`** (`packages/companies-house/`) — Standalone package for
   ingesting, storing, and analysing Companies House financial data. Supports
   XBRL (bulk ZIPs and the REST API), PDF extraction (via kreuzberg), SQL
   queries on Parquet, and company financial analysis with sector
   benchmarking. Depends on `uk-data` for the Companies House REST API client.

2. **`uk-data`** (`packages/uk-data/`) — Unified UK data-loading layer. Source
   **adapters** (Companies House REST + bulk, ONS, BoE, HMRC, Land Registry,
   EPC, historical, regional), **workflows** (high-level `fetch_*` helpers),
   **transformers**, typed **models** (`TimeSeries`, `Entity`, `Event`),
   **storage** (`RawStore`/`CanonicalStore`), and a `UKDataClient`. This is the
   single home for external data retrieval.

3. **`companies_house_abm`** (`packages/companies-house-abm/`) — Agent-Based
   Model of the UK economy calibrated from Companies House data. Depends on
   `uk-data`, which only the `calibration/` layer imports. Contains the ABM
   agents/markets/simulation, a `calibration/` layer (data→`ModelConfig`, firm
   profiling, input-output, parameter sweeps), a `reporting/` layer (simulation
   evaluation), and a FastAPI economy simulator webapp. Raw data retrieval lives
   in `uk-data`, not here; `tests/test_layering.py` enforces this.

4. **`companies-house-abm-rust`** (`packages/rust-abm/`) — Optional Rust
   extension built with maturin. Outputs `companies_house_abm._rust_abm`. Not a
   uv workspace member; built separately via `make build-rust`.

**Status**: Alpha (v0.4.1 ABM / v0.2.1 companies-house) · **License**: MIT ·
**Python**: >=3.12 (CI tests 3.12-3.14)

## Repository Structure

```
packages/
├── companies-house/                  # Standalone data package
│   ├── pyproject.toml                # Package config (hatchling)
│   └── src/companies_house/
│       ├── __init__.py               # Exports: CompanyFiling, COMPANIES_HOUSE_SCHEMA, etc.
│       ├── py.typed                  # PEP 561 marker
│       ├── schema.py                 # 39-column Polars schema + Pydantic CompanyFiling model
│       ├── cli.py                    # Typer CLI: build, fetch, query, report
│       ├── ingest/                   # Ingestion pipelines
│       │   ├── accounts.py           # Reads one set of accounts (iXBRL or XBRL)
│       │   ├── xbrl.py               # Runs it over ZIPs, in parallel, and merges
│       │   ├── api.py                # Reads one company's filings from the REST API
│       │   └── pdf.py                # PDF via kreuzberg text extraction (optional dep)
│       ├── storage.py                # Parquet files: merge, add to, query with SQL
│       └── analysis/                 # Company financial analysis
│           ├── reports.py            # CompanyReport, analyse_company, generate_report
│           ├── forecasting.py        # ForecastResult, linear trend extrapolation
│           ├── benchmarks.py         # SectorBenchmark, revenue-weighted peer comparison
│           └── formatting.py         # Report text generation, tables, ordinal helpers
├── uk-data/                          # Unified UK data-loading layer
│   ├── pyproject.toml                # Package config (hatchling)
│   └── src/uk_data/
│       ├── client.py                 # UKDataClient: source registry front door
│       ├── registry.py               # Adapter registry
│       ├── cli.py                    # Typer CLI: fetch-data, sources, get-series, entities, events
│       ├── adapters/                 # Source-specific fetchers (CH, ONS, BoE, HMRC, LR, EPC, historical, regional)
│       ├── workflows/                # High-level fetch_* helpers (boe, ons, historical, snapshot)
│       ├── transformers/             # Raw → TimeSeries/Entity/Event transformers
│       ├── models/                   # Typed records: TimeSeries, Entity, Event
│       ├── storage/                  # RawStore + CanonicalStore (parquet/DuckDB)
│       ├── api/                      # Companies House REST API client
│       │   ├── client.py             # APIConfig, CompaniesHouseClient (auth, rate limiting)
│       │   ├── search.py             # Company search endpoint
│       │   ├── filings.py            # Filing history + document download
│       │   └── models.py             # Pydantic response models
│       └── utils/                    # Shared HTTP (urllib + cache) + series helpers
├── companies-house-abm/              # ABM package
│   ├── pyproject.toml                # Package config (hatchling)
│   └── src/companies_house_abm/
│       ├── __init__.py               # Package version
│       ├── cli.py                    # ABM CLI: calibrate, profile-firms, run/evaluate simulations, serve
│       ├── calibration/             # Data → ModelConfig (retrieval lives in uk-data)
│       │   ├── from_data.py          # Translate fetched ONS/BoE/HMRC data into ModelConfig
│       │   ├── firms.py              # Company accounts → sectors, sizes and cash of firms
│       │   ├── firm_profiles.py      # Firm data loading, profiling and distribution fitting
│       │   ├── input_output.py       # Published ONS input-output table (static)
│       │   ├── scenarios.py          # Build historical scenarios from uk_data series
│       │   ├── sweep.py              # Parameter sweeps + sensitivity analysis
│       │   └── uk_economy.py         # Measure and fit the toy UK economy
│       ├── reporting/                # Simulation evaluation vs calibration targets
│       │   ├── evaluation.py         # evaluate_simulation, evaluate_historical, reports
│       │   ├── policy.py             # Effect of a policy, in any model
│       │   ├── runs.py               # Run any model with many seeds (docs/running-models.md)
│       │   └── stylised_facts.py     # The same business-cycle facts for data and model
│       ├── webapp/                   # FastAPI economy simulator
│       │   ├── app.py                # REST API + static file serving
│       │   ├── models.py             # Pydantic request/response models
│       │   └── static/               # Frontend assets (index.html, app.js, styles.css)
│       └── abm/                      # Agent-based model
│           ├── config.py             # Frozen dataclass configuration + YAML loader
│           ├── rules.py              # Taxes, interest rate rules, lending limits (docs/policies.md)
│           ├── timeline.py           # When a rule applies
│           ├── base.py               # Base classes of the Mesa models and agents
│           ├── model.py              # Simulation orchestrator
│           ├── uk_economy.py         # Toy UK economy (docs/uk-economy.md)
│           ├── farmer/               # Farmer's models (docs/farmer-models.md)
│           ├── agents/               # Firm, Household, Bank, CentralBank, Government
│           └── markets/              # Goods, Labour, Credit, Housing
└── rust-abm/                         # Rust ABM extension (maturin, not a uv member)
    ├── Cargo.toml
    ├── pyproject.toml                # maturin build config
    ├── python/                       # Python stubs / init for the extension
    └── src/                          # Rust source
tests/                                # Pytest test suite (all packages tested together)
config/model_parameters.yml           # ABM model parameters (200+)
docs/                                 # MkDocs documentation
notebooks/                            # Marimo interactive notebooks
scripts/
├── build_rust_abm.sh                 # Build & install Rust extension
└── run_benchmark.py                  # Python vs Rust benchmark
```

## Workspace Architecture

The monorepo uses **uv workspace** with `members = ["packages/*"]` in the root
`pyproject.toml`. The root is a virtual workspace root (`package = false`) that
holds only dev/docs dependency groups and project-wide tool configuration.

Each package uses `hatchling` as its build backend and declares
`packages = ["src/<name>"]` in `[tool.hatch.build.targets.wheel]`.

### Workspace Sources

`companies_house_abm` declares:

```toml
[tool.uv.sources]
uk-data = { workspace = true }
```

so `uk-data` resolves to the local workspace member rather than PyPI. The root
declares `companies-house` the same way, because the dev group installs
`companies-house[xbrl,analysis]` for the tests.

## Dual Schema (`schema.py`)

The 39-column Companies House schema has two representations in
`companies_house/schema.py`:

| Representation | Type | Purpose |
|---|---|---|
| `COMPANIES_HOUSE_SCHEMA` | `dict[str, pl.DataType]` | Polars DataFrame construction, Parquet I/O |
| `CompanyFiling` | Pydantic `BaseModel` | LLM extraction target, API validation |

`CompanyFiling` has methods: `to_polars_row()`, `polars_schema()`.

## Storage

Company accounts are Parquet files, handled by `companies_house.storage`:

- `build_dataset()` in `companies_house.ingest.xbrl` keeps a Parquet file for each
  ZIP, and `merge_parts()` joins them. The last filing for each company and period is
  kept.
- The file is sorted by company, not partitioned. Looking up one company then skips
  almost all of it, and it is 44% smaller than in the order the ZIPs were read.
- `add_accounts()` adds rows to an existing file.
- `query_accounts()` runs SQL on a file through an in-memory DuckDB.

## PDF Extraction Pipeline

```
PDF bytes → kreuzberg (text extraction) → structured output → CompanyFiling → Parquet
```

- **kreuzberg**: Async PDF/image text extraction with OCR support (optional dep
  `companies-house[pdf]`)

## Companies House API Client

Lives in `uk_data.api` (`from uk_data.api.client import APIConfig,
CompaniesHouseClient`). Consumed by the `companies_house` CLI's
`search`/`filings`/`fetch` commands.

- HTTP Basic auth (API key as username, empty password)
- Rate limiting: 600 requests / 5 minutes (configurable)
- Auth via `COMPANIES_HOUSE_API_KEY` env var or `APIConfig(api_key=...)`
- Endpoints: search, filing history, document download (handles S3 redirect)

## Rust Extension (`packages/rust-abm/`)

The Rust extension is **not** a uv workspace member — it is built with maturin
separately:

```bash
make build-rust          # builds release .so and copies to packages/companies-house-abm/src/companies_house_abm/
make build-rust -- --dev # debug build
```

The output `.so` (`_rust_abm.cpython-*.so`) is placed alongside the Python ABM
package and is `import`-able as `companies_house_abm._rust_abm`. Tests that
require it are skipped automatically when the extension is not built.

## Environment Variables

| Variable | Required | Purpose |
|----------|----------|---------|
| `COMPANIES_HOUSE_API_KEY` | For API commands | HTTP Basic auth username for Companies House REST API |

## Dependencies

### companies-house (standalone package)

| Dependency | Purpose |
|---|---|
| polars, pyarrow | DataFrame + Parquet I/O |
| duckdb | SQL on Parquet files |
| typer | CLI framework |
| pydantic | Schema validation |

Optional: `lxml` (xbrl), `kreuzberg` (pdf), `numpy`+`scipy`
(analysis). Depends on `uk-data` for the Companies House REST API client.

### uk-data (data-loading package)

| Dependency | Purpose |
|---|---|
| polars, pyarrow | DataFrame + Parquet I/O |
| duckdb | CanonicalStore upsert/query |
| typer | CLI framework |
| pydantic | Typed response/record models |
| httpx | Downloads (via `uk_data.utils.http`) |
| fastexcel | Reads the regional spreadsheets |

### companies_house_abm (ABM package)

Depends on `uk-data` (used by `calibration/` only), plus: mesa, networkx,
numpy, scipy, matplotlib, pyyaml, marimo, fastapi, uvicorn, pydantic.

### Dev

pytest, pytest-cov, ruff, ty, hatch, prek, pysentry-rs.

### Research

pymc, arviz and geopandas, in the `research` dependency group. Only
`notebooks/regional_investment.py` uses them.
