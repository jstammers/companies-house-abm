# Financial Market Crash Model — Validation Report

**Status:** Phase 1 implemented (core M1-M8, standalone daily engine). Shocks
now reach prices and procyclical haircuts deepen fast crashes, but the calm
regime does not yet reproduce every stylised fact, so the Phase 1 exit
criterion is **partly met**. Phases 0, 2-5 not implemented — see
[Scope](#scope-of-this-pass).
**Companion documents:** [`financial-market-crash.md`](financial-market-crash.md)
(design plan this implements) · [`financial-market-crash-results.json`](financial-market-crash-results.json)
(raw numbers behind every figure quoted below).

## Scope of this pass

The design plan in `financial-market-crash.md` lays out a six-phase roadmap:
a Companies House data-pipeline extension (Phase 0), a standalone core
engine (Phase 1), NBFI-specific mechanisms — variation margin, redemptions,
funding rollover (Phase 2), endogenous cycles and a central-bank backstop
(Phase 3), coupling to the real-economy ABM (Phase 4), and calibration
sweeps against real data (Phase 5).

This pass implements **Phase 1 only**: the standalone daily leveraged-asset
market with the eight core mechanisms (M1-M8), calibrated from the
literature-sourced parameter values in the design doc rather than from
newly-ingested external data. That was a deliberate scope decision, agreed
before implementation started, because Phases 0 and 2-5 each involve
substantial additional work (new XBRL tags, new agent types, real BoE/SEC
data ingestion, coupling to a 1000-firm quarterly model) that would not fit
in a single implementation pass. Concretely, **not implemented**:
variation margin (M9), the redemption/fund-run channel (M10), funding
rollover risk (M11), heterogeneous fundamentalist/chartist switching (M12),
a central-bank backstop (M13), real-economy coupling (M14), and the
crowding/concentration diagnostic (M15). Every number in this report comes
from the Phase 1 engine only.

## What was built

All new code lives under `packages/companies-house-abm/src/companies_house_abm/`:

| File | Contents |
|---|---|
| `abm/assets/security.py` | `RiskyAsset` — price, fundamental value, ADV, EWMA volatility, haircut, undigested order flow, M4 (price impact) |
| `abm/agents/investor.py` | `LeveragedInvestor` — M1 (position-taking), M3 (margin calls) |
| `abm/agents/dealer.py` | `Dealer` — M5 (capital-limited liquidity supply) |
| `abm/markets/funding.py` | `RiskBasedHaircuts` — M2 (procyclical haircuts) — and the fixed ones to compare with |
| `abm/markets/asset_market.py` | `AssetMarket` — the within-day sequence (§5.5), M6 (mark-to-market), M8 (default resolution), and the fire-sale cascade iteration |
| `abm/financial_model.py` | `FinancialSimulation` — the standalone daily `Model`, mirroring the existing quarterly `Simulation`'s structure |
| `reporting/financial_metrics.py` | Tier 1/2 validation diagnostics (Hill tail exponent, ACF, skew/kurtosis, leverage effect, procyclicality) |
| `abm/config.py` | `RiskyAssetConfig`, `InvestorConfig`, `MarginConfig`, `MarketLiquidityConfig`, `FinancialMarketConfig`, hung off `ModelConfig` per the design doc, plus a new `financial:` block in `config/model_parameters.yml` |
| `tests/test_abm_financial_market.py` | Unit tests covering the balance-sheet identities, margin-call triggers, haircut computation, dealer capacity, and simulation-level invariants |
| `scripts/financial_crash_experiments.py` | Reproduces every number in this report |

Overlapping portfolios (M7) are not a separate mechanism in this
implementation — they fall out of the design directly: investors draw a
random basket of assets weighted toward a shared "core" pool
(`portfolio_overlap`), so a common-factor shock or a fire sale in one asset
mechanically marks down every other investor who happens to hold it.

### Deliberate simplifications versus the design doc

- **Single net-debt wedge instead of separate cash/margin-loan accounts.**
  `LeveragedInvestor.net_debt` can be positive (a margin loan) or negative
  (surplus cash); this is algebraically identical to §5.3's
  `equity = assets - liabilities` for every computation that matters
  (equity, leverage, collateral value) and matches the aggregate-fund
  abstraction in Thurner, Farmer & Geanakoplos (2012), the paper the design
  doc names as the closest published analogue. A dedicated `Position`
  class (per-loan bookkeeping, as in `assets/mortgage.py`) was dropped as
  unnecessary complexity for a portfolio-level margin loan.
- **`Dealer` does not subclass `Bank`.** The design doc suggests extending
  the existing `Bank` agent; this implementation keeps `Dealer` independent
  because the quarterly `Bank`'s interface (loan books, deposits, capital
  ratios) doesn't map cleanly onto inventory-based market-making, and Phase
  1 is explicitly standalone.
