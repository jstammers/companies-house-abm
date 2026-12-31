import marimo

__generated_with = "0.26.1"
app = marimo.App(width="medium", app_title="Economy simulator")

with app.setup:
    import os
    from collections.abc import Callable, Mapping
    from concurrent.futures import ProcessPoolExecutor
    from dataclasses import dataclass, fields, is_dataclass, replace
    from functools import partial
    from typing import Any

    import marimo as mo
    import matplotlib.pyplot as plt
    import numpy as np

    from companies_house_abm.abm import load_config, model, sector_model, uk_economy
    from companies_house_abm.abm.rules import (
        FlatTax,
        HeldRate,
        IncomeLimit,
        LoanLimit,
        Strictest,
    )
    from companies_house_abm.abm.timeline import Timeline
    from companies_house_abm.reporting import Comparison, Estimate, Runs, run_seeds

    MUTED, GRID, GREY, BLUE = "#666666", "#e6e6e6", "#8a8a8a", "#257de0"
    plt.rcParams.update(
        {
            "figure.dpi": 130,
            "font.size": 8,
            "axes.edgecolor": GRID,
            "axes.titlesize": 9,
            "axes.titlelocation": "left",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.axisbelow": True,
            "axes.grid": True,
            "grid.color": GRID,
            "grid.linewidth": 0.6,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
            "legend.frameon": False,
        }
    )


@app.cell
def _():
    mo.md("""
    # Economy simulator

    Change a policy or a setting, and see what it does to the economy. Each version runs
    many times with the same random events, so that what remains is the effect of the change.
    """)
    return


@app.class_definition
@dataclass(frozen=True)
class Lever:
    """A rule that one number can describe.

    Attributes:
        label: What the number means.
        step: A typical change, to start from.
        read: Returns the number for a rule.
        write: Returns the rule for a number, given the usual rule.
        usually: What to say about the usual rule, if its number says too little.
    """

    label: str
    step: float
    read: Callable[[Any], float]
    write: Callable[[Any, float], Any]
    usually: str = ""


@app.function
def income_limit(limit: LoanLimit) -> float:
    """Return the multiple of income in a limit on loans."""
    limits = limit.limits if isinstance(limit, Strictest) else (limit,)
    return next(each.times for each in limits if isinstance(each, IncomeLimit))


@app.function
def with_income_limit(limit: LoanLimit, times: float) -> LoanLimit:
    """Return *limit* with another multiple of income. Any stress test stays."""
    limits = limit.limits if isinstance(limit, Strictest) else (limit,)
    others = (each for each in limits if not isinstance(each, IncomeLimit))
    return Strictest((IncomeLimit(times), *others))


@app.cell
def _():
    def tax(label: str, step: float) -> Lever:
        return Lever(
            f"{label}, %",
            step,
            read=lambda usual: 100 * usual.rate,
            write=lambda _, percent: FlatTax(percent / 100),
        )

    def share(label: str, step: float) -> Lever:
        return Lever(
            label,
            step,
            read=lambda usual: 100 * usual,
            write=lambda _, percent: percent / 100,
        )

    # By the names that the models use. Each model offers those that it has.
    LEVERS = {
        "income_tax": tax("Income tax", 2),
        "profits_tax": tax("Tax on profits", 5),
        "sales_tax": share("Tax on household spending, %", -2),
        "stamp_duty": tax("Stamp duty", -3),
        "public_spending": share("Public spending, % of GDP", 1),
        "extra_transfers": share("Extra payments to households, % of GDP", 1),
        "benefit_rate": share("Unemployment benefit, % of the average wage", 10),
        "rate_rule": Lever(
            "Interest rate held at, %",
            step=1,
            read=lambda usual: 100 * (usual.neutral + usual.target),
            write=lambda _, percent: HeldRate(percent / 100),
            usually="set by the central bank",
        ),
        "capital_requirement": share("Capital of banks, % of their loans", 4),
        "loan_limit": Lever(
            "Largest mortgage, times income", -1, income_limit, with_income_limit
        ),
        "max_loan_to_value": share("Largest mortgage, % of the price", -10),
        "import_price_rise": share("Import prices, % above normal", 20),
        "pay_growth": share("Growth of all pay and rents, % a quarter", 1),
        "buyer_search": share("People looking for a home, % of those who could", 2),
    }
    return (LEVERS,)


