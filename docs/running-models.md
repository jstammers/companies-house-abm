# Run a Model Many Times

One run says little, because chance moves it as much as most policies do. A single run of
the [housing history](housing-market.md#historical-simulation) misses real prices by
anything from 3% to 19%. The same few tools run every model with many random seeds, and
with or without a policy.

```python
from functools import partial

from companies_house_abm.abm.uk_economy import UKEconomyConfig, simulate
from companies_house_abm.reporting import run_seeds

usual = partial(simulate, UKEconomyConfig(), quarters=24)
runs = run_seeds(usual, seeds=range(50))

unemployment = runs["unemployment"]
unemployment.mean  # the average of the runs, for each quarter
unemployment.error  # the standard error of that average
unemployment.over(0, 4)  # the same two for the first year as a whole
unemployment.by_seed  # every run: one row per seed
```

`partial` fills in everything but the seed.

## In the browser

```bash
uv run marimo run notebooks/simulator.py
```

The simulator does all of this without code. Pick the toy UK economy, the whole economy or
the model with one firm per sector. Then choose policies with their first and last quarter,
or other settings. It shows what they change, with margins, in charts and by year.

It asks each model for its rules and settings, so a new setting appears by itself. A new
rule needs a line in the notebook, to say how one number describes it. The crash model and
Farmer's models have [guides](financial-market-crash.md) and
[scripts](farmer-models.md) of their own.

## Measure a policy

```python
from companies_house_abm.abm.rules import FlatTax
from companies_house_abm.abm.timeline import Timeline
from companies_house_abm.reporting import policy_effect

rise = Timeline(FlatTax(0.30)).since(0, FlatTax(0.32))
effect = policy_effect(usual, seeds=range(50), income_tax=rise)

second_year = effect.percent("gdp_real").over(4, 8)
print(f"{second_year.mean:.2f}% ± {2 * second_year.error:.2f}")
effect.points("unemployment")  # for rates and shares: percentage points
effect.difference("failures")  # in the unit of the result itself
```

Each seed runs twice, with and without the changes in the timeline. Both runs meet the same
random events, so most of the noise cancels out. [Policies](policies.md) lists the rules
that each model takes.

The margin covers chance only. It does not say whether the model is right.

## Compare two versions

`policy_effect` returns a `Comparison`. Make one yourself to compare two sets of settings,
or a model before and after a fix:

```python
from dataclasses import replace

from companies_house_abm.reporting import Comparison

config = UKEconomyConfig()
flexible = replace(config, reprice_probability=0.9)
before, after = (
    run_seeds(partial(simulate, version, 24), seeds=range(50))
    for version in (config, flexible)
)
Comparison(before, after).points("inflation")
```

Both must use the same seeds.

## Use several processors

```python
from concurrent.futures import ProcessPoolExecutor

if __name__ == "__main__":
    with ProcessPoolExecutor(8) as pool:
        runs = run_seeds(usual, seeds=range(50), pool=pool)
```

Starting the processes takes a second or two, so use one pool for everything. It helps the
slower models. For the toy UK economy it pays off only above a few hundred runs. The model
must be an imported function or a `partial` of one, not a `lambda`.

## The models

Each has a function called `simulate`, which returns a result for each name:

| Model | Module | Length | Takes rules |
|---|---|---|:---:|
| [Toy UK economy](uk-economy.md) | `abm.uk_economy` | `quarters` | yes |
| [Whole economy](modelling-approach.md) | `abm.model` | `periods` | yes |
| [One firm per sector](modelling-approach.md#one-firm-per-sector) | `abm.sector_model` | `periods` | yes |
| [Housing history](housing-market.md) | `abm.historical_simulation` | set by the scenario | yes |
| [Market crash](financial-market-crash.md) | `abm.financial_model` | `days` | yes |
| [Farmer: savings](farmer-models.md) | `abm.farmer.imitation` | `steps` | |
| [Farmer: leverage](farmer-models.md) | `abm.farmer.leverage_cycle` | `years` | |

The rules given to the housing history replace those of the time, to see what would have
happened with them.

The runner knows none of these models. Any function works if it takes a `seed` and returns
series or numbers by name, in a dict or a dataclass. All runs must have the same length.

Mesa has a `batch_run` of its own. It only runs Mesa models with a data collector, which the
toy UK economy and Farmer's models are not, and it does not pair runs.
