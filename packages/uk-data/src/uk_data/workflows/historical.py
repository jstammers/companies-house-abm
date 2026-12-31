"""Historical quarterly series as :class:`~uk_data.models.TimeSeries`.

:class:`HistoricalAdapter` coordinates the low-level quarterly fetchers in
:mod:`uk_data.adapters.historical_quarterly` to return a
:class:`~uk_data.models.TimeSeries` for any supported historical series.

It combines several sources, so it is a workflow and not a source adapter.
"""

from __future__ import annotations

from uk_data.adapters.historical_quarterly import (
    _HISTORICAL_SERIES_IDS,
    _REGISTRY,
    fetch_history,
)
from uk_data.models import series_from_observations


class HistoricalAdapter:
    """Orchestration adapter for historical quarterly data.

    Coordinates the low-level quarterly fetchers in
    :mod:`uk_data.adapters.historical_quarterly` to return a
    :class:`~uk_data.models.TimeSeries` for any supported historical series.

    Supported series (pass as *series_id*):

    - ``"hpi"`` — UK average house prices (GBP, quarterly).
    - ``"bank_rate"`` — End-of-quarter Bank Rate (%).
    - ``"mortgage_rate"`` — Quarterly effective household lending rate (%).
    - ``"earnings_index"`` — Average Weekly Earnings index (index, quarterly).
    - ``"transactions"`` — Quarterly residential property transactions (count).
    - ``"mortgage_approvals"`` — Quarterly mortgage approvals for purchase (count).
    - National accounts, prices and labour market series from the ONS, such as
      ``"gdp_real"``, ``"cpi"`` and ``"unemployment"``. See
      :meth:`available_series` for the full list.

    ``metadata["source_quality"]`` is ``"live"``, ``"derived"`` or ``"fallback"``.

    Example::

        >>> from uk_data.workflows.historical import HistoricalAdapter
        >>> adapter = HistoricalAdapter()
        >>> ts = adapter.fetch_series("bank_rate", start="2020Q1", end="2020Q4")
        >>> ts.source
        'historical'
    """

    def available_series(self) -> list[str]:
        """Return the list of supported historical series IDs."""
        return list(_HISTORICAL_SERIES_IDS)

    def fetch_series(self, series_id: str, **kwargs: object):  # type: ignore[return]
        """Fetch a historical quarterly time series.

        Args:
            series_id: One of the supported series IDs returned by
                :meth:`available_series`.
            **kwargs: Optional overrides:

                - ``concept`` — canonical concept name for the returned
                  :class:`~uk_data.models.TimeSeries` (defaults to
                  *series_id*).
                - ``start`` — first quarter inclusive (default ``"2013Q1"``).
                - ``end`` — last quarter inclusive (default: the latest one).

        Returns:
            A :class:`~uk_data.models.TimeSeries` with quarterly frequency.

        Raises:
            ValueError: If *series_id* is not supported.
        """
        if series_id not in _REGISTRY:
            msg = f"Unsupported historical series: {series_id!r}"
            raise ValueError(msg)
        concept = str(kwargs.get("concept", series_id.lower()))
        start = str(kwargs.get("start", "2013Q1"))
        end = kwargs.get("end")
        spec = _REGISTRY[series_id]
        history = fetch_history(series_id, start, None if end is None else str(end))
        return series_from_observations(
            series_id=concept,
            name=spec.name,
            frequency="Q",
            units=spec.units,
            seasonal_adjustment="SA" if spec.seasonally_adjusted else "NSA",
            geography="UK",
            observations=history.rows,
            source="historical",
            source_series_id=series_id,
            date_key="quarter",
            metadata={"source_quality": history.quality},
        )
