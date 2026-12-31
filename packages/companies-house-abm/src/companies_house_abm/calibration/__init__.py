"""Calibration layer for the Companies House ABM.

Turns externally-sourced data (fetched by :mod:`uk_data`) and Companies House
firm accounts into the :class:`~companies_house_abm.abm.config.ModelConfig`
consumed by the model, and tunes model parameters against calibration targets.

Submodules:

- :mod:`~companies_house_abm.calibration.from_data` — translate ONS/BoE/HMRC/Land
  Registry data into `ModelConfig` parameters (``calibrate_*``).
- :mod:`~companies_house_abm.calibration.firm_profiles` — profile Companies House
  firm accounts and fit per-sector distributions.
- :mod:`~companies_house_abm.calibration.input_output` — sector production
  relations from the published ONS input-output table.
- :mod:`~companies_house_abm.calibration.scenarios` — build historical scenarios
  from `uk_data` quarterly series.
- :mod:`~companies_house_abm.calibration.sweep` — parameter sweeps and
  sensitivity analysis over the model.

Raw data retrieval lives in :mod:`uk_data`, not here. This is the only layer
that connects the two: the model, reporting and web app never import a data
source.
"""

from __future__ import annotations

from companies_house_abm.calibration.firm_profiles import run_profile_pipeline
from companies_house_abm.calibration.from_data import (
    calibrate_banks,
    calibrate_government,
    calibrate_households,
    calibrate_housing,
    calibrate_io_sectors,
    calibrate_model,
)
from companies_house_abm.calibration.input_output import input_output_table
from companies_house_abm.calibration.scenarios import build_uk_2013_2024
from companies_house_abm.calibration.sweep import (
    SweepResult,
    SweepSummary,
    parameter_sweep,
    sensitivity_analysis,
)

__all__ = [
    "SweepResult",
    "SweepSummary",
    "build_uk_2013_2024",
    "calibrate_banks",
    "calibrate_government",
    "calibrate_households",
    "calibrate_housing",
    "calibrate_io_sectors",
    "calibrate_model",
    "input_output_table",
    "parameter_sweep",
    "run_profile_pipeline",
    "sensitivity_analysis",
]
