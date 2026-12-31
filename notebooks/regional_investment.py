import marimo

__generated_with = "0.26.1"
app = marimo.App(width="medium")


@app.cell
def _():
    from pathlib import Path

    import arviz as az
    import geopandas as gpd
    import marimo as mo
    import matplotlib.pyplot as plt
    import numpy as np
    import polars as pl
    import pymc as pm
    from matplotlib.colors import LinearSegmentedColormap, Normalize, TwoSlopeNorm

    from uk_data.adapters import regional

    INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
    BLUE, ORANGE, AQUA, GREY = "#257de0", "#f47230", "#00b894", "#c4c4c4"
    WORSE_BETTER = LinearSegmentedColormap.from_list(
        "worse_better", ["#ec4647", "#efefef", "#257de0"]
    )
    LOW_HIGH = LinearSegmentedColormap.from_list("low_high", ["#e8f1fc", "#123f73"])
    plt.rcParams.update(
        {
            "figure.dpi": 130,
            "font.size": 9,
            "text.color": INK,
            "axes.labelcolor": MUTED,
            "axes.edgecolor": GRID,
            "axes.titlesize": 10,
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
    return (
        AQUA,
        BLUE,
        GREY,
        INK,
        LOW_HIGH,
        MUTED,
        Normalize,
        ORANGE,
        Path,
        TwoSlopeNorm,
        WORSE_BETTER,
        az,
        gpd,
        mo,
        np,
        pl,
        plt,
        pm,
        regional,
    )


@app.cell
def _(mo):
    mo.md("""
    # Did places that lost the most public spending fall behind?

    **The idea being tested.** Wealth gaps have widened and living standards have
    got worse because government and councils stopped investing in places.

    **How it is tested.** English councils cut services by very different amounts
    after 2010. If the idea is right, places with deeper cuts should have done
    worse afterwards, compared with similar places. The notebook starts with
    simple linear regressions, then fits a Bayesian hierarchical model.

    **What was fixed in advance.** The outcomes, periods, controls and the rule
    for judging the result were written down before any link was calculated.
    Anything added later is labelled.

    The first run downloads about 130 MB from ONS, the 2011 Census, the Treasury
    and the housing ministry into `data/regional`. After that, the notebook takes
    about five minutes.
    """)


@app.cell
def _(
    growth_gap,
    mo,
    people_verdicts,
    share_explained,
    verdicts,
    wealth_gap_shares,
):
    _by_outcome = {v["outcome"]: v for v in verdicts}
    _income, _health = (_by_outcome[f"{n} to 2019"] for n in ("Income", "Health"))
    _people = people_verdicts["Income to 2019"]
    _homes_and_pensions = (
        wealth_gap_shares["property"] + wealth_gap_shares["private pension"]
    )
    mo.md(
        f"""
    ## What it found

    * **Income: some support, but weak and small.** Areas with deeper council cuts had
      slower income growth. A cut 10 points deeper goes with about
      {_income["middle"]:.1f} points less growth from 2010 to 2019 (90% interval
      {_income["low"]:.1f} to {_income["high"]:.1f}). That accounts for only about
      {share_explained[1]:.0f}% of the {growth_gap:.1f}-point gap in growth between the
      richest and poorest fifths of areas, and knowing the cuts does not help to
      predict income growth in a region the model has not seen.
    * **Who lives there does not explain that link away.** Allowing for age,
      education, birthplace and how built-up an area is leaves it at about
      {_people["middle"]:.1f} points ({_people["low"]:.1f} to {_people["high"]:.1f}).
      Income also grew more in places with more graduates.
    * **Health: no support.** Healthy life expectancy did no worse where cuts were
      deeper. The 90% interval for a cut 10 points smaller runs from
      {_health["low"]:+.2f} to {_health["high"]:+.2f} years.
    * **Wealth: not testable with this data.** Inequality between households barely
      changed, but the gap between regions more than doubled. Property and pensions
      make up {_homes_and_pensions:.0f}% of that increase.
    * **What this cannot say.** It compares places with each other, so it cannot see
      harm that cuts did *everywhere*. It also does not test welfare or crime, so it
      does not show that investment matters more than they do.
    """
    )


@app.cell
def _(Path, pl, regional):
    DATA = Path(__file__).resolve().parent.parent / "data" / "regional"
    prices = regional.fetch_prices()
    council_areas = regional.fetch_council_areas(DATA)

    def in_2024_pounds(column):
        """Remove inflation, using the CPIH price index for each year."""
        index = pl.col("year").replace_strict(prices, return_dtype=pl.Float64)
        return pl.col(column) * prices[2024] / index

    def per_head(column):
        """Turn £ million into pounds per person in 2024 prices."""
        return in_2024_pounds(column) * 1e6 / pl.col("population")

    income_by_council = regional.fetch_income(DATA)
    income = (
        income_by_council.join(council_areas, on="code")
        .group_by("area", "region", "year")
        .agg(pl.col("income", "benefits", "population").sum())
        .with_columns(income=per_head("income"), benefits=per_head("benefits"))
    )
    services = (
        regional.fetch_council_spending(DATA)
        .join(income.select("area", "year", "population"), on=["area", "year"])
        .with_columns(per_head=per_head("spending"))
    )
    return (
        DATA,
        council_areas,
        in_2024_pounds,
        income,
        income_by_council,
        services,
    )


@app.cell
def _(DATA, council_areas, gpd, regional):
    _shapes = gpd.GeoDataFrame.from_features(
        regional.fetch_boundaries(DATA), crs=4326
    ).to_crs(27700)
    _shapes["area"] = _shapes["CTYUA24CD"].map(dict(council_areas.iter_rows()))
    shapes = _shapes.dropna(subset="area").dissolve("area").sort_index()
    return (shapes,)


@app.cell
def _(DATA, council_areas, income, pl, regional, services, shapes):
    def _wide(table, value, years, prefix):
        return (
            table.filter(pl.col("year").is_in(years))
            .pivot("year", index="area", values=value)
            .rename({str(y): f"{prefix}_{y}" for y in years})
        )

    population = regional.fetch_population(DATA)
    _ages = population.filter(pl.col("year") == 2011)
    _everyone = pl.sum_horizontal("under_16", "working_age", "over_64")
    _hectares = pl.DataFrame(
        {"area": shapes.index.to_list(), "hectares": shapes.area.to_numpy() / 1e4}
    )
    _by_age = (
        _ages.join(council_areas, on="code")
        .join(_hectares, on="area")
        .group_by("area")
        .agg(
            over_64=100 * pl.col("over_64").sum() / _everyone.sum(),
            under_16=100 * pl.col("under_16").sum() / _everyone.sum(),
            density=_everyone.sum() / pl.col("hectares").first(),
        )
        .with_columns(log_density=pl.col("density").log())
    )

    def _share(part, whole):
        return 100 * pl.col(part).sum() / pl.col(whole).sum()

    _census = (
        regional.fetch_census(DATA)
        .join(council_areas, on="code")
        .group_by("area")
        .agg(
            graduates=_share("graduates", "adults"),
            born_abroad=_share("born_abroad", "residents"),
            ethnic_minority=_share("ethnic_minority", "residents"),
        )
    )

    # Mean of men and women. Areas made of several councils are averaged by
    # population. Errors are combined as if independent.
    healthy_life = regional.fetch_healthy_life(DATA)
    _weight = pl.col("people") / pl.col("people").sum()
    _health = (
        healthy_life.filter(pl.col("kind") == "Local Areas")
        .join(council_areas, on="code")
        .join(_ages.select("code", people=_everyone), on="code", how="left")
        .with_columns(pl.col("people").fill_null(1), start=pl.col("period").str.head(4))
        .filter(pl.col("start").is_in(["2011", "2017", "2022"]))
        .group_by("area", "start")
        .agg(
            years=(pl.col("years") * _weight).sum(),
            error=((pl.col("error") * _weight) ** 2).sum().sqrt(),
        )
        .pivot("start", index="area", values=["years", "error"])
    )
    _total = services.group_by("area", "year").agg(pl.col("per_head").sum())

    def _change(prefix, start, end):
        return 100 * (pl.col(f"{prefix}_{end}") / pl.col(f"{prefix}_{start}") - 1)

    def _growth(start, end):
        return 100 * (pl.col(f"income_{end}") / pl.col(f"income_{start}")).log()

    def _error(end):
        return (pl.col(f"error_{end}") ** 2 + pl.col("error_2011") ** 2).sqrt()

    places = (
        income.select("area", "region")
        .unique()
        .join(_wide(income, "income", [1997, 2010, 2019, 2024], "income"), on="area")
        .join(_wide(income, "benefits", [2010, 2019], "benefits"), on="area")
        .join(
            _wide(income, "population", [1997, 2010, 2019, 2024], "people"), on="area"
        )
        .join(_wide(_total, "per_head", [2010, 2019, 2024], "spending"), on="area")
        .join(_by_age, on="area")
        .join(_census, on="area")
        .join(_health, on="area")
        .with_columns(
            spending_to_2019=_change("spending", 2010, 2019),
            spending_to_2024=_change("spending", 2010, 2024),
            income_to_2019=_growth(2010, 2019),
            income_to_2024=_growth(2010, 2024),
            income_before=_growth(1997, 2010),
            health_to_2019=pl.col("years_2017") - pl.col("years_2011"),
            health_to_2024=pl.col("years_2022") - pl.col("years_2011"),
            health_to_2019_error=_error(2017),
            health_to_2024_error=_error(2022),
            people_to_2019=_change("people", 2010, 2019),
            people_to_2024=_change("people", 2010, 2024),
            benefits_to_2019=100
            * (pl.col("benefits_2019") - pl.col("benefits_2010"))
            / pl.col("income_2010"),
            log_income_2010=pl.col("income_2010").log(),
            log_income_1997=pl.col("income_1997").log(),
            london=(pl.col("region") == "London").cast(pl.Float64),
        )
        .with_columns(fifth=pl.col("income_2010").rank("ordinal") * 5 // (pl.len() + 1))
        .sort("area")
    )
    assert places.height == 148
    assert sum(places.null_count().row(0)) == 0
    assert shapes.index.to_list() == places["area"].to_list()
    return healthy_life, places, population


@app.cell
def _(DATA, pl, regional):
    wealth, wealth_parts, inequality = regional.fetch_wealth(DATA)
    # ONS changed how it values pensions for 2020 to 2022, so stop before that.
    comparable = wealth["period"].unique(maintain_order=True).to_list()[:-1]
    median_wealth = (
        wealth.filter(pl.col("measure") == "p50", pl.col("period").is_in(comparable))
        .pivot("period", index="region", values="wealth")
        .filter(~pl.col("region").str.contains("England Region|Great Britain"))
    )
    gini = inequality.filter(
        pl.col("kind") == "Total Wealth", pl.col("period").is_in(comparable)
    )["gini"].to_list()
    return comparable, gini, median_wealth, wealth_parts


@app.cell
def _(comparable, gini, healthy_life, median_wealth, mo, pl, places):
    def _gap(period):
        by_region = dict(median_wealth.select("region", period).iter_rows())
        return by_region["South East"] - by_region["North East"]

    _england = healthy_life.filter(pl.col("name") == "England").pivot(
        "period", index="sex", values="years"
    )
    _was = _england["2011 to 2013"].mean()
    _now = _england["2022 to 2024"].mean()
    _before = places["income_before"].mean() / 13
    _since = places["income_to_2024"].mean() / 14
    mo.md(
        f"""
        ## 1. Has it actually got worse?

        Partly. The answer depends on which measure you use.

        | Measure | Then | Latest comparable | Worse? |
        |---|---|---|---|
        | Wealth inequality across Great Britain (Gini, 0 to 1) | {gini[0]:.2f} (2006-08) | {gini[-1]:.2f} (2018-20) | Barely changed |
        | Gap in typical household wealth, South East minus North East | £{_gap(comparable[0]):,.0f} | £{_gap(comparable[-1]):,.0f} | **More than doubled** |
        | Growth in real income per person, average area | {_before:.1f}% a year (1997-2010) | {_since:.1f}% a year (2010-24) | **Slowed by about half** |
        | Healthy life expectancy at birth, England | {_was:.1f} years (2011-13) | {_now:.1f} years (2022-24) | **Fell**, almost all since 2018-20 |

        Overall wealth inequality was already very high and has hardly moved. What
        grew is the gap *between regions*, so that is the part worth explaining.
        """
    )


@app.cell
def _(
    BLUE,
    GREY,
    INK,
    MUTED,
    ORANGE,
    comparable,
    income,
    median_wealth,
    pl,
    places,
    plt,
):
    _fig, (_left, _right) = plt.subplots(1, 2, figsize=(9.5, 3.7))
    _colours = {"South East": BLUE, "North East": ORANGE}
    _years = [2007, 2009, 2011, 2013, 2015, 2017, 2019]
    for _name, *_values in median_wealth.select("region", *comparable).iter_rows():
        _shown = _name in _colours
        _left.plot(
            _years,
            [v / 1000 for v in _values],
            color=_colours.get(_name, GREY),
            lw=2 if _shown else 1,
            zorder=3 if _shown else 2,
        )
        if _shown or _name == "London":
            _left.text(
                2019.3, _values[-1] / 1000, _name, va="center", color=INK, fontsize=8
            )
    _left.set(
        title="Typical household wealth, £ thousand\n(2020-22 prices; grey: other regions)",
        ylim=(0, None),
        xlim=(2006.5, 2022.5),
        xticks=[2007, 2011, 2015, 2019],
    )

    _fifths = (
        income.join(places.select("area", "fifth"), on="area")
        .group_by("fifth", "year")
        .agg(
            (pl.col("income") * pl.col("population")).sum() / pl.col("population").sum()
        )
        .sort("year")
    )
    for _fifth, _colour, _label in [
        (4, BLUE, "Richest fifth\nof areas"),
        (2, GREY, "Middle fifth"),
        (0, ORANGE, "Poorest fifth"),
    ]:
        _line = _fifths.filter(pl.col("fifth") == _fifth)
        _right.plot(_line["year"], _line["income"] / 1000, color=_colour, lw=2)
        _right.text(2024.5, _line["income"][-1] / 1000, _label, va="center", fontsize=8)
    _right.axvline(2010, color=MUTED, lw=0.8, ls=":")
    _right.text(2010.2, 2, "cuts begin", color=MUTED, fontsize=8)
    _right.set(
        title="Income per person after tax, £ thousand\n(2024 prices; fifths set by income in 2010)",
        ylim=(0, None),
        xlim=(1996, 2032),
        xticks=[1997, 2010, 2024],
    )
    _fig.tight_layout()
    _fig


@app.cell
def _(
    LOW_HIGH,
    MUTED,
    Normalize,
    TwoSlopeNorm,
    WORSE_BETTER,
    np,
    places,
    shapes,
):
    def draw_map(ax, values, title, unit, centre=None, judged=True):
        """Colour each area by its value, with London enlarged in a corner.

        Red to blue means worse to better. If the value is not something to be
        *judged*, such as age, pale to dark means low to high.
        """
        values = np.asarray(values)
        if judged:
            centre = values.mean() if centre is None else centre
            spread = np.quantile(np.abs(values - centre), 0.95)
            norm = TwoSlopeNorm(centre, centre - spread, centre + spread)
        else:
            norm = Normalize(*np.quantile(values, [0.02, 0.98]))
        style = {
            "column": values,
            "cmap": WORSE_BETTER if judged else LOW_HIGH,
            "norm": norm,
            "edgecolor": "white",
            "linewidth": 0.2,
        }
        shapes.plot(ax=ax, **style)
        # Over the Irish Sea, clear of the coast.
        inset = ax.inset_axes((-0.06, 0.44, 0.42, 0.3))
        shapes.plot(ax=inset, **style)
        west, south, east, north = shapes[
            (places["region"] == "London").to_numpy()
        ].total_bounds
        inset.set(xlim=(west, east), ylim=(south, north))
        inset.set_title("London", fontsize=7, color=MUTED, loc="center", pad=2)
        for axis in (ax, inset):
            axis.set(xticks=[], yticks=[], xlabel="", ylabel="")
            axis.grid(False)
            axis.spines[:].set_visible(False)
        ax.set_title(title)
        bar = ax.figure.colorbar(
            ax.collections[0], ax=ax, orientation="horizontal", shrink=0.7, pad=0.02
        )
        bar.set_label(unit, fontsize=8)
        bar.outline.set_visible(False)

    return (draw_map,)


@app.cell
def _(draw_map, mo, places, plt):
    _fig, _axes = plt.subplots(1, 3, figsize=(11, 5.2), layout="constrained")
    draw_map(
        _axes[0],
        places["spending_to_2019"],
        "Council spending per person\n2010-11 to 2019-20",
        "% change",
    )
    draw_map(
        _axes[1],
        places["income_to_2019"],
        "Income per person\n2010 to 2019",
        "% growth",
    )
    draw_map(
        _axes[2],
        places["health_to_2019"],
        "Healthy life expectancy\n2011-13 to 2017-19",
        "change in years",
    )
    mo.vstack(
        [
            mo.md(
                """
                ## 2. Where it happened

                Grey is the England average, red is worse than average and blue is
                better. If cuts explained everything, the red areas would match from
                map to map. They do not. London had deep cuts *and* the fastest
                income growth.
                """
            ),
            _fig,
        ]
    )


@app.cell
def _(mo, pl, places):
    def _mean(column, name, digits=0):
        return pl.col(column).mean().round(digits).cast(pl.Int64).alias(name)

    _table = (
        places.group_by("region")
        .agg(
            pl.len().alias("Areas"),
            _mean("under_16", "Under 16, %"),
            _mean("over_64", "Aged 65+, %"),
            _mean("graduates", "Graduates, %"),
            _mean("born_abroad", "Born abroad, %"),
            _mean("ethnic_minority", "Ethnic minority, %"),
            _mean("density", "People per hectare"),
            _mean("people_to_2024", "Population growth 2010-24, %"),
            _mean("income_2010", "Income 2010, £"),
            _mean("income_to_2024", "Income growth 2010-24, %"),
            _mean("spending_to_2019", "Council spending 2010-19, %"),
        )
        .sort("Council spending 2010-19, %")
        .rename({"region": "Region"})
    )
    _rows = [_table.columns, ["---"] * _table.width, *_table.iter_rows()]
    _markdown = "\n".join(f"| {' | '.join(map(str, row))} |" for row in _rows)
    _overlap = places.select(pl.corr("born_abroad", "ethnic_minority")).item()
    mo.md(
        "### Who lives where\n\n"
        "Places differ in who lives there, and that affects income, health and the "
        "demand for services. These are averages across the areas in each region. Age, "
        "education, birthplace and ethnic group are from 2011, when the cuts began, so "
        "the cuts cannot have changed them.\n\n"
        + _markdown
        + "\n\n*Graduates* are people aged 16 and over with a degree or similar. "
        "*Ethnic minority* means every group except White British. It overlaps so much "
        f"with being born abroad (correlation {_overlap:.2f}) that the models use only "
        "one of the two."
    )


@app.cell
def _(draw_map, places, plt):
    _fig, _axes = plt.subplots(1, 3, figsize=(11, 5.2), layout="constrained")
    for _ax, _column, _title in [
        (_axes[0], "over_64", "Aged 65 and over, 2011"),
        (_axes[1], "graduates", "Graduates, 2011"),
        (_axes[2], "born_abroad", "Born outside the UK, 2011"),
    ]:
        draw_map(_ax, places[_column], _title, "% of people", judged=False)
    _fig


@app.cell
def _(DATA, council_areas, pl, places, population, regional):
    _everyone = pl.sum_horizontal("under_16", "working_age", "over_64")
    _people = population.join(council_areas, on="code").join(
        places.select("area", "fifth", "region"), on="area"
    )
    ageing = (
        _people.group_by("fifth", "year")
        .agg(older=100 * pl.col("over_64").sum() / _everyone.sum())
        .sort("year")
    )
    _start = (
        _people.filter(pl.col("year") == 2011)
        .group_by("region")
        .agg(start=_everyone.sum())
    )
    movement = (
        regional.fetch_population_change(DATA)
        .filter(pl.col("year").is_between(2012, 2024))
        .join(council_areas, on="code")
        .join(places.select("area", "region"), on="area")
        .group_by("region")
        .agg(pl.col("natural", "within_uk", "abroad").sum())
        .join(_start, on="region")
        .with_columns(pl.col("natural", "within_uk", "abroad") * 100 / pl.col("start"))
        .sort("within_uk")
    )
    return ageing, movement


@app.cell
def _(AQUA, BLUE, GREY, INK, ORANGE, ageing, mo, movement, np, pl, plt):
    _fig, (_left, _right) = plt.subplots(
        1, 2, figsize=(10, 3.9), width_ratios=(1, 1.25)
    )
    for _fifth, _colour, _label, _align in [
        (4, BLUE, "Richest fifth", "bottom"),
        (2, GREY, "Middle fifth", "center"),
        (0, ORANGE, "Poorest fifth", "top"),
    ]:
        _line = ageing.filter(pl.col("fifth") == _fifth)
        _left.plot(_line["year"], _line["older"], color=_colour, lw=2)
        _left.text(2025.3, _line["older"][-1], _label, va=_align, fontsize=8)
    _left.set(
        title="People aged 65 and over, %\n(fifths set by income in 2010)",
        ylim=(0, None),
        xlim=(2010.5, 2030),
        xticks=[2011, 2015, 2020, 2025],
    )

    _y = np.arange(movement.height)
    _above, _below = np.zeros(movement.height), np.zeros(movement.height)
    for _cause, _colour, _label in [
        ("natural", BLUE, "Births minus deaths"),
        ("within_uk", ORANGE, "Moves within the UK"),
        ("abroad", AQUA, "Moves from abroad"),
    ]:
        _values = movement[_cause].to_numpy()
        _right.barh(
            _y,
            _values,
            left=np.where(_values > 0, _above, _below),
            height=0.62,
            color=_colour,
            edgecolor="white",
            linewidth=1,
            label=_label,
        )
        _above += np.maximum(_values, 0)
        _below += np.minimum(_values, 0)
    _right.axvline(0, color=INK, lw=0.8)
    _right.set(yticks=_y, yticklabels=movement["region"])
    _right.set_title(
        "Why population changed, 2011 to 2024,\n% of people in 2011", pad=22
    )
    _right.grid(axis="y", visible=False)
    _right.legend(
        loc="lower left", bbox_to_anchor=(-0.02, 0.99), ncols=3, fontsize=8, borderpad=0
    )
    _fig.tight_layout()
    mo.vstack([mo.md("### How that has changed"), _fig])


@app.cell
def _(DATA, in_2024_pounds, income_by_council, pl, regional):
    _groups = {
        "Health": "Health",
        "Education": "Education",
        "Transport": "Transport",
        "Enterprise And Economic Development": "Industry and science",
        "Science And Technology": "Industry and science",
    }
    _people = income_by_council.group_by("region", "year").agg(
        pl.col("population").sum()
    )
    # Population for 2025 is not in the income file, so the last year is dropped.
    capital = (
        regional.fetch_public_spending(DATA)
        .filter(pl.col("kind") == "capital")
        .with_columns(pl.col("function").replace_strict(_groups, default="Other"))
        .group_by("region", "year", "function")
        .agg(pl.col("spending").sum())
        .join(_people, on=["region", "year"])
        .with_columns(
            pounds=in_2024_pounds("spending") * 1e6,
            english=~pl.col("region").is_in(["Wales", "Scotland", "Northern Ireland"]),
        )
    )
    return (capital,)


@app.cell
def _(BLUE, GREY, INK, MUTED, ORANGE, capital, mo, np, pl, plt, services):
    _fig, (_left, _right) = plt.subplots(
        1, 2, figsize=(10, 3.9), width_ratios=(1, 1.15)
    )
    _by_service = (
        services.with_columns(real=pl.col("per_head") * pl.col("population"))
        .group_by("service", "year")
        .agg(pl.col("real", "population").sum())
        .with_columns(real=pl.col("real") / pl.col("population"))
        .filter(pl.col("service") != "other")
        .pivot("year", index="service", values="real")
        .with_columns(change=100 * (pl.col("2019") / pl.col("2010") - 1))
        .sort("change", descending=True)
    )
    _y = np.arange(_by_service.height)
    _left.barh(_y, _by_service["change"], height=0.6, color=ORANGE)
    for _i, (_value, _service) in enumerate(
        _by_service.select("change", "service").iter_rows()
    ):
        _left.text(
            _value + (1 if _value > 0 else -1),
            _i,
            f"{_value:+.0f}%" if abs(_value) >= 0.5 else "0%",
            va="center",
            ha="left" if _value > 0 else "right",
            fontsize=8,
        )
    _left.set(
        yticks=_y,
        yticklabels=[s.capitalize() for s in _by_service["service"]],
        title="Council spending per person by service,\n2010-11 to 2019-20, after inflation",
        xlim=(-75, 12),
    )
    _left.grid(axis="y", visible=False)
    _left.axvline(0, color=MUTED, lw=0.8)

    _england = (
        capital.filter("english")
        .group_by("year", "function")
        .agg(pl.col("pounds", "population").sum())
        .with_columns(per_head=pl.col("pounds") / pl.col("population"))
        .sort("year")
    )
    for _name, _colour in [
        ("Transport", BLUE),
        ("Education", ORANGE),
        ("Health", INK),
        ("Industry and science", GREY),
    ]:
        _line = _england.filter(pl.col("function") == _name)
        _old = _line.filter(pl.col("year") <= 2012)
        _new = _line.filter(pl.col("year") >= 2013)
        _right.plot(_old["year"], _old["per_head"], color=_colour, lw=2)
        _right.plot(_new["year"], _new["per_head"], color=_colour, lw=2)
        _right.text(2024.4, _new["per_head"][-1], _name, va="center", fontsize=8)
    _right.axvline(2012.5, color=MUTED, lw=0.8, ls=":")
    _right.text(2012.7, 8, "accounting rules changed", color=MUTED, fontsize=7.5)
    _right.set(
        title="Public investment per person in England,\n£ a year, 2024 prices",
        ylim=(0, None),
        xlim=(2008.5, 2030.5),
        xticks=[2009, 2013, 2019, 2024],
    )
    _fig.tight_layout()
    mo.vstack(
        [
            mo.md(
                """
                ## 3. What was cut

                Councils protected social care, which they must provide by law, and cut
                nearly everything else hard. National figures are more mixed. Investment in
                education has fallen since 2010, while transport has grown since 2013 and
                health since 2016. The jumps in 2020 are the first year of the pandemic.
                The right-hand chart covers all public bodies in England.
                """
            ),
            _fig,
        ]
    )


@app.cell
def _(capital, comparable, median_wealth, mo, pl, wealth_parts):
    _gain = median_wealth.select(
        "region", gain=pl.col(comparable[-1]) - pl.col(comparable[0])
    )

    def _rank_link(spending, regions):
        """Rank correlation of wealth gained with investment, 2013-14 to 2019-20."""
        invested = (
            spending.filter(pl.col("year").is_between(2013, 2019))
            .group_by("region")
            .agg((pl.col("pounds") / pl.col("population")).sum())
        )
        table = regions.join(invested, on="region")
        return table.select(pl.corr("gain", "pounds", method="spearman")).item()

    _four = capital.filter(pl.col("function") != "Other")
    _outside = _gain.filter(pl.col("region") != "London")
    _ends = [comparable[0], comparable[-1]]
    _wide = wealth_parts.filter(pl.col("period").is_in(_ends)).pivot(
        "period", index=["part", "region"], values="wealth"
    )

    def _gap(part):
        rows = _wide.filter(pl.col("part") == part).select("region", *_ends)
        by_region = {name: values for name, *values in rows.iter_rows()}
        pairs = zip(by_region["South East"], by_region["North East"], strict=True)
        return [south - north for south, north in pairs]

    _was, _now = _gap("total")
    wealth_gap_shares = {
        part: 100 * (_gap(part)[1] - _gap(part)[0]) / (_now - _was)
        for part in ("property", "private pension", "financial", "physical")
    }
    _names = {
        "property": "Property, after mortgages",
        "private pension": "Private pensions",
        "financial": "Savings and investments",
        "physical": "Possessions",
    }
    _rows = "\n".join(
        f"| {_names[part]} | £{_gap(part)[0]:,.0f} | £{_gap(part)[1]:,.0f} | {share:.0f}% |"
        for part, share in wealth_gap_shares.items()
    )
    mo.md(
        "### What widened the wealth gap?\n\n"
        "Added after the plan. ONS publishes wealth for regions only, so there are 11 "
        "places to compare. That is enough to describe the gap, but not to test a "
        "cause.\n\n"
        "| Average wealth per household, South East minus North East | 2006-08 "
        "| 2018-20 | Share of the increase |\n|---|---|---|---|\n"
        + _rows
        + f"\n| **Total** | £{_was:,.0f} | £{_now:,.0f} | 100% |\n\n"
        "These are averages, so they are higher than the typical (median) household in "
        "section 1. Most of the increase is property and pensions, which councils do "
        "not control directly.\n\nRegions with more public investment did tend to gain "
        "more wealth, but how closely depends on what is counted. For health, "
        "education, transport and industry the rank correlation is "
        f"{_rank_link(_four, _gain):.2f} ({_rank_link(_four, _outside):.2f} without "
        f"London). For all public investment it is {_rank_link(capital, _gain):.2f} "
        f"({_rank_link(capital, _outside):.2f}). A perfect match would be 1. Investment "
        "may also follow wealth instead of causing it."
    )
    return (wealth_gap_shares,)


@app.cell
def _(mo):
    mo.md(r"""
    ## 4. Simple linear regressions

    For each of the 148 areas in England:

    $$
    \text{outcome}_i = \alpha + \beta\,\text{spending change}_i
      + \gamma_1 \log(\text{income}_{2010})_i + \gamma_2\,\text{aged 65+}_i
      + \gamma_3\,\text{London}_i + \varepsilon_i
    $$

    * **Spending change** is the % change in council service spending per person
      after inflation. It leaves out schools, public health, police and fire,
      because responsibility for those moved or lies elsewhere.
    * **Outcomes** are growth in income per person after tax, and the change in
      healthy life expectancy.
    * **β above zero supports the idea**: smaller cuts go with better outcomes.
    * Uncertainty uses HC3 standard errors, which stay valid when some areas vary
      more than others.
    """)


@app.cell
def _(np, pl, places):
    CONTROLS = ["log_income_2010", "over_64", "london"]
    DEMOGRAPHICS = {
        "under_16": "Under 16",
        "graduates": "Graduates",
        "born_abroad": "Born abroad",
        "log_density": "People per hectare (log)",
    }

    def ols(outcome, spending, controls, table=places):
        """Return the spending slope, its standard error and the R-squared."""
        y = table[outcome].to_numpy()
        names = [spending, *controls]
        x = np.column_stack([np.ones(len(y)), table.select(names).to_numpy()])
        inverse = np.linalg.inv(x.T @ x)
        left = y - x @ inverse @ x.T @ y
        leverage = np.einsum("ij,jk,ik->i", x, inverse, x)
        meat = (x.T * (left / (1 - leverage)) ** 2) @ x
        error = np.sqrt((inverse @ meat @ inverse)[1, 1])
        return (inverse @ x.T @ y)[1], error, 1 - left.var() / y.var()

    _outside = places.filter(pl.col("london") == 0)
    # Bridge tolls and a one-off entry make these two councils' figures negative.
    _no_oddities = places.filter(~pl.col("area").is_in(["E0601", "E4202"]))

    def _checks(outcome):
        to_2019, to_2024 = f"{outcome}_to_2019", f"{outcome}_to_2024"
        cut, long_cut = "spending_to_2019", "spending_to_2024"
        return [
            ("Planned: to 2019", *ols(to_2019, cut, CONTROLS)),
            ("Planned: to 2024", *ols(to_2024, long_cut, CONTROLS)),
            (
                "Planned: allowing for benefits and pensions",
                *ols(to_2019, cut, [*CONTROLS, "benefits_to_2019"]),
            ),
            (
                "Added: allowing for population growth",
                *ols(to_2019, cut, [*CONTROLS, "people_to_2019"]),
            ),
            (
                "Added: allowing for demographics",
                *ols(to_2019, cut, [*CONTROLS, *DEMOGRAPHICS]),
            ),
            (
                "Added: outside London",
                *ols(to_2019, cut, CONTROLS[:2], _outside),
            ),
            (
                "Added: without Halton and Bury",
                *ols(to_2019, cut, CONTROLS, _no_oddities),
            ),
        ]

    linear = {"income": _checks("income"), "health": _checks("health")}
    linear["income"].append(
        (
            "Planned: income growth BEFORE the cuts",
            *ols(
                "income_before",
                "spending_to_2019",
                ["log_income_1997", "over_64", "london"],
            ),
        )
    )
    return DEMOGRAPHICS, linear


@app.cell
def _(BLUE, INK, MUTED, linear, mo, plt):
    _fig, _axes = plt.subplots(
        2, 1, figsize=(8.2, 5.4), height_ratios=(8, 7), layout="constrained"
    )
    for _ax, (_name, _unit) in zip(
        _axes,
        {
            "income": "Income: extra growth, percentage points",
            "health": "Healthy life expectancy: extra years",
        }.items(),
        strict=True,
    ):
        _rows = linear[_name][::-1]
        for _i, (_label, _slope, _error, _) in enumerate(_rows):
            _ax.plot(
                [10 * (_slope - 1.96 * _error), 10 * (_slope + 1.96 * _error)],
                [_i, _i],
                color=MUTED if "BEFORE" in _label else BLUE,
                lw=2,
            )
            _ax.plot(
                10 * _slope, _i, "o", ms=7, color=MUTED if "BEFORE" in _label else BLUE
            )
        _ax.axvline(0, color=INK, lw=0.8)
        _ax.set(yticks=range(len(_rows)), yticklabels=[r[0] for r in _rows])
        _ax.set_title(f"{_unit} for a cut 10 points smaller (95% interval)")
        _ax.grid(axis="y", visible=False)
    _slope, _error, _fit = linear["income"][0][1:]
    mo.vstack(
        [
            mo.md(
                f"""
                ### Results

                **Income** leans the way the idea predicts. A cut 10 points smaller
                goes with {10 * _slope:.1f} points more income growth by 2019, though
                the planned 2019 test narrowly includes zero. The grey row is a check
                on the period before the cuts. It shows no link, so these places were
                not already on different paths.

                **Health** does not. Up to 2019 the link points the *wrong way*, and by
                2022-24 there is no clear link.
                """
            ),
            _fig,
        ]
    )


@app.cell
def _(mo):
    mo.md(r"""
    ## 5. Bayesian hierarchical model

    The regressions treat London, the North East and everywhere else as if one
    slope fits all, and ignore the fact that healthy life expectancy is estimated
    from a survey. This model deals with both.

    $$
    \begin{aligned}
    y_i &\sim \text{StudentT}\left(\nu,\ \mu_i,\ \sqrt{\sigma^2 + s_i^2}\right) \\
    \mu_i &= \alpha + a_{r[i]} + (\beta + b_{r[i]})\,\text{spending}_i
           + \gamma_1\,\text{income}_i + \gamma_2\,\text{aged 65+}_i \\
    a_r &\sim \text{Normal}(0, \tau_a), \qquad b_r \sim \text{Normal}(0, \tau_b)
    \end{aligned}
    $$

    | Part | Prior | Why |
    |---|---|---|
    | $\alpha, \beta, \gamma$ | Normal(0, 0.5) | Everything is in standard deviations, so a slope above 1 would be extraordinary |
    | $a_r$, $\tau_a$ | HalfNormal(0.5) spread | Each of nine regions has its own level. This replaces the London control |
    | $b_r$, $\tau_b$ | HalfNormal(0.5) spread | Cuts may matter more in some regions. Regions with little data borrow from the rest |
    | $\sigma$ | HalfNormal(1) | Variation the model does not explain |
    | $\nu$ | Gamma(2, 0.1) | Low values allow outliers, such as central London |
    | $s_i$ | Fixed | Sampling error published by ONS. Zero for income |

    Region effects are written as a spread times a standard normal, which the
    sampler handles far better when there are few groups. The model is fitted with
    PyMC's NUTS sampler: four chains of 1,000 draws after 1,000 for tuning.

    **The rule, set in advance:** spending helps to explain an outcome only if the
    90% interval for its slope excludes zero *and* leaving it out makes predictions
    for unseen areas worse.
    """)


@app.cell
def _(DEMOGRAPHICS, links, np, places, pm):
    REGIONS = places["region"].unique().sort().to_list()
    region_of = np.array([REGIONS.index(r) for r in places["region"]])
    OUTCOMES = {
        "Income to 2019": ("income_to_2019", "spending_to_2019"),
        "Income to 2024": ("income_to_2024", "spending_to_2024"),
        "Health to 2019": ("health_to_2019", "spending_to_2019"),
        "Health to 2024": ("health_to_2024", "spending_to_2024"),
        "Income before the cuts": ("income_before", "spending_to_2019"),
    }

    def standard(column):
        values = places[column].to_numpy()
        return (values - values.mean()) / values.std()

    def sampling_error(outcome):
        """Published error in standard deviations of the outcome; zero for income."""
        column = f"{OUTCOMES[outcome][0]}_error"
        if column not in places.columns:
            return np.zeros(places.height)
        return places[column].to_numpy() / places[OUTCOMES[outcome][0]].to_numpy().std()

    def build(
        outcome,
        spending=True,
        regions=True,
        demographics=False,
        neighbours=False,
        hidden=None,
    ):
        """Build the model. *hidden* names a region whose outcomes it never sees."""
        y_name, cut_name = OUTCOMES[outcome]
        base = "log_income_1997" if outcome.endswith("cuts") else "log_income_2010"
        names = {base: "Starting income", "over_64": "Aged 65+"}
        if demographics:
            names |= DEMOGRAPHICS
        controls = np.column_stack([standard(column) for column in names])
        seen = np.array([r != hidden for r in places["region"]])
        coords = {"region": REGIONS, "control": list(names.values())}
        with pm.Model(coords=coords) as model:
            mean = pm.Normal("level", 0, 0.5) + pm.math.dot(
                controls, pm.Normal("controls", 0, 0.5, dims="control")
            )
            if regions:
                spread = pm.HalfNormal("region_spread", 0.5)
                offset = pm.Normal("region_offset", 0, 1, dims="region")
                mean = mean + (spread * offset)[region_of]
            if spending:
                slope = pm.Normal("slope", 0, 0.5)
                if regions:
                    spread = pm.HalfNormal("slope_spread", 0.5)
                    offset = pm.Normal("slope_offset", 0, 1, dims="region")
                    slope = pm.Deterministic(
                        "slopes", slope + spread * offset, dims="region"
                    )[region_of]
                mean = mean + slope * standard(cut_name)
            if neighbours:
                spread = pm.HalfNormal("neighbour_spread", 0.5)
                mean = mean + spread * pm.ICAR("neighbour_pattern", W=links)
            pm.Deterministic("mean", mean)
            noise = pm.HalfNormal("noise", 1)
            pm.StudentT(
                "outcome",
                nu=pm.Gamma("tails", 2, 0.1),
                mu=mean[seen],
                sigma=pm.math.sqrt(noise**2 + sampling_error(outcome)[seen] ** 2),
                observed=standard(y_name)[seen],
            )
        return model

    def fit(outcome, draws=1000, chains=4, **options):
        # One core: starting extra processes from inside a notebook is unreliable.
        with build(outcome, **options):
            fitted = pm.sample(
                draws,
                tune=1000,
                chains=chains,
                cores=1,
                target_accept=0.95,
                random_seed=1,
                progressbar=False,
                quiet=True,
            )
            pm.compute_log_likelihood(fitted, progressbar=False)
        return fitted

    return OUTCOMES, REGIONS, build, fit, sampling_error, standard


@app.cell
def _(OUTCOMES, fit):
    fits = {outcome: fit(outcome) for outcome in OUTCOMES}
    without_spending = {outcome: fit(outcome, spending=False) for outcome in OUTCOMES}
    without_regions = {outcome: fit(outcome, regions=False) for outcome in OUTCOMES}
    return fits, without_regions, without_spending


@app.cell
def _(OUTCOMES, az, fits, np, places, without_regions, without_spending):
    def draws(fitted, name):
        """Return every draw of a parameter, with draws along the first axis."""
        values = fitted.posterior[name].values
        return values.reshape(-1, *values.shape[2:])

    def per_ten_points(outcome):
        """Turn standardised slopes into the outcome's units per 10 points."""
        y_name, cut_name = OUTCOMES[outcome]
        return 10 * places[y_name].to_numpy().std() / places[cut_name].to_numpy().std()

    def prediction_gain(better, worse):
        """How much better one model predicts unseen areas, and the standard error."""
        gain = (
            az.loo(better, pointwise=True).elpd_i.values
            - az.loo(worse, pointwise=True).elpd_i.values
        )
        return gain.sum(), np.sqrt(len(gain) * gain.var())

    verdicts = []
    for _outcome, _fitted in fits.items():
        _low, _middle, _high = np.quantile(
            draws(_fitted, "slope") * per_ten_points(_outcome), [0.05, 0.5, 0.95]
        )
        _gain, _error = prediction_gain(_fitted, without_spending[_outcome])
        _region_gain, _region_error = prediction_gain(
            _fitted, without_regions[_outcome]
        )
        verdicts.append(
            {
                "outcome": _outcome,
                "low": _low,
                "middle": _middle,
                "high": _high,
                "gain": _gain,
                "gain_error": _error,
                "region_gain": _region_gain,
                "region_error": _region_error,
                "passes": bool((_low > 0 or _high < 0) and _gain > 0),
            }
        )
    return draws, per_ten_points, prediction_gain, verdicts


@app.cell
def _(mo, verdicts):
    def _row(v):
        unit = "years" if v["outcome"].startswith("Health") else "points"
        if not v["passes"]:
            verdict = "No clear link"
        else:
            verdict = "Supports the idea" if v["middle"] > 0 else "Wrong direction"
            if v["gain"] < 2 * v["gain_error"]:
                verdict += ", weakly"
        return (
            f"| {v['outcome']} | {v['middle']:+.2f} {unit} "
            f"({v['low']:+.2f} to {v['high']:+.2f}) "
            f"| {v['gain']:+.1f} ± {v['gain_error']:.1f} | {verdict} "
            f"| {v['region_gain']:+.1f} ± {v['region_error']:.1f} |"
        )

    mo.md(
        "### Results\n\n"
        "| Outcome | Effect of a cut 10 points smaller (90% interval) "
        "| Gain in prediction from including spending | Verdict under the rule "
        "| Gain from letting regions differ |\n|---|---|---|---|---|\n"
        + "\n".join(_row(v) for v in verdicts)
        + "\n\nThe gain is the change in expected log predictive density, from "
        "leave-one-out cross-validation, with one standard error. Above zero means "
        "it helps to predict areas the model has not seen. A gain smaller than about "
        "twice its error is weak evidence.\n\nLetting regions differ does not help for "
        "income after 2010: the simpler model predicts slightly better, and the slopes "
        "below are nearly the same everywhere."
    )


@app.cell
def _(BLUE, INK, MUTED, REGIONS, draws, fits, np, per_ten_points, places, plt):
    _order = np.argsort(
        [places.filter(region=r)["spending_to_2019"].mean() for r in REGIONS]
    )[::-1]
    _fig, _axes = plt.subplots(1, 2, figsize=(9.5, 3.6), sharey=True)
    for _ax, _outcome, _unit in [
        (_axes[0], "Income to 2019", "Income growth, percentage points"),
        (_axes[1], "Health to 2019", "Healthy life expectancy, years"),
    ]:
        _scale = per_ten_points(_outcome)
        _slopes = draws(fits[_outcome], "slopes") * _scale
        for _i, _region in enumerate(_order):
            _low, _middle, _high = np.quantile(_slopes[:, _region], [0.05, 0.5, 0.95])
            _ax.plot([_low, _high], [_i, _i], color=BLUE, lw=2)
            _ax.plot(_middle, _i, "o", ms=7, color=BLUE)
        _overall = np.median(draws(fits[_outcome], "slope") * _scale)
        _ax.axvline(0, color=INK, lw=0.8)
        _ax.axvline(_overall, color=MUTED, lw=1, ls="--")
        _ax.set_title(f"{_unit}\nfor a cut 10 points smaller")
        _ax.grid(axis="y", visible=False)
    _axes[0].set(yticks=range(len(REGIONS)), yticklabels=[REGIONS[i] for i in _order])
    _fig.suptitle(
        "Slope by region, 90% interval (deepest cuts at the top; dashed: overall)",
        x=0.01,
        ha="left",
        fontsize=9,
        color=MUTED,
    )
    _fig.tight_layout()
    _fig


@app.cell
def _(draws, fits, mo, np, places):
    _poorest, _richest = (places.filter(fifth=f) for f in (0, 4))
    _slope = (
        draws(fits["Income to 2019"], "slope")
        * places["income_to_2019"].to_numpy().std()
        / places["spending_to_2019"].to_numpy().std()
    )
    _extra_cut = (
        _richest["spending_to_2019"].mean() - _poorest["spending_to_2019"].mean()
    )
    growth_gap = _richest["income_to_2019"].mean() - _poorest["income_to_2019"].mean()
    share_explained = 100 * np.quantile(
        _slope * _extra_cut / growth_gap, [0.05, 0.5, 0.95]
    )
    mo.md(
        f"""
        ### How much does it explain?

        A real link can still be a small one. From 2010 to 2019, income in the richest
        fifth of areas grew by {growth_gap:.1f} points more than in the poorest fifth.
        The poorest fifth had cuts {_extra_cut:.1f} points deeper. Put together, the
        difference in cuts accounts for about **{share_explained[1]:.0f}% of that gap**
        (90% interval {share_explained[0]:.0f}% to {share_explained[2]:.0f}%), even if
        the whole link is cause and effect.
        """
    )
    return growth_gap, share_explained


@app.cell
def _(mo):
    mo.md("""
    ## 6. Does who lives there explain it instead?

    Added after seeing the results above. Areas with deep cuts may simply have a
    different mix of people. This version of the model adds four facts about each area
    in 2011: the share of under-16s, graduates and people born abroad, and how densely
    populated it is. The share aged 65 and over was already included. The priors and the
    rule stay the same.
    """)


@app.cell
def _(OUTCOMES, fit):
    with_people = {outcome: fit(outcome, demographics=True) for outcome in OUTCOMES}
    only_people = {
        outcome: fit(outcome, demographics=True, spending=False) for outcome in OUTCOMES
    }
    return only_people, with_people


@app.cell
def _(
    draws,
    fits,
    mo,
    np,
    only_people,
    per_ten_points,
    prediction_gain,
    verdicts,
    with_people,
):
    people_verdicts = {}
    for _outcome, _fitted in with_people.items():
        _low, _middle, _high = np.quantile(
            draws(_fitted, "slope") * per_ten_points(_outcome), [0.05, 0.5, 0.95]
        )
        _gain, _error = prediction_gain(_fitted, only_people[_outcome])
        _people_gain, _people_error = prediction_gain(_fitted, fits[_outcome])
        people_verdicts[_outcome] = {
            "low": _low,
            "middle": _middle,
            "high": _high,
            "gain": _gain,
            "gain_error": _error,
            "people_gain": _people_gain,
            "people_error": _people_error,
            "passes": bool((_low > 0 or _high < 0) and _gain > 0),
        }
        people_verdicts[_outcome]["weak"] = (
            people_verdicts[_outcome]["passes"] and _gain < 2 * _error
        )
    _rows = "\n".join(
        f"| {v['outcome']} | {v['middle']:+.2f} "
        f"| {p['middle']:+.2f} ({p['low']:+.2f} to {p['high']:+.2f}) "
        f"| {p['gain']:+.1f} ± {p['gain_error']:.1f} "
        f"| {'Yes, weakly' if p['weak'] else 'Yes' if p['passes'] else 'No'} "
        f"| {p['people_gain']:+.1f} ± {p['people_error']:.1f} |"
        for v in verdicts
        for p in [people_verdicts[v["outcome"]]]
    )
    mo.md(
        "| Outcome | Effect of a cut 10 points smaller, before | With demographics "
        "(90% interval) | Gain in prediction from spending | Passes the rule? "
        "| Gain in prediction from demographics |\n|---|---|---|---|---|---|\n" + _rows
    )
    return (people_verdicts,)


@app.cell
def _(BLUE, INK, ORANGE, OUTCOMES, draws, np, places, plt, with_people):
    _fig, _axes = plt.subplots(1, 2, figsize=(9.5, 3.5), sharey=True)
    for _ax, _outcome, _unit in [
        (_axes[0], "Income to 2019", "Income growth, percentage points"),
        (_axes[1], "Health to 2019", "Healthy life expectancy, years"),
    ]:
        _fitted = with_people[_outcome]
        _spread = places[OUTCOMES[_outcome][0]].to_numpy().std()
        _names = ["Smaller cut", *_fitted.posterior["control"].values.tolist()]
        _slopes = _spread * np.column_stack(
            [draws(_fitted, "slope"), draws(_fitted, "controls")]
        )
        for _i, _name in enumerate(_names):
            _low, _middle, _high = np.quantile(_slopes[:, _i], [0.05, 0.5, 0.95])
            _colour = ORANGE if _i == 0 else BLUE
            _ax.plot([_low, _high], [-_i, -_i], color=_colour, lw=2)
            _ax.plot(_middle, -_i, "o", ms=7, color=_colour)
        _ax.axvline(0, color=INK, lw=0.8)
        _ax.set_title(f"{_unit},\nfor one standard deviation more")
        _ax.grid(axis="y", visible=False)
    _axes[0].set(yticks=[-i for i in range(len(_names))], yticklabels=_names)
    _fig.tight_layout()
    _fig


@app.cell
def _(OUTCOMES, draws, mo, np, people_verdicts, places, with_people):
    _outcome = "Income to 2019"
    _names = with_people[_outcome].posterior["control"].values.tolist()
    _per_ten = (
        10
        * places[OUTCOMES[_outcome][0]].to_numpy().std()
        / places["graduates"].to_numpy().std()
    )
    _low, _middle, _high = np.quantile(
        draws(with_people[_outcome], "controls")[:, _names.index("Graduates")]
        * _per_ten,
        [0.05, 0.5, 0.95],
    )
    _before = people_verdicts["Income before the cuts"]
    mo.md(f"""
    * **The link with spending stays about the same**, for income and for health.
    * **Demographics do not improve predictions after 2010.** The model in section 5
      stays the main one, because it is simpler and predicts as well. They mattered far
      more to income growth *before* the cuts (a gain of {_before["people_gain"]:.0f} ±
      {_before["people_error"]:.0f}).
    * **Graduates stand out.** Income grew {_middle:.1f} points more by 2019 for every 10
      points more graduates in 2011 (90% interval {_low:.1f} to {_high:.1f}).
    * **For health, nothing is clear.** Older areas did slightly worse and areas with
      more graduates slightly better, but both lines end almost at zero. With 14 lines
      in the charts, one or two could look clear by chance.
    """)


@app.cell
def _(mo):
    mo.md("""
    ## 7. How good is the model?

    Five checks: did the sampler work, were the priors sensible, does simulated
    data look like the real data, does the model cope with a region it has never
    seen, and is there a geographical pattern it misses?
    """)


@app.cell
def _(
    OUTCOMES,
    az,
    build,
    draws,
    fits,
    np,
    pm,
    sampling_error,
    standard,
    with_people,
):
    def simulate(fitted, outcome, seed=0):
        """Draw possible outcomes for every area, in standard deviations."""
        random = np.random.default_rng(seed)
        mean, noise, tails = (draws(fitted, n) for n in ("mean", "noise", "tails"))
        scale = np.sqrt(noise[:, None] ** 2 + sampling_error(outcome) ** 2)
        return mean + scale * random.standard_t(tails[:, None], mean.shape)

    def covered(simulated, actual, level=0.9):
        """Percentage of areas inside their own prediction interval."""
        low, high = np.quantile(simulated, [(1 - level) / 2, (1 + level) / 2], axis=0)
        return 100 * np.mean((actual >= low) & (actual <= high))

    health_report = []
    _versions = [(o, o, f) for o, f in fits.items()]
    _versions += [(f"{o}, with demographics", o, f) for o, f in with_people.items()]
    for _label, _outcome, _fitted in _versions:
        _free = [v.name for v in build(_outcome).free_RVs]
        _posterior = _fitted.posterior.to_dataset()[_free]
        _simulated = simulate(_fitted, _outcome)
        _actual = standard(OUTCOMES[_outcome][0])
        _centre = np.median(draws(_fitted, "mean"), axis=0)
        health_report.append(
            {
                "outcome": _label,
                "divergences": int(_fitted.sample_stats["diverging"].sum()),
                "rhat": max(float(v.max()) for v in az.rhat(_posterior).values()),
                "ess": min(float(v.min()) for v in az.ess(_posterior).values()),
                "covered": covered(_simulated, _actual),
                "bad_k": int((az.loo(_fitted, pointwise=True).pareto_k > 0.7).sum()),
                "r2": 1 - np.var(_actual - _centre) / np.var(_actual),
            }
        )
    with build("Income to 2019"):
        prior = pm.sample_prior_predictive(1000, random_seed=1)
    return covered, health_report, prior, simulate


@app.cell
def _(health_report, mo):
    _rows = "\n".join(
        f"| {h['outcome']} | {h['divergences']} | {h['rhat']:.3f} | {h['ess']:,.0f} "
        f"| {h['bad_k']} | {h['covered']:.0f}% | {h['r2']:.2f} |"
        for h in health_report
    )
    mo.md(
        "### Sampler and fit\n\n"
        "| Outcome | Divergences | Largest R-hat | Smallest effective sample "
        "| Areas LOO finds unreliable | Areas inside 90% interval | R² |\n"
        "|---|---|---|---|---|---|---|\n"
        + _rows
        + "\n\nGood values are 0 divergences, R-hat below 1.01, an effective sample "
        "above 400, no unreliable areas and about 90% inside the interval. R² is the "
        "share of variation between areas that the model accounts for."
    )


@app.cell
def _(BLUE, GREY, INK, OUTCOMES, fits, mo, np, plt, prior, simulate, standard):
    _fig, _axes = plt.subplots(1, 3, figsize=(10.5, 3.1))
    _bins = np.linspace(-6, 6, 49)
    _middle = (_bins[1:] + _bins[:-1]) / 2
    _income = standard(OUTCOMES["Income to 2019"][0])

    def _overlay(ax, simulated, actual, title):
        for row in simulated:
            ax.plot(
                _middle,
                np.histogram(row, _bins, density=True)[0],
                color=GREY,
                lw=0.5,
                alpha=0.35,
            )
        ax.plot(_middle, np.histogram(actual, _bins, density=True)[0], color=BLUE, lw=2)
        ax.set(title=title, xlabel="standard deviations", yticks=[], ylim=(0, 1.1))

    _prior = prior.prior_predictive["outcome"].values.reshape(-1, len(_income))
    _overlay(_axes[0], _prior[:80], _income, "Before seeing data: income")
    for _ax, _outcome in zip(
        _axes[1:], ["Income to 2019", "Health to 2019"], strict=True
    ):
        _overlay(
            _ax,
            simulate(fits[_outcome], _outcome)[::50],
            standard(OUTCOMES[_outcome][0]),
            f"After fitting: {_outcome.lower()}",
        )
    _axes[0].text(-5.8, 0.98, "blue: real areas", color=INK, fontsize=8)
    _axes[0].text(-5.8, 0.88, "grey: simulated", color=INK, fontsize=8)
    _fig.tight_layout()
    mo.vstack(
        [
            mo.md(
                """
                ### Simulated against real data

                The priors alone allow a wide but believable range. After fitting, the
                simulated areas should follow the blue line.
                """
            ),
            _fig,
        ]
    )


@app.cell
def _(OUTCOMES, REGIONS, covered, fit, np, places, simulate, standard):
    # Refit without each region in turn, then predict it. Fewer draws are enough
    # for predictions. This is the slowest cell.
    held_out = []
    for _outcome in ("Income to 2019", "Health to 2019"):
        _actual = standard(OUTCOMES[_outcome][0])
        for _label, _options in {
            "With spending": {},
            "Without spending": {"spending": False},
            "With spending and demographics": {"demographics": True},
        }.items():
            _predicted = np.zeros((1000, places.height))
            _baseline = np.zeros(places.height)
            for _region in REGIONS:
                _mask = (places["region"] == _region).to_numpy()
                _fitted = fit(_outcome, draws=500, chains=2, hidden=_region, **_options)
                _predicted[:, _mask] = simulate(_fitted, _outcome)[:, _mask]
                _baseline[_mask] = _actual[~_mask].mean()
            _error = np.mean((_actual - np.median(_predicted, axis=0)) ** 2)
            held_out.append(
                {
                    "outcome": _outcome,
                    "model": _label,
                    "r2": 1 - _error / np.mean((_actual - _baseline) ** 2),
                    "covered": covered(_predicted, _actual),
                }
            )
    return (held_out,)


@app.cell
def _(held_out, mo):
    _rows = "\n".join(
        f"| {h['outcome']} | {h['model']} | {h['r2']:+.2f} | {h['covered']:.0f}% |"
        for h in held_out
    )
    mo.md(
        "### Predicting a region the model has never seen\n\n"
        "| Outcome | Model | Improvement on guessing the average of the other "
        "regions | Areas inside 90% interval |\n|---|---|---|---|\n"
        + _rows
        + "\n\nAn improvement of 1 would be perfect and 0 is no better than a guess. "
        "This is the hardest test here. Knowing the spending change makes almost no "
        "difference to it, for income as well as health, so the link is too weak to "
        "help predict a whole new region. Adding demographics predicts a new region "
        "worse for income, and only slightly better for health."
    )


@app.cell
def _(np, shapes):
    # Areas within 500 metres count as neighbours, because simplified boundaries
    # do not always touch. An island is joined to the nearest other area.
    _near = shapes[["geometry"]].sjoin(
        shapes[["geometry"]].set_geometry(shapes.buffer(500)), predicate="intersects"
    )
    _position = {area: i for i, area in enumerate(shapes.index)}
    links = np.zeros((len(shapes), len(shapes)), dtype=int)
    for _area, _other in zip(_near.index, _near.iloc[:, -1], strict=True):
        if _area != _other:
            links[_position[_area], _position[_other]] = 1
    for _i in np.flatnonzero(links.sum(axis=0) == 0):
        _distance = shapes.distance(shapes.geometry.iloc[_i]).to_numpy(copy=True)
        _distance[_i] = np.inf
        links[_i, _distance.argmin()] = links[_distance.argmin(), _i] = 1
    assert (links == links.T).all()
    return (links,)


@app.cell
def _(OUTCOMES, draws, fits, links, np, standard):
    def morans_i(values, shuffles=2000):
        """Return how alike neighbours are, and the chance of that at random."""
        random = np.random.default_rng(0)

        def score(v):
            return len(v) / links.sum() * (v @ links @ v) / (v @ v)

        values = values - values.mean()
        actual = score(values)
        by_chance = [score(random.permutation(values)) for _ in range(shuffles)]
        return actual, (1 + np.sum(np.array(by_chance) >= actual)) / (shuffles + 1)

    residuals = {
        outcome: standard(OUTCOMES[outcome][0])
        - np.median(draws(fits[outcome], "mean"), axis=0)
        for outcome in ("Income to 2019", "Health to 2019")
    }
    clustering = {
        outcome: (morans_i(standard(OUTCOMES[outcome][0])), morans_i(left))
        for outcome, left in residuals.items()
    }
    return clustering, residuals


@app.cell
def _(clustering, draw_map, mo, plt, residuals):
    _fig, _axes = plt.subplots(1, 2, figsize=(8, 5.2), layout="constrained")
    for _ax, (_outcome, _left) in zip(_axes, residuals.items(), strict=True):
        draw_map(_ax, _left, _outcome, "standard deviations from prediction", centre=0)
    _rows = "\n".join(
        f"| {outcome} | {raw[0]:.2f} | {left[0]:.2f} "
        f"| {'under 0.001' if left[1] < 0.001 else f'{left[1]:.2f}'} |"
        for outcome, (raw, left) in clustering.items()
    )
    mo.vstack(
        [
            mo.md(
                "### What the model misses, on a map\n\n"
                "Blue areas did better than the model predicts and red areas did worse. "
                "Moran's I measures whether neighbours are alike: 0 is no pattern and 1 "
                "is strong clustering.\n\n"
                "| Outcome | Moran's I in the outcome | In what is left over "
                "| Probability by chance |\n|---|---|---|---|\n" + _rows
            ),
            _fig,
        ]
    )


@app.cell
def _(fit):
    with_neighbours = {
        outcome: fit(outcome, neighbours=True)
        for outcome in ("Income to 2019", "Income to 2024", "Health to 2019")
    }
    return (with_neighbours,)


@app.cell
def _(draws, fits, mo, np, per_ten_points, with_neighbours):
    def _slope(fitted, outcome):
        low, middle, high = np.quantile(
            draws(fitted, "slope") * per_ten_points(outcome), [0.05, 0.5, 0.95]
        )
        return f"{middle:+.2f} ({low:+.2f} to {high:+.2f})"

    _rows = "\n".join(
        f"| {outcome} | {_slope(fits[outcome], outcome)} | {_slope(fitted, outcome)} "
        f"| {int(fitted.sample_stats['diverging'].sum())} |"
        for outcome, fitted in with_neighbours.items()
    )
    mo.md(
        "### Allowing for neighbours\n\nAdded because of the pattern above. Each area "
        "also gets an effect that leans towards those of its neighbours.\n\n"
        "| Outcome | Slope in the main model | Slope allowing for neighbours "
        "| Divergences |\n|---|---|---|---|\n" + _rows
    )


@app.cell
def _(mo):
    mo.md("""
    ## 8. Limits, and where to go next

    **Reasons for caution**

    * **A link is not a cause.** Growing areas collect more council tax, so growth can
      protect spending as well as the other way round.
    * **Only differences between areas count.** If cuts held back the whole country,
      every area would be affected and this method would miss it.
    * **It covers council services, not all investment.** Schools, the NHS and building
      projects are shown for England in section 3 but are not in the models.
    * **Health is measured roughly.** The typical sampling error in the change in
      healthy life expectancy is about three quarters of the spread between areas, so
      a modest effect could be hidden. [Alexiou and others
      (2021)](https://pmc.ncbi.nlm.nih.gov/articles/PMC8390384) did link council funding
      cuts to lower *life expectancy*, a different measure.
    * **Population is on both sides.** Spending and income are both per person, which can
      create a link by itself. Allowing for population growth did not remove it.
    * **Demographics describe places, not people.** Income grew faster where more people
      have degrees. That may be down to the jobs there, and says nothing about what
      any one person's age, education or birthplace leads to.
    * **"Benefits" is not welfare.** The ONS figure includes state and private pensions,
      and it is already part of income.

    **Next steps, most useful first**

    1. **Follow every area year by year**, 2010 to 2024, instead of comparing two end
       points. Each area is then compared with itself, which removes anything about a
       place that does not change. The council files for every year already exist.
    2. **Get closer to cause and effect.** Cuts came through central government grants,
       so councils that relied most on grants in 2010 lost most, whatever their
       prospects. That reliance can stand in for the cuts themselves.
    3. **Add real investment by area:** council building projects, school funding and
       NHS allocations.
    4. **Test the rival explanations fairly**, using benefit spending from the Department
       for Work and Pensions and police-recorded crime for the same areas.
    5. **Measure wealth locally.** Land Registry house prices would give all 148 areas a
       measure of property wealth, instead of 11 regions.
    6. **Use life expectancy as well as healthy life expectancy**, and model income and
       health together.
    """)


if __name__ == "__main__":
    app.run()