- **No separate `funding.py` rollover market.** `markets/funding.py` holds
  only the haircut function (M2); rollover risk (M11) is an explicit
  Phase-2 extension, out of scope here.
- **Demand has two components, not one.** The design doc's M1 says demand
  "scales with perceived mispricing." Allocation *within* an investor's basket
  follows relative mispricing (a softmax). The *level* of desired exposure also
  scales with the basket's average mispricing (`mispricing_sensitivity`), up to
  the point where a margin call would follow.
- **Lender losses are not tracked.** Defaulted investors are liquidated into
  the market (M8), but the lender's loss is not booked against its capital.

## How prices respond to shocks

The first version of this engine moved prices only through order flow, with an
impact proportional to recent realised volatility. In quiet markets that
volatility sat at its floor, so a 25% fall in every asset's fundamental value
lowered prices by about 1%. Nothing downstream — losses, margin calls, haircuts
— was ever exercised. The current engine differs in five ways:

1. **News is public.** A change in fundamental value moves the price
   one-for-one. Order flow then pushes the price away from fundamental value,
   so `log(price / fundamental)` is the fire-sale discount and can be read off
   directly (`mean_dislocation`).
2. **Impact depends on accumulated flow.** The square-root law applies to
   order flow the market has not yet digested, so a sale has the same impact
   however it is split. Previously each slice was charged separately, and a
   wave of defaults moved prices many times too far. Part of the flow is
   digested quickly (`resiliency`) and the rest by slow-moving capital
   (`slow_resiliency`; Duffie 2010).
3. **Haircuts set leverage.** Investors use a fixed share of the leverage that
   lenders offer (1 / haircut), so a doubling of haircuts halves their target
   (Adrian & Shin 2010; Aymanns & Farmer 2015). Previously each investor had a
   fixed limit that always bound before the haircut did — the naive mechanism
   that §1 of the design doc warns against.
4. **Daily limits are daily.** The liquidation cap and impact decay apply once
   a day, not once per cascade round, and investors no longer buy past the
   limit that triggers their own margin call.
5. **Haircuts cover a 10-day close-out.** `var_multiplier` is 7.4
   (2.33 × √10, a 99% one-tailed VaR over ten days) instead of 3.

## Validation results

All figures below are from `scripts/financial_crash_experiments.py`; raw
output, including every per-seed value, is in
`financial-market-crash-results.json`. Figures are medians across seeds, with
the range in brackets. Setup: 8 assets, 200 investors.

### Tier 1 and 2 — calm regime (8 seeds, 1,500 trading days each)

| Stylised fact | Target | 3× leverage | 5× leverage | Verdict |
|---|---|---|---|---|
| Fat tails (Hill exponent) | ≈ 3 | 4.3 [4.0, 4.8] | 3.7 [3.3, 4.1] | Partial — fatter with leverage, still too thin |
| Excess kurtosis | > 0, typically 5-50 | 0.5 [0.2, 1.2] | 1.8 [1.1, 2.9] | Partial — right sign, too small |
| Volatility clustering (mean ACF of \|returns\|, lags 1-10) | clearly positive, slow decay | 0.03 [0.00, 0.04] | 0.04 [0.01, 0.07] | ✗ too weak |
| No linear return autocorrelation (lag 1) | ≈ 0 | 0.13 [0.11, 0.17] | 0.23 [0.19, 0.26] | ✗ too high, though down from 0.42 |
| Leverage effect, corr(r_t, \|r_{t+1}\|) | < 0 | -0.11 [-0.16, -0.07] | -0.20 [-0.23, -0.12] | ✓ |
| Negative skew | < 0 | -0.26 [-0.41, -0.13] | -0.62 [-0.75, -0.44] | ✓ |
| Procyclical leverage, corr(leverage, price) | > 0 | -0.05 [-0.24, 0.09] | -0.14 [-0.31, -0.06] | ✗ |
| No defaults without a shock | 0 | 0 in every seed | 0 in every seed | ✓ |
| Aggregational Gaussianity | thinner at longer horizons | — | — | not evaluated |

More leverage gives fatter tails, more negative skew and a stronger leverage
effect in every case, which is the central result of Thurner, Farmer &
Geanakoplos (2012). The sizes are too small. The earlier version of this report
found much fatter tails and strong clustering, but those came from a market
that was frozen most of the time and jumped occasionally, not from the leverage
mechanism.

