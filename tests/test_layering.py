"""Keep data sources separate from the model library.

Data flows one way: ``uk_data`` and ``companies_house`` fetch it,
``companies_house_abm.calibration`` turns it into model inputs, and the model,
reporting and web app only see those inputs. Imports are read from the source,
so ones made inside functions count too.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGES = Path(__file__).parents[1] / "packages"
ABM = PACKAGES / "companies-house-abm/src/companies_house_abm"
UK_DATA = PACKAGES / "uk-data/src/uk_data"
COMPANIES_HOUSE = PACKAGES / "companies-house/src/companies_house"

DATA_SOURCES = ("uk_data", "companies_house", "urllib.request", "httpx", "requests")


def _imports(root: Path) -> list[tuple[str, str]]:
    """Return (location, dotted name) for every import under *root*."""
    found = []
    for path in sorted(root.rglob("*.py")) if root.is_dir() else [root]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, f"{path}: relative import"
                names = [f"{node.module}.{alias.name}" for alias in node.names]
            else:
                continue
            where = f"{path.relative_to(PACKAGES)}:{node.lineno}"
            found += [(where, name) for name in names]
    assert found, f"no imports found under {root}"
    return found


def _violations(root: Path, forbidden: tuple[str, ...]) -> list[str]:
    return [
        f"{where} imports {name}"
        for where, name in _imports(root)
        if any(name == f or name.startswith(f"{f}.") for f in forbidden)
    ]


@pytest.mark.parametrize("layer", ["abm", "reporting", "webapp", "cli.py"])
def test_only_calibration_imports_data_sources(layer):
    assert _violations(ABM / layer, DATA_SOURCES) == []


def test_model_does_not_depend_on_the_layers_above_it():
    above = ("calibration", "reporting", "webapp", "cli")
    forbidden = tuple(f"companies_house_abm.{layer}" for layer in above)
    assert _violations(ABM / "abm", forbidden) == []


def test_the_runner_knows_no_model():
    assert _violations(ABM / "reporting/runs.py", ("companies_house_abm",)) == []
    models = tuple(
        f"companies_house_abm.abm.{path.stem}"
        for path in (ABM / "abm").iterdir()
        if path.stem != "timeline"
    )
    assert _violations(ABM / "reporting/policy.py", models) == []


@pytest.mark.parametrize("source", [UK_DATA, COMPANIES_HOUSE], ids=lambda p: p.name)
def test_data_sources_do_not_depend_on_the_model(source):
    assert _violations(source, ("companies_house_abm",)) == []


def test_calibration_uses_only_public_data_functions():
    private = [
        f"{where} imports {name}"
        for where, name in _imports(ABM / "calibration")
        if name.startswith(DATA_SOURCES)
        and any(part.startswith("_") for part in name.split("."))
    ]
    assert private == []