@app.class_definition
@dataclass(frozen=True)
class Measure:
    """A line in the charts.

    Attributes:
        unit: What it is measured in.
        values: Returns it, given the results of a model.
        relative: Give changes as a percentage of the usual value.
    """

    unit: str
    values: Callable[[Mapping[str, np.ndarray]], np.ndarray]
    relative: bool = False

    @property
    def change_unit(self) -> str:
        """What a change is measured in."""
        if self.relative:
            return "%"
        return "points" if self.unit.startswith("%") else self.unit


@app.class_definition
@dataclass(frozen=True)
class Model:
    """An economy to choose.

    Attributes:
        about: What it is, and what to know before using its results.
        simulate: Runs it, given the settings, the quarters, a seed and the rules.
        start: Returns the economy with those settings, which knows its usual rules.
        settings: Its settings, or None if it reads its own.
        quarters: How long to run at first.
        measures: What to show.
        broken: Whether its results are of no use yet.
    """

    about: str
    simulate: Callable[..., Mapping[str, Any]]
    start: Callable[[Any], object]
    settings: Any
    quarters: int
    measures: Mapping[str, Measure]
    broken: bool = False


@app.cell
def _():
    def money(name: str, unit: str = "£", times: float = 1) -> Measure:
        return Measure(unit, lambda results: times * results[name], relative=True)

    def percent(name: str, unit: str = "%") -> Measure:
        return Measure(unit, lambda results: 100 * results[name])

    def of_gdp(name: str, quarters: int, sign: int = 1) -> Measure:
        """Compare an amount with the GDP of that many quarters."""
        return Measure(
            "% of GDP",
            lambda results: sign * 100 * results[name] / (quarters * results["gdp"]),
        )

    def number(name: str) -> Measure:
        return Measure("number", lambda results: results[name])

    TOY = {
        "GDP": money("gdp_real", "£ a quarter, constant prices", 1e6),
        "Unemployment": percent("unemployment"),
        "Inflation": percent("inflation", "% a year"),
        "Policy rate": percent("policy_rate"),
        "Average wage": money("wage", "£ a quarter"),
        "Household spending": money(
            "consumption_real", "£ a quarter, constant prices", 1e6
        ),
        "Investment": money("investment_real", "£ a quarter, constant prices", 1e6),
        "Government deficit": percent("deficit", "% of GDP"),
        "Government debt": percent("public_debt", "% of GDP"),
        "Mortgage debt": percent("mortgage_debt", "% of GDP"),
        "Business debt": percent("corporate_debt", "% of GDP"),
        "Firm failures": percent("failures", "% of firms"),
    }
    WHOLE = {
        "GDP": money("gdp", "£ a quarter"),
        "Unemployment": percent("unemployment_rate"),
        "Inflation": percent("inflation", "% a quarter"),
        "Policy rate": percent("policy_rate"),
        "Average wage": money("average_wage", "£ a quarter"),
        "House price": money("average_house_price"),
        "Homes sold": number("housing_transactions"),
        "Home owners": percent("homeownership_rate", "% of households"),
        # This model records income less spending
        "Government deficit": of_gdp("government_deficit", 1, sign=-1),
        "Government debt": of_gdp("government_debt", 4),
        "Business lending": of_gdp("total_lending", 4),
        "Firm failures": number("firm_bankruptcies"),
    }
    MODELS = {
        "Toy UK economy": Model(
            about="Small and fast. Its behaviour is fitted to UK data.",
            simulate=uk_economy.simulate,
            start=uk_economy.UKEconomy,
            settings=uk_economy.UKEconomyConfig(),
            quarters=24,
            measures=TOY,
        ),
        "Whole economy": Model(
            about=(
                "Has a housing market and firms taken from company accounts. Its banks "
                "hold so much capital that a rule about it changes nothing. Its policy "
                "rate falls to the floor within three years, unless you hold it."
            ),
            simulate=model.simulate,
            start=model.Simulation,
            settings=load_config(),
            quarters=40,
            measures=WHOLE,
        ),
        "One firm per sector": Model(
            about=(
                "**This model does not work yet.** Its output falls by more than 99% "
                "within five years, with or without a policy."
            ),
            simulate=sector_model.simulate,
            start=sector_model.create_sector_representative_simulation,
            settings=None,
            quarters=20,
            measures=WHOLE,
            broken=True,
        ),
    }
    return (MODELS,)


