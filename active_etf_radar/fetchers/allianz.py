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


TOKEN_URL = "https://etf.allianzgi.com.tw/webapi/api/AntiForgery/GetAntiForgeryToken"
API_URL = "https://etf.allianzgi.com.tw/webapi/api/Fund/GetFundTradeInfo"


class AllianzFetcher:
    provider = "allianz"

    def __init__(self, client: JsonClient | None = None) -> None:
        self.client = client or UrllibJsonClient()

    def fetch(
        self,
        etf_code: str,
        etf_name: str,
        source_config: dict[str, Any],
        pcf_date: date | None = None,
    ) -> FetchedSnapshot:
        fund_no = source_config.get("fund_no")
        if not fund_no:
            raise PermanentFetchError(f"{etf_code}: allianz source requires fund_no")
        token_payload = self.client.get_json(TOKEN_URL)
        token = token_payload.get("token") if isinstance(token_payload, dict) else None
        if not token:
            raise FetchError(f"{etf_code}: allianz did not return an antiforgery token")
        requested = f"{pcf_date.isoformat()}T00:00:00" if pcf_date else None
        payload = self.client.post_json(
            API_URL,
            {"FundNo": str(fund_no), "Date": requested},
            headers={"X-XSRF-TOKEN": str(token)},
        )
        return parse_allianz(payload, etf_code, etf_name)


def parse_allianz(payload: dict[str, Any], etf_code: str, etf_name: str) -> FetchedSnapshot:
    entries = payload.get("Entries")
    if not isinstance(entries, dict):
        message = payload.get("Message") or payload.get("message") or "no details"
        if "查無申購買回清單資料" in str(message):
            raise SnapshotUnavailableError(f"{etf_code}: {message}")
        raise FetchError(
            f"{etf_code}: allianz response has no Entries object ({message})"
        )
    response_code = str(entries.get("CSecuritiesCode") or "").strip()
    if response_code and response_code != etf_code:
        raise FetchError(f"{etf_code}: allianz response belongs to {response_code}")

    source_date = iso_date(entries.get("CNavDt"))
    pcf_date = iso_date(entries.get("CPcfdate"))
    fund_nav = number(entries.get("CAnceTotalAv"))
    holdings: list[Holding] = []

    tables = entries.get("DynamicTableData") or []
    stock_tables = [
        table for table in tables if str(table.get("TableTitle") or "").startswith("股票")
    ]
    if not stock_tables:
        raise FetchError(f"{etf_code}: allianz response has no stock table")

    for row in stock_tables[0].get("Rows") or []:
        if not isinstance(row, list) or len(row) < 5:
            continue
        shares = number(row[3])
        if shares <= 0:
            continue
        weight = number(row[4])
        market_value, close = derive_value_and_close(
            shares=shares, weight=weight, fund_nav=fund_nav
        )
        holdings.append(
            Holding(
                source_date=source_date,
                etf_code=etf_code,
                etf_name=etf_name,
                stock_code=str(row[1]).strip(),
                stock_name=str(row[2]).strip(),
                shares=shares,
                weight=weight,
                close=close,
                market_value=market_value,
                sector="",
            )
        )

    warnings = (
        "安聯持股權重僅提供到小數點後兩位，close 與 market_value 為權重及基金淨資產推估值。",
    )
    return FetchedSnapshot(
        provider="allianz",
        source_date=source_date,
        pcf_date=pcf_date,
        etf_code=etf_code,
        etf_name=etf_name,
        holdings=holdings,
        raw_payload=payload,
        warnings=warnings,
    )
