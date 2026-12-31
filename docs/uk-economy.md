# Toy UK Economy

A small agent-based model of the UK for trying out policies. By default it has 4,000
households and 400 firms, plus a bank, a government, a central bank and the rest of
the world. One step is one quarter, and 100 quarters take less than a tenth of a
second.

It borrows its approach from the data-driven models of Farmer's group (Poledna et
al. 2023; Wiese et al. 2024): start from national statistics, keep every account
balanced, and fit only a few behavioural parameters.

## Try a policy

```python
from companies_house_abm.abm.policy import Policy
from companies_house_abm.abm.uk_economy import UKEconomyConfig
from companies_house_abm.reporting.policy import policy_effect

spending = Policy(periods=4, add={"government_share": 0.01})
result = policy_effect(UKEconomyConfig(), [spending])
effect, standard_error = result.year("gdp_real", 1)
```

A [policy](policies.md) can change any setting of `UKEconomyConfig` that the model reads
during a run, such as `income_tax`, `product_tax`, `capital_requirement` or
`government_share`. Three more settings exist only for policies: `rate_shock`,
`extra_transfers` and `import_price_rise`.

Each random seed runs twice, with and without the policy, and meets the same random
events both times. The difference is the effect of the policy.

`uv run python scripts/uk_economy_experiments.py` prints the tables below. Add
`--fit` to fit the behaviour again.

## How it works

Each quarter:

1. Firms plan output from the demand they have seen and the stock they hold. They
   hire, or lay workers off.
2. Households are paid, taxed and receive benefits. They spend out of smoothed
   income and savings, and spend less when real interest rates are high.
3. Firms invest towards the capital they need, and less when real rates are high or
   the bank is short of capital.
4. Buyers choose between firms by price, and between UK goods and imports.
5. Firms repay or borrow, and fail if they run out of cash. The bank takes the loss.
6. Firms reset prices from wages and demand. The central bank sets its rate from
   inflation, unemployment and vacancies.

Every payment has a payer and a receiver. The model checks each quarter that
deposits and bank capital equal loans and government debt, and stops if they do not.

**Measured, not chosen:** spending shares, wages, household income, unemployment,
vacancies, public debt, the deficit, interest rates and trend growth, from the ONS
and OECD series in `uk-data`. The mark-up, transfers, the share of profit paid out
and the spending rate then follow from the accounts.

**Approximate:** company and mortgage debt, bank capital, tax rates, depreciation
and lending margins. These are round numbers and have not been checked against a
source.

**Firm sizes** follow a power law. Company accounts give it an exponent of 1.07, but
the model uses 1.6, which is more even. With only 400 firms, the measured figure puts a
fifth of all jobs in one firm, and what happens to that firm moves the whole economy.
Average distance from the UK facts below, over 200 runs (lower is better):

| Firm sizes | 1997–2012 | 2013–2026 |
|---|---:|---:|
| 1.6 (used) | 2.07 ± 0.06 | 3.52 ± 0.26 |
| 1.07, measured | 2.17 ± 0.07 | 3.98 ± 0.31 |
| 1.07, behaviour fitted again | 2.27 ± 0.07 | 3.84 ± 0.25 |

Set `UKEconomyConfig(firm_size_exponent=1.07)` to study large firms.

**Fitted:** the 17 parameters in `calibration/uk_economy.py`, `SEARCH`.

## Does it behave like the UK?

The behaviour was fitted to 1997–2012 and then tested on 2013–2026, which played no
part in the fit. The pandemic quarters (2020–2021) are left out. "Close" means within
two units, where a unit is the sampling error of the UK figure, or a tenth of the
figure if that is larger.

| Fact | UK 1997–2012 | Model | Close | UK 2013–2026 | Model | Close |
|---|---:|---:|:---:|---:|---:|:---:|
| GDP growth per quarter, average | 0.0049 | 0.0051 | yes | 0.0046 | 0.0044 | yes |
| GDP growth per quarter, volatility | 0.0068 | 0.0055 | yes | 0.0031 | 0.0046 | no |
| Annual GDP growth, persistence | 0.8973 | 0.8995 | yes | 0.9014 | 0.8850 | yes |
| Consumption growth over a year, volatility | 0.0249 | 0.0207 | yes | 0.0142 | 0.0188 | no |
| Investment growth over a year, volatility | 0.0545 | 0.0631 | yes | 0.0332 | 0.0450 | no |
| Consumption moves with GDP (correlation) | 0.8973 | 0.4186 | no | 0.7513 | 0.4071 | yes |
| Investment moves with GDP (correlation) | 0.7921 | 0.4829 | yes | 0.6699 | 0.4897 | yes |
| Inflation, average | 0.0213 | 0.0230 | yes | 0.0308 | 0.0173 | yes |
| Inflation, volatility | 0.0107 | 0.0108 | yes | 0.0267 | 0.0127 | no |
| Inflation, persistence | 0.8869 | 0.8071 | yes | 0.9527 | 0.8378 | yes |
| Unemployment, average | 0.0610 | 0.0769 | no | 0.0485 | 0.0678 | no |
| Unemployment, volatility | 0.0119 | 0.0159 | no | 0.0108 | 0.0161 | no |
| Unemployment, persistence | 0.9832 | 0.9340 | yes | 0.9865 | 0.9519 | yes |
| Unemployment falls when GDP grows (Okun, correlation) | -0.8590 | -0.9312 | yes | -0.7237 | -0.8826 | yes |
| Vacancies fall when unemployment rises (Beveridge, correlation) | -0.9542 | -0.5224 | no | -0.7135 | -0.6118 | yes |
| Interest rate, volatility | 0.0220 | 0.0159 | yes | 0.0187 | 0.0087 | no |
| Consumption, share of GDP | 0.6241 | 0.6786 | yes | 0.6054 | 0.6425 | yes |
| Investment, share of GDP | 0.1776 | 0.1650 | yes | 0.1857 | 0.1777 | yes |
| Pay of employees, share of GDP | 0.4897 | 0.4817 | yes | 0.4848 | 0.4772 | yes |

