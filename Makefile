.PHONY: verify fix lint format format-check type-check install test test-cov test-integration test-uk-data test-uk-data-integration test-matrix test-matrix-cov pysentry docs docs-serve build-rust benchmark

# Verify - check everything without making changes
verify: lint format-check type-check

# Fix - automatically fix what can be fixed
fix:
	uv run ruff check --fix .
	uv run ruff format .

# Individual targets
lint:
	uv run ruff check .

format-check:
	uv run ruff format --check .

format:
	uv run ruff format .

type-check:
	uv run ty check

# Install all dependencies
install:
	uv sync --all-groups

# Run tests (all packages, excluding integration)
test:
	uv run pytest tests/ packages/uk-data/tests/ -m "not integration" -v

# Run tests with coverage
test-cov:
	uv run pytest -m "not integration" --cov --cov-report=xml --cov-report=term-missing

# Run live-source integration tests explicitly
test-integration:
	uv run pytest tests/ packages/uk-data/tests/ -m integration -v

# Run uk-data unit tests only
test-uk-data:
	uv run pytest packages/uk-data/tests/ -m "not integration" -v

# Run uk-data integration tests only
test-uk-data-integration:
	uv run pytest packages/uk-data/tests/ -m integration -v

# Run tests across all Python versions
test-matrix:
	uv run hatch test

# Run tests with coverage across all Python versions
test-matrix-cov:
	uv run hatch test --cover


# Dependency vulnerability scanning.
# PYSEC-2026-89 (markdown, HIGH) has no available fix: the vulnerable range
# extends past the latest published release, per pysentry's own "unfixable"
# classification. --ignore-while-no-fix drops it only until a fixed version
# ships, at which point this scan starts failing again until it's upgraded.
# GHSA-rr9w-vmjp-9cg9 (pillow, MEDIUM) affects every release up to 13.0.0. It
# needs ImageMath, which nothing here uses; pillow only comes with matplotlib.
pysentry:
	uv run pysentry-rs --ignore-while-no-fix PYSEC-2026-89 --ignore-while-no-fix GHSA-rr9w-vmjp-9cg9


# Build the Rust ABM extension (requires cargo + maturin)
build-rust:
	./scripts/build_rust_abm.sh

# Run ABM performance benchmark (Python vs Rust)
benchmark:
	uv run python scripts/run_benchmark.py

# Documentation
docs:
	uv run mkdocs build

docs-serve:
	uv run mkdocs serve
