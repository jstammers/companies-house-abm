"""A small agent-based model of the UK economy, built for policy experiments.

Households work, consume, save and repay mortgages. Firms plan output from the
demand they have seen, hire, invest, set prices and borrow. A bank, a government,
a central bank and the rest of the world complete the economy. One step is one
quarter.

Three rules, taken from the data-driven models of Farmer's group (Poledna et al.
2023; Wiese et al. 2024), keep it honest:

- **Money is conserved.** Every payment has a payer and a receiver, and
  :meth:`UKEconomy.step` checks that deposits equal loans plus government bonds
  less bank equity.
- **It starts from data.** Spending shares, debts, tax rates and unemployment are
  :class:`UKEconomyConfig` inputs measured from UK statistics
  (``calibration/uk_economy.py`` fills them in). Consumption, mark-ups, transfers
  and matching efficiency are then implied, not chosen.
- **Few free parameters.** Only the fields in the "Behaviour" and "Shocks" blocks
  are fitted.

The housing market, energy and separate industries are left out.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, TypedDict, Unpack

import numpy as np

from companies_house_abm.abm.rules import Economy, FlatTax, IncomeLimit, TaylorRule
from companies_house_abm.abm.timeline import Timeline, delay_all

if TYPE_CHECKING:
    from companies_house_abm.abm.rules import LoanLimit, RateRule, Tax


@dataclass(frozen=True)
class UKEconomyConfig:
    """Measured UK starting point, behaviour, shocks and policy.

    Shares are of quarterly GDP at market prices; stocks are in quarters of GDP.
    Rates are annual unless they say otherwise.
    """

    # Size of the simulation
    n_households: int = 4000
    n_firms: int = 400
    #: With an exponent of 1, firms ten times as large are ten times as rare. Company
    #: accounts give 1.07, but with 400 firms that puts a fifth of all jobs in one of
    #: them, and the model then matches UK data less well. See docs/uk-economy.md.
    firm_size_exponent: float = 1.6

    # Spending and income, measured
    gdp: float = 797_194.0  # GBP million per quarter
    labour_force: float = 36_295.0  # thousands
    government_share: float = 0.21
    investment_share: float = 0.188
    export_share: float = 0.304
    import_share: float = 0.316
    wage_share: float = 0.494
    disposable_income_share: float = 0.638
    deficit: float = 0.044  # public sector borrowing
    unemployment: float = 0.046
    vacancy_rate: float = 0.022
    trend_growth: float = 0.0041  # of output per worker, per quarter

    # Balance sheets, measured
    public_debt: float = 3.76
    corporate_debt: float = 1.60
    mortgage_debt: float = 2.10
    bank_equity: float = 0.52
    mortgage_holders: float = 0.40  # share of households
    loan_to_income_spread: float = 0.40  # standard deviation of the logarithm

    # Technology and interest margins, measured
    depreciation: float = 0.015  # per quarter
    quit_rate: float = 0.010  # moves into unemployment without a layoff, per quarter
    loan_spread: float = 0.025
    mortgage_spread: float = 0.012
    deposit_spread: float = 0.006  # below the policy rate

    # Behaviour, fitted to UK data for 1997-2012
    job_loss_rate: float = 0.0172  # all moves into unemployment; sets hiring speed
    demand_learning: float = 0.586  # weight of the latest sales in expected demand
    inventory_speed: float = 0.0815
    investment_speed: float = 0.0288
    investment_rate_response: float = 3.06  # change in desired capital per 1.00 of rate
    consumption_rate_response: float = 1.07
    wealth_effect: float = 0.00682  # spending out of deposits, per quarter
    income_smoothing: float = 0.58  # weight of the latest income
    reprice_probability: float = 0.455  # per quarter
    demand_pricing: float = 0.217  # price response to demand over normal output
    wage_slack_response: float = 0.572  # annual wage growth per 1.00 of slack
    expectation_anchor: float = 0.801  # weight of the target in expected inflation
    price_competition: float = 2.0

    # Shocks, also fitted: quarterly standard deviations and persistence
    productivity_shock: float = 0.00382
    export_shock: float = 0.01
    import_price_shock: float = 0.0145
    demand_shock: float = 0.00647
    shock_persistence: float = 0.825

    # Fixed by convention
    normal_utilisation: float = 0.85
    inventory_target: float = 0.30  # quarters of sales
    trade_elasticity: float = 0.6
    trade_speed: float = 0.10  # part of the switch between suppliers, per quarter
    exchange_rate_response: float = 1.0  # fall in import prices per 1.00 of rate
    max_firm_leverage: float = 0.70  # debt over the value of capital
    bank_financed: float = 0.25  # share of investment that needs new credit
    capital_buffer: float = 1.25  # bank capital aimed for, over the requirement

    # Policy
    policy_rate: float = 0.0446
    neutral_real_rate: float = 0.0139
    inflation_target: float = 0.02
    taylor_inflation: float = 1.5
    taylor_slack: float = 0.5
    rate_smoothing: float = 0.80
    rate_floor: float = 0.001
    product_tax: float = 0.22  # VAT and duties on household spending, before tax
    income_tax: float = 0.30  # income tax and National Insurance
    corporate_tax: float = 0.18  # effective rate on profit
    benefit_rate: float = 0.35  # unemployment benefit over the average wage
    debt_response: float = 0.05  # spending cut per unit of excess debt ratio
    capital_requirement: float = 0.12  # bank equity over loans
    max_loan_to_income: float = 4.5

    def __post_init__(self) -> None:
        if min(self.n_households, self.n_firms) < 10:
            raise ValueError("use at least 10 households and 10 firms")
        if not 0 < self.unemployment < 0.5:
            raise ValueError("unemployment must be a fraction between 0 and 0.5")

    @property
    def rate_rule(self) -> TaylorRule:
        """How the central bank sets its rate."""
        return TaylorRule(
            target=self.inflation_target,
            neutral=self.neutral_real_rate,
            on_inflation=self.taylor_inflation,
            on_slack=self.taylor_slack,
            smoothing=self.rate_smoothing,
            floor=self.rate_floor,
        )


class UKEconomyRules(TypedDict, total=False):
    """What :class:`UKEconomy` accepts, for functions that pass it on."""

    income_tax: Timeline[Tax]
    profits_tax: Timeline[Tax]
    sales_tax: Timeline[float]
    public_spending: Timeline[float]
    extra_transfers: Timeline[float]
    benefit_rate: Timeline[float]
    rate_rule: Timeline[RateRule]
    capital_requirement: Timeline[float]
    loan_limit: Timeline[LoanLimit]
    import_price_rise: Timeline[float]


class UKEconomy:
    """The simulated economy. Call :meth:`step`, or :func:`simulate`."""

    def __init__(
        self,
        config: UKEconomyConfig | None = None,
        seed: int = 0,
        *,
        income_tax: Timeline[Tax] | None = None,
        profits_tax: Timeline[Tax] | None = None,
        sales_tax: Timeline[float] | None = None,
        public_spending: Timeline[float] | None = None,
        extra_transfers: Timeline[float] | None = None,
        benefit_rate: Timeline[float] | None = None,
        rate_rule: Timeline[RateRule] | None = None,
        capital_requirement: Timeline[float] | None = None,
        loan_limit: Timeline[LoanLimit] | None = None,
        import_price_rise: Timeline[float] | None = None,
    ) -> None:
        """Set up the economy that the settings describe.

        Rules apply from the first quarter on, and do not alter the starting point. The
        settings give the usual ones. Pass only the ones to change. Amounts are per
        quarter, so the bands of an income or profits tax are, too.

        Args:
            config: The settings.
            seed: Random seed.
            income_tax: Tax on pay and dividends.
            profits_tax: Tax on the profits of firms.
            sales_tax: Tax on household spending as a share of the price before tax.
            public_spending: Government purchases as a share of GDP.
            extra_transfers: Payments to all households on top of the usual ones, as a
                share of GDP.
            benefit_rate: Unemployment benefit as a share of the average wage.
            rate_rule: How the central bank sets its rate.
            capital_requirement: Least capital of the bank as a share of its loans.
            loan_limit: How much people can borrow for their income.
            import_price_rise: Rise in import prices from outside the model, as a share.
        """
        self.config = c = config or UKEconomyConfig()
        self.income_tax = income_tax or Timeline(FlatTax(c.income_tax))
        self.profits_tax = profits_tax or Timeline(FlatTax(c.corporate_tax))
        self.sales_tax = sales_tax or Timeline(c.product_tax)
        self.public_spending = public_spending or Timeline(c.government_share)
        self.extra_transfers = extra_transfers or Timeline(0.0)
        self.benefit_rate = benefit_rate or Timeline(c.benefit_rate)
        self.rate_rule = rate_rule or Timeline(c.rate_rule)
        self.capital_requirement = capital_requirement or Timeline(
            c.capital_requirement
        )
        self.loan_limit = loan_limit or Timeline(IncomeLimit(c.max_loan_to_income))
        self.import_price_rise = import_price_rise or Timeline(0.0)

        self.seed = seed
        self.rng = rng = np.random.default_rng(seed)
        self.quarter = 0
        self.scale = c.labour_force * 1000 / c.n_households  # people per agent
        n, f = c.n_households, c.n_firms
        #: GDP per agent, the unit in which everything below is initialised (GBP)
        self.unit = y = c.gdp * 1e6 / (c.labour_force * 1000)
        total = y * n

        # Households: jobs, pay, deposits, mortgages and shares in firms
        weights = rng.pareto(c.firm_size_exponent, f) + 1
        weights /= weights.sum()
        self.job = rng.choice(f, size=n, p=weights)
        self.job[rng.random(n) < c.unemployment] = -1
        skill = rng.lognormal(0, 0.45, n)
        self.skill = skill / skill.mean()
        wealth = rng.lognormal(0, 1.0, n)
        self.ownership = wealth / wealth.sum()
        borrowers = self.skill * (rng.random(n) < c.mortgage_holders)
        borrowers *= rng.lognormal(0, c.loan_to_income_spread, n)
        self.mortgage = c.mortgage_debt * total * borrowers / borrowers.sum()
        #: Loan each household wants, in quarters of its pay
        pay = c.wage_share * total / ((1 - c.unemployment) * n) * self.skill
        self.loan_to_wage = self.mortgage / pay

        # Firms. Prices start at 1; output per worker follows from GDP
        self.employees = np.bincount(self.job[self.job >= 0], minlength=f)
        workers = self.employees.sum()
        consumption = 1 - c.government_share - c.investment_share
        consumption += c.import_share - c.export_share
        self.tax_take = consumption * c.product_tax / (1 + c.product_tax)
        output = (1 - self.tax_take) * total
        self.productivity = output / workers
        self.firm_productivity = rng.lognormal(0, 0.10, f)
        self.firm_productivity /= (
            self.firm_productivity * self.employees
        ).sum() / workers
        self.wage = np.full(f, c.wage_share * total / workers)
        self.markup = self.productivity / self.wage[0]
        self.price = np.ones(f)
        self.expected = np.maximum(self.employees, 0.5) * (
            self.productivity * self.firm_productivity
        )
        self.share = self.expected / self.expected.sum()
        self.inventory = c.inventory_target * self.expected
        self.capital_output = c.investment_share / (c.depreciation + c.trend_growth)
        self.capital_output *= total / output
        self.capital = self.capital_output * self.expected
        self.loans = c.corporate_debt * total * self.share
        self.normal_leverage = self.loans.sum() / self.capital.sum()
        self.cash = 0.5 * self.wage * self.employees + 0.1 * y

        # Bank, government and the rest of the world
        self.bonds = c.public_debt * total
        self.bank_equity = c.bank_equity * total
        self.foreign = 0.5 * total
        self.dividends, self.bank_dividends = self._implied_dividends(total)
        deposits = self.loans.sum() + self.mortgage.sum() + self.bonds
        deposits -= self.bank_equity + self.cash.sum() + self.foreign
        deposits -= self.dividends + self.bank_dividends
        if deposits <= 0:
            raise ValueError("the starting debts leave households without deposits")
        self.deposits = deposits * self.ownership

        # Implied by the data: transfers, spending out of income, hiring efficiency
        wages = c.wage_share * total
        benefits = c.benefit_rate * wages / workers * (n - workers)
        interest = (c.policy_rate - c.deposit_spread) / 4 * self.deposits.sum()
        interest -= (c.policy_rate + c.mortgage_spread) / 4 * self.mortgage.sum()
        property_income = self.dividends + self.bank_dividends
        taxed = (1 - c.income_tax) * (wages + property_income)
        disposable = c.disposable_income_share * total
        self.transfer = max(disposable - taxed - interest - benefits, 0.0) / total
        spending = consumption * total - c.wealth_effect * self.deposits.sum()
        self.income_spent = spending / disposable
        self.smooth_income = (
            disposable * (0.5 * self.skill + 0.5 * self.ownership * n) / n
        )
        vacancies = c.vacancy_rate * n
        hires = c.job_loss_rate * workers
        self.matching = hires / np.sqrt(max(n - workers, 1) * vacancies)
        self.government = c.government_share * total
        self.exports = c.export_share * total
        demand = consumption + c.government_share + c.investment_share + c.export_share
        self.import_content = c.import_share / demand

        # Rates, expectations and shocks
        self.rate = c.policy_rate
        self.mortgage_rate = c.policy_rate + c.mortgage_spread
        self.bond_rate = c.policy_rate
        self.trend = 1.0
        self.import_price = 1.0
        self.world_price = 1.0
        self.import_ratio = self.export_ratio = 1.0  # home prices over foreign
        self.expected_growth = c.trend_growth
        self.consumer_prices = [
            (1 + c.product_tax) * (1 + c.inflation_target) ** (-lag / 4)
            for lag in range(4, 0, -1)
        ]
        self.expected_inflation = c.inflation_target
        self.shock = dict.fromkeys(("export", "import_price", "demand"), 0.0)
        self.last_output = output

    def _implied_dividends(self, total: float) -> tuple[float, float]:
        """Work out what firms and the bank pay out, from the sector accounts.

        Household income and the public deficit are both measured, so the income
        households receive from firms (dividends, rents and self-employment) is
        what makes the two agree. It also fixes the share of profit paid out.
        """
        c = self.config
        capital = self.capital.sum()
        firm_interest = (c.policy_rate + c.loan_spread) / 4 * c.corporate_debt * total
        mortgage_interest = (c.policy_rate + c.mortgage_spread) / 4 * c.mortgage_debt
        bond_interest = c.policy_rate / 4 * c.public_debt * total
        deposits = c.corporate_debt + c.mortgage_debt + c.public_debt - c.bank_equity
        household_interest = (c.policy_rate - c.deposit_spread) / 4 * deposits * total
        household_interest -= mortgage_interest * total

        profit = (1 - self.tax_take - c.wage_share) * total - firm_interest
        profit -= c.depreciation * capital
        after_tax = (1 - c.corporate_tax) * profit
        received = c.government_share + c.disposable_income_share - c.wage_share
        received -= self.tax_take + c.deficit
        received = received * total - household_interest + bond_interest
        received -= c.corporate_tax * profit
        bank = firm_interest + bond_interest - household_interest
        nominal_growth = c.trend_growth + c.inflation_target / 4
        bank = max(bank - nominal_growth * c.bank_equity * total, 0.0)
        self.payout = min(max((received - bank) / after_tax, 0.0), 1.0)
        return self.payout * after_tax, bank

    # ------------------------------------------------------------------
    # One quarter
    # ------------------------------------------------------------------

    def step(self) -> dict[str, float]:
        """Advance one quarter and return its national accounts."""
        # A fresh stream each quarter: runs that differ only in a rule then meet the
        # same random events, so their difference is the effect of the rule
        self.rng = rng = np.random.default_rng([self.seed, self.quarter])
        c, now = self.config, self.quarter
        sales_tax = self.sales_tax.at(now)
        n, f = c.n_households, c.n_firms

        for name, size in (
            ("export", c.export_shock),
            ("import_price", c.import_price_shock),
            ("demand", c.demand_shock),
        ):
            self.shock[name] = c.shock_persistence * self.shock[name]
            self.shock[name] += size * rng.standard_normal()
        self.trend *= 1 + c.trend_growth
        self.productivity *= 1 + c.trend_growth + c.productivity_shock * rng.normal()
        self.world_price *= (1 + c.inflation_target) ** 0.25
        neutral = c.neutral_real_rate + c.inflation_target
        foreign_price = self.world_price * np.exp(
            -c.exchange_rate_response * (self.rate - neutral)
        )
        self.import_price = foreign_price * np.exp(self.shock["import_price"])
        self.import_price *= 1 + self.import_price_rise.at(now)
        real_gap = self.rate - self.expected_inflation - c.neutral_real_rate
        output_per_worker = self.productivity * self.firm_productivity

        # Firms plan output from expected sales, stocks and capacity
        wanted = self.expected + c.inventory_speed * (
            c.inventory_target * self.expected - self.inventory
        )
        capacity = self.capital / self.capital_output / c.normal_utilisation
        plan = np.clip(wanted, 0, capacity)
        vacancies = self._labour_market(plan / output_per_worker)
        output = np.minimum(self.employees * output_per_worker, capacity)

        # Wages are renegotiated once a year, a quarter of firms at a time
        unemployment = 1 - self.employees.sum() / n
        slack = unemployment - c.unemployment - (vacancies / n - c.vacancy_rate)
        due = np.arange(f) % 4 == self.quarter % 4
        market_wage = self.wage @ self.employees / self.employees.sum()
        growth = (1 + self.expected_inflation) * (1 + c.trend_growth) ** 4 - 1
        growth -= c.wage_slack_response * slack
        catch_up = 0.5 * (market_wage / self.wage - 1)
        self.wage[due] *= (1 + growth + catch_up)[due]

        # The bank lends less freely when its capital is below what it aims for
        lending = self.loans.sum() + self.mortgage.sum()
        target_capital = self.capital_requirement.at(now) * c.capital_buffer
        credit = np.clip(self.bank_equity / lending / target_capital, 0, 1)

        # Household income
        employed = self.job >= 0
        pay = np.where(employed, self.wage[self.job] * self.skill, 0.0)
        paid = np.bincount(self.job[employed], weights=pay[employed], minlength=f)
        wage_bill = self.wage * self.employees
        with np.errstate(divide="ignore", invalid="ignore"):
            factor = np.where(paid > 0, wage_bill / paid, 0.0)
        pay *= np.where(employed, factor[self.job], 0.0)
        benefits = np.where(employed, 0.0, self.benefit_rate.at(now) * market_wage)
        level = self._price_level()
        nominal_trend = self.unit * self.trend * level
        transfers = (self.transfer + self.extra_transfers.at(now)) * nominal_trend
        deposit_rate = max(self.rate - c.deposit_spread, 0.0) / 4
        dividends = (self.dividends + self.bank_dividends) * self.ownership
        income_tax = self.income_tax.at(now).due(pay + dividends)
        mortgage_interest = self.mortgage_rate / 4 * self.mortgage
        income = pay + benefits + transfers + dividends + deposit_rate * self.deposits
        income -= income_tax + mortgage_interest
        household_interest = deposit_rate * self.deposits.sum()
        self.deposits += income

        # Mortgages move towards the loan a household wants and is allowed
        dearer = self.mortgage_rate - c.mortgage_spread - neutral
        limit = 4 * self.loan_limit.at(now).multiple(self.mortgage_rate)
        multiple = np.minimum(self.loan_to_wage * np.exp(-6 * dearer), limit)
        change = 0.04 * (multiple * market_wage * self.skill - self.mortgage)
        change = np.where(employed, change, np.minimum(change, 0))
        change = np.where(change > 0, credit * change, change)
        change = np.maximum(change, -np.maximum(self.deposits, 0))
        self.mortgage += change
        self.deposits += change

        # Demand, in quantities
        weight = self.share * np.exp(
            c.price_competition * (1 - self.price / (self.share @ self.price))
            + 0.03 * rng.standard_normal(f)
        )
        weight /= weight.sum()
        domestic_price = weight @ self.price
        # Buyers at home and abroad take time to change supplier
        self.import_ratio += c.trade_speed * (
            domestic_price / self.import_price - self.import_ratio
        )
        self.export_ratio += c.trade_speed * (
            domestic_price / foreign_price - self.export_ratio
        )
        imported = self.import_content * self.import_ratio**c.trade_elasticity
        imported = min(imported, 0.9)
        basket = (1 - imported) * domestic_price + imported * self.import_price

        self.smooth_income += c.income_smoothing * (income - self.smooth_income)
        spent = self.income_spent * (1 - c.consumption_rate_response * real_gap)
        budget = spent * self.smooth_income + c.wealth_effect * self.deposits
        budget = np.clip(budget * np.exp(self.shock["demand"]), 0, None)
        budget = np.minimum(budget, 0.95 * np.maximum(self.deposits, 0))
        consumption = budget / basket / (1 + sales_tax)

        desired = self.capital_output * self.expected
        desired *= np.exp(-c.investment_rate_response * real_gap)
        investment = c.depreciation * self.capital
        investment += c.investment_speed * (desired - self.capital)
        investment += c.trend_growth * self.capital
        room = self.loans < c.max_firm_leverage * basket * self.capital
        investment = np.clip(investment, 0, None)
        investment *= np.where(room, 1 - c.bank_financed * (1 - credit), 0.3)

        nominal_gdp = 4 * nominal_trend * n
        excess_debt = self.bonds / nominal_gdp - c.public_debt / 4
        purchases = self.government * self.trend * (1 - c.debt_response * excess_debt)
        extra_share = self.public_spending.at(now) - c.government_share
        purchases += extra_share * self.unit * self.trend * n
        exports = self.exports * self.trend * np.exp(self.shock["export"])
        exports *= self.export_ratio**-c.trade_elasticity

        # Goods market: customers of a firm that has sold out try the others
        uses = np.array([consumption.sum(), investment.sum(), purchases, exports])
        demand = (1 - imported) * uses.sum() * weight
        supply = output + self.inventory
        sales = np.minimum(demand, supply)
        unmet, spare = demand.sum() - sales.sum(), supply - sales
        extra = spare * min(unmet / max(spare.sum(), 1e-12), 1.0)
        sales += extra
        served = sales.sum() / demand.sum()
        # Rationed buyers get the same share of everything they wanted
        consumption, investment, uses = (
            consumption * served,
            investment * served,
            uses * served,
        )
        revenue = self.price * sales
        paid_price = revenue.sum() / sales.sum()
        cost = (1 - imported) * paid_price + imported * self.import_price
        imports = imported * uses.sum()

        # Payments by households, the government and the rest of the world
        self.deposits -= consumption * cost * (1 + sales_tax)
        product_taxes = sales_tax * cost * uses[0]
        self.foreign += self.import_price * imports - cost * uses[3]

        # Firms: interest, tax, investment, dividends and borrowing
        leverage = self.loans / (basket * self.capital)
        loan_rate = self.rate + c.loan_spread + 0.02 * leverage
        firm_interest = loan_rate / 4 * self.loans
        surplus = revenue - wage_bill - firm_interest
        profit = surplus - c.depreciation * basket * self.capital
        corporate_tax = self.profits_tax.at(now).due(np.maximum(profit, 0))
        buffer = 0.5 * wage_bill
        payout = self.payout * np.maximum(profit - corporate_tax, 0)
        payout += 0.10 * np.maximum(self.cash - 2 * buffer, 0)
        self.cash += surplus - corporate_tax - cost * investment - payout
        self.dividends = payout.sum()
        self.capital += investment - c.depreciation * self.capital
        self.inventory = supply - sales

        normal_debt = self.normal_leverage * basket * self.capital
        shortfall = np.maximum(buffer - self.cash, 0)
        shortfall += 0.05 * np.maximum(normal_debt - self.loans, 0)
        room = np.maximum(c.max_firm_leverage * basket * self.capital - self.loans, 0)
        borrowed = np.minimum(shortfall, room)
        # A firm that would fail without credit is served first; the rest wait
        borrowed = np.where(self.cash < 0, borrowed, credit * borrowed)
        repaid = np.minimum(
            0.25 * np.maximum(self.cash - buffer, 0),
            np.maximum(self.loans - normal_debt, 0),
        )
        self.loans += borrowed - repaid
        self.cash += borrowed - repaid
        failed = self.cash < 0
        losses = self.loans[failed].sum() - self.cash[failed].sum()
        self.loans[failed] = 0.0
        self.cash[failed] = 0.0

        # Bank
        mortgage_income = mortgage_interest.sum()
        bond_interest = self.bond_rate / 4 * self.bonds
        bank_profit = firm_interest.sum() + mortgage_income + bond_interest
        bank_profit -= household_interest + losses
        self.bank_equity += bank_profit
        lending = self.loans.sum() + self.mortgage.sum()
        # Profit is paid out, except what growth and the capital target call for
        nominal_growth = c.trend_growth + c.inflation_target / 4
        next_dividends = bank_profit - nominal_growth * self.bank_equity
        next_dividends += 0.06 * (self.bank_equity - target_capital * lending)
        next_dividends = max(next_dividends, 0.0)

        # Government: borrows whatever taxes do not cover, and rescues the bank
        rescue = max(0.03 * lending - self.bank_equity, 0.0)
        self.bank_equity += rescue
        taxes = income_tax.sum() + product_taxes + corporate_tax.sum()
        outlays = cost * uses[2] + benefits.sum() + transfers * n + bond_interest
        deficit = outlays - taxes
        self.bonds += deficit + rescue

        # Dividends leave firms and the bank now and reach households next quarter
        self.bank_dividends = next_dividends
        self.bank_equity -= next_dividends
        self._check_balance()

        # Expectations and prices for the next quarter
        self._learn(demand + extra, sales, output)
        self._set_prices(demand, output_per_worker)
        consumer_price = cost * (1 + sales_tax)
        self.consumer_prices.append(consumer_price)
        inflation = self.consumer_prices[-1] / self.consumer_prices[-5] - 1
        self._set_rates(inflation, slack)

        stock_change = output.sum() - sales.sum()
        gdp = revenue.sum() + paid_price * stock_change + product_taxes
        self.quarter += 1
        to_million = self.scale / 1e6
        return {
            "gdp_nominal": gdp * to_million,
            "gdp_real": output.sum() / (1 - self.tax_take) * to_million,
            "consumption_real": uses[0] * (1 + c.product_tax) * to_million,
            "consumption_nominal": cost * uses[0] * (1 + sales_tax) * to_million,
            "investment_real": uses[1] * to_million,
            "investment_nominal": cost * uses[1] * to_million,
            "government_real": uses[2] * to_million,
            "government_nominal": cost * uses[2] * to_million,
            "exports_nominal": cost * uses[3] * to_million,
            "imports_nominal": self.import_price * imports * to_million,
            "stock_change_nominal": paid_price * stock_change * to_million,
            "employee_compensation": wage_bill.sum() * to_million,
            "household_income": income.sum() * to_million,
            "cpi": consumer_price,
            "inflation": inflation,
            "unemployment": unemployment,
            "vacancies": vacancies / n,
            "wage": market_wage,
            "policy_rate": self.rate,
            "public_debt": self.bonds / gdp / 4,
            "deficit": deficit / gdp,
            "corporate_debt": self.loans.sum() / gdp / 4,
            "mortgage_debt": self.mortgage.sum() / gdp / 4,
            "bank_capital": self.bank_equity / lending,
            "credit": float(credit),
            "failures": failed.mean(),
            "rationed": 1 - served,
        }

    # ------------------------------------------------------------------
    # Parts of the quarter
    # ------------------------------------------------------------------

    def _price_level(self) -> float:
        return float(self.share @ self.price)

    def _whole(self, amounts: np.ndarray) -> np.ndarray:
        """Round to whole workers at random, so that small changes average out."""
        return np.floor(amounts + self.rng.random(len(amounts))).astype(int)

    def _labour_market(self, wanted: np.ndarray) -> float:
        """Separate, lay off and hire; return the vacancies posted."""
        c, rng = self.config, self.rng
        employed = np.flatnonzero(self.job >= 0)
        leavers = employed[rng.random(c.n_households)[employed] < c.quit_rate]
        self.job[leavers] = -1
        searching = np.flatnonzero(self.job < 0)
        self.employees = np.bincount(self.job[self.job >= 0], minlength=c.n_firms)

        gap = wanted - self.employees
        # Firms hold on to part of the staff they do not need
        surplus = np.minimum(self._whole(np.maximum(-gap, 0) * 0.5), self.employees)
        if surplus.any():
            order = rng.permutation(np.flatnonzero(self.job >= 0))
            order = order[np.argsort(self.job[order], kind="stable")]
            firm = self.job[order]
            rank = np.arange(len(order)) - np.searchsorted(firm, firm)
            self.job[order[rank < surplus[firm]]] = -1

        openings = self._whole(np.maximum(gap, 0))
        vacancies = float(openings.sum())
        matches = self.matching * np.sqrt(len(searching) * vacancies)
        hires = min(int(matches + rng.random()), len(searching), int(vacancies))
        if hires:
            places = np.repeat(np.arange(c.n_firms), openings)
            self.job[rng.choice(searching, hires, replace=False)] = rng.choice(
                places, hires, replace=False
            )
        self.employees = np.bincount(self.job[self.job >= 0], minlength=c.n_firms)
        return vacancies

    def _learn(self, demand: np.ndarray, sales: np.ndarray, output: np.ndarray) -> None:
        c = self.config
        growth = np.log(output.sum() / self.last_output)
        self.last_output = output.sum()
        self.expected_growth += 0.1 * (
            np.clip(growth, -0.05, 0.05) - self.expected_growth
        )
        outlook = 0.5 * (self.expected_growth + c.trend_growth)
        self.expected += c.demand_learning * (demand - self.expected)
        self.expected = np.maximum(
            self.expected * (1 + outlook), 0.1 * self.productivity
        )
        self.share += 0.25 * (sales / sales.sum() - self.share)
        self.share /= self.share.sum()

    def _set_prices(self, demand: np.ndarray, output_per_worker: np.ndarray) -> None:
        c = self.config
        pressure = demand / np.maximum(self.capital / self.capital_output, 1e-9) - 1
        target = self.markup * self.wage / self.productivity
        target *= (output_per_worker / self.productivity) ** -0.5
        target *= 1 + c.demand_pricing * np.clip(pressure, -0.5, 0.5)
        target *= 1 + self.expected_inflation / 4 / c.reprice_probability / 2
        changing = self.rng.random(c.n_firms) < c.reprice_probability
        self.price[changing] = target[changing]

    def _set_rates(self, inflation: float, slack: float) -> None:
        c = self.config
        self.expected_inflation = (
            c.expectation_anchor * c.inflation_target
            + (1 - c.expectation_anchor) * inflation
        )
        rule = self.rate_rule.at(self.quarter)
        self.rate = rule.rate(Economy(inflation, slack, self.rate))
        # Most mortgages are fixed for a few years, and bonds for longer
        self.mortgage_rate += 0.12 * (
            self.rate + c.mortgage_spread - self.mortgage_rate
        )
        self.bond_rate += 0.04 * (self.rate - self.bond_rate)

    def _check_balance(self) -> None:
        """Raise if money has appeared or disappeared."""
        in_transit = self.dividends + self.bank_dividends
        deposits = self.deposits.sum() + self.cash.sum() + self.foreign + in_transit
        assets = self.loans.sum() + self.mortgage.sum() + self.bonds
        if abs(deposits + self.bank_equity - assets) > 1e-6 * assets:
            raise RuntimeError(
                f"accounts do not balance in quarter {self.quarter}: "
                f"{deposits + self.bank_equity:.6g} against {assets:.6g}"
            )


def simulate(
    config: UKEconomyConfig | None = None,
    quarters: int = 100,
    seed: int = 0,
    burn_in: int = 40,
    **rules: Unpack[UKEconomyRules],
) -> dict[str, np.ndarray]:
    """Run the economy and return each series as an array of length ``quarters``.

    The first ``burn_in`` quarters let the firms settle and are dropped. The
    dates of the *rules* count from the end of the burn-in, and what a rule usually
    says applies during it.
    """
    economy = UKEconomy(config, seed, **delay_all(rules, burn_in))
    rows = [economy.step() for _ in range(burn_in + quarters)][burn_in:]
    return {name: np.array([row[name] for row in rows]) for name in rows[0]}
