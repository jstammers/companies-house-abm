"""Experiments for the financial-crash module's validation report.

Runs the standalone daily :class:`FinancialSimulation`
(``docs/financial-market-crash.md``, Phase 1) and writes every number quoted
in ``docs/financial-market-crash-report.md`` to a JSON file. Each experiment is
repeated across seeds, and per-seed values are kept, because single runs of
this model are not representative:

1. ``baseline``         — long calm-regime runs at 3x and 5x target leverage,
                           for Tier 1/2 stylised facts (Cont 2001).
2. ``shocks``           — an LDI-shaped shock (gilts, 4 days) and a
                           COVID-shaped shock (all assets, 23 days). Paired
                           runs share one history up to the shock; haircuts
                           then respond in one and stay frozen in the other
                           (the M2 counterfactual).
3. ``ai_concentration`` — an illustrative (not calibrated) scenario with few,
                           highly correlated, high-leverage-tail assets,
                           standing in for a market dominated by a handful of
                           AI-related mega-caps.

Usage::

    uv run python scripts/financial_crash_experiments.py
"""

from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

_SRC_ROOTS = [
    "packages/companies-house-abm/src",
    "packages/uk-data/src",
    "packages/companies-house/src",
]
_REPO_ROOT = Path(__file__).resolve().parents[1]
for _root in _SRC_ROOTS:
    sys.path.insert(0, str(_REPO_ROOT / _root))

from companies_house_abm.abm.config import (  # noqa: E402
    FinancialMarketConfig,
    InvestorConfig,
    RiskyAssetConfig,
)
from companies_house_abm.abm.financial_model import FinancialSimulation  # noqa: E402
from companies_house_abm.abm.markets.funding import (  # noqa: E402
    HeldHaircuts,
    usual_haircuts,
)
from companies_house_abm.abm.timeline import Timeline  # noqa: E402
from companies_house_abm.reporting.financial_metrics import (  # noqa: E402
    procyclicality,
    stylised_facts_report,
)

OUTPUT_PATH = _REPO_ROOT / "docs" / "financial-market-crash-results.json"

SHOCK_DAY = 150
SHOCK_WINDOW = 40


@dataclass(frozen=True)
class Episode:
    """A fundamental shock spread over the length of a real episode."""

    magnitude: float
    days: int
    classes: tuple[str, ...] | None  # None = every asset


EPISODES = {
    # Mini-budget (23 Sep 2022) to the Bank of England's intervention (28 Sep)
    "ldi": Episode(magnitude=0.12, days=4, classes=("gilt",)),
    # Equity peak (19 Feb 2020) to trough (23 Mar 2020)
    "covid": Episode(magnitude=0.25, days=23, classes=None),
}
SHOCK_ARMS = (("ldi", 3.0), ("ldi", 5.0), ("covid", 3.5), ("covid", 5.0))


def _stylised_facts(sim: FinancialSimulation, days: int) -> dict:
    result = sim.run(days)
    returns = result.return_series
    facts = stylised_facts_report(returns.mean(axis=1), max_lag=20)
    facts["acf_abs_return_mean_lag1_10"] = float(
        np.mean(facts.pop("acf_abs_return_decay")[:10])
    )
    facts["procyclicality_leverage_vs_price"] = procyclicality(
        np.array(result.leverage_series), result.price_paths.mean(axis=1)
    )
    facts["cross_asset_correlation"] = float(
        np.mean(np.corrcoef(returns.T)[np.triu_indices(returns.shape[1], k=1)])
    )
    facts["total_margin_calls"] = int(sum(r.n_margin_calls for r in result.records))
    facts["total_defaults"] = int(sum(result.default_series))
    return facts


def run_baseline(leverage: float, seed: int, days: int = 1500) -> dict:
    cfg = FinancialMarketConfig(
        seed=seed, investors=InvestorConfig(target_leverage_mean=leverage)
    )
    return _stylised_facts(FinancialSimulation.from_config(cfg), days)


def run_ai_concentration(seed: int, days: int = 750) -> dict:
    """Few, highly correlated names held by nearly everyone, with a fat
    leverage tail (options, structured products, margin lending)."""
    cfg = FinancialMarketConfig(
        seed=seed,
        assets=RiskyAssetConfig(
            count=4, classes=("equity",), common_factor_share=0.9, fundamental_vol=0.015
        ),
        investors=InvestorConfig(
            target_leverage_mean=3.5, target_leverage_std=2.0, portfolio_overlap=0.9
        ),
    )
    return _stylised_facts(FinancialSimulation.from_config(cfg), days)