The remaining failures have identifiable causes. News has constant volatility,
so any clustering must come from leverage alone. Return autocorrelation comes
from investors closing only 25% of their position gap each day
(`rebalancing_speed`), which spreads one day's reaction over several.

### Tier 3 — the M2 counterfactual (does the amplifier do the work?)

The design doc's key internal check (§7): *"without procyclical haircuts
(M2 off), the crash should be materially smaller."* Each pair of runs shares one
history up to the shock. Haircuts then respond in one and stay frozen at their
pre-shock level in the other. Comparing two separate histories instead would
mix this effect with the lower leverage that investors facing variable haircuts
already carry into the shock.

Shocks are spread over the length of the episode they are shaped after: four
trading days for the September 2022 gilt crisis and 23 for the February-March
2020 fall. Results are for the shocked assets over 40 trading days, 12 seeds:

| Scenario | Price fall (haircuts respond / frozen) | Fire-sale discount (respond / frozen) | Discount ratio | Holdings sold (respond / frozen) |
|---|---|---|---|---|
| LDI-shaped: gilts -12%, 3× | -18.2% / -14.3% | -6.9% / -2.7% | **2.5** | 42% / 8% |
| LDI-shaped: gilts -12%, 5× | -19.4% / -17.1% | -9.6% / -6.5% | **1.5** | 52% / 24% |
| COVID-shaped: all assets -25%, 3.5× | -27.8% / -28.1% | -6.1% / -5.0% | **1.15** | 59% / 52% |
| COVID-shaped: all assets -25%, 5× | -28.8% / -29.1% | -7.3% / -6.4% | **1.13** | 70% / 67% |

**The amplifier works for fast shocks.** In the LDI-shaped runs the fire-sale
discount is deeper in 12 of 12 seeds at both leverage levels, and the overall
price fall is larger in 11 (3×) and 12 (5×) of them.

**It adds little to slow ones.** In the COVID-shaped runs the discount is still
deeper in every seed, but only by about 15%, and the overall price fall is not
larger (deeper in 1 of 12 seeds). Over 23 days investors sell most of what they
will sell either way, and early sales are digested before the trough. This fits
the design doc's view that fund redemptions (M10), not margin, were the main
amplifier in March 2020.

At 5× leverage forced selling accounts for about 44% of the LDI-shaped fall (in
log terms), against the roughly 50% in the Bank of England's attribution. Treat
that as encouraging, not as replication: how large investors are relative to
trading volume drives this number, and that ratio is not calibrated.

### Verdict: how well does Phase 1 reproduce historic crash dynamics?

**The crash mechanism works; the calm regime needs more.** Shocks move prices,
losses trigger margin calls, haircuts rise, and forced selling deepens a fast
crash in a way that disappears when haircuts are frozen. The market is stable
without a shock. It does not yet reproduce volatility clustering, near-zero
return autocorrelation or procyclical leverage, so the exit criterion for
Phase 1 is only partly met.

M9-M13 (variation margin, redemptions, rollover risk, heterogeneous beliefs,
central-bank backstop) are not implemented, so these scenarios match the
episodes in size and duration, not in mechanism. Genuine episode replication is
a Phase 2 deliverable.

## Applying this to today's AI-driven US market

This section is explicitly illustrative, not a calibrated forecast. No US
equity data was ingested; the `ai_concentration` scenario below uses the
same synthetic fundamentals process as everything else, with parameters
chosen to caricature three structural features of the current market rather
than to fit any real time series.

### What the scenario changes, and why

| Parameter | Baseline | AI-concentration | Real-world analogue |
|---|---|---|---|
| Asset count | 8 | **4** | A handful of names (the "Magnificent Seven" plus AI-capex beneficiaries) now account for a historically unusual share of US index market cap and of index-level return variance |
| `common_factor_share` | 0.5 | **0.9** | AI-capex names move together on shared macro/AI-capex-cycle news to an unusual degree |
| `portfolio_overlap` | 0.6 | **0.9** | Passive/index ownership and crowded hedge-fund positioning mean most investors hold nearly the same basket |
| `fundamental_vol` (per day) | 1.0% | **1.5%** | Single-theme growth names are more volatile than a diversified universe |
| `target_leverage_mean` | 3.0 | **3.5** | Moderately higher typical leverage |
| `target_leverage_std` | 1.0 | **2.0** | A fatter leverage tail — options exposure, structured products and margin lending create pockets of much higher effective leverage than the market-wide average |

### Results

Medians across 8 seeds, 750 trading days:

