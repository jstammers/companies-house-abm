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
from dataclasses import replace

import numpy as np

from companies_house_abm.abm.policy import Policy
from companies_house_abm.abm.uk_economy import UKEconomyConfig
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
from companies_house_abm.reporting.stylised_facts import FACTS, measure, tolerance

FITTED = ("1997Q1", "2012Q4")
HELD_OUT = ("2013Q1", "2026Q3")

POLICIES = [
    Policy("Policy rate up 1 point, one quarter", periods=1, add={"rate_shock": 0.01}),
    Policy(
        "Government purchases up 1% of GDP, one year",
        periods=4,
        add={"government_share": 0.01},
    ),
    Policy(
        "Government purchases up 1% of GDP, for good", add={"government_share": 0.01}
    ),
    Policy("Transfers up 1% of GDP, for good", add={"extra_transfers": 0.01}),
    Policy("Tax on spending down 2 points", add={"product_tax": -0.02}),
    Policy("Income tax up 2 points", add={"income_tax": 0.02}),
    Policy(
        "Import prices up 20%, two years", periods=8, set={"import_price_rise": 0.20}
    ),
    Policy("Bank capital requirement up 4 points", add={"capital_requirement": 0.04}),
]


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

    config = replace(UKEconomyConfig(), **behaviour)
    years = (1, 2, 3, 5)
    print("\n| Policy | Series |" + "".join(f" Year {y} |" for y in years))
    print("|---|---|" + "---:|" * len(years))
    for policy in POLICIES:
        result = policy_effect(
            config, [policy], seeds=range(args.seeds), quarters=20, workers=workers
        )
        for series in ("gdp_real", "cpi", "unemployment"):
            cells = (result.year(series, year) for year in years)
            values = "".join(f" {e:+.2f} ± {2 * se:.2f} |" for e, se in cells)
            print(f"| {policy.name} | {series} |{values}")


if __name__ == "__main__":
    main()