def run_shock(name: str, leverage: float, seed: int, frozen_haircuts: bool) -> dict:
    """One arm of the M2 counterfactual, measured on the shocked assets."""
    episode = EPISODES[name]
    cfg = FinancialMarketConfig(
        seed=seed, investors=InvestorConfig(target_leverage_mean=leverage)
    )
    usual = Timeline(usual_haircuts(cfg.margin))
    held = usual.since(SHOCK_DAY, HeldHaircuts())
    sim = FinancialSimulation.from_config(
        cfg, haircut_rule=held if frozen_haircuts else usual
    )
    shocked = [
        i
        for i, asset in enumerate(sim.assets)
        if episode.classes is None or asset.asset_class in episode.classes
    ]
    daily_factor = (1.0 - episode.magnitude) ** (1.0 / episode.days)

    before = sim.run(SHOCK_DAY)
    price_before = np.mean([sim.assets[i].price for i in shocked])
    shares_before = sum(inv.holdings[shocked].sum() for inv in sim.investors)
    prices, discounts, shares, margin_calls, defaults = [], [], [], 0, 0
    for day in range(SHOCK_WINDOW):
        if day < episode.days:
            for i in shocked:
                sim.assets[i].fundamental_value *= daily_factor
        sim.step()
        prices.append(np.mean([sim.assets[i].price for i in shocked]))
        discounts.append(np.mean([sim.assets[i].dislocation for i in shocked]))
        shares.append(sum(inv.holdings[shocked].sum() for inv in sim.investors))
        margin_calls += sim.latest_record.n_margin_calls
        defaults += sim.latest_record.n_defaults
    return {
        "price_fall": float(min(prices) / price_before - 1.0),
        "days_to_trough": int(np.argmin(prices)) + 1,
        "fire_sale_discount": float(min(discounts)),
        "share_of_holdings_sold": float(1.0 - min(shares) / shares_before),
        "margin_calls": margin_calls,
        "defaults": defaults,
        "defaults_before_shock": int(sum(before.default_series)),
    }


def _collect(runs: list[dict]) -> dict:
    """Median and per-seed values for each metric."""
    return {
        key: {
            "median": float(np.nanmedian([run[key] for run in runs])),
            "by_seed": [run[key] for run in runs],
        }
        for key in runs[0]
    }


def main() -> None:
    long_seeds, shock_seeds = range(1, 9), range(1, 13)
    workers = max(1, min(8, (os.cpu_count() or 2) - 2))
    print(f"Running with {workers} workers...")
    with ProcessPoolExecutor(workers) as pool:
        # Longest runs first so the pool stays busy
        baseline = {
            leverage: [pool.submit(run_baseline, leverage, s) for s in long_seeds]
            for leverage in (3.0, 5.0)
        }
        ai = [pool.submit(run_ai_concentration, s) for s in long_seeds]
        shocks = {
            (name, leverage, frozen): [
                pool.submit(run_shock, name, leverage, s, frozen) for s in shock_seeds
            ]
            for name, leverage in SHOCK_ARMS
            for frozen in (False, True)
        }

        results: dict = {
            "baseline": {
                f"leverage_{leverage:g}x": _collect([f.result() for f in futures])
                for leverage, futures in baseline.items()
            },
            "shocks": {},
            "ai_concentration": _collect([f.result() for f in ai]),
        }
        for name, leverage in SHOCK_ARMS:
            responding, frozen = (
                [f.result() for f in shocks[name, leverage, flag]]
                for flag in (False, True)
            )
            ratios = [
                a["fire_sale_discount"] / b["fire_sale_discount"]
                for a, b in zip(responding, frozen, strict=True)
            ]
            results["shocks"][f"{name}_{leverage:g}x"] = {
                "haircuts_respond": _collect(responding),
                "haircuts_frozen": _collect(frozen),
                "discount_ratio": {
                    "median": float(np.median(ratios)),
                    "by_seed": ratios,
                },
            }

    results["seeds"] = {"baseline_and_ai": [*long_seeds], "shocks": [*shock_seeds]}
    OUTPUT_PATH.write_text(json.dumps(results, indent=2) + "\n")
    print(f"Wrote {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