| Metric | Baseline, 3× | AI-concentration |
|---|---|---|
| Daily return std | 0.89% | **1.91%** |
| Excess kurtosis | 0.5 | **1.2** |
| Skewness | -0.26 | **-0.51** |
| Hill tail exponent | 4.3 | **3.5** (fatter) |
| Cross-asset return correlation | 0.59 | **0.94** |
| Leverage effect | -0.11 | **-0.14** |
| Investor defaults | 0 / 200 | **4 / 200** (range 1-36) |

The scenario's fundamentals are themselves 50% more volatile and more
correlated, so part of the higher volatility and correlation is an input. The
baseline runs are also twice as long. The defaults are an outcome: every seed
has at least one here and none does in the baseline.

An earlier version of this report gave a default rate of 89% for this scenario.
That came from the price-impact error described above, which charged each
default separately and let a few failures bring down the whole market. It
should not be quoted.

### What this suggests about the current market, read qualitatively

- **Concentration raises risk, but gradually in this model.** Leverage
  combined with correlation and crowding (M7, overlapping portfolios) gives
  fatter tails and some defaults, not a collapse. The sharp phase transition of
  Caccioli et al. (2014) does not appear at these settings. These runs do not
  separate the effect of concentration from that of more volatile news.
- **The model's biggest blind spot for this application is the
  redemption channel (M10), not leverage.** US equity ownership today is
  dominated by passive/index funds and ETFs to a degree the original design
  doc's UK-focused NBFI section (§2.6) does not emphasise (that section is
  built around open-ended bond funds and LDI). A concentration-driven
  sell-off in a market this passively owned would likely be amplified by
  mechanical index/ETF redemption flows — the same "reverse flight to
  liquidity" mechanism documented for March 2020 corporate-bond funds
  (Falato, Goldstein & Hortaçsu 2021), but via index rebalancing rather than
  active credit selling. This is squarely M10 territory and is not built.
- **A genuinely new mechanism would be needed that the original design
  doc does not cover at all: circular vendor financing.** Recent AI-capex
  financing arrangements — where AI infrastructure buyers, chip suppliers
  and cloud providers are financially intertwined through investment,
  supply and offtake agreements — create a correlated-default channel that
  doesn't map onto any of M1-M15 as written. It behaves like a hybrid of
  overlapping portfolios (M7) and price-mediated contagion, but through
  *revenue* and *capex* dependencies between firms rather than shared asset
  holdings between investors. Modelling it properly would mean coupling the
  financial-crash module to the firm-level real-economy ABM's supply-chain
  representation (a Phase 4 concern) rather than anything in Phase 1-3.
- **What would be needed to make this rigorous rather than illustrative:**
  (1) real market-cap weights, realised correlations and margin-debt levels
  for the relevant names (FINRA margin statistics, 13F/N-PORT holdings data
  — sources already catalogued in §6 of the design doc); (2) the redemption
  channel (M10) calibrated to passive/ETF flow data rather than open-ended
  bond funds; (3) the circular-financing mechanism above; (4) a calibrated
  ratio of leveraged holdings to trading volume, which sets how far forced
  selling moves prices.

## Limitations and recommended next steps

- **Calibrate market depth first.** Leveraged investors hold tens of days of
  trading volume in each asset. That ratio largely determines the size of every
  fire-sale discount in this report, and it is currently an arbitrary default.
- **Volatility clustering and procyclical leverage** are missing from the calm
  regime. Time-varying news volatility or heterogeneous beliefs (M12) are the
  natural candidates.
- **Return autocorrelation** (0.13-0.23 against a target near zero) comes from
  slow rebalancing. Use this model for crash dynamics, not for short-horizon
  return prediction.
- **No real data was ingested.** Every parameter in this report is either
  the design doc's literature-sourced default or a hand-chosen illustrative
  value for the AI scenario. Phase 0 (Companies House investment-trust XBRL
  extraction) and the wider §6 data-sourcing plan remain undone.
- **M9-M15 are not implemented.** In particular, M10 (redemptions) is the
  single highest-priority addition for both the March-2020 replication the
  design doc targets and the AI-concentration application above.
- **Aggregational Gaussianity** (Tier 1's fifth stylised fact) was not
  evaluated this pass.
- **Coupling to the real-economy model (Phase 4)** and the central-bank
  backstop (M13, Phase 3) remain future work; without M13 every shock in
  this model runs to whatever floor the mechanics produce, with no policy
  response to compare against — a real limitation for any policy-relevant
  use of the model.

## Reproducing this report

```bash
uv run python scripts/financial_crash_experiments.py
uv run pytest tests/test_abm_financial_market.py
```

Both are deterministic given the seeds hard-coded in the script and tests.
