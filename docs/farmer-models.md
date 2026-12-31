# Farmer's Models

Two small models by J. Doyne Farmer and co-authors, rebuilt from the published
equations and checked against the published numbers. Both produce booms and
slumps from the inside, with no outside shock. They are the reference point for
the [toy UK economy](uk-economy.md).

| Module | Paper | Question |
|---|---|---|
| `abm/farmer/leverage_cycle.py` | Aymanns, Caccioli, Farmer and Tan (2016), *Taming the Basel leverage cycle*, [arXiv:1507.04136](https://arxiv.org/abs/1507.04136) | Can a bank's risk rule cause crashes? |
| `abm/farmer/imitation.py` | Asano, Kolb, Heitzig and Farmer (2021), *Emergent inequality and business cycles in a simple behavioral macroeconomic model*, [arXiv:1907.02155](https://arxiv.org/abs/1907.02155) | What happens when people copy whoever spends most? |

## Leverage cycle

```python
from companies_house_abm.abm.farmer.leverage_cycle import LeverageCycleConfig, simulate

basel = simulate(LeverageCycleConfig(cyclicality=-0.5))   # Value-at-Risk rule
constant = simulate(LeverageCycleConfig(cyclicality=0.0))  # fixed leverage limit
```

| Result | Paper | Here |
|---|---:|---:|
| Small bank | settles | settles at price 25, leverage 10 |
| Cycle, no noise | about 15 years | about 17.5 years |
| Cycle, with noise | about 10 years | about 10.7 years |
| Critical leverage | the same for every rule | 8.84 for every rule tested |
| Highest over lowest price | about 2 | about 1.6 |

The paper's Table 1 prints a risk level of 0.075, but its figures use 0.01. The
code uses 0.01.

## Imitation

```python
from companies_house_abm.abm.farmer.imitation import ImitationConfig, simulate

result = simulate(ImitationConfig(interaction_time=500), steps=75_000)
```

| Result | Paper | Here |
|---|---:|---:|
| Splits into rich and poor | when people look less often than about every 250 steps | one group at 200, two at 300 |
| Output above that point | 10.15 | 10.2 |
| Consumption above that point | 4.99 | 4.98 |

**One difference.** Below the critical point the paper gives a formula for the
savings rate and calls it a good fit. Here savings settle 5 to 9 percentage points
lower. The formula assumes that everybody looks at the others at the same moment,
while the model has them look at random times. With `simultaneous=True` the
simulation agrees with the formula:

| Time between looks | Formula | All at once | At random times |
|---:|---:|---:|---:|
| 20 | 0.282 | 0.278 | 0.222 |
| 50 | 0.416 | 0.417 | 0.325 |
| 100 | 0.479 | 0.480 | 0.397 |

## Not included

- The COVID input-output model of Pichler et al.
  ([arXiv:2102.09608](https://arxiv.org/abs/2102.09608)), which forecast the 2020
  UK recession. It needs a UK input-output table with 55 industries, which this
  repository does not hold.
- The occupational mobility model of del Rio-Chanona et al. (2021).
