from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from active_etf_radar.daily import find_missing_pcf_dates, run_daily_collection
from active_etf_radar.fetchers import SnapshotUnavailableError, TransientFetchError
from active_etf_radar.models import FetchedSnapshot, Holding
from active_etf_radar.sector import SectorMapResult
from active_etf_radar.storage import (
    fetch_attempts_for_run,
    list_snapshot_pcf_dates,
    permanent_backfill_dates,
    recent_daily_runs,
    record_snapshot,
)


def snapshot(etf_code: str, pcf_date: date, source_date: date) -> FetchedSnapshot:
    holding = Holding(
        source_date=source_date,
        etf_code=etf_code,
        etf_name=f"ETF {etf_code}",
        stock_code="2330",
        stock_name="台積電",
        shares=100,
        weight=100,
        close=100,
        market_value=10_000,
        sector="半導體業",
    )
    return FetchedSnapshot(
        provider="stub",
        source_date=source_date,
        pcf_date=pcf_date,
        etf_code=etf_code,
        etf_name=f"ETF {etf_code}",
        holdings=[holding],
        raw_payload={"pcf_date": pcf_date.isoformat()},
    )


def no_sector_network(cache_path: Path, **kwargs) -> SectorMapResult:
    return SectorMapResult({}, (), None, False)


class StubFetcher:
    provider = "stub"

    def __init__(self, responses: dict[date | None, Any]) -> None:
        self.responses = responses
        self.calls: list[date | None] = []

    def fetch(
        self,
        etf_code: str,
        etf_name: str,
        source_config: dict[str, Any],
        pcf_date: date | None = None,
    ) -> FetchedSnapshot:
        self.calls.append(pcf_date)
        response = self.responses[pcf_date]
        if isinstance(response, Exception):
            raise response
        return response


class GapDetectionTests(unittest.TestCase):
    def test_gap_detection_skips_weekends_without_fixed_lookback_window(self) -> None:
        self.assertEqual(
            find_missing_pcf_dates([date(2026, 8, 14), date(2026, 8, 20)]),
            [date(2026, 8, 17), date(2026, 8, 18), date(2026, 8, 19)],
        )
        self.assertEqual(find_missing_pcf_dates([date(2026, 8, 20)]), [])


