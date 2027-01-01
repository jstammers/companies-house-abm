# UK Housing Market ABM

## Overview

The housing market module simulates the UK residential property market using
**bilateral matching with aspiration-level pricing**, following the approach
described by Farmer (2025) and adapted for the UK by Baptista et al. (2016)
and Carro et al. (2022).

Unlike the goods or labour markets, the housing market does **not** clear to
equilibrium. Buyers and sellers are matched bilaterally, prices adjust
sluggishly through aspiration-level adaptation, and persistent imbalances
between supply and demand are the norm — just like real housing markets.

## Architecture

### Components

| Component | File | Purpose |
|-----------|------|---------|
| **Property** | `abm/assets/property.py` | Passive asset: value, type, region, listing state |
| **Mortgage** | `abm/assets/mortgage.py` | Loan contract: principal, rate, LTV, arrears tracking |
| **HousingMarket** | `abm/markets/housing.py` | Bilateral matching, aspiration-level pricing |
| **Household** (extended) | `abm/agents/household.py` | Tenure, buy/rent decision, housing payment |
| **Bank** (extended) | `abm/agents/bank.py` | Mortgage evaluation, origination, foreclosure |
| **Config** | `abm/config.py` | `PropertyConfig`, `HousingMarketConfig`, `MortgageConfig` |
| **Data sources** | `uk_data.adapters.land_registry`, `uk_data.workflows.ons` | UK house price and tenure data |

### Data Flow

```
Household.decide_buy_or_rent()        →  wants_to_buy = True/False
Owner sell decision (1.5% a quarter)  →  Property.list_for_sale()
Repossession                          →  Property.list_for_sale()
                                         ↓
                            HousingMarket.clear()
                                         ↓
                    ┌────────────────────────────────────────┐
                    │  1. Update asking prices (aspiration)  │
                    │  2. Collect buyers who are looking     │
                    │  3. Collect listings (on_market)       │
                    │  4. Bilateral matching                 │
                    │  5. Revalue all homes                  │
                    └────────────────────────────────────────┘
                                         ↓
              Bank.evaluate_mortgage() → Bank.originate_mortgage()
                                         ↓
                              Property.sell() → ownership transfer
```

A period is a quarter. Rent and mortgage payments are monthly amounts, so three are paid in
each period.

## Key Mechanisms

### Aspiration-Level Pricing (Farmer 2025)

Sellers ask for more than the home is worth and gradually lower the price:

1. **Initial listing**: `asking_price = market_value × (1 + initial_markup)`
   (default markup: 5%)
2. **Reduction**: `asking_price *= (1 - price_reduction_rate)` for each quarter without a
   sale (default reduction: 10%)
3. **Delisting**: owners give up after `max_months_listed` months (default: 6). Empty homes,
   such as repossessed ones, stay on the market.

### How House Prices Change

After each quarter, the value of every home changes by the same percentage:

```
growth = total paid for the homes sold ÷ total value of those homes
```

If homes sell at the first asking price, prices rise. If sellers have to lower the price,
prices fall. Like an official index, this does not depend on whether cheap or expensive
homes were sold.

### Buy/Rent Decision

A renter wants to buy if a year in the average home costs less as an owner than as a tenant:

- **Owning** = interest on the part that must be borrowed + maintenance − expected growth in
  the value
- **Renting** = 12 × the average monthly rent

People expect prices to grow by a mix of the recent trend (65% weight) and 2% a year (35%).
Renters with more savings borrow less, so high mortgage rates put off some of them and not
others. Buyers must have a job.

Only `search_share` of those who want to buy look for a home in a given quarter. It is set so
that about 1% of homes are sold each quarter, as in the UK.

### FPC Macroprudential Toolkit

Bank mortgage evaluation applies the Financial Policy Committee's
macroprudential tools:

