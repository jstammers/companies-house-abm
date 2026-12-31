# Testing

## Conventions

- Tests in `tests/` using pytest with class-based organisation.
- `test_companies_house_*.py` — tests for the `companies_house` package (schema,
  storage, API, PDF).
- `test_accounts.py` — reading one set of accounts, using small made-up filings.
- `test_ingest.py` — XBRL ingest tests; imports from `companies_house.ingest.xbrl`
  directly.
- `test_company_analysis.py` — analysis tests; imports from
  `companies_house.analysis.*` directly.
- `test_xbrl_schema_integration.py` — validates real XBRL fixtures against the
  schema.
- `test_abm_*.py` — ABM agent/market/model/config tests.
- `test_data_sources.py` — data source and calibration tests.
- `test_layering.py` — data sources stay out of the model and reporting, and the runner
  knows no model.
- `test_runs.py` — every model with many seeds, with and without a policy. Add new models
  to `MODELS` there.
- `test_notebook.py` — runs the simulator with every model and policy, and checks the
  other working notebooks.
- XBRL ingest tests read real ZIPs of small filings. Only the download is mocked,
  by patching `accounts_files` and `download_accounts_file` in
  `companies_house.ingest.xbrl`.
- Coverage sources: `companies_house` and `companies_house_abm`.

## Layout

- `tests/` — shared suite covering all packages, plus `fixtures/` with real XBRL
  test files (HTML + XML).
- `packages/uk-data/tests/` — `uk-data` package tests (also collected by the root
  pytest config via `testpaths`).

## Markers

Integration and slow tests are opt-in. Run the fast offline suite with:

```bash
uv run pytest -m "not integration and not slow"
```
