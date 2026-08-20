from __future__ import annotations

from datetime import date
from typing import Any

from ..models import FetchedSnapshot, Holding
from . import (
    FetchError,
    JsonClient,
    PermanentFetchError,
    TransientFetchError,
    derive_value_and_close,
    iso_date,
    number,
)
from .http import UrllibJsonClient


API_URL = "https://www.ezmoney.com.tw/ETF/Transaction/GetPCF"
HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Origin": "https://www.ezmoney.com.tw",
    "Referer": "https://www.ezmoney.com.tw/ETF/Transaction/",
    "X-Requested-With": "XMLHttpRequest",
}


class EzmoneyFetcher:
    provider = "ezmoney"

    def __init__(self, client: JsonClient | None = None) -> None:
        self.client = client or UrllibJsonClient()

    def fetch(
        self,
        etf_code: str,
        etf_name: str,
        source_config: dict[str, Any],
        pcf_date: date | None = None,
    ) -> FetchedSnapshot:
        fund_code = source_config.get("fund_code")
        if not fund_code:
            raise PermanentFetchError(f"{etf_code}: ezmoney source requires fund_code")
        requested = pcf_date or date.today()
        roc_date = f"{requested.year - 1911:03d}/{requested.month:02d}/{requested.day:02d}"
        try:
            payload = self.client.post_json(
                API_URL,
                {"fundCode": str(fund_code), "date": roc_date, "specificDate": True},
                headers=HEADERS,
            )
        except FetchError as exc:
            raise TransientFetchError(
                f"{etf_code}: 統一官網拒絕標準 HTTP 查詢；請勿繞過 WAF，"
                f"可改採官網允許的下載方式或向投信確認 API。原始錯誤：{exc}"
            ) from exc
        return parse_ezmoney(payload, etf_code, etf_name)


def parse_ezmoney(payload: dict[str, Any], etf_code: str, etf_name: str) -> FetchedSnapshot:
    pcf_items = payload.get("pcf") or payload.get("PCF") or []
    if isinstance(pcf_items, dict):
        pcf_items = [pcf_items]
    pcf = pcf_items[0] if pcf_items else {}
    assets = payload.get("asset") or payload.get("Asset") or []
    stock_asset = next(
        (item for item in assets if str(item.get("AssetCode") or "").upper() == "ST"),
        None,
    )
    if not stock_asset:
        raise FetchError(f"{etf_code}: ezmoney response has no stock asset section")
    rows = stock_asset.get("Details") or []
    if not rows:
        raise FetchError(f"{etf_code}: ezmoney stock asset section is empty")

    source_date = _ezmoney_date(rows[0].get("TranDate"))
    post_date = pcf.get("PostDate") or payload.get("PostDate")
    pcf_date = _ezmoney_date(post_date) if post_date else source_date
    holdings: list[Holding] = []

    for row in rows:
        row_date = _ezmoney_date(row.get("TranDate"))
        if row_date != source_date:
            raise FetchError(f"{etf_code}: ezmoney response mixes multiple holding dates")
        shares = number(row.get("Share"))
        if shares <= 0:
            continue
        weight = number(row.get("NavRate"))
        market_value = number(row.get("Amount"))
        market_value, close = derive_value_and_close(
            shares=shares,
            weight=weight,
            fund_nav=0.0,
            market_value=market_value,
        )
        holdings.append(
            Holding(
                source_date=source_date,
                etf_code=etf_code,
                etf_name=etf_name,
                stock_code=str(row.get("DetailCode") or "").strip(),
                stock_name=str(row.get("DetailName") or "").strip(),
                shares=shares,
                weight=weight,
                close=close,
                market_value=market_value,
                sector="",
            )
        )

    return FetchedSnapshot(
        provider="ezmoney",
        source_date=source_date,
        pcf_date=pcf_date,
        etf_code=etf_code,
        etf_name=etf_name,
        holdings=holdings,
        raw_payload=payload,
    )


def _ezmoney_date(value: Any) -> date:
    text = str(value or "").strip()[:10]
    parts = text.replace("-", "/").split("/")
    if len(parts) == 3 and parts[0].isdigit() and int(parts[0]) < 1911:
        return date(int(parts[0]) + 1911, int(parts[1]), int(parts[2]))
    return iso_date(value)
