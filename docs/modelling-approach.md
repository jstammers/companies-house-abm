# Modelling Approach

This page documents the modelling approach implemented in the Companies House ABM.  The model simulates the UK economy as a complex adaptive system where heterogeneous agents interact through decentralised markets.

## Theoretical Foundations

The model draws on four streams of economic thought:

1. **Stock-Flow Consistent (SFC) modelling** — Every financial flow results in a consistent change in stocks.  Money is conserved; there are no "black holes" in the accounting.
2. **Post-Keynesian economics** — Demand-driven dynamics, financial constraints and persistent unemployment are central features.
3. **Complexity economics** — Macro outcomes emerge from micro interactions among heterogeneous, boundedly rational agents.
4. **Input-Output analysis** — Sectoral interdependencies shape how shocks propagate through the economy.

## Agents

### Firm

Firms are the core productive agents.  Each holds a balance sheet initialised from Companies House XBRL data and executes the following steps each period:

1. **Plan production** — target output equals expected sales plus an inventory replenishment buffer.
2. **Set price** — a markup over the wages in one unit of output, adapted in response to excess demand.
3. **Determine labour demand** — vacancies are posted if more workers are needed, and workers are laid off if fewer are.
4. **Produce** — output is the minimum of desired production, labour capacity and physical capital.  Each worker makes a fixed quantity, which differs between firms and does not grow.
5. **Update financials** — revenue is recorded, wages paid, profit and equity updated.  Firms whose equity-to-capital ratio falls below a threshold go bankrupt, and their workers lose their jobs.
6. **Pay out profits** — profit after tax goes to households in equal parts, because the model does not say who owns firms.  Rent and mortgage interest are paid out in the same way.

Key attributes: `sector`, `employees`, `turnover`, `capital`, `cash`, `debt`, `equity`, `markup`, `inventory`.

### Household

Households supply labour, consume goods, and participate in the housing market.  Each period:

1. **Receive income** — wages if employed, transfer income if not, and profits and rents paid out in the last period.
2. **Make housing payment** — mortgage amortisation (if owner) or rent payment (if renter).
3. **Consume** — a consumption function combining a fraction of the income left after tax and housing costs (MPC) and a small draw on wealth.
4. **Save** — unspent income accumulates as deposits/wealth.
5. **Decide buy or rent** — compare the yearly cost of owning and renting, given mortgage rates, savings and the growth in prices that people expect (Farmer 2025).

Key attributes: `income`, `wealth`, `mpc`, `employed`, `wage`, `tenure`, `property_id`, `mortgage`, `rent`, `housing_wealth`, `wants_to_buy`.

### Bank

Banks lend to firms and to buyers of homes, and must have enough capital for it.  They start with mortgages: 46% of owners have one, taken out at some time in the last 25 years for 3.3 times their income.  Each period:

1. **Set lending rate** — policy rate plus a markup, with a risk premium that rises with bad loans.
2. **Set mortgage rate** — policy rate plus a spread and risk premium.
3. **Write off bad loans** — what firms owed that have failed.  The bank gets back the collateral, half of the loan.
4. **Collect interest and repayments** — each firm has one bank, and repays its loan as soon as it has the cash.
5. **Evaluate loans** — check that equity and revenue are enough for the new loan and what the firm owes already.
6. **Evaluate mortgages** — apply FPC macroprudential checks (LTV, DTI, affordability stress test).
7. **Assess foreclosures** — foreclose on mortgages with 3+ months of arrears.
8. **Work out profit** — borrowers' interest goes to savers, apart from a margin: the markup on loans and the spread on mortgages.  Running costs take 54% of it, and bad loans come off the rest.
9. **Update capital** — the bank keeps its profit until it has the capital that it aims for, and pays out the rest.  Mortgages count for 0.35 of their value in risk-weighted assets.

Regulatory constraints follow Basel III.  A bank below the minimum capital ratio (10%) cannot lend.  Banks aim for a buffer of 2 points above it.  Deposits are what is left of a bank's loans and reserves after its capital, so its books always balance.

The numbers come from UK data:

