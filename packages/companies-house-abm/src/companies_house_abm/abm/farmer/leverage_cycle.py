"""The Basel leverage cycle (Aymanns, Caccioli, Farmer and Tan, 2016).

A bank and a value-investing fund share one risky asset. The bank follows a
Value-at-Risk rule: when prices have been calm it perceives less risk, borrows
more and buys, which pushes the price up. When the price slips, perceived risk
jumps, the bank must sell, and its own selling makes prices fall further. The
result is a slow boom and a sudden crash about every 10 to 15 years, without any
outside shock.

The policy question is the cyclicality ``b`` of the leverage rule: ``-0.5`` is
Basel II Value-at-Risk, ``0`` is a constant leverage limit, and positive values
are countercyclical.

Equation numbers refer to "Taming the Basel leverage cycle", Journal of Financial
Stability 27, 263-277 (arXiv:1507.04136).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np


@dataclass(frozen=True)
class LeverageCycleConfig:
    """Parameters of the model; the defaults are the paper's macroprudential case.

    ``risk_level`` is the value used in the paper's figures (0.01). Its Table 1
    prints 0.075, which would put the equilibrium leverage at 75.
    """

    time_step: float = 0.1  # tau, years
    volatility_memory: float = 0.5  # delta, per year
    var_horizon: float = 0.1  # t_VaR, years
    risk_offset: float = 1e-6  # sigma_0 squared
    cyclicality: float = -0.5  # b
    risk_level: float = 0.01  # alpha
    equity_target: float = 2.27  # E bar; 1e-5 makes the bank negligible
    bank_weight: float = 0.3  # w_B
    leverage_speed: float = 9.5  # theta, per year
    equity_speed: float = 10.0  # eta, per year
    fundamental_value: float = 25.0  # mu
    mean_reversion: float = 0.1  # rho, per year
    initial_fund_weight: float = 0.5  # w_F(0)
    noise: bool = False
    garch_base: float = 1e-3  # a_0
    garch_error: float = 0.016  # a_1
    garch_persistence: float = 0.87  # b_1

    @property
    def equilibrium_leverage(self) -> float:
        """Leverage at the fixed point (equation 7)."""
        return self.risk_level * self.risk_offset**self.cyclicality

    def with_equilibrium_leverage(self, leverage: float) -> LeverageCycleConfig:
        """Return a copy whose risk level gives this equilibrium leverage."""
        level = leverage / self.risk_offset**self.cyclicality
        return replace(self, risk_level=level)


@dataclass(frozen=True)
class LeverageCycleResult:
    """Yearly time axis with the simulated price, leverage and perceived risk."""

    years: np.ndarray
    price: np.ndarray
    target_leverage: np.ndarray
    perceived_risk: np.ndarray
    collapsed: bool


def fixed_point(config: LeverageCycleConfig) -> np.ndarray:
    """Return the equilibrium state (equation 6).

    The state is perceived variance, fund weight, price, the bank's share of the
    asset, bank liabilities and the previous price.
    """
    leverage = config.equilibrium_leverage
    equity, price = config.equity_target, config.fundamental_value
    share = leverage * equity * config.bank_weight / price
    return np.array(
        [
            0.0,
            config.initial_fund_weight,
            price,
            share,
            (leverage - 1.0) * equity,
            price,
        ]
    )


def step(
    state: np.ndarray, config: LeverageCycleConfig, shock: float = 0.0
) -> np.ndarray:
    """Advance the state by one time step (equations 5a to 5f)."""
    variance, fund_weight, price, share, liabilities, previous_price = state
    tau, w_b = config.time_step, config.bank_weight

    assets = price * share / w_b
    equity = assets - liabilities
    target = config.risk_level * (variance + config.risk_offset) ** config.cyclicality
    adjustment = tau * config.leverage_speed * (target * equity - assets)
    new_equity = tau * config.equity_speed * (config.equity_target - equity)
    bank_cash = (1 - w_b) * share * price / w_b + new_equity
    fund_cash = (1 - fund_weight) * (1 - share) * price / fund_weight - new_equity

    log_return = np.log(price / previous_price) * config.var_horizon / tau
    memory = tau * config.volatility_memory
    next_variance = (1 - memory) * variance + memory * log_return**2
    pull = tau * config.mean_reversion * (config.fundamental_value - price)
    next_weight = fund_weight + fund_weight / price * (pull + np.sqrt(tau) * shock)
    next_price = (w_b * (bank_cash + adjustment) + next_weight * fund_cash) / (
        1 - w_b * share - (1 - share) * next_weight
    )
    next_share = w_b * (share * next_price + bank_cash + adjustment) / next_price
    return np.array(
        [
            next_variance,
            next_weight,
            next_price,
            next_share,
            liabilities + adjustment,
            price,
        ]
    )


def leading_eigenvalue(config: LeverageCycleConfig) -> float:
    """Return the modulus of the leading eigenvalue at the fixed point.

    Above 1 the equilibrium is unstable and leverage cycles appear. A stable
    equilibrium gives exactly 1, not less, because the fund's initial weight is a
    free constant and the map is neutral in that direction.
    """
    state = fixed_point(config)
    size = 1e-6 * np.maximum(np.abs(state), 1.0)
    size[0] = 1e-10  # perceived variance is itself tiny
    columns = [
        (step(state + bump, config) - step(state - bump, config)) / (2 * bump.sum())
        for bump in np.diag(size)
    ]
    return float(np.abs(np.linalg.eigvals(np.column_stack(columns))).max())


def critical_leverage(config: LeverageCycleConfig) -> float:
    """Return the equilibrium leverage above which leverage cycles appear."""
    low, high = 1.01, 60.0
    for _ in range(40):
        middle = (low + high) / 2
        if leading_eigenvalue(config.with_equilibrium_leverage(middle)) > 1 + 1e-7:
            high = middle
        else:
            low = middle
    return (low + high) / 2


def simulate(
    config: LeverageCycleConfig | None = None, years: float = 300.0, seed: int = 0
) -> LeverageCycleResult:
    """Simulate the model from just beside its equilibrium.

    The run stops early, with ``collapsed`` set, if the price diverges or the bank
    fails, which the paper calls global instability.
    """
    config = config or LeverageCycleConfig()
    rng = np.random.default_rng(seed)
    state = fixed_point(config)
    state[5] *= 0.99  # a 1% price change starts the dynamics
    noise_variance = config.garch_base / (
        1 - config.garch_error - config.garch_persistence
    )
    path = []
    collapsed = False
    for _ in range(round(years / config.time_step)):
        shock = 0.0
        if config.noise:
            shock = np.sqrt(noise_variance) * rng.standard_normal()
            noise_variance = (
                config.garch_base
                + config.garch_error * shock**2
                + config.garch_persistence * noise_variance
            )
        with np.errstate(all="ignore"):
            state = step(state, config, shock)
        if not np.all(np.isfinite(state)) or not 0 < state[2] < 1e6 or state[1] <= 0:
            collapsed = True
            break
        path.append(state)
    history = np.array(path).reshape(-1, 6)
    variance = history[:, 0]
    return LeverageCycleResult(
        years=config.time_step * np.arange(1, len(history) + 1),
        price=history[:, 2],
        target_leverage=config.risk_level
        * (variance + config.risk_offset) ** config.cyclicality,
        perceived_risk=np.sqrt(variance),
        collapsed=collapsed,
    )
