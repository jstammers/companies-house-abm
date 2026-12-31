"""Refresh the stored UK history that uk-data uses when a source is unavailable.

Usage::

    uv run python scripts/refresh_historical_data.py

Series whose source cannot be reached keep their stored values and are listed.
Stored quarters missing from the new download are kept, so that history is only
ever extended or corrected.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from uk_data.adapters.historical_quarterly import _REGISTRY, fetch_history

STORED = (
    Path(__file__).resolve().parents[1]
    / "packages/uk-data/src/uk_data/data/historical_fallbacks.json"
)
FIRST_QUARTER = "1997Q1"


def main() -> int:
    stored = json.loads(STORED.read_text(encoding="utf-8"))
    for key in _REGISTRY:
        history = fetch_history(key, FIRST_QUARTER)
        if history.quality == "fallback":
            print(f"{key:22} KEPT stored values")
            continue
        fresh = {row["quarter"]: float(f"{row['value']:.10g}") for row in history.rows}
        stored[key] = dict(sorted((stored.get(key, {}) | fresh).items()))
        print(f"{key:22} {history.quality:8} {min(fresh)} to {max(fresh)}")
    STORED.write_text(json.dumps(stored, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
