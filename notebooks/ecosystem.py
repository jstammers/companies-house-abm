import marimo

__generated_with = "0.26.1"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    mo.md(
        """
        # ABM Ecosystem Simulation

        This notebook runs the **full agent-based model** — firms, households,
        banks, central bank and government interacting through goods, labour
        and credit markets.  Use the sliders to change parameters and observe
        emergent macroeconomic dynamics.
        """
    )
    return (mo,)


@app.cell
def _(mo):
    from dataclasses import replace

    import matplotlib.pyplot as plt
    import numpy as np

    from companies_house_abm.abm import Simulation, load_config

    mo.md("## 1. Configure the Simulation")
    return Simulation, load_config, np, plt, replace


@app.cell
def _(mo):
    n_firms = mo.ui.slider(50, 1000, value=200, step=50, label="Number of firms")
    n_hh = mo.ui.slider(500, 5000, value=1000, step=500, label="Number of households")
    n_periods_eco = mo.ui.slider(10, 100, value=40, step=10, label="Simulation periods")
    seed = mo.ui.slider(1, 100, value=42, step=1, label="Random seed")
    mo.md(
        f"""
        ### Population & Duration

        {n_firms}
        {n_hh}
        {n_periods_eco}
        {seed}
        """
    )
    return n_firms, n_hh, n_periods_eco, seed


@app.cell
def _(mo):
    markup_eco = mo.ui.slider(
        0.05, 0.40, value=0.15, step=0.05, label="Firm price markup"
    )
    mpc_eco = mo.ui.slider(0.5, 0.95, value=0.80, step=0.05, label="Household MPC")
    pi_target = mo.ui.slider(
        0.01, 0.05, value=0.02, step=0.005, label="Inflation target"
    )
    mo.md(
        f"""
        ### Behavioural Parameters

        {markup_eco}
        {mpc_eco}
        {pi_target}
        """
    )
    return markup_eco, mpc_eco, pi_target


@app.cell
def _(
    Simulation,
    load_config,
    markup_eco,
    mo,
    mpc_eco,
    n_firms,
    n_hh,
    n_periods_eco,
    pi_target,
    replace,
    seed,
):
    _usual = load_config()
    config = replace(
        _usual,
        simulation=replace(_usual.simulation, seed=seed.value),
        firms=replace(_usual.firms, sample_size=n_firms.value),
        firm_behavior=replace(_usual.firm_behavior, price_markup=markup_eco.value),
        households=replace(_usual.households, count=n_hh.value, mpc_mean=mpc_eco.value),
        taylor_rule=replace(_usual.taylor_rule, inflation_target=pi_target.value),
    )
    sim = Simulation(config)
    result = sim.run(periods=n_periods_eco.value)
    mo.md(
        f"""
        ## 2. Results

        Ran **{n_periods_eco.value}** periods with **{n_firms.value}** firms
        and **{n_hh.value}** households.
        """
    )
    return result, sim


@app.cell
def _(np, plt, result):
    records = result.records
    periods_arr = np.arange(1, len(records) + 1)

    fig, axes = plt.subplots(3, 2, figsize=(14, 12))
    fig.suptitle("Macroeconomic Dynamics", fontsize=14)

    # GDP
    axes[0, 0].plot(periods_arr, [r.gdp for r in records])
    axes[0, 0].set_title("GDP")
    axes[0, 0].grid(alpha=0.3)

    # Inflation
    axes[0, 1].plot(periods_arr, [r.inflation * 100 for r in records])
    axes[0, 1].set_title("Inflation (% per quarter)")
    axes[0, 1].grid(alpha=0.3)

    # Unemployment
    axes[1, 0].plot(
        periods_arr, [r.unemployment_rate * 100 for r in records], color="red"
    )
    axes[1, 0].set_title("Unemployment Rate (%)")
    axes[1, 0].grid(alpha=0.3)

    # Policy rate
    axes[1, 1].plot(periods_arr, [r.policy_rate * 100 for r in records], color="green")
    axes[1, 1].set_title("Policy Rate (%)")
    axes[1, 1].grid(alpha=0.3)

    # Government deficit
    axes[2, 0].bar(
        periods_arr,
        [r.government_deficit for r in records],
        color=[
            "green" if d > 0 else "red" for d in [r.government_deficit for r in records]
        ],
        alpha=0.7,
    )
    axes[2, 0].set_title("Government Surplus (+) / Deficit (-)")
    axes[2, 0].grid(alpha=0.3)

    # Employment
    axes[2, 1].plot(periods_arr, [r.total_employment for r in records], color="teal")
    axes[2, 1].set_title("Total Employment")
    axes[2, 1].grid(alpha=0.3)

    fig.tight_layout()
    fig


@app.cell
def _(mo):
    mo.md("""
    ## 3. Firm-Level Distributions
    """)


@app.cell
def _(plt, sim):
    active = [f for f in sim.firms if not f.bankrupt]

    fig3, axes3 = plt.subplots(1, 3, figsize=(14, 4))

    turnovers = [f.turnover for f in active if f.turnover > 0]
    if turnovers:
        axes3[0].hist(turnovers, bins=30, edgecolor="black", alpha=0.7)
    axes3[0].set_title("Turnover Distribution")
    axes3[0].set_xlabel("Turnover (£)")

    profits = [f.profit for f in active]
    if profits:
        axes3[1].hist(profits, bins=30, edgecolor="black", alpha=0.7, color="green")
    axes3[1].set_title("Profit Distribution")
    axes3[1].set_xlabel("Profit (£)")

    employees = [f.employees for f in active if f.employees > 0]
    if employees:
        axes3[2].hist(employees, bins=20, edgecolor="black", alpha=0.7, color="orange")
    axes3[2].set_title("Employment Distribution")
    axes3[2].set_xlabel("Employees")

    fig3.suptitle("Firm-Level Heterogeneity (Final Period)", fontsize=14)
    fig3.tight_layout()
    fig3


@app.cell
def _(mo, result, sim):
    bankrupt_count = sum(1 for f in sim.firms if f.bankrupt)
    final = result.records[-1]
    mo.md(
        f"""
        ## 4. Summary Statistics

        | Metric | Value |
        |--------|-------|
        | Final GDP | £{final.gdp:,.0f} |
        | Final unemployment | {final.unemployment_rate:.1%} |
        | Final policy rate | {final.policy_rate:.2%} |
        | Government debt | £{final.government_debt:,.0f} |
        | Bankrupt firms | {bankrupt_count} / {len(sim.firms)} |
        | Total employment | {final.total_employment:,} |
        """
    )


if __name__ == "__main__":
    app.run()
