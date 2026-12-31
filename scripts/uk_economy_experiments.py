"""Compare the toy UK economy with UK data, and run the policy experiments.

Usage::

    uv run python scripts/uk_economy_experiments.py          # tables only
    uv run python scripts/uk_economy_experiments.py --fit    # refit first (~1 min)

The behaviour is fitted to 1997-2012 and then tested on 2013-2026, without the
pandemic quarters. The output is the Markdown used in ``docs/uk-economy.md``.
"""

from __future__ import annotations

import argparse
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import partial
from typing import Any

import numpy as np

from companies_house_abm.abm.rules import FlatTax, RaisedRate
from companies_house_abm.abm.timeline import Timeline
from companies_house_abm.abm.uk_economy import UKEconomyConfig, simulate
from companies_house_abm.calibration.uk_economy import (
    SEARCH,
    build_uk_economy,
    distance,
    fit_behaviour,
    select,
    simulated_facts,
    uk_history,
)
from companies_house_abm.reporting.policy import policy_effect
from companies_house_abm.reporting.runs import Comparison
from companies_house_abm.reporting.stylised_facts import FACTS, measure, tolerance

FITTED = ("1997Q1", "2012Q4")
HELD_OUT = ("2013Q1", "2026Q3")
#: What the policy table shows, and how each change is measured
SERIES = (
    ("GDP, %", "gdp_real", Comparison.percent),
    ("Prices, %", "cpi", Comparison.percent),
    ("Unemployment, points", "unemployment", Comparison.points),
)

C = UKEconomyConfig()
SHARE = Timeline(C.government_share)
POLICIES: dict[str, dict[str, Timeline[Any]]] = {
    "Policy rate up 1 point, one quarter": {
        "rate_rule": Timeline(C.rate_rule).during(0, 1, RaisedRate(C.rate_rule, 0.01))
    },
    "Government purchases up 1% of GDP, one year": {
        "public_spending": SHARE.during(0, 4, SHARE.usual + 0.01)
    },
    "Government purchases up 1% of GDP, for good": {
        "public_spending": SHARE.since(0, SHARE.usual + 0.01)
    },
    "Transfers up 1% of GDP, for good": {
        "extra_transfers": Timeline(0.0).since(0, 0.01)
    },
    "Tax on spending down 2 points": {
        "sales_tax": Timeline(C.product_tax).since(0, C.product_tax - 0.02)
    },
    "Income tax up 2 points": {
        "income_tax": Timeline(FlatTax(C.income_tax)).since(
            0, FlatTax(C.income_tax + 0.02)
        )
    },
    "Import prices up 20%, two years": {
        "import_price_rise": Timeline(0.0).during(0, 8, 0.20)
    },
    "Bank capital requirement up 4 points": {
        "capital_requirement": Timeline(C.capital_requirement).since(
            0, C.capital_requirement + 0.04
        )
    },
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fit", action="store_true", help="refit the behaviour")
    parser.add_argument("--seeds", type=int, default=60)
    args = parser.parse_args()
    workers = max((os.cpu_count() or 2) - 4, 1)

    quarters, data = uk_history()
    behaviour = {name: getattr(UKEconomyConfig(), name) for name in SEARCH}
    for label, (start, end) in {"fitted": FITTED, "held out": HELD_OUT}.items():
        period = select(quarters, data, start, end)
        observed, allowed = measure(period), tolerance(period)
        base = build_uk_economy(period)
        if args.fit and label == "fitted":
            best, history = fit_behaviour(base, observed, allowed, workers=workers)
            behaviour = {name: getattr(best, name) for name in SEARCH}
            print("distance by round:", np.round(history, 2))
            print({name: float(f"{value:.3g}") for name, value in behaviour.items()})
        facts = simulated_facts(replace(base, **behaviour), range(16))
        print(f"\n{start} to {end} ({label})\n")
        print("| Fact | UK | Model | Close |\n|---|---:|---:|:---:|")
        close = 0
        for name, (description, _) in FACTS.items():
            model = float(np.nanmean(facts[name]))
            fits = abs(model - observed[name]) <= 2 * allowed[name]
            close += fits
            print(
                f"| {description} | {observed[name]:.4f} | {model:.4f} "
                f"| {'yes' if fits else 'no'} |"
            )
        score = distance(facts, observed, allowed)
        print(f"\n{close} of {len(FACTS)} close; distance {score:.2f}")

    usual = partial(simulate, replace(UKEconomyConfig(), **behaviour), 20)
    years = (1, 2, 3, 5)
    print("\n| Policy | Series |" + "".join(f" Year {y} |" for y in years))
    print("|---|---|" + "---:|" * len(years))
    with ProcessPoolExecutor(workers) as pool:
        for name, rules in POLICIES.items():
            effect = policy_effect(usual, seeds=range(args.seeds), pool=pool, **rules)
            for label, series, change in SERIES:
                quarters = change(effect, series)
                cells = [quarters.over(4 * year - 4, 4 * year) for year in years]
                values = "".join(f" {c.mean:+.2f} ± {2 * c.error:.2f} |" for c in cells)
                print(f"| {name} | {label} |{values}")


if __name__ == "__main__":
    main()
