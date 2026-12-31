"""The two Farmer models against the numbers published in their papers."""

from __future__ import annotations

import numpy as np
import pytest

from companies_house_abm.abm.farmer import imitation, leverage_cycle
from companies_house_abm.abm.farmer.imitation import ImitationConfig
from companies_house_abm.abm.farmer.leverage_cycle import LeverageCycleConfig


class TestLeverageCycle:
    def test_equilibrium_does_not_move(self) -> None:
        config = LeverageCycleConfig()
        state = leverage_cycle.fixed_point(config)
        np.testing.assert_allclose(leverage_cycle.step(state, config), state)
        assert config.equilibrium_leverage == pytest.approx(10)

    def test_small_bank_settles(self) -> None:
        result = leverage_cycle.simulate(LeverageCycleConfig(equity_target=1e-5))
        assert not result.collapsed
        assert result.price[-1] == pytest.approx(25, rel=1e-3)
        assert result.target_leverage[-1] == pytest.approx(10, rel=1e-2)

    def test_large_bank_cycles_without_outside_shocks(self) -> None:
        result = leverage_cycle.simulate(LeverageCycleConfig(), years=500)
        assert not result.collapsed
        price = result.price[len(result.price) // 3 :]
        assert price.max() / price.min() > 1.4
        # Paper: a cycle of about 15 years
        spectrum = np.abs(np.fft.rfft(price - price.mean(), 8 * len(price)))
        frequency = np.fft.rfftfreq(8 * len(price), 0.1)
        band = (frequency > 1 / 60) & (frequency < 1 / 2)
        years = 1 / frequency[band][spectrum[band].argmax()]
        assert 12 < years < 20

    def test_critical_leverage_does_not_depend_on_cyclicality(self) -> None:
        values = [
            leverage_cycle.critical_leverage(LeverageCycleConfig(cyclicality=b))
            for b in (-0.5, 0.0, 0.5)
        ]
        assert values == pytest.approx([values[0]] * 3, rel=1e-3)
        assert values[0] == pytest.approx(8.84, abs=0.05)

    def test_stability_changes_at_the_critical_leverage(self) -> None:
        config = LeverageCycleConfig()
        calm = leverage_cycle.leading_eigenvalue(config.with_equilibrium_leverage(8))
        cycling = leverage_cycle.leading_eigenvalue(
            config.with_equilibrium_leverage(10)
        )
        assert calm == pytest.approx(1, abs=1e-6)
        assert cycling > 1.001


class TestImitation:
    @pytest.mark.parametrize("interaction_time", [20, 50])
    def test_simultaneous_copying_matches_the_formula(
        self, interaction_time: int
    ) -> None:
        config = ImitationConfig(interaction_time=interaction_time, simultaneous=True)
        result = imitation.simulate(config, steps=300 * interaction_time)
        settled = result.savings_rate[len(result.savings_rate) // 4 :].mean()
        predicted = imitation.predicted_savings_rate(interaction_time, 0.05)
        assert settled == pytest.approx(predicted, abs=0.015)

    def test_looking_less_often_raises_saving(self) -> None:
        rates = [
            imitation.simulate(
                ImitationConfig(interaction_time=time), steps=200 * time
            ).savings_rate[50 * time :]
            for time in (5, 20, 100)
        ]
        means = [rate.mean() for rate in rates]
        assert means == sorted(means)
        assert means[-1] < 0.45

    def test_rich_and_poor_emerge_above_the_critical_time(self) -> None:
        # Paper: output 10.15 and consumption 4.99, close to the best possible
        config = ImitationConfig(interaction_time=500)
        result = imitation.simulate(config, steps=60_000)
        late = slice(20_000, None)
        assert result.output[late].mean() == pytest.approx(10.15, rel=0.05)
        assert result.consumption[late].mean() == pytest.approx(4.99, rel=0.03)
        assert result.output[late].std() > 0.3
        rates = result.final_savings_rates
        assert (rates < 0.35).any()
        assert (rates > 0.60).any()

    def test_a_sparse_network_runs(self) -> None:
        config = ImitationConfig(interaction_time=20, link_probability=0.1)
        result = imitation.simulate(config, steps=1000)
        assert np.all(np.isfinite(result.output))
        assert np.all(result.final_savings_rates >= 0)
        assert np.all(result.final_savings_rates <= 1)
