# Settings

Every setting is defined once, in `companies_house_abm/abm/config.py`, with its type, its
usual value and what it means. The [list below](#all-settings) comes from there.

A model takes its settings when it is created:

```python
from companies_house_abm.abm import ModelConfig, Simulation
from companies_house_abm.abm.config import FirmConfig

result = Simulation(ModelConfig(firms=FirmConfig(sample_size=500))).run(periods=40)
```

They stay the same during a run. Taxes, lending limits and other rules can change: see
[Policies](policies.md).

## Settings in a file

A file has the same names, and only needs the settings that differ from the usual ones:

```yaml
simulation:
  periods: 80
firm_behavior:
  price_markup: 0.20
```

```bash
uv run companies_house_abm run-simulation --config my_settings.yml
```

`load_config(path)` reads a file and `save_config(config, path)` writes one. A name that is
not a setting, or a value of the wrong type, is an error that says which one it is.

Without a path, `load_config()` reads `config/model_parameters.yml`. That file only holds the
[measured firms](firm-data-analysis.md), so it differs from `ModelConfig()` in
`firms.profiles` and in nothing else.

## Add a setting

Add a field with a description to the class that it belongs to, and read it where it is
needed, for example with `self.config.firm_behavior.price_markup` in an agent. Files, the
[simulator](running-models.md#in-the-browser) and this page then know it too. A test fails if nothing reads
a setting.

The toy UK economy, Farmer's models and the market crash model have settings of their own, in
`UKEconomyConfig`, in each of Farmer's models and under `financial_market`.

## All settings

::: companies_house_abm.abm.config
    options:
      show_root_heading: false
      show_root_toc_entry: false
      show_source: false
      show_signature: false
      members_order: source
      heading_level: 3