@app.function
def numbers(settings: Any, within: str = "") -> dict[str, float]:
    """Return each setting that is a number or a switch, by its path."""
    found = {}
    for field in fields(settings):
        path, value = within + field.name, getattr(settings, field.name)
        if is_dataclass(value):
            found |= numbers(value, f"{path}.")
        elif isinstance(value, int | float):
            found[path] = value
    return found


@app.function
def with_numbers(settings: Any, changed: Mapping[str, float]) -> Any:
    """Return *settings* with other values at some paths."""
    for path, value in changed.items():
        name, _, rest = path.partition(".")
        if rest:
            value = with_numbers(getattr(settings, name), {rest: value})
        settings = replace(settings, **{name: value})
    return settings


@app.function
def in_words(path: str) -> str:
    """Return the path of a setting as text: ``banks.count`` is "Banks: count"."""
    return path.replace(".", ": ").replace("_", " ").capitalize()


@app.function
def usual_rules(economy: object) -> dict[str, Any]:
    """Return the usual value of each rule that an economy has, by name."""
    held = vars(economy).items()
    return {name: rule.usual for name, rule in held if isinstance(rule, Timeline)}


@app.cell
def _(MODELS):
    chosen_model = mo.ui.dropdown(
        MODELS, value="Toy UK economy", label="**Model**", full_width=True
    )
    return (chosen_model,)


@app.cell
def _(chosen_model):
    economy = chosen_model.value
    return (economy,)


@app.cell
def _(LEVERS, economy):
    # The length and the seeds are chosen here, and the crash model has its own guide
    elsewhere = ("simulation.", "financial_market.")

    usual = usual_rules(economy.start(economy.settings))
    levers = {name: lever for name, lever in LEVERS.items() if name in usual}
    settings = {} if economy.settings is None else numbers(economy.settings)

    chosen_length = mo.ui.slider(
        8,
        80,
        4,
        economy.quarters,
        label="Length in quarters",
        show_value=True,
        full_width=True,
    )
    chosen_levers = mo.ui.multiselect(
        {lever.label: name for name, lever in levers.items()},
        value=[levers["income_tax"].label],
        label="**Policies to change**",
        full_width=True,
    )
    chosen_settings = mo.ui.multiselect(
        {in_words(path): path for path in settings if not path.startswith(elsewhere)},
        label="**Settings to change**",
        full_width=True,
    )
    return chosen_length, chosen_levers, chosen_settings, settings, usual


@app.cell
def _(LEVERS, chosen_length, chosen_levers, chosen_settings, settings, usual):
    def controls() -> tuple[str, dict[str, Any]]:
        """Return the layout of the form and what is in it."""
        lines, inputs = [], {}
        for name in chosen_levers.value:
            lever = LEVERS[name]
            number = round(lever.read(usual[name]), 6)
            inputs[f"{name}_to"] = mo.ui.number(
                value=round(number + lever.step, 6), full_width=True
            )
            inputs[f"{name}_when"] = mo.ui.range_slider(
                1, chosen_length.value, 1, label="In quarters", show_value=True
            )
            lines += [
                f"**{lever.label}** (usually {lever.usually or f'{number:g}'})",
                f"{{{name}_to}}",
                f"{{{name}_when}}",
            ]
        for position, path in enumerate(chosen_settings.value):
            value = settings[path]
            key = f"setting_{position}"
            if isinstance(value, bool):
                inputs[key] = mo.ui.switch(value)
            else:
                step = 1 if isinstance(value, int) else None
                inputs[key] = mo.ui.number(value=value, step=step, full_width=True)
            lines += [f"**{in_words(path)}** (usually {value:g})", f"{{{key}}}"]
        inputs["in_both"] = mo.ui.checkbox(
            label="Use these settings in both versions",
            disabled=not chosen_settings.value,
        )
        inputs["runs"] = mo.ui.slider(
            10, 100, 10, 30, label="Runs of each", show_value=True, full_width=True
        )
        if chosen_settings.value:
            lines.append("{in_both}")
        return "\n\n".join([*lines, "{runs}"]), inputs

    _layout, _inputs = controls()
    form = (
        mo.md(_layout)
        .batch(**_inputs)
        .form(
            submit_button_label="Run",
            show_clear_button=True,
            clear_button_label="Reset",
            bordered=False,
            validate=lambda values: (
                "Fill in every number." if None in values.values() else None
            ),
        )
    )
    return (form,)


