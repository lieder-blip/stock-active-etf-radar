from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True)
class Holding:
    source_date: date
    etf_code: str
    etf_name: str
    stock_code: str
    stock_name: str
    shares: float
    weight: float
    close: float
    market_value: float
    sector: str


@dataclass(frozen=True)
class HoldingDelta:
    source_date: date
    previous_date: date
    etf_code: str
    etf_name: str
    stock_code: str
    stock_name: str
    sector: str
    shares_delta: float
    weight_delta: float
    estimated_trade_value: float


@dataclass(frozen=True)
class FetchedSnapshot:
    """One issuer's normalized PCF snapshot plus its auditable raw response."""

    provider: str
    source_date: date
    pcf_date: date
    etf_code: str
    etf_name: str
    holdings: list[Holding]
    raw_payload: dict[str, Any]
    warnings: tuple[str, ...] = ()
