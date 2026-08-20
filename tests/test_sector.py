from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from active_etf_radar.collector import collect_snapshots
from active_etf_radar.models import FetchedSnapshot, Holding
from active_etf_radar.sector import (
    LISTED_URL,
    OTC_URL,
    SectorMapError,
    fetch_sector_map,
    load_sector_map,
    parse_sector_html,
)


def fixture_html(rows: str) -> bytes:
    html = f"""
    <html><body><table>
      <tr>
        <td>有價證券代號及名稱</td><td>國際證券辨識號碼(ISIN Code)</td>
        <td>上市日</td><td>市場別</td><td>產業別</td><td>CFICode</td><td>備註</td>
      </tr>
      <tr><td colspan="7"><b>股票</b></td></tr>
      {rows}
    </table></body></html>
    """
    return html.encode("cp950")


class FakeHtmlClient:
    def __init__(self, responses: dict[str, bytes]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def get_bytes(self, url: str) -> bytes:
        self.calls.append(url)
        return self.responses[url]


class SectorParserTests(unittest.TestCase):
    def test_parser_decodes_big5_and_supports_at_fullwidth_and_normal_spaces(self) -> None:
        payload = fixture_html(
            """
            <tr><td>2330@台積電</td><td>TW0002330008</td><td>1994/09/05</td>
                <td>上市</td><td>半導體業</td><td>ESVUFR</td><td></td></tr>
            <tr><td>3653　健策</td><td>TW0003653002</td><td>2009/11/18</td>
                <td>上市</td><td>電子零組件業</td><td>ESVUFR</td><td></td></tr>
            <tr><td>1101 台泥</td><td>TW0001101004</td><td>1962/02/09</td>
                <td>上市</td><td>水泥工業</td><td>ESVUFR</td><td></td></tr>
            """
        )

        self.assertEqual(
            parse_sector_html(payload),
            {
                "2330": "半導體業",
                "3653": "電子零組件業",
                "1101": "水泥工業",
            },
        )

    def test_fetch_merges_listed_and_otc_official_pages(self) -> None:
        listed = fixture_html(
            "<tr><td>2330　台積電</td><td>ISIN</td><td>1994/09/05</td>"
            "<td>上市</td><td>半導體業</td><td>ESVUFR</td><td></td></tr>"
        )
        otc = fixture_html(
            "<tr><td>6488　環球晶</td><td>ISIN</td><td>2015/09/25</td>"
            "<td>上櫃</td><td>半導體業</td><td>ESVUFR</td><td></td></tr>"
        )
        client = FakeHtmlClient({LISTED_URL: listed, OTC_URL: otc})

        mapping = fetch_sector_map(client)

        self.assertEqual(mapping, {"2330": "半導體業", "6488": "半導體業"})
        self.assertEqual(client.calls, [LISTED_URL, OTC_URL])


class SectorCacheTests(unittest.TestCase):
    def test_expired_cache_falls_back_when_refresh_fails(self) -> None:
        now = datetime(2026, 8, 20, 12, tzinfo=timezone.utc)
        old_time = now - timedelta(days=10)
        document = {
            "updated_at": old_time.isoformat(),
            "map": {"2330": "半導體業"},
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "sector_map.json"
            cache_path.write_text(
                json.dumps(document, ensure_ascii=False), encoding="utf-8"
            )
            original = cache_path.read_text(encoding="utf-8")

            def fail_refresh() -> dict[str, str]:
                raise SectorMapError("network offline")

            result = load_sector_map(cache_path, fetcher=fail_refresh, now=now)

            self.assertEqual(cache_path.read_text(encoding="utf-8"), original)

        self.assertEqual(result.mapping, {"2330": "半導體業"})
        self.assertFalse(result.refreshed)
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("已 10 天未更新", result.warnings[0])
        self.assertIn("network offline", result.warnings[0])

    def test_fresh_cache_avoids_network_request(self) -> None:
        now = datetime(2026, 8, 20, 12, tzinfo=timezone.utc)
        document = {
            "updated_at": (now - timedelta(days=7)).isoformat(),
            "map": {"2330": "半導體業"},
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "sector_map.json"
            cache_path.write_text(json.dumps(document), encoding="utf-8")

            def unexpected_refresh() -> dict[str, str]:
                self.fail("fresh seven-day cache should not use the network")

            result = load_sector_map(cache_path, fetcher=unexpected_refresh, now=now)

        self.assertEqual(result.mapping, {"2330": "半導體業"})
        self.assertFalse(result.refreshed)
        self.assertEqual(result.warnings, ())


class SectorEnrichmentTests(unittest.TestCase):
    def test_stale_fallback_enriches_known_code_and_propagates_warnings(self) -> None:
        source_date = date(2026, 8, 20)

        def holding(code: str, name: str) -> Holding:
            return Holding(
                source_date=source_date,
                etf_code="TEST",
                etf_name="Test ETF",
                stock_code=code,
                stock_name=name,
                shares=100,
                weight=50,
                close=100,
                market_value=10_000,
                sector="",
            )

        class StubFetcher:
            provider = "stub"

            def fetch(
                self,
                etf_code: str,
                etf_name: str,
                source_config: dict[str, Any],
                pcf_date: date | None = None,
            ) -> FetchedSnapshot:
                return FetchedSnapshot(
                    provider="stub",
                    source_date=source_date,
                    pcf_date=date(2026, 8, 21),
                    etf_code=etf_code,
                    etf_name=etf_name,
                    holdings=[holding("2330", "台積電"), holding("9999", "未知股票")],
                    raw_payload={},
                )

        config = {
            "etfs": [
                {"code": "TEST", "name": "Test ETF", "source": {"provider": "stub"}}
            ]
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            now = datetime(2026, 8, 20, 12, tzinfo=timezone.utc)
            cache_path = Path(temp_dir) / "sector_map.json"
            cache_path.write_text(
                json.dumps(
                    {
                        "updated_at": (now - timedelta(days=10)).isoformat(),
                        "map": {"2330": "半導體業"},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            def fail_refresh() -> dict[str, str]:
                raise SectorMapError("network offline")

            sectors = load_sector_map(cache_path, fetcher=fail_refresh, now=now)
            result = collect_snapshots(
                config_path,
                fetchers={"stub": StubFetcher()},
                sector_map=sectors.mapping,
                sector_warnings=sectors.warnings,
            )

        self.assertEqual(result.errors, {})
        by_code = {row.stock_code: row for row in result.snapshots[0].holdings}
        self.assertEqual(by_code["2330"].sector, "半導體業")
        self.assertEqual(by_code["9999"].sector, "")
        self.assertTrue(
            any("已 10 天未更新" in warning for warning in result.snapshots[0].warnings)
        )
        self.assertTrue(
            any(
                "9999" in warning and "查無官方產業分類" in warning
                for warning in result.snapshots[0].warnings
            )
        )


if __name__ == "__main__":
    unittest.main()
