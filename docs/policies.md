# Policies

A policy is a change to the settings of a model, from a given period, for a while or
for good. Every model takes policies in the same form.

```python
from companies_house_abm.abm import Simulation, load_config
from companies_house_abm.abm.policy import Policy

policies = [
    Policy(
        "Stamp duty holiday",
        start=8,
        periods=4,
        set={"housing_market.transaction_cost": 0.02},
    ),
    Policy("Income tax up 2 points", start=12, add={"income_tax": 0.02}),
]
simulation = Simulation(load_config(), policies)
simulation.initialize_agents()
result = simulation.run(periods=40)
```

- `set` gives a setting a new value. `add` adds to it.
- `start` counts periods from the start of the run, beginning at 0. A negative number means
  the policy was already in force.
- Without `periods`, the policy stays for good. Otherwise the setting goes back by itself.
- If several policies set the same thing, the last one in the list wins.

## Models

| Model | How to pass policies | One period |
|---|---|---|
| Whole economy with housing | `Simulation(config, policies)` | Quarter |
| Firms by sector | `create_sector_representative_simulation(..., policies=policies)` | Quarter |
| UK history, 2013 to 2024 | `HistoricalScenario.policies` | Quarter |
| [Toy UK economy](uk-economy.md) | `UKEconomy(config, policies)` or `policy_effect(config, policies)` | Quarter |
| [Financial market crash](financial-market-crash.md) | `FinancialSimulation(config, policies)` | Day |

[Farmer's models](farmer-models.md) repeat published results and take no policies.

## Names of settings

Use the name in the config, with its section first: `mortgage.max_ltv`. The toy UK economy
has no sections.

These short names work in both the whole economy and the toy UK economy:

| Short name | In the whole economy |
|---|---|
| `benefit_rate` | `transfers.unemployment_benefit_ratio` |
| `capital_requirement` | `banks.capital_requirement` |
| `corporate_tax` | `fiscal_rule.tax_rate_corporate` |
| `government_share` | `fiscal_rule.spending_gdp_ratio` |
| `income_tax` | `fiscal_rule.tax_rate_income_base` |
| `inflation_target` | `taylor_rule.inflation_target` |
| `max_loan_to_income` | `mortgage.max_dti` |
| `mortgage_spread` | `mortgage.mortgage_spread` |

## Mistakes

A model checks its policies before the run. It refuses a setting that does not exist, and
one that it only reads while setting up. `households.count`, for example, cannot change
during a run, so a policy on it would do nothing.

A policy reaches a model only through its settings. To try something new, add a setting to
the config and read it where it matters.

## In a new model

Subclass `ConfiguredModel` and call `apply_policies()` at the start of `step`. Agents that
subclass `EconomyAgent` and markets that subclass `BaseMarket` read the settings in force
from `self.config`. They must not keep a copy, or a policy will not reach them.

List the settings that are only read during set-up in `fixed_settings`. A test in
`tests/test_policy.py` compares each list with what the model really reads.