@app.cell
def _(chosen_length, chosen_levers, chosen_model, chosen_settings, economy, form):
    mo.sidebar(
        [
            chosen_model,
            mo.callout(mo.md(economy.about), "danger")
            if economy.broken
            else mo.md(economy.about),
            chosen_length,
            chosen_levers,
            *([chosen_settings] if economy.settings is not None else []),
            form,
        ],
        width="23rem",
    )
    return


@app.cell
def _():
    # Processes start when they are needed and end with the notebook
    pool = ProcessPoolExecutor(max((os.cpu_count() or 2) - 4, 1))
    return (pool,)


@app.cell
def _(chosen_length, chosen_levers, chosen_settings, form, settings):
    # Before the first press of the button, what the form starts with
    _inputs = form.value or form.element.value

    quarters = chosen_length.value
    seeds = range(int(_inputs["runs"]))
    #: For each policy: the new number, and its first and last quarter
    policies = {
        name: (_inputs[f"{name}_to"], *_inputs[f"{name}_when"])
        for name in chosen_levers.value
    }
    #: The new settings of the usual version and of the changed one
    changed_settings = {
        path: type(settings[path])(_inputs[f"setting_{position}"])
        for position, path in enumerate(chosen_settings.value)
    }
    usual_settings = changed_settings if _inputs["in_both"] else {}
    return changed_settings, policies, quarters, seeds, usual_settings


@app.cell
def _(
    LEVERS,
    changed_settings,
    economy,
    policies,
    pool,
    quarters,
    seeds,
    usual_settings,
):
    def _version(new_settings, new_policies) -> Runs:
        """Run the model with some settings and policies, and measure it."""
        config = with_numbers(economy.settings, new_settings)
        usual = usual_rules(economy.start(config))
        rules = {
            name: Timeline(usual[name]).during(
                first - 1, last, LEVERS[name].write(usual[name], number)
            )
            for name, (number, first, last) in new_policies.items()
        }
        runs = run_seeds(
            partial(economy.simulate, config, quarters, **rules), seeds, pool
        )
        measured = {
            label: measure.values(runs.results)
            for label, measure in economy.measures.items()
        }
        return Runs(runs.seeds, measured)

    try:
        with mo.status.spinner("Running the simulations"):
            usual_runs = _version(usual_settings, {})
            effect = None
            if policies or changed_settings != usual_settings:
                effect = Comparison(usual_runs, _version(changed_settings, policies))
    except (ArithmeticError, RuntimeError, ValueError) as error:
        mo.stop(
            True,
            mo.callout(f"The model cannot run with these numbers: {error}", "danger"),
        )
    return effect, usual_runs


@app.function
def change(effect: Comparison, label: str, measure: Measure) -> Estimate:
    """Return the change in a measure, in its ``change_unit``."""
    with np.errstate(divide="ignore", invalid="ignore"):  # a usual value of zero
        return effect.percent(label) if measure.relative else effect.difference(label)


@app.function
def short(number: float, _=None) -> str:
    """Return a number in few digits: 0.25, 9065, 15.2k or 924bn."""
    for least, size, name in ((1e9, 1e9, "bn"), (1e6, 1e6, "m"), (1e4, 1e3, "k")):
        if abs(number) >= least:
            return f"{number / size:.4g}{name}"
    return f"{number:.4g}"


@app.function
def with_margin(estimate: Estimate, sign: str = "") -> str:
    """Return an average and its margin as text. The *sign* "+" marks a rise."""
    mean, margin = float(estimate.mean), 2 * float(estimate.error)
    if not np.isfinite(mean):
        return "n/a"
    if abs(mean) >= 1e4:
        return f"{short(mean)} ± {short(margin)}"
    return f"{mean:{sign}.2f} ± {margin:.2f}"