- 35% of households own their home outright and 30% with a mortgage ([English Housing Survey 2023–24](https://www.gov.uk/government/statistics/chapters-for-english-housing-survey-2023-to-2024-headline-findings-on-demographics-and-household-resilience/chapter-1-profile-of-households-and-dwellings)).
- The average new mortgage was 3.3 times the borrower's income in 2024 ([ONS](https://www.ons.gov.uk/peoplepopulationandcommunity/housing/bulletins/mortgagestatisticsuk/2025/pdf)).
- Costs were about 54% of the income of large UK banks in 2024 ([S&P](https://spglobal.com/ratings/en/research/articles/250226-three-takeaways-from-u-k-banks-full-year-2024-results-13428003)).

### Central Bank

The central bank sets the policy interest rate using a **Taylor rule**:

$$
i_t = \rho \, i_{t-1} + (1-\rho) \left[ \pi^* + \phi_\pi (\pi_t - \pi^*) + \phi_y \hat{y}_t \right]
$$

where $\rho$ is the smoothing parameter, $\pi^*$ the inflation target, $\pi_t$ the rise in prices over the last year, and $\hat{y}_t$ the output gap, which the model does not measure yet and sets to zero.  A lower bound prevents the rate from falling below a floor.

### Government

The government collects corporate and income taxes, spends a fraction of GDP, and pays unemployment benefits.  A fiscal rule lowers the next period's spending when the deficit is above its target share of GDP, and raises it when the deficit is below.

## Markets

### Goods Market

Firms post prices and supply goods from inventory.  Demand comes from household consumption and government spending.  Demand is allocated across firms in proportion to their **stock** and **price competitiveness** (lower-priced firms attract a larger share).  Buyers who find a firm sold out go on to the others, and keep their money if everything is sold out.  After clearing, firms observe their individual excess-demand signal and adjust their markup accordingly.

### Labour Market

Matching occurs with frictions:

1. **Layoffs** — firms lay off the workers they do not need, and failed firms all of them.
2. **Exogenous separations** — each period a fraction of employed workers lose their jobs.
3. **Vacancy posting** — firms post vacancies based on production plans. Every vacancy has the same chance of being filled.
4. **Job search** — unemployed households search with a configurable intensity.
5. **Matching** — seekers are matched to vacancies with a probability controlled by matching efficiency.  Wages are a sticky blend of the firm's offered wage and the economy-wide average.

### Credit Market

Firms with negative cash balances apply for loans.  Applications are distributed across banks in round-robin fashion.  Each bank evaluates the application against collateral and debt-service-coverage thresholds.  When credit rationing is enabled, applications that fail the evaluation are rejected outright.

### Housing Market

The housing market uses **bilateral matching with aspiration-level pricing** (Farmer 2025), fundamentally different from the equilibrium-clearing approach used for goods and labour.  Each period:

1. **Sellers update asking prices** — unsold listings are reduced by 10% per period; after 6 months owners give up (aspiration-level adaptation).
2. **Buyers search** — each buyer visits up to 10 listed properties within their budget and picks the most valuable. The budget depends on savings, on what banks lend, and on income.
3. **Mortgage evaluation** — banks apply FPC macroprudential checks: LTV cap (90%), DTI limit (4.5x), and an affordability stress test (+3% rate buffer).
4. **Transactions** — if the mortgage is approved, ownership transfers, the bank creates a mortgage, and the seller's mortgage is paid off.
5. **Revaluation** — the value of every home moves by how far the sales were above or below the values of the homes sold.

Properties are passive assets (not agents) with region, type, and price attributes.  Mortgages are shared reference objects between banks and households.

See [Housing Market](housing-market.md) for full documentation.

## One firm per sector

`abm.sector_model` is the same economy with 13 firms, each a copy of a UK sector. Its runs
differ less from each other, so small effects show with fewer of them. Three things differ:

- **Size.** The sectors share the households out as they share UK jobs (Labour Force Survey,
  2023), and the output as they share UK GDP (Blue Book, 2023). Everybody earns the same at
  the start, so the margin of a sector is the output per job that is not pay. Farms make less
  than that pay, and get a margin of 1%.
- **Buyers** divide their spending among the sectors in fixed shares, whatever the prices.
  They only go elsewhere when a sector is sold out.
- **The start is in balance.** Households have the savings, and the government the budget,
  with which they buy exactly what the firms make.

In 20 runs of 20 years with 5,000 households, unemployment settles at 3%. Output falls by 4%
in the first years and then stays level, and no sector fails. Sectors keep their share of
sales, give or take a fifth in a single quarter.

- Use 300 households or more. With 50, a sector can be a single worker, and output depends on
  who finds a job.
- A policy moves all sectors together, because buyers keep their shares and firms buy nothing
  from each other. The model cannot say which sector gains or loses.
- The [limits of the whole economy](uk-economy.md#why-not-the-earlier-model) apply here too.

## How a model is put together

The models build on [Mesa](https://mesa.readthedocs.io/), which creates the agents and keeps
the only list of them. A model creates its agents, and then the markets in which they trade:

```python
from companies_house_abm.abm.agents.firm import Firm
from companies_house_abm.abm.agents.household import Household
from companies_house_abm.abm.base import ConfiguredModel
from companies_house_abm.abm.config import ModelConfig
from companies_house_abm.abm.markets.labor import LaborMarket


class JobMarket(ConfiguredModel[ModelConfig]):
    """An economy in which people only look for work."""

    def __init__(self, config: ModelConfig, seed: int = 0) -> None:
        super().__init__(config, seed=seed)
        firms = Firm.create_agents(self, 10, employees=1, wage_bill=9_000.0)
        firms.set("vacancies", 20)
        Household.create_agents(self, 250)
        self.labor_market = LaborMarket(self)

    def step(self) -> None:
        self.labor_market.clear()
```

- **Settings and random numbers** come from the model. Agents and markets read both there.
- **Markets find their agents** with `model.agents_of_type(Firm)`, which includes types
  derived from `Firm`. Agents take part from the moment they are created until
  `agent.remove()`.
- **Agents refer to each other directly**: `household.employer` is a firm, and
  `mortgage.lender` a bank. Homes are not agents, so the housing market gets a list of them.

`agents_of_type` returns a Mesa `AgentSet`. Go through it with a loop, or call `.to_list()`
to pick agents by their position.

## Within-Period Sequence

Each simulation period follows this 16-step sequence:

1. Government resets period flows.
2. Central bank sets the policy rate (Taylor rule).
3. Banks update lending rates **and mortgage rates** from the new policy rate.
4. Credit market clears (bad loans written off, interest and repayments, new loans).
5. Firms step (plan, price, labour demand, produce, financials).
6. Labour market clears (layoffs, separations, matching).
7. **Banks assess foreclosures** (mortgages in arrears).
8. Households step (income, **housing payment**, consumption, saving).
9. **Households make buy/sell decisions** (buy-vs-rent comparison, owner sell probability).
10. **Housing market clears** (bilateral matching, mortgage origination).
11. Government calculates spending.
12. Goods market clears (demand allocated, markup adaptation).  The value of sales is GDP: firms buy nothing from each other, so it is also value added.
13. Banks step (profit, capital update).
14. Taxes collected (corporate and income; buyers of homes paid theirs in step 10), then profits, rents and interest paid out.
15. Government ends period (deficit, debt) and sets its next spending ratio.
16. Central bank observes inflation and output gap.

All pay and rents rise by 0.5% at the start of each quarter (`pay_growth`), in line with the inflation target.

## Configuration

All parameters are stored in `config/model_parameters.yml` and loaded into frozen dataclass objects via `companies_house_abm.abm.config.load_config()`.  Parameters are organised by component:

| Section | Examples |
|---------|----------|
| `simulation` | `periods`, `seed`, `warm_up_periods` |
| `agents.firms` | `sample_size`, `sectors`, `entry_rate` |
| `behavior.firms` | `price_markup`, `inventory_target_ratio` |
| `agents.households` | `count`, `mpc_mean`, `income_mean` |
| `agents.banks` | `count`, `capital_requirement` |
| `agents.properties` | `count`, `regions`, `types`, `average_price` |
| `behavior.banks.mortgage` | `max_ltv`, `max_dti`, `stress_test_buffer` |
| `markets.housing` | `search_intensity`, `price_reduction_rate`, `rental_yield` |
| `policy.central_bank` | Taylor rule coefficients |
| `policy.government` | Tax rates, spending ratio, transfers |
| `markets.*` | Price adjustment speed, matching efficiency |

Parameters stay the same during a run. Taxes, lending limits and other rules can change: see
[Policies](policies.md).

## Validation Targets

The model aims to reproduce the following UK stylised facts:

| Fact | Target |
|------|--------|
| Firm size distribution | Power law, Pareto $\alpha \approx 1.06$ |
| GDP growth (quarterly) | Mean $\approx 0.5\%$, std $\approx 1\%$ |
| Unemployment rate | Mean $\approx 4.5\%$ |
| Inflation | Mean $\approx 2\%$ |
| Wage share of income | $\approx 55\%$ |
| Investment / GDP | $\approx 17\%$ |
| Homeownership rate | $\approx 64\%$ |
| Average house price | $\approx$ £285,000 |
| Price-to-income ratio | $\approx 8.3$ |
| Gross rental yield | $4{-}5\%$ |

## Interactive Exploration

Marimo notebooks in `notebooks/` allow interactive parameter exploration:

| Notebook | Description |
|----------|-------------|
| `simulator.py` | [What a policy or setting does](running-models.md#in-the-browser) to a whole economy |
| `firm_agent.py` | Single-firm dynamics and parameter sensitivity |
| `household_agent.py` | Consumption function and wealth distribution |
| `bank_agent.py` | Lending decisions and NPL impact |
| `policy_agents.py` | Taylor rule response and fiscal dynamics |
| `ecosystem.py` | Full multi-agent simulation |

Run any notebook with `uv run marimo edit notebooks/<name>.py`, or with `marimo run` to hide
the code.
