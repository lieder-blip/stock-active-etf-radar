from __future__ import annotations

from datetime import date
from typing import Any

from ..models import FetchedSnapshot, Holding
from . import (
    FetchError,
    JsonClient,
    PermanentFetchError,
    SnapshotUnavailableError,
    derive_value_and_close,
    iso_date,
    number,
)
from .http import UrllibJsonClient


API_URL = "https://www.capitalfund.com.tw/CFWeb/api/etf/buyback"


class CapitalFetcher:
    provider = "capital"

    def __init__(self, client: JsonClient | None = None) -> None:
        self.client = client or UrllibJsonClient()

    def fetch(
        self,
        etf_code: str,
        etf_name: str,
        source_config: dict[str, Any],
        pcf_date: date | None = None,
    ) -> FetchedSnapshot:
        requested = pcf_date or date.today()
        fund_id = source_config.get("fund_id")
        if fund_id is None:
            raise PermanentFetchError(f"{etf_code}: capital source requires fund_id")
        payload = self.client.post_json(
            API_URL,
            {"fundId": int(fund_id), "date": requested.strftime("%Y/%m/%d")},
        )
        return parse_capital(payload, etf_code, etf_name)


def parse_capital(payload: dict[str, Any], etf_code: str, etf_name: str) -> FetchedSnapshot:
    if payload.get("code") != 200 or not isinstance(payload.get("data"), dict):
        message = str(payload.get("message") or "unsuccessful response")
        if payload.get("code") == 400 and "沒有查詢到" in message:
            raise SnapshotUnavailableError(f"{etf_code}: {message}")
        raise FetchError(f"{etf_code}: capital returned {message}")
    data = payload["data"]
    pcf = data.get("pcf") or {}
    source_date = iso_date(pcf.get("date2"))
    pcf_date = iso_date(pcf.get("date1"))
    fund_nav = number(pcf.get("nav"))
    holdings: list[Holding] = []

    for row in data.get("stocks") or []:
        shares = number(row.get("share"))
        if shares <= 0:
            continue
        weight = number(row.get("weight"))
        market_value, close = derive_value_and_close(
            shares=shares, weight=weight, fund_nav=fund_nav
        )
        holdings.append(
            Holding(
                source_date=source_date,
                etf_code=etf_code,
                etf_name=etf_name,
                stock_code=str(row.get("stocNo") or "").strip(),
                stock_name=str(row.get("stocName") or "").strip(),
                shares=shares,
                weight=weight,
                close=close,
                market_value=market_value,
                sector="",
            )
        )

    return FetchedSnapshot(
        provider="capital",
        source_date=source_date,
        pcf_date=pcf_date,
        etf_code=etf_code,
        etf_name=etf_name,
        holdings=holdings,
        raw_payload=payload,
    )
