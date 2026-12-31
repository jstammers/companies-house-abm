# Companies House ABM

Agent-Based Modelling using Companies House Account Data

## Installation

Install using pip:

```bash
pip install companies_house_abm
```

Or using uv (recommended):

```bash
uv add companies_house_abm
```

To install with ABM and web application support:

```bash
uv sync --all-groups
```

## Quick Start

```python
import companies_house_abm

print(companies_house_abm.__version__)
```

### Command Line Interface

Each package has its own command: `companies-house` for company accounts, `ukd` for
UK economic data, and `companies_house_abm` for the model.

#### Build a file of company accounts

```bash
# Read folders of accounts ZIPs into one Parquet file
companies-house build ./zips/ --output accounts.parquet

# Download the latest daily ZIPs first, and include them
companies-house build ./zips/ --download ./daily/ --output accounts.parquet
```

#### Fetch UK economic data

Save publicly available data from ONS, Bank of England, HMRC, HM Land Registry and
Companies House:

```bash
# Fetch all sources and save to ./data/
ukd fetch-data

# Fetch only ONS and Bank of England data
ukd fetch-data --source ons --source boe
```

#### Calibrate the model

```bash
# Write a model config calibrated to current UK data
companies_house_abm calibrate --output ./calibrated.yml

# Say hello
companies_house_abm hello World

# Profile firm data and fit distributions
companies_house_abm profile-firms \
    --parquet data/companies_house_accounts.parquet \
    --output data/firm_distribution_parameters.yml

# Profile with SIC code sector assignment
companies_house_abm profile-firms \
    --sic-file data/sic_codes.csv \
    --sample 0.01

# Output as JSON
companies_house_abm profile-firms --format json -o data/params.json
```

### Interactive Notebooks

Marimo notebooks are available in `notebooks/` for interactive exploration:

```bash
# Firm data analysis (profiling, distributions, parameter export)
marimo edit notebooks/firm_data_analysis.py

# Individual agent explorers
marimo edit notebooks/firm_agent.py
marimo edit notebooks/ecosystem.py

# Did places that lost the most public spending fall behind?
# Maps, linear regressions and a Bayesian hierarchical model (PyMC)
marimo edit notebooks/regional_investment.py
```

#### Launch the deprecated FastAPI web application

```bash
# Start the economy simulator at http://127.0.0.1:8000
companies_house_abm serve

# Custom host and port
companies_house_abm serve --host 0.0.0.0 --port 8080

# Enable auto-reload for development
companies_house_abm serve --reload
```

`companies_house_abm serve` remains available as a legacy interface, but it is
deprecated while the simulator transitions toward Mesa-native tooling.

### ABM Usage

```python
from companies_house_abm.abm import Simulation, load_config

config = load_config()  # reads config/model_parameters.yml
sim = Simulation(config)
sim.initialize_agents()
result = sim.run(periods=60)

# Access housing market results
for rec in result.records:
    print(f"Period {rec.period}: Price=£{rec.average_house_price:,.0f} "
          f"Ownership={rec.homeownership_rate:.1%}")
```

See the [Housing Market](housing-market.md) documentation for full details on
running housing simulations, policy experiments, and calibration from live data.

See the [Financial Market Crash Model](financial-market-crash.md) for the
literature review, data-source review and design plan for the leveraged-investor
asset market module.

## Development

### Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) for package management

### Setup

Clone the repository and install dependencies:

```bash
git clone https://github.com/jstammers/companies-house-abm.git
cd companies-house-abm
make install
```

### Running Tests

```bash
make test

# With coverage
make test-cov

# Across all Python versions
make test-matrix
```

### Code Quality

```bash
# Run all checks (lint, format, type-check)
make verify

# Auto-fix lint and format issues
make fix
```

### Prek Hooks

Install prek hooks:

```bash
prek install
```

## License

This project is licensed under the MIT License - see the [LICENSE](https://github.com/jstammers/companies-house-abm/blob/main/LICENSE) file for details.