| Check | Default | Description |
|-------|---------|-------------|
| **LTV cap** | 90% | Loan-to-value ratio must not exceed this |
| **DTI cap** | 4.5× | Debt-to-income ratio must not exceed this |
| **Stress test** | +3% buffer | Borrower must afford payments at rate + buffer |
| **Affordability** | <40% income | Stressed monthly payment < 40% of gross income |

These parameters are fully configurable, enabling policy experiments
(e.g. varying the LTV cap to study bubble sensitivity per Baptista et al.).

### Bilateral Matching

Each period, the market matches buyers to properties:

1. Shuffle buyers randomly (fairness)
2. Each buyer's budget is the lowest of three amounts:
   - savings plus the largest loan that a bank would give for the buyer's income
   - the price for which the savings cover the deposit and the transaction costs
   - the price that the buyer has in mind: 4.5 × yearly income, with a random spread between
     buyers (Baptista et al. 2016, equation 3)
3. Buyer visits up to `search_intensity` (default: 10) homes within the budget
4. Buyer picks the one with the highest value
5. Bank evaluates the mortgage application
6. If approved: ownership transfers and the seller's mortgage is paid off. The buyer pays the
   transaction costs, which go to the government.

### Repossession

A household that cannot pay for three months loses the home, which is then sold. The sale
pays off the mortgage. The household keeps what is left, or owes the rest.

## Running a Simulation

### Basic Usage

```python
from companies_house_abm.abm.model import Simulation

sim = Simulation.from_config()
result = sim.run(periods=20)  # 20 quarters = 5 years

# Access housing time series
for record in result.records:
    print(
        f"Period {record.period}: "
        f"Price=£{record.average_house_price:,.0f} "
        f"Txns={record.housing_transactions} "
        f"Ownership={record.homeownership_rate:.1%}"
    )
```

### Custom Configuration

```python
from companies_house_abm.abm.config import (
    HousingMarketConfig,
    ModelConfig,
    MortgageConfig,
    PropertyConfig,
    SimulationConfig,
)
from companies_house_abm.abm.model import Simulation

config = ModelConfig(
    simulation=SimulationConfig(periods=40, seed=42),
    properties=PropertyConfig(count=5000, average_price=300_000),
    housing_market=HousingMarketConfig(
        search_intensity=15,
        price_reduction_rate=0.08,
    ),
    mortgage=MortgageConfig(
        max_ltv=0.80,        # Tighter LTV cap
        max_dti=4.0,         # Tighter DTI limit
        stress_test_buffer=0.04,
    ),
)

sim = Simulation(config)
sim.initialize_agents()
result = sim.run()
```

### Policy Experiments

Compare the effect of different LTV caps:

```python
from companies_house_abm.abm.config import ModelConfig, MortgageConfig
from companies_house_abm.abm.model import Simulation

for max_ltv in [0.75, 0.85, 0.95]:
    config = ModelConfig(mortgage=MortgageConfig(max_ltv=max_ltv))
    sim = Simulation(config)
    sim.initialize_agents()
    result = sim.run(periods=20)
    final = result.records[-1]
    print(
        f"LTV={max_ltv:.0%}: "
        f"Price=£{final.average_house_price:,.0f} "
        f"Txns={sum(r.housing_transactions for r in result.records)}"
    )
```

To change a rule part of the way through a run, see [Policies](policies.md).

### In the browser

