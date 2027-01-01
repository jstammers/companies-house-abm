# Policies

A policy is a rule that differs from the usual one for some time. Two kinds of object
describe it:

- A **rule** answers one question: how much tax is due, or what the interest rate should be.
- A **timeline** says when each rule applies.

Neither knows which model uses it.

```python
from companies_house_abm.abm import Simulation, load_config
from companies_house_abm.abm.rules import FlatTax
from companies_house_abm.abm.timeline import Timeline

holiday = Timeline(FlatTax(0.05)).during(8, 12, FlatTax(0.02))
rise = Timeline(FlatTax(0.20)).since(12, FlatTax(0.22))

simulation = Simulation(load_config(), stamp_duty=holiday, income_tax=rise)
simulation.initialize_agents()
result = simulation.run(periods=40)
```

Pass only the rules that you want to change. The settings give the others. A model refuses a
rule that it does not have: `UKEconomy(stamp_duty=holiday)` is an error, in the type checker
as well as at run time.

## Timelines

A timeline can hold anything: a tax, a rule for the interest rate or a number.

| Timeline | Meaning |
|---|---|
| `Timeline(a)` | Always `a` |
| `.since(8, b)` | `b` from period 8, for good |
| `.during(8, 12, b)` | `b` in periods 8 to 11, then `a` again |
| `.following([b, c, d])` | One value per period from period 0, then `a` |
| `.delayed(4)` | The same changes, 4 periods later |

Periods count from 0. Where changes overlap, the last one added applies.

**`Timeline(b)` is not a reform.** It describes an economy that has always had `b`. To see
what happens when `b` arrives, write `Timeline(a).since(0, b)`.

**The usual value replaces the setting.** The usual income tax is 20% in the whole economy and
30% in the toy one, so `Timeline(FlatTax(0.20)).since(8, FlatTax(0.22))` cuts the tax of the
toy economy before it raises it.

To see what a policy does, compare many runs [with and without
it](running-models.md#measure-a-policy).

## Rules

| Question | Rules | Method |
|---|---|---|
| How much tax is due? | `FlatTax`, `BandedTax` | `due(amount)` |
| What should the interest rate be? | `TaylorRule`, `HeldRate`, `RaisedRate` | `rate(economy)` |
| How much can a person borrow? | `IncomeLimit`, `StressTest`, `Strictest` | `multiple(mortgage_rate)` |
| Which haircuts do lenders ask for? | `RiskBasedHaircuts`, `FixedHaircuts`, `HeldHaircuts` | `haircuts(volatility, current)` |

The first three are in `companies_house_abm.abm.rules`, the last in
`companies_house_abm.abm.markets.funding`.

To add a rule, write a class with the same method. The models need no change:

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class TaxAbove:
    """A tax on the part of an amount above a threshold."""

    threshold: float
    rate: float

    def due(self, amount):
        return self.rate * (amount - self.threshold) * (amount > self.threshold)


Simulation(load_config(), stamp_duty=Timeline(TaxAbove(250_000, 0.05)))
```

`due` must also work on an array, because the toy UK economy taxes everybody at once.
Income and profits are per quarter, so divide yearly bands by four.

## What each model accepts

| Name | Holds | [Whole economy](modelling-approach.md) | [Toy UK economy](uk-economy.md) |
|---|---|:---:|:---:|
| `income_tax` | Tax | yes | yes |
| `profits_tax` | Tax | yes | yes |
| `stamp_duty` | Tax | yes | |
| `sales_tax` | Share of the price before tax | | yes |
| `public_spending` | Share of GDP | yes | yes |
| `extra_transfers` | Share of GDP | | yes |
| `benefit_rate` | Share of the average wage | yes | yes |
| `rate_rule` | Rule for the interest rate | yes | yes |
| `capital_requirement` | Share of a bank's loans | yes | yes |
| `loan_limit` | Limit on borrowing | yes | yes |
| `max_loan_to_value` | Share of the price | yes | |

Some things change from outside, without anybody deciding them. They use timelines too:

| Name | Holds | Whole economy | Toy UK economy |
|---|---|:---:|:---:|
| `mortgage_rate` | Rate, or `None` for the banks' own | yes | |
| `pay_growth` | Rise in all pay and rents per quarter. Usually 0.5% | yes | |
| `buyer_search` | Share of willing buyers who look for a home | yes | |
| `import_price_rise` | Share | | yes |

- `create_sector_representative_simulation` takes the same rules as `Simulation`.
- `FinancialSimulation`, the [crash model](financial-market-crash.md), takes `haircut_rule`.
  Its periods are days.
- `HistoricalScenario.rules` is a function that returns the rules of the time, given the
  settings of the run. Rules passed to `HistoricalSimulation` replace them.
- [Farmer's models](farmer-models.md) repeat published results and take no rules.

### What they do in the whole economy

Average change compared with an unchanged economy, over 32 pairs of runs of 15 years. The
rate is held from the start, and the other changes come after two years:

| Change | House prices, years 4–7 | GDP, years 4–7 | New mortgages, year 3 |
|---|---:|---:|---:|
| Interest rate held at 5% | −26% | −1.4% | −93% |
| Interest rate held at 0.1% | +3% | −0.4% | +23% |
| `capital_requirement` 14%, not 10%, at once | −9% | −0.6% | −82% |
| `capital_requirement` 14%, in steps over three years | 0% | −0.3% | +2% |
| `capital_requirement` 8% | 0% | +0.2% | +3% |

Differences of less than 3% in house prices, 0.2% in GDP or 10% in mortgages can be chance.

- **Capital.** Banks start with the capital that they aim for: 2 points more than they must
  have. A rise that uses up this buffer stops all new loans until they have kept enough
  profit. If they have time to prepare, little happens. A lower requirement changes little,
  because capital does not hold back lending in the usual run.
- **Interest rate.** The `rate_rule` compares the rise in prices over the last year with the
  target. The rate goes from 2% to about 4% in the third year. After about six years it
  reaches its floor of 0.1%, because prices fall for a while, and it stays there for about
  40% of a run of 20 years. An effect of `rate_rule` is therefore easier to see early in a run.

## In a new model

Take a `Timeline` for each rule as a keyword argument. In each period, ask it for the rule
that applies with `timeline.at(period)`, and give that to whoever uses it. The tax office
then holds a tax, not a date or a setting.
