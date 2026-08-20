from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from .models import Holding


REQUIRED_COLUMNS = {
    "source_date",
    "etf_code",
    "stock_code",
    "stock_name",
    "shares",
    "weight",
    "close",
}


def load_holdings_csv(path: Path) -> list[Holding]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        columns = set(reader.fieldnames or [])
        missing = REQUIRED_COLUMNS - columns
        if missing:
            raise ValueError(f"CSV missing required columns: {', '.join(sorted(missing))}")

        holdings = []
        for row in reader:
            close = _to_float(row["close"])
            shares = _to_float(row["shares"])
            market_value = _to_float(row.get("market_value", "")) or shares * close
            holdings.append(
                Holding(
                    source_date=date.fromisoformat(row["source_date"]),
                    etf_code=row["etf_code"].strip(),
                    etf_name=row.get("etf_name", "").strip(),
                    stock_code=row["stock_code"].strip(),
                    stock_name=row["stock_name"].strip(),
                    shares=shares,
                    weight=_to_float(row["weight"]),
                    close=close,
                    market_value=market_value,
                    sector=row.get("sector", "").strip(),
                )
            )
    return holdings


def _to_float(value: str | None) -> float:
    if value is None:
        return 0.0
    text = value.strip().replace(",", "")
    if not text:
        return 0.0
    return float(text)