class DailyRunTests(unittest.TestCase):
    def _write_config(self, root: Path) -> Path:
        path = root / "config.json"
        path.write_text(
            json.dumps(
                {
                    "etfs": [
                        {
                            "code": "TEST",
                            "name": "Test ETF",
                            "source": {"provider": "stub"},
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        return path

    def _seed_pcf(self, db_path: Path, pcf_date: date, source_date: date) -> None:
        record_snapshot(
            db_path,
            source_date=source_date,
            etf_code="TEST",
            pcf_date=pcf_date,
            provider="stub",
            raw_path=Path("seed.json"),
        )

    def test_daily_run_fetches_latest_and_backfills_detected_gap(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "history.sqlite"
            config_path = self._write_config(root)
            self._seed_pcf(db_path, date(2026, 8, 18), date(2026, 8, 17))
            fetcher = StubFetcher(
                {
                    None: snapshot("TEST", date(2026, 8, 20), date(2026, 8, 19)),
                    date(2026, 8, 19): snapshot(
                        "TEST", date(2026, 8, 19), date(2026, 8, 18)
                    ),
                }
            )

            result = run_daily_collection(
                db_path=db_path,
                config_path=config_path,
                raw_dir=root / "raw",
                sector_cache=root / "sector.json",
                log_dir=root / "logs",
                fetchers={"stub": fetcher},
                sector_loader=no_sector_network,
                now=datetime(2026, 8, 20, 12, tzinfo=timezone.utc),
            )

            self.assertEqual(
                list_snapshot_pcf_dates(db_path, "TEST"),
                [date(2026, 8, 18), date(2026, 8, 19), date(2026, 8, 20)],
            )
            self.assertTrue(result.log_path.is_file())
            runs = recent_daily_runs(db_path)
            attempts = fetch_attempts_for_run(db_path, result.run_id)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.latest_successes, 1)
        self.assertEqual(result.backfill_successes, 1)
        self.assertEqual(fetcher.calls, [None, date(2026, 8, 19)])
        self.assertEqual(runs[0]["status"], "success")
        self.assertEqual([item["mode"] for item in attempts], ["latest", "backfill"])

    def test_permanent_gap_is_not_retried_but_transient_gap_is(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "history.sqlite"
            config_path = self._write_config(root)
            self._seed_pcf(db_path, date(2026, 8, 18), date(2026, 8, 17))
            fetcher = StubFetcher(
                {
                    None: snapshot("TEST", date(2026, 8, 21), date(2026, 8, 20)),
                    date(2026, 8, 20): SnapshotUnavailableError("查無該日期資料"),
                    date(2026, 8, 19): TransientFetchError("network timeout"),
                }
            )
            kwargs = {
                "db_path": db_path,
                "config_path": config_path,
                "raw_dir": root / "raw",
                "sector_cache": root / "sector.json",
                "log_dir": root / "logs",
                "fetchers": {"stub": fetcher},
                "sector_loader": no_sector_network,
                "now": datetime(2026, 8, 21, 12, tzinfo=timezone.utc),
            }

            first = run_daily_collection(**kwargs)
            second = run_daily_collection(**kwargs)
            permanent = permanent_backfill_dates(db_path, "TEST")

        self.assertEqual(first.status, "partial")
        self.assertEqual(first.permanent_failures, 1)
        self.assertEqual(first.transient_failures, 1)
        self.assertEqual(second.permanent_failures, 0)
        self.assertEqual(second.transient_failures, 1)
        self.assertEqual(permanent, {date(2026, 8, 20)})
        self.assertEqual(fetcher.calls.count(date(2026, 8, 20)), 1)
        self.assertEqual(fetcher.calls.count(date(2026, 8, 19)), 2)

    def test_mismatched_backfill_pcf_date_is_permanent_and_not_saved(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "history.sqlite"
            config_path = self._write_config(root)
            self._seed_pcf(db_path, date(2026, 8, 18), date(2026, 8, 17))
            fetcher = StubFetcher(
                {
                    None: snapshot("TEST", date(2026, 8, 21), date(2026, 8, 20)),
                    # The issuer ignored the requested 08-20 and returned 08-19.
                    date(2026, 8, 20): snapshot(
                        "TEST", date(2026, 8, 19), date(2026, 8, 18)
                    ),
                }
            )
            kwargs = {
                "db_path": db_path,
                "config_path": config_path,
                "raw_dir": root / "raw",
                "sector_cache": root / "sector.json",
                "log_dir": root / "logs",
                "max_backfills": 1,
                "fetchers": {"stub": fetcher},
                "sector_loader": no_sector_network,
                "now": datetime(2026, 8, 21, 12, tzinfo=timezone.utc),
            }

            first = run_daily_collection(**kwargs)
            second = run_daily_collection(**kwargs)
            permanent = permanent_backfill_dates(db_path, "TEST")
            saved_dates = list_snapshot_pcf_dates(db_path, "TEST")
            first_attempts = fetch_attempts_for_run(db_path, first.run_id)

        mismatch = next(
            item
            for item in first_attempts
            if item["mode"] == "backfill"
            and item["requested_pcf_date"] == "2026-08-20"
        )
        self.assertEqual(first.status, "success_with_permanent_gaps")
        self.assertEqual(first.permanent_failures, 1)
        self.assertEqual(mismatch["status"], "permanent_failure")
        self.assertIn("returned PCF 2026-08-19", mismatch["message"])
        self.assertEqual(permanent, {date(2026, 8, 20)})
        self.assertNotIn(date(2026, 8, 19), saved_dates)
        self.assertEqual(fetcher.calls.count(date(2026, 8, 20)), 1)
        self.assertEqual(second.permanent_failures, 0)


if __name__ == "__main__":
    unittest.main()
