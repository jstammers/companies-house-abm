"""Pytest configuration and fixtures."""

import datetime
import inspect
import sys
from collections.abc import Generator
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

from uk_data.utils import http as _http


def pytest_sessionstart(session: pytest.Session) -> None:
    """Rebuild optional merge-ref Pydantic models with a runtime datetime namespace.

    The PR CI runs against GitHub's pull-request merge ref, which can include the
    ``uk_data`` package from the base branch even when it is not present in this
    branch checkout. Those models use postponed annotations with
    ``datetime.date`` but import ``datetime`` only under ``TYPE_CHECKING``,
    which leaves the runtime namespace incomplete for Pydantic validation.

    When ``uk_data.api.models`` is importable, rebuild the affected models with
    the real ``datetime`` module injected. This keeps the test environment
    stable across the branch-only and merge-ref layouts without affecting
    branches where ``uk_data`` is absent.
    """
    try:
        from uk_data.api import models as uk_models  # noqa: PLC0415
    except ImportError:
        return

    for _, model in inspect.getmembers(uk_models, inspect.isclass):
        if model.__module__ == uk_models.__name__ and issubclass(model, BaseModel):
            model.model_rebuild(_types_namespace={"datetime": datetime})


@pytest.fixture(autouse=True)
def reset_typer_force_terminal() -> Generator[None]:
    """Reset typer.rich_utils.FORCE_TERMINAL before each test.

    When FORCE_COLOR=1 is set in CI, the first CLI ``--help`` invocation
    imports ``typer.rich_utils`` which sets the module-level constant
    ``FORCE_TERMINAL = True`` at import time.  Because Python caches imported
    modules, this value persists for the rest of the test session.  Later
    tests that attempt to suppress colours via ``CliRunner(env={"FORCE_COLOR":
    None})`` patch ``os.environ`` too late: ``_get_rich_console()`` already
    reads the cached ``FORCE_TERMINAL = True``, causing Rich to inject ANSI
    escape codes that split option names such as ``--zip-dir`` across multiple
    sequences, breaking ``"zip-dir" in result.stdout`` assertions.

    This fixture resets ``FORCE_TERMINAL`` to ``None`` before every test so
    that each CLI invocation creates a console that auto-detects terminal
    capabilities from the (possibly patched) environment rather than using the
    stale cached value.
    """
    ru = sys.modules.get("typer.rich_utils")
    old = getattr(ru, "FORCE_TERMINAL", None) if ru is not None else None
    if ru is not None:
        ru.FORCE_TERMINAL = None  # type: ignore[attr-defined]
    yield
    if ru is not None:
        ru.FORCE_TERMINAL = old  # type: ignore[attr-defined]


@pytest.fixture
def sample_data() -> dict[str, str]:
    """Provide sample data for tests."""
    return {"key": "value"}


@pytest.fixture(autouse=True)
def _no_network(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep unit tests offline, and skip the waits between download retries."""
    if request.node.get_closest_marker("integration"):
        return

    def refuse(_transport: object, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"unit tests are offline: {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(_http, "time", SimpleNamespace(sleep=lambda _seconds: None))
