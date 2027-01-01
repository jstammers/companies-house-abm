"""Labor market for the ABM.

Firms post vacancies with offered wages; unemployed households search
for jobs.  Matching occurs with frictions controlled by the matching
efficiency parameter.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from companies_house_abm.abm.agents.firm import Firm
from companies_house_abm.abm.agents.household import Household
from companies_house_abm.abm.config import ModelConfig
from companies_house_abm.abm.markets.base import BaseMarket

if TYPE_CHECKING:
    from typing import Any

    from mesa.agentset import AbstractAgentSet

    from companies_house_abm.abm.base import ConfiguredModel


class LaborMarket(BaseMarket[ModelConfig]):
    """The labor market.

    Attributes:
        total_employed: Number of employed households after clearing.
        total_unemployed: Number of unemployed households.
        unemployment_rate: Fraction of labour force unemployed.
        average_wage: Economy-wide average wage.
        total_matches: Matches formed this period.
        total_separations: Separations this period.
    """

    def __init__(self, model: ConfiguredModel[ModelConfig]) -> None:
        super().__init__(model)
        self.total_employed: int = 0
        self.total_unemployed: int = 0
        self.unemployment_rate: float = 0.0
        self.average_wage: float = 0.0
        self.total_matches: int = 0
        self.total_separations: int = 0

    def clear(self) -> dict[str, Any]:
        """Clear the labor market.

        1. Firms lay off workers they do not need, and failed firms all of them.
        2. Exogenous separations.
        3. Firms post vacancies (already set by their step).
        4. Unemployed households search.
        5. Match job-seekers to vacancies.
        6. Update wages.

        Returns:
            Aggregate labour market outcomes.
        """
        firms = self.model.agents_of_type(Firm)
        households = self.model.agents_of_type(Household)
        self.total_separations = 0
        self._layoffs(firms, households)
        self._exogenous_separations(households)
        self.total_matches = self._match(firms, households)
        self._update_statistics(households)
        return self.get_state()

    def _layoffs(
        self, firms: AbstractAgentSet[Firm], households: AbstractAgentSet[Household]
    ) -> None:
        """Lay off the workers that firms no longer need, chosen at random."""
        leaving = {
            firm: firm.employees if firm.bankrupt else firm.layoffs for firm in firms
        }
        if not any(leaving.values()):
            return
        workers = [h for h in households if h.employed]
        for i in self.model.rng.permutation(len(workers)):
            employer = workers[i].employer
            if employer is not None and leaving[employer] > 0:
                leaving[employer] -= 1
                self._separate(workers[i])

    def _exogenous_separations(self, households: AbstractAgentSet[Household]) -> None:
        """Randomly separate some employed workers from their firms."""
        sep_rate = self.config.labor_market.separation_rate
        for hh in households:
            if hh.employed and self.model.rng.random() < sep_rate:
                self._separate(hh)

    def _separate(self, household: Household) -> None:
        """Separate a household from their employer."""
        if household.employer is not None:
            household.employer.fire(1, household.wage)
        household.become_unemployed()
        self.total_separations += 1

    def _match(
        self, firms: AbstractAgentSet[Firm], households: AbstractAgentSet[Household]
    ) -> int:
        """Match job-seekers to vacancies.

        Every vacancy has the same chance of being filled. If firms hired one after
        another, those at the back of the list would never find anyone when workers
        are scarce.

        Returns:
            Number of new matches formed.
        """
        efficiency = self.config.labor_market.matching_efficiency
        stickiness = self.config.labor_market.wage_stickiness
        rng = self.model.rng

        vacancies = [
            firm for firm in firms if not firm.bankrupt for _ in range(firm.vacancies)
        ]
        seekers = [h for h in households if h.is_searching(rng)]
        if not vacancies or not seekers:
            return 0
        vacancies = [vacancies[i] for i in rng.permutation(len(vacancies))]
        seekers = [h for h in seekers if rng.random() <= efficiency]

        matches = 0
        for firm, hh in zip(vacancies, seekers, strict=False):
            # Wage is sticky: blend firm's offered wage with market
            wage = firm.wage_rate
            if self.average_wage > 0:
                wage = stickiness * self.average_wage + (1 - stickiness) * wage
            firm.hire(1, wage)
            hh.become_employed(firm, wage)
            matches += 1
        return matches

    def _update_statistics(self, households: AbstractAgentSet[Household]) -> None:
        """Update aggregate labour market statistics."""
        employed = [h for h in households if h.employed]
        total = len(households)
        self.total_employed = len(employed)
        self.total_unemployed = total - self.total_employed
        self.unemployment_rate = self.total_unemployed / total if total > 0 else 0.0
        wages = [h.wage for h in employed if h.wage > 0]
        self.average_wage = sum(wages) / len(wages) if wages else 0.0

    def get_state(self) -> dict[str, Any]:
        """Return labour market statistics."""
        return {
            "total_employed": self.total_employed,
            "total_unemployed": self.total_unemployed,
            "unemployment_rate": self.unemployment_rate,
            "average_wage": self.average_wage,
            "total_matches": self.total_matches,
            "total_separations": self.total_separations,
        }
