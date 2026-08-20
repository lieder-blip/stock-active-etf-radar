from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import Any

from active_etf_radar.collector import archive_snapshot, collect_snapshots, validate_snapshot
from active_etf_radar.fetchers import FetchError, SnapshotUnavailableError
from active_etf_radar.fetchers.allianz import AllianzFetcher, parse_allianz
from active_etf_radar.fetchers.capital import parse_capital
from active_etf_radar.fetchers.ezmoney import parse_ezmoney
from active_etf_radar.models import FetchedSnapshot, Holding


class FakeClient:
    def __init__(self, get_response: Any = None, post_response: Any = None) -> None:
        self.get_response = get_response
        self.post_response = post_response
        self.posts: list[tuple[str, dict[str, Any], dict[str, str] | None]] = []

    def get_json(self, url: str, *, headers: dict[str, str] | None = None) -> Any:
        return self.get_response

    def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> Any:
        self.posts.append((url, payload, headers))
        return self.post_response


def capital_payload() -> dict[str, Any]:
    return {
        "code": 200,
        "data": {
            "pcf": {
                "date1": "2026-08-21",
                "date2": "2026-08-20",
                "nav": 1_000_000,
            },
            "stocks": [
                {
                    "stocNo": "2330",
                    "stocName": "台積電",
                    "share": 1_000,
                    "weight": 60.0,
                }
            ],
        },
    }


def allianz_payload() -> dict[str, Any]:
    return {
        "Entries": {
            "CSecuritiesCode": "00984A",
            "CNavDt": "2026-08-20T00:00:00",
            "CPcfdate": "2026-08-21T00:00:00",
            "CAnceTotalAv": 1_000_000,
            "DynamicTableData": [
                {
                    "TableTitle": "股票 (90.00%)",
                    "Rows": [
                        ["1", "2330", "台積電", "1,000", "60.00%"],
                        ["2", "2454", "聯發科", "500", "30.00%"],
                    ],
                },
                {"TableTitle": "期貨", "Rows": [["TX", "臺指期"]]},
            ],
        }
    }


def ezmoney_payload() -> dict[str, Any]:
    return {
        "pcf": [{"PostDate": "115/08/21"}],
        "asset": [
            {"AssetCode": "CA", "Details": []},
            {
                "AssetCode": "ST",
                "Details": [
                    {
                        "TranDate": "115/08/20",
                        "DetailCode": "2330",
                        "DetailName": "台積電",
                        "Share": "1,000",
                        "Amount": "600,000",
                        "NavRate": "60.0",
                    }
                ],
            },
        ],
    }


class ParserTests(unittest.TestCase):
    def test_capital_uses_underlying_date_and_precise_weight(self) -> None:
        snapshot = parse_capital(capital_payload(), "00982A", "群益台灣強棒")

        self.assertEqual(snapshot.source_date, date(2026, 8, 20))
        self.assertEqual(snapshot.pcf_date, date(2026, 8, 21))
        self.assertEqual(snapshot.holdings[0].market_value, 600_000)
        self.assertEqual(snapshot.holdings[0].close, 600)

    def test_capital_explicit_no_data_is_permanent_for_requested_date(self) -> None:
        with self.assertRaises(SnapshotUnavailableError):
            parse_capital(
                {"code": 400, "data": None, "message": "沒有查詢到該條件的數據"},
                "00982A",
                "群益台灣強棒",
            )

    def test_allianz_selects_stock_table_and_sends_xsrf_header(self) -> None:
        client = FakeClient(
            get_response={"token": "test-token"}, post_response=allianz_payload()
        )
        snapshot = AllianzFetcher(client).fetch(
            "00984A", "安聯台灣高息", {"fund_no": "E0001"}
        )

        self.assertEqual(snapshot.source_date, date(2026, 8, 20))
        self.assertEqual(len(snapshot.holdings), 2)
        self.assertEqual(client.posts[0][1], {"FundNo": "E0001", "Date": None})
        self.assertEqual(client.posts[0][2], {"X-XSRF-TOKEN": "test-token"})

    def test_allianz_rejects_response_for_different_etf(self) -> None:
        with self.assertRaisesRegex(FetchError, "belongs to 00984A"):
            parse_allianz(allianz_payload(), "00993A", "安聯台灣")

    def test_allianz_explicit_no_data_is_permanent_for_requested_date(self) -> None:
        with self.assertRaises(SnapshotUnavailableError):
            parse_allianz(
                {"Entries": None, "Message": "查無申購買回清單資料!"},
                "00984A",
                "安聯台灣高息",
            )

    def test_ezmoney_converts_roc_dates_and_uses_reported_amount(self) -> None:
        snapshot = parse_ezmoney(ezmoney_payload(), "00981A", "統一台股增長")

        self.assertEqual(snapshot.source_date, date(2026, 8, 20))
        self.assertEqual(snapshot.pcf_date, date(2026, 8, 21))
        self.assertEqual(snapshot.holdings[0].close, 600)
        self.assertEqual(snapshot.holdings[0].market_value, 600_000)


class CollectorTests(unittest.TestCase):
    def test_duplicate_stock_code_is_rejected(self) -> None:
        holding = Holding(
            source_date=date(2026, 8, 20),
            etf_code="00982A",
            etf_name="ETF",
            stock_code="2330",
            stock_name="台積電",
            shares=1,
            weight=60,
            close=600,
            market_value=600,
            sector="",
        )
        snapshot = FetchedSnapshot(
            provider="test",
            source_date=date(2026, 8, 20),
            pcf_date=date(2026, 8, 21),
            etf_code="00982A",
            etf_name="ETF",
            holdings=[holding, holding],
            raw_payload={},
        )

        with self.assertRaisesRegex(FetchError, "duplicate stock code"):
            validate_snapshot(snapshot)

    def test_collection_keeps_success_when_another_provider_fails(self) -> None:
        class StubFetcher:
            provider = "stub"

            def __init__(self, fail: bool = False) -> None:
                self.fail = fail

            def fetch(self, code, name, source, pcf_date=None):
                if self.fail:
                    raise FetchError("offline")
                return parse_capital(capital_payload(), code, name)

        config = {
            "etfs": [
                {"code": "GOOD", "name": "Good", "source": {"provider": "good"}},
                {"code": "BAD", "name": "Bad", "source": {"provider": "bad"}},
            ]
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            result = collect_snapshots(
                config_path,
                fetchers={"good": StubFetcher(), "bad": StubFetcher(fail=True)},
            )

        self.assertEqual([item.etf_code for item in result.snapshots], ["GOOD"])
        self.assertEqual(result.errors, {"BAD": "offline"})

    def test_archive_wraps_raw_response_with_dates(self) -> None:
        snapshot = validate_snapshot(
            parse_capital(capital_payload(), "00982A", "群益台灣強棒")
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = archive_snapshot(snapshot, Path(temp_dir))
            document = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(document["source_date"], "2026-08-20")
        self.assertEqual(document["pcf_date"], "2026-08-21")
        self.assertEqual(document["response"]["code"], 200)


if __name__ == "__main__":
    unittest.main()
