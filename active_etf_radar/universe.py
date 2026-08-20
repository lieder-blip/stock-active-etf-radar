from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_etf_config(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"ETF config not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    etfs = data.get("etfs")
    if not isinstance(etfs, list):
        raise ValueError(f"ETF config must contain an etfs array: {path}")
    return etfs


def load_etf_universe(path: Path) -> dict[str, str]:
    """Load the confirmed active-ETF list as {etf_code: etf_name}.

    Returns an empty dict if the config file is missing, so coverage
    falls back to inferring the universe from the ingested snapshot
    instead of failing the whole report.
    """
    if not path.exists():
        return {}
    return {etf["code"]: etf.get("name", "") for etf in load_etf_config(path)}