It is close on 15 of 19 facts in the fitted period and 12 of 19 in the later one.
What it gets wrong:

- **Unemployment** is too high, by 1.5 to 2 points, and swings too much.
- **Consumption** follows GDP too loosely.
- **After 2013** the model is too volatile in normal times, and cannot produce the
  2022 inflation by itself. Give it an import price shock for that.

An earlier version matched 14 of 19 facts in the later period. In that version a
stricter capital rule did not reduce lending, so the bank was corrected and the
behaviour fitted again. The later period was not used to choose between them.

## What policies do

Starting from the UK economy of 2023–2026. Effects are compared with the same
economy without the policy, as an average over the year, with a 95% margin from 60
runs. The margin covers chance only, not whether the model is right.

| Policy | Series | Year 1 | Year 2 | Year 3 | Year 5 |
|---|---|---:|---:|---:|---:|
| Policy rate up 1 point, one quarter | GDP, % | -0.17 ± 0.01 | -0.60 ± 0.06 | -0.06 ± 0.07 | +0.38 ± 0.11 |
| Policy rate up 1 point, one quarter | Prices, % | -0.17 ± 0.01 | -0.25 ± 0.06 | -0.39 ± 0.07 | -0.27 ± 0.08 |
| Policy rate up 1 point, one quarter | Unemployment, points | +0.16 ± 0.01 | +0.58 ± 0.06 | +0.04 ± 0.07 | -0.38 ± 0.11 |
| Government purchases up 1% of GDP, one year | GDP, % | +0.40 ± 0.03 | +0.63 ± 0.06 | -0.42 ± 0.07 | -0.06 ± 0.11 |
| Government purchases up 1% of GDP, one year | Prices, % | +0.11 ± 0.03 | +0.43 ± 0.06 | +0.52 ± 0.07 | +0.18 ± 0.07 |
| Government purchases up 1% of GDP, one year | Unemployment, points | -0.41 ± 0.03 | -0.66 ± 0.06 | +0.40 ± 0.07 | +0.03 ± 0.11 |
| Government purchases up 1% of GDP, for good | GDP, % | +0.40 ± 0.03 | +1.00 ± 0.06 | +0.64 ± 0.07 | -0.01 ± 0.12 |
| Government purchases up 1% of GDP, for good | Prices, % | +0.11 ± 0.03 | +0.53 ± 0.06 | +1.00 ± 0.08 | +1.59 ± 0.09 |
| Government purchases up 1% of GDP, for good | Unemployment, points | -0.41 ± 0.03 | -1.04 ± 0.06 | -0.69 ± 0.07 | -0.06 ± 0.11 |
| Transfers up 1% of GDP, for good | GDP, % | +0.23 ± 0.03 | +0.72 ± 0.06 | +0.53 ± 0.07 | +0.07 ± 0.11 |
| Transfers up 1% of GDP, for good | Prices, % | +0.07 ± 0.02 | +0.35 ± 0.06 | +0.71 ± 0.07 | +1.19 ± 0.08 |
| Transfers up 1% of GDP, for good | Unemployment, points | -0.23 ± 0.03 | -0.74 ± 0.06 | -0.56 ± 0.07 | -0.12 ± 0.11 |
| Tax on spending down 2 points | GDP, % | +0.37 ± 0.03 | +1.49 ± 0.08 | +1.35 ± 0.07 | -0.60 ± 0.11 |
| Tax on spending down 2 points | Prices, % | -1.43 ± 0.03 | -1.04 ± 0.06 | -0.48 ± 0.08 | +0.21 ± 0.09 |
| Tax on spending down 2 points | Unemployment, points | -0.38 ± 0.03 | -1.50 ± 0.07 | -1.38 ± 0.07 | +0.56 ± 0.11 |
| Income tax up 2 points | GDP, % | -0.33 ± 0.03 | -1.08 ± 0.07 | -0.88 ± 0.07 | +0.09 ± 0.12 |
| Income tax up 2 points | Prices, % | -0.09 ± 0.03 | -0.37 ± 0.06 | -0.92 ± 0.07 | -1.76 ± 0.08 |
| Income tax up 2 points | Unemployment, points | +0.34 ± 0.03 | +1.09 ± 0.07 | +0.91 ± 0.07 | -0.00 ± 0.12 |
| Import prices up 20%, two years | GDP, % | -0.81 ± 0.04 | -3.17 ± 0.11 | -1.10 ± 0.09 | +3.98 ± 0.25 |
| Import prices up 20%, two years | Prices, % | +4.14 ± 0.04 | +3.67 ± 0.06 | -1.08 ± 0.08 | +0.68 ± 0.18 |
| Import prices up 20%, two years | Unemployment, points | +0.80 ± 0.04 | +3.14 ± 0.11 | +1.01 ± 0.09 | -4.11 ± 0.22 |
| Bank capital requirement up 4 points | GDP, % | -0.56 ± 0.03 | -1.35 ± 0.07 | -0.54 ± 0.07 | +0.63 ± 0.12 |
| Bank capital requirement up 4 points | Prices, % | -0.10 ± 0.03 | -0.45 ± 0.06 | -0.94 ± 0.07 | -1.13 ± 0.10 |
| Bank capital requirement up 4 points | Unemployment, points | +0.55 ± 0.04 | +1.32 ± 0.07 | +0.48 ± 0.07 | -0.67 ± 0.11 |