`uv run marimo run notebooks/simulator.py` runs the whole economy, with its housing market,
in the browser. Lending limits, stamp duty and the interest rate are among the policies, and
the settings above among the settings. See
[Run a Model Many Times](running-models.md#in-the-browser).

### What Moves House Prices

Average change in house prices compared with an unchanged economy, over 16 pairs of runs. The
change comes after five years, and the mortgage rate is otherwise held at 3.5%. Differences
of less than 2 points can be chance:

| Change | After 1 year | After 3 years | After 7 years |
|---|---:|---:|---:|
| Mortgage rate 5% | −1% | −1% | −1% |
| Mortgage rate 8% | −5% | −17% | −33% |
| Loans up to 3 × income, not 4.5 | −3% | −7% | −11% |
| Loans up to 75% of the value, not 90% | −2% | −3% | −5% |
| Transaction costs 10%, not 5% | −1% | −1% | −1% |
| Pay 10% higher | 0% | +3% | +7% |

People want to buy while owning costs less than renting. Rents rise with pay, so a mortgage
rate of 5% puts few of them off, but one of 6.5% lowers prices by 17% after 7 years. If pay
and rents do not rise (`pay_growth` of 0), 5% is enough to lower them by 13%.

### Historical Simulation

`companies_house_abm housing simulate-historical` runs the UK from 2013 to 2024. Pay, rents,
Bank Rate, mortgage rates and [changes in the rules](policies.md) come from the period.
Averages of 20 runs before the fixes and 32 now:

| 2013–2024 | Before the fixes | Now | Actual |
|---|---:|---:|---:|
| Average price in 2024 ÷ 2013 | 0.98 | 1.51 | 1.63 |
| Typical error in the price (RMSE) | 37% | 9% | |

Single runs differ a lot: their typical error lies between 4% and 17%.

The run starts from the real price in 2013. No setting was fitted to the later ones, and
the long-run rise follows from pay.

**It gets the long-run rise right, but not the timing:**

- Growth from year to year does not follow the real one (correlation 0.0). Real prices
  rose fastest in 2013–2016 and stalled in 2023. The simulated ones rise steadily.
- Sales barely change. The real market had a rush in 2021, when stamp duty was cut, and a
  slump in 2023.

With `--start 2019Q1`, the run begins from the prices, pay and rules of that quarter. The
typical error is then 9% (32 runs).

The command makes a single run. To [repeat it](running-models.md) with many seeds:

```python
from functools import partial

import numpy as np

from companies_house_abm.abm.historical_simulation import simulate
from companies_house_abm.calibration import build_uk_2013_2024
from companies_house_abm.reporting import run_seeds

scenario = build_uk_2013_2024()
runs = run_seeds(partial(simulate, scenario), seeds=range(40, 72))
gap = runs["average_house_price"].by_seed - scenario.actual_hpi
errors = np.sqrt((gap**2).mean(axis=1)) / np.mean(scenario.actual_hpi)
```

### Limits

- **Home ownership cannot change.** Only owner-occupiers and banks sell. Each sale makes one
  owner a renter and one renter an owner, so the share stays at 64%. Do not use the model to
  study ownership.
- **Prices drift upwards** by about a fifth in 20 years, even if pay does not rise, because
  savings build up. The size depends on `search_share`.
- There is one national market.
- Everyone gets an equal part of rents and profits, so there are no landlords.

### Calibration from Live Data

```python
from companies_house_abm.calibration import calibrate_housing
from uk_data.adapters.land_registry import fetch_regional_prices
from uk_data.workflows.ons import (
    fetch_affordability_ratio,
    fetch_tenure_distribution,
)

# Fetch current UK housing data
prices = fetch_regional_prices()  # HM Land Registry
tenure = fetch_tenure_distribution()  # English Housing Survey
affordability = fetch_affordability_ratio()  # ONS

# Auto-calibrate housing parameters
prop_config, market_config = calibrate_housing()
```

## Configuration Reference

### PropertyConfig

| Parameter | Default | Description |
|-----------|---------|-------------|
| `count` | 12,000 | Number of properties in the simulation |
| `regions` | 11 UK regions | Region labels for heterogeneity |
| `types` | 4 types | detached, semi_detached, terraced, flat |
| `type_shares` | (0.16, 0.24, 0.28, 0.32) | Share of each type |
| `average_price` | £285,000 | UK average house price |

### HousingMarketConfig

| Parameter | Default | Description |
|-----------|---------|-------------|
| `search_intensity` | 10 | Properties visited per buyer per period |
| `initial_markup` | 5% | Initial asking price markup above market value |
| `price_reduction_rate` | 10% | Price reduction for each quarter without a sale |
| `max_months_listed` | 6 | Months before an owner gives up |
| `backward_expectation_weight` | 0.65 | Weight on backward-looking price trend |
| `expectation_lookback` | 12 | Quarters of price history for expectations |
| `transaction_cost` | 5% | Transaction costs (stamp duty etc.), paid by the buyer |
| `maintenance_cost` | 1% | Annual maintenance cost as share of value |
| `rental_yield` | 4.5% | Gross rental yield |
| `search_share` | 5% | Share of willing buyers who look for a home in a quarter |
| `desired_price_to_income` | 4.5 | Price that buyers have in mind, in years of income |
| `desired_price_spread` | 0.5 | Spread between buyers (standard deviation of the logarithm) |

### MortgageConfig

| Parameter | Default | Description |
|-----------|---------|-------------|
| `max_ltv` | 90% | Maximum loan-to-value ratio |
| `max_dti` | 4.5× | Maximum debt-to-income multiple |
| `stress_test_buffer` | 3% | Rate buffer for affordability stress test |
| `default_term_months` | 300 | Default mortgage term (25 years) |
| `fixed_rate_share` | 75% | Share of new mortgages at fixed rates |
| `fixed_rate_period` | 24 months | Time before a fixed rate changes to the current one |
| `mortgage_risk_weight` | 0.35 | Basel risk weight for mortgage assets |
| `foreclosure_threshold` | 3 months | Arrears before foreclosure |
| `mortgage_spread` | 1.5% | Spread over policy rate |
| `initial_holders` | 46% | Share of owners who start with a mortgage |
| `initial_loan_to_income` | 3.3× | Size of those mortgages when they were new |

## Simulation Output

Each period record includes:

| Field | Description |
|-------|-------------|
| `average_house_price` | Average value of all homes |
| `housing_transactions` | Number of sales completed |
| `housing_listings` | Properties currently on the market |
| `homeownership_rate` | Share of households who are owner-occupiers |
| `house_price_inflation` | House price change in the quarter |
| `total_mortgage_lending` | Total new mortgage lending this period |
| `foreclosures` | Mortgages foreclosed this period |

Time-series properties on `SimulationResult`:

- `result.house_price_series` — average house price per period
- `result.homeownership_series` — homeownership rate per period

## Validation Targets

| Metric | Target | Source |
|--------|--------|--------|
| Homeownership rate | ~64% | English Housing Survey 2023-24 |
| Average house price | ~£285,000 | ONS UK HPI |
| Price-to-income ratio | ~8.3 | ONS Affordability Ratio |
| Average mortgage LTV | ~70% | BoE MLAR |
| Average time to sell | 3–4 months | Rightmove/Zoopla |
| Gross rental yield | 4–5% | ONS Rental Index |

## Theoretical Background

The housing market module is based on three key papers:

1. **Farmer (2025)** "Quantitative agent-based models: a promising
   alternative for macroeconomics" — describes the aspiration-level pricing
   mechanism, backward-looking expectations, and the insight that lending
   policy (not interest rates) was the primary driver of the 2008 bubble.

2. **Baptista et al. (2016)** "Macroprudential policy in an agent-based
   model of the UK housing market" — adapts the Farmer/Geanakoplos
   Washington DC model for the UK, adding FPC macroprudential tools.

3. **Carro et al. (2022)** — further development of the Bank of England
   housing ABM with improved calibration and validation.

## Future Development

- **bytes-and-mortar integration**: Use HM Land Registry Price Paid and
  EPC data for property-level calibration
- **Mortgage default risk**: Combine housing simulation, economy simulation,
  and borrower characteristics to estimate P(default)
- **Regional heterogeneity**: Full spatial model with 11 UK regions
- **Rental market**: Explicit rental market mechanism with landlord agents