@app.function
def draw(lines, measures, unit, spans=(), zero=False):
    """Draw a small chart for each measure.

    Args:
        lines: For each version, its name, its colour and a function that returns the
            estimate for a measure.
        measures: The measures, by label.
        unit: Returns the unit to write above the chart of a measure.
        spans: The first and last quarter of each policy, to shade.
        zero: Whether to mark zero.
    """
    columns = 3
    rows = -(-len(measures) // columns)
    figure, axes = plt.subplots(
        rows, columns, figsize=(9.5, 1.9 * rows + 0.3), layout="constrained"
    )
    for ax, (label, measure) in zip(axes.flat, measures.items(), strict=False):
        for name, colour, estimate_of in lines:
            estimate = estimate_of(label, measure)
            mean, margin = estimate.mean, 2 * estimate.error
            quarter = np.arange(1, len(mean) + 1)
            ax.fill_between(
                quarter, mean - margin, mean + margin, color=colour, alpha=0.2, lw=0
            )
            ax.plot(quarter, mean, color=colour, lw=1.6, label=name)
        for first, last in spans:
            ax.axvspan(first, last, color=GRID, alpha=0.45, lw=0, zorder=0)
        if zero:
            ax.axhline(0, color=MUTED, lw=0.8)
        ax.set_title(label, pad=12)
        ax.text(0, 1.03, unit(measure), transform=ax.transAxes, color=MUTED, fontsize=7)
        ax.yaxis.set_major_formatter(short)
        ax.margins(x=0)
        # Do not blow up movements of less than 1%
        low, high = ax.get_ylim()
        spare = 0.01 * max(abs(low), abs(high)) - (high - low)
        if spare > 0:
            ax.set_ylim(low - spare / 2, high + spare / 2)
    for ax in axes.flat[len(measures) :]:
        ax.set_visible(False)
    for ax in axes[-1]:
        ax.set_xlabel("Quarter", color=MUTED)
    if len(lines) > 1:
        handles, names = axes.flat[0].get_legend_handles_labels()
        figure.legend(handles, names, loc="outside upper left", ncols=len(lines))
    plt.close(figure)
    return figure


@app.cell
def _():
    # In a cell of its own, so that new results do not replace it
    view = mo.ui.radio(
        ["Difference", "Both versions"], value="Difference", inline=True, label="Show"
    )
    return (view,)


@app.cell
def _(economy, effect, policies, quarters, usual_runs, view):
    def _levels():
        lines = [("Usual", GREY, lambda label, _: usual_runs[label])]
        if effect:
            lines.append(("Changed", BLUE, lambda label, _: effect.changed[label]))
        return draw(lines, economy.measures, lambda measure: measure.unit, _spans)

    def _differences():
        return draw(
            [("Change", BLUE, partial(change, effect))],
            economy.measures,
            lambda measure: measure.change_unit,
            _spans,
            zero=True,
        )

    # A policy that lasts for the whole run needs no shading
    _spans = [
        (first, last)
        for _, first, last in policies.values()
        if (first, last) != (1, quarters)
    ]
    if effect is None:
        figure = _levels()
        _above = [mo.md("## The economy")]
    else:
        figure = _differences() if view.value == "Difference" else _levels()
        _above = [mo.md("## What the change does"), view]
    mo.vstack([*_above, figure])
    return (figure,)


@app.cell
def _(economy, effect, quarters, usual_runs):
    def _by_year():
        """Return a row for each measure, with its average in some of the years."""
        years = [year for year in (1, 2, 3, 4, 5, 10, 15, 20) if 4 * year <= quarters]
        for label, measure in economy.measures.items():
            if effect is None:
                estimate, unit, sign = usual_runs[label], measure.unit, ""
            else:
                estimate = change(effect, label, measure)
                unit, sign = measure.change_unit, "+"
            row = {"": label, "Unit": unit}
            for year in years:
                average = estimate.over(4 * year - 4, 4 * year)
                row[f"Year {year}"] = with_margin(average, sign)
            yield row

    mo.vstack(
        [
            mo.md("## Average by year"),
            mo.ui.table(
                list(_by_year()),
                selection=None,
                pagination=False,
                show_data_types=False,
                show_column_summaries=False,
                show_search=False,
            ),
        ]
    )
    return


@app.cell
def _():
    mo.md("""
    ## How to read this

    - **The margin is twice the standard error** of the average over the runs. A change
      smaller than its margin may be chance. More runs make it narrower.
    - **It covers chance only.** It does not say whether the model is right.
    - **Usual** is the model with its own settings and rules. **Changed** has your policies
      and settings. To see what a policy does in an economy with other settings, use them in
      both versions.
    - **Shading** marks the quarters of a policy that does not last for the whole run.
    - Some settings of the whole economy are not used by the model yet. They change nothing.

    To run other models or to write a rule of your own, see `docs/running-models.md` and
    `docs/policies.md`.
    """)
    return


if __name__ == "__main__":
    app.run()