Compared with published UK estimates:

| Policy | Model | Published |
|---|---|---|
| Interest rate up 1 point | GDP −0.6% in year 2; prices −0.4% by year 3 | Output −0.6%, inflation up to −1 point after 2 to 3 years ([Cloyne and Hürtgen 2016](https://www.aeaweb.org/articles?id=10.1257/mac.20150093)) |
| Government purchases, per 1% of GDP | +0.4% in year 1, +1.0% in year 2 | +0.6% for day-to-day spending, +1.0% for investment, in year 1 ([OBR](https://obr.uk/box/fiscal-multipliers/)) |
| Transfers, per 1% of GDP | +0.2% in year 1, +0.7% in year 2 | +0.6% in year 1 (OBR, with day-to-day spending) |
| Tax on spending, per 1% of GDP | 0.4% in year 1, 1.5% in year 2 | 0.35% in year 1 (OBR, VAT) |
| Income tax, per 1% of GDP | 0.25% in year 1, 0.8% in year 2 | 0.3% in year 1 (OBR) |

First-year effects are close to the OBR's for taxes and smaller for spending. The OBR
values date from 2010 and fade over five years, while the model's grow in the second
year. **Second-year effects are therefore probably too large.** The effect of
interest rates on output is about right, but on inflation it is too weak.

## Limits

- **Rebounds are too strong.** The economy overshoots after a shock. The rise in GDP
  five years after the import price shock is not believable.
- **No housing market,** so mortgage limits have almost no effect and cannot be
  studied here.
- **One kind of firm.** There are no industries, energy sector or regions.
- **Expectations are simple.** Nobody reacts to a policy before it starts.
- **Not a forecast.** Use it to compare policies and see how effects travel, not to
  predict their size.

## Why not the earlier model?

`abm/model.py`, which `run-simulation`, the web app and the housing market use, no longer
collapses, but **do not use it for policy questions**. Average of 20 runs of 80 quarters:

| After 80 quarters | Before the fixes | Now |
|---|---:|---:|
| Goods sold, compared with what firms could make at the start | 10% | 95% |
| Wages paid by firms that had failed | 90% | 0% |
| Public debt, compared with yearly GDP | −1,243% | 79% |
| UK targets met, of 7 | 1.1 | 1.7 |

It used to fail because buyers who found a firm sold out did not try another, output could
never rise, money disappeared when it changed hands, and public spending fell after a
surplus.

It met 4.2 targets until households began to set aside tax and housing costs before they spend.
They used to spend more than they had, which pushed up profit margins. That produced the
right inflation and wage share for the wrong reason. Households now save 5–9% of their
income. In the UK it was 8% in 2013–2024 (ONS, series DGD8). Setting `mpc_mean` to 0.95 would
meet 3.6 targets, but would move saving away from the data.

It still cannot answer policy questions:

- **Interest rates do nothing to output.** Moving them between 0.1% and 10% changes it by
  0.1% or less, because firms do not invest. They do change house prices and sales.
- **Tax and spending have an effect, but it has not been checked against evidence.** Cutting
  public spending by a quarter lowers output by 6.5% after a year, and raising income tax to
  30% lowers it by 7%. In both cases output is above the baseline five years later.
- **Nothing grows.** Workers never become more productive and firms do not invest. GDP
  growth and inflation are both below target.
- **Pay does not follow prices.** Prices rise through firms' profit margins, so the share
  of wages in GDP falls throughout, from 86% to 73%.
- **It has no business cycle.** GDP growth varies a quarter as much as it should.
- **Many settings do nothing,** including `entry_rate`, `investment_sensitivity`,
  `wage_adjustment_speed` and `phillips_curve_slope`.

The version with one firm per sector (`run-sector-model`) still collapses. Its firms are as
large as whole UK industries, but they sell to only 10,000 households. The optional Rust
version has none of these fixes.
