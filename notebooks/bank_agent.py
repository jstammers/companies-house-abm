import marimo

__generated_with = "0.26.1"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    mo.md(
        """
        # Bank Agent Explorer

        This notebook explores the **Bank** agent.  Banks accept deposits,
        extend loans, earn interest income, and must maintain regulatory
        capital ratios (Basel III style).
        """
    )
    return (mo,)


@app.cell
def _(mo):
    import matplotlib.pyplot as plt
    import numpy as np

    from companies_house_abm.abm.agents.bank import Bank
    from companies_house_abm.abm.base import ConfiguredModel
    from companies_house_abm.abm.config import (
        BankBehaviorConfig,
        BankConfig,
        ModelConfig,
    )

    mo.md("## 1. Bank Configuration")
    return (
        Bank,
        BankBehaviorConfig,
        BankConfig,
        ConfiguredModel,
        ModelConfig,
        np,
        plt,
    )


@app.cell
def _(mo):
    capital_req = mo.ui.slider(
        0.04, 0.20, value=0.10, step=0.01, label="Capital requirement"
    )
    buffer = mo.ui.slider(0.00, 0.05, value=0.02, step=0.005, label="Capital buffer")
    markup = mo.ui.slider(
        0.005, 0.05, value=0.02, step=0.005, label="Base interest markup"
    )
    risk_sens = mo.ui.slider(
        0.01, 0.20, value=0.05, step=0.01, label="Risk premium sensitivity"
    )
    mo.md(
        f"""
        ### Regulatory & Pricing Parameters

        {capital_req}
        {buffer}
        {markup}
        {risk_sens}
        """
    )
    return buffer, capital_req, markup, risk_sens


@app.cell
def _(
    Bank,
    BankBehaviorConfig,
    BankConfig,
    ConfiguredModel,
    ModelConfig,
    buffer,
    capital_req,
    markup,
    mo,
    risk_sens,
):
    config = ModelConfig(
        banks=BankConfig(capital_requirement=capital_req.value),
        bank_behavior=BankBehaviorConfig(
            base_interest_markup=markup.value,
            risk_premium_sensitivity=risk_sens.value,
            capital_buffer=buffer.value,
        ),
    )
    # Agents read their settings from the model that they belong to
    bank = Bank(
        ConfiguredModel(config),
        capital=1_000_000.0,
        reserves=100_000.0,
        loans=5_000_000.0,
    )
    mo.md(
        f"""
        ### Bank State

        | Metric | Value |
        |--------|-------|
        | Capital | £{bank.capital:,.0f} |
        | Loans | £{bank.loans:,.0f} |
        | Deposits | £{bank.deposits:,.0f} |
        | Capital ratio | {bank.capital_ratio:.2%} |
        | Required ratio | {capital_req.value:.2%} |
        | Ratio that it aims for | {capital_req.value + buffer.value:.2%} |
        | Meets requirement | {bank.meets_capital_requirement} |
        | Reserve ratio | {bank.reserve_ratio:.2%} |
        """
    )
    return bank, config


@app.cell
def _(mo):
    mo.md("""
    ## 2. Lending Decision
    """)


@app.cell
def _(bank, mo):
    bank.set_policy_rate(0.05)

    test_cases = [
        ("Low risk", 50_000, 100_000, 200_000),
        ("Medium risk", 100_000, 80_000, 150_000),
        ("High risk", 200_000, 50_000, 80_000),
        ("Very high risk", 300_000, 10_000, 20_000),
    ]

    rows = []
    for label, amount, equity, revenue in test_cases:
        approved = bank.evaluate_loan(amount, equity, revenue)
        rows.append(
            f"| {label} | £{amount:,} | £{equity:,} | £{revenue:,} | "
            f"{'Approved' if approved else 'Rejected'} |"
        )

    table = "\n".join(rows)
    mo.md(
        f"""
        ### Loan Evaluation (policy rate = 5%)

        | Scenario | Amount | Equity | Revenue | Decision |
        |----------|--------|--------|---------|----------|
        {table}

        Interest rate charged: **{bank.interest_rate:.2%}**
        """
    )


@app.cell
def _(mo):
    mo.md("""
    ## 3. NPL Impact on Lending Rate
    """)


@app.cell
def _(Bank, ConfiguredModel, config, np, plt):
    npl_fractions = np.linspace(0, 0.15, 50)
    rates = []

    for npl_frac in npl_fractions:
        _b = Bank(ConfiguredModel(config), capital=1_000_000.0, loans=5_000_000.0)
        _b.non_performing_loans = npl_frac * _b.loans
        _b.set_policy_rate(0.05)
        rates.append(_b.interest_rate)

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.plot(npl_fractions * 100, [r * 100 for r in rates], linewidth=2)
    ax.set_xlabel("NPL ratio (%)")
    ax.set_ylabel("Lending rate (%)")
    ax.set_title("How Non-Performing Loans Affect the Lending Rate")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig


if __name__ == "__main__":
    app.run()
