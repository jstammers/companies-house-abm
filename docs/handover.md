# Handover

State of the project on 1 January 2027, at the end of the work that made its models stable and
gave them one way to run, change and configure them. It is written as a starting point for
specifications with [spec-kit](https://github.com/github/spec-kit).

## Where it stands

The goal is to capture how a real economy moves, so that settings and policies can be studied
before they are tried. Today:

- **The [toy UK economy](uk-economy.md) can answer simple policy questions.** Its effects were
  compared with published UK estimates. In the first year they are close for taxes and too
  small for public spending. In the second year they are probably too large.
- **The [whole economy](modelling-approach.md) is stable, but cannot yet.** It has firms
  measured from company accounts, households, banks and a housing market. It meets 3.7 of its
  7 UK targets on average, and it does not grow or have business cycles.
- **House prices respond** to pay, mortgage rates and lending limits. See
  [Housing Market](housing-market.md).
- **The [crash model](financial-market-crash-report.md)** shows how forced sales spread. Its
  market depth is a guess, so the size of a crash means little.
- **[Farmer's models](farmer-models.md)** reproduce his published results.

Every model [runs the same way](running-models.md), takes [policies](policies.md) in the same
form and has its [settings](settings.md) defined once. `notebooks/simulator.py` offers the
economies in the browser.

## Run and check it

```bash
make install
```

```bash
uv run marimo run notebooks/simulator.py
```

Before every commit: `make fix`, `make verify`, `make test`. The same checks run on pull
requests into `main`. See [Development](development.md).

## Principles

These hold in the code today, and are meant as the text of a spec-kit constitution:

1. **Each part has one job.** Only `uk-data` fetches data, and only `calibration/` passes it to
   the models. A model knows nothing about the tools that run it or draw its results.
   (`tests/test_layering.py`)
2. **A policy does not know who uses it.** Taxes, interest rates and lending limits are small
   rules that work in any model. A timeline says when they apply. No rule or tool refers to
   the inside of a model. (`tests/test_rules.py`)
3. **Reuse before writing.** Mesa creates and tracks the agents. Models share rules, agents
   and the runner. A new model adds only what is new about it.
4. **Everything is defined once.** A setting has one definition, and something reads it.
   (`tests/test_abm_config.py`)
5. **Money is never created or lost by accident.** What one agent pays, another receives.
   (`tests/test_simulation_economy.py`)
6. **The same seed gives the same results.** A change that is only meant to tidy the code does
   not change any number. A change that does says which numbers, and why.
7. **Claims need evidence.** The effect of a policy comes from many pairs of runs, with and
   without it, and is compared with published estimates. If there are none, the text says so.
8. **Notebooks are part of the product.** They are Marimo notebooks, and tests check them.
9. **Keep it small.** No boilerplate, no options that nobody uses, and breaking changes rather
   than two ways to do the same thing.

## What to specify next

The order puts first what blocks the most. Numbers come from 20 runs of 80 quarters with the
usual settings.

| | Feature | Why | How to tell that it works |
|---|---|---|---|
| 1 | New firms replace those that fail | 47% of firms fail in 20 years and none is replaced, so unemployment goes from 4% to 7.6% | Unemployment no longer drifts; firms start and fail at the rates in ONS business demography |
| 2 | Pay reacts to unemployment and prices | Pay rises by 2% a year whatever happens, so prices rise by only 1% and the interest rate is at its floor 40% of the time | Inflation averages 2%; the rate is rarely at its floor |
| 3 | Firms invest and become more productive | Interest rates hardly change output, and nothing grows | A rise of 1 point in the rate lowers output by about 0.6% by the second year, as in the toy economy and published estimates |
| 4 | The central bank sees how far output is from normal | `output_gap_coefficient` has no effect | The rate falls in a recession before prices do |
| 5 | Shocks to demand, productivity and credit | There is no business cycle: GDP growth varies a third as much as it should | GDP growth, unemployment and investment move together as in UK data |
| 6 | Evidence for taxes and spending in the whole economy | Their effects have not been compared with anything | The same table as for the [toy economy](uk-economy.md#what-policies-do) |

Features 3 and 5 are each more than one specification. Smaller ones for other models:

- **Toy economy:** it overshoots after a shock, and its second-year effects are too large.
- **Crash model:** measure the market depth, then add investors who withdraw their money and a
  central bank that steps in. See the
  [report](financial-market-crash-report.md#limitations-and-recommended-next-steps).
- **Regional notebook:** its last section lists what to add to the analysis.

**One decision comes first: which economy is the main one.** The toy economy has the evidence,
and the whole economy has the firms, banks and homes. The order above assumes that the whole
economy becomes the main one, and that it has to pass the comparisons that the toy economy
passes now. If quick policy answers matter more, improve the toy economy first instead.

## Data

Nothing in `data/` is in git.

| What | Where | Made with |
|---|---|---|
| Archive of company accounts, 281 GB: monthly files from 2010, daily ones from February 2022 to 30 December 2026 | `/Volumes/Data/companies-house` | Downloaded from a mirror and Companies House |
| All accounts in one file: 80 million rows, 7.8 million companies, sorted by company | `data/companies_house_accounts.parquet` | `companies-house build` |
| Industry of each company | `data/sic_codes.parquet` | `ukd fetch-data` |
| Firms of each sector, as the models use them | `config/model_parameters.yml` | `companies_house_abm calibrate`, then copy `firms.profiles` |

Companies House only keeps about a week of daily files, and nothing here runs on a schedule.
To keep the archive complete, run this at least once a week:

```bash
uv run companies-house build /Volumes/Data/companies-house/monthly /Volumes/Data/companies-house/daily --download /Volumes/Data/companies-house/daily --output data/companies_house_accounts.parquet
```

## Loose ends

- **Older pull requests:** [36](https://github.com/jstammers/companies-house-abm/pull/36)
  (research on goods markets, has conflicts),
  [40](https://github.com/jstammers/companies-house-abm/pull/40) (another way to read ONS data)
  and [42](https://github.com/jstammers/companies-house-abm/pull/42) (plans for notebooks about
  Piketty's work). They are older than most of the code. Each could become a specification
  or be closed.
- **Older issues:** [30](https://github.com/jstammers/companies-house-abm/issues/30),
  [32](https://github.com/jstammers/companies-house-abm/issues/32),
  [37](https://github.com/jstammers/companies-house-abm/issues/37) and
  [38](https://github.com/jstammers/companies-house-abm/issues/38) are about `uk-data`.
- **`.planning/`** belongs to an earlier way of planning. Its state stops in April 2026 and does
  not know about later work. Two systems of specifications will contradict each other, so
  archive it when spec-kit takes over.
- **Fixes for `stream-read-xbrl`** wait on six branches of the
  [fork](https://github.com/jstammers/stream-read-xbrl/branches), ready for pull requests to
  the original project.
- **The optional Rust version** of the whole economy has none of the fixes that made
  it stable. Update it or remove it, but do not compare results with it.
- **The type checker** reports 37 warnings, which do not fail the checks.
- **Design documents** ([ABM Design](abm-design.md),
  [Stochastic Behaviour](stochastic-bounded-rationality.md)) describe plans as well as what
  exists. They are good sources for specifications, not descriptions of the code.

## Start with spec-kit

From its documentation on
[existing projects](https://github.github.io/spec-kit/how-to/existing-projects.html),
[commands](https://github.github.io/spec-kit/reference/agentic-sdd.html) and
[Claude Code](https://github.github.io/spec-kit/integrations/claude.html), read on 1 January 2027:

1. Commit your work and make a branch. `--force` allows a folder that is not empty, and can
   replace files with the same names as its own. The documentation does not say what happens
   to an existing `CLAUDE.md`, so look at the differences afterwards.

    ```bash
    uv tool install specify-cli
    ```

    ```bash
    specify init --here --force --integration claude
    ```

2. `/speckit-constitution` with the [principles](#principles) above. It writes
   `.specify/memory/constitution.md`. Only add what is already true or agreed.
3. `/speckit-specify` with one feature: what should happen and why, not how. Do not start by
   specifying the system as it is. The documentation advises against it, and these pages
   describe it already.
4. `/speckit-clarify`, `/speckit-plan`, `/speckit-tasks`, `/speckit-analyze` and
   `/speckit-implement`. Techniques and file names belong in the plan, where this page and
   [Architecture](architecture.md) are the input.

A first specification could start from this text:

> In the whole economy, new firms should start up to take the place of firms that fail. Today
> 1,000 firms start and about 470 have failed after 20 years. None is replaced, so unemployment
> rises from 4% to 7.6% and long runs cannot be used to study policies.
>
> New firms should look like the young firms of their sector in company accounts, and somebody
> has to pay for what they start with, so that the accounts still balance. People who study
> policies should be able to choose how many firms start, and to switch it off and get exactly
> the results of today.
>
> It works if, in 20 runs of 80 quarters, unemployment in years 11 to 20 is within one
> percentage point of years 2 to 10, the number of active firms stays within 10% of the start,
> and the shares of firms that start and fail each year are close to ONS business demography.

Questions that it leaves open: whether more firms start when profits are high, and whether
owners, banks or both provide the money.
