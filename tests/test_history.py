from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from active_etf_radar.history import export_history, rebuild_database_from_history
from active_etf_radar.models import Holding
from active_etf_radar.storage import (
    list_dates,
    list_snapshot_pcf_dates,
    load_holdings,
    record_snapshot,
    record_fetch_attempt,
    replace_etf_holdings,
    permanent_backfill_dates,
)


DATE_1 = date(2026, 8, 19)
DATE_2 = date(2026, 8, 20)


def holding(
    source_date: date,
    etf_code: str,
    stock_code: str,
    shares: float,
) -> Holding:
    return Holding(
        source_date=source_date,
        etf_code=etf_code,
        etf_name=f"ETF {etf_code}",
        stock_code=stock_code,
        stock_name=f"Stock {stock_code}",
        shares=shares,
        weight=10,
        close=100,
        market_value=shares * 100,
        sector="測試產業",
    )


class HistoryRoundTripTests(unittest.TestCase):
    def _seed(self, db_path: Path) -> None:
        for source_date, pcf_date in (
            (DATE_1, date(2026, 8, 20)),
            (DATE_2, date(2026, 8, 21)),
        ):
            for etf_code in ("A", "B"):
                rows = [holding(source_date, etf_code, "2330", 100)]
                if etf_code == "A":
                    rows.append(holding(source_date, etf_code, "2317", 50))
                replace_etf_holdings(db_path, rows)
                record_snapshot(
                    db_path,
                    source_date=source_date,
                    etf_code=etf_code,
                    pcf_date=pcf_date,
                    provider="stub",
                    raw_path=Path("data/raw/private.json"),
                    warnings=("estimated price",),
                )
        record_fetch_attempt(
            db_path,
            run_id="seed-run",
            attempted_at=datetime(2026, 8, 20, 12, tzinfo=timezone.utc),
            mode="backfill",
            etf_code="A",
            requested_pcf_date=date(2026, 8, 16),
            status="permanent_failure",
            message="official source has no snapshot",
        )

    def test_export_and_rebuild_preserve_holdings_and_pcf_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            original_db = root / "original.sqlite"
            rebuilt_db = root / "rebuilt.sqlite"
            history_dir = root / "history"
            self._seed(original_db)

            paths = export_history(original_db, history_dir)
            first_text = paths[0].read_text(encoding="utf-8")
            export_history(original_db, history_dir)
            file_count, holding_count = rebuild_database_from_history(
                history_dir,
                rebuilt_db,
            )

            self.assertEqual(paths[0].read_text(encoding="utf-8"), first_text)
            payload = json.loads(first_text)
            self.assertEqual(payload["schema_version"], 1)
            self.assertNotIn("raw_path", first_text)
            self.assertNotIn("fetched_at", first_text)
            state_text = (history_dir / "backfill_state.json").read_text(
                encoding="utf-8"
            )
            self.assertIn("permanent_failures", state_text)
            self.assertEqual(file_count, 2)
            self.assertEqual(holding_count, 6)
            self.assertEqual(list_dates(rebuilt_db), [DATE_1, DATE_2])
            for source_date in (DATE_1, DATE_2):
                self.assertEqual(
                    load_holdings(rebuilt_db, source_date),
                    load_holdings(original_db, source_date),
                )
            self.assertEqual(
                list_snapshot_pcf_dates(rebuilt_db, "A"),
                [date(2026, 8, 20), date(2026, 8, 21)],
            )
            self.assertEqual(
                permanent_backfill_dates(rebuilt_db, "A"),
                {date(2026, 8, 16)},
            )

    def test_corrected_etf_replaces_stale_rows_without_removing_other_etf(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            original_db = root / "original.sqlite"
            rebuilt_db = root / "rebuilt.sqlite"
            history_dir = root / "history"
            self._seed(original_db)
            export_history(original_db, history_dir)

            corrected_a = [holding(DATE_2, "A", "2330", 125)]
            replace_etf_holdings(original_db, corrected_a)
            export_history(original_db, history_dir)
            rebuild_database_from_history(history_dir, rebuilt_db)

            rebuilt = load_holdings(rebuilt_db, DATE_2)
            rebuilt_a = [item for item in rebuilt if item.etf_code == "A"]
            rebuilt_b = [item for item in rebuilt if item.etf_code == "B"]

            self.assertEqual(rebuilt_a, corrected_a)
            self.assertEqual(len(rebuilt_b), 1)
            self.assertEqual(rebuilt_b[0].stock_code, "2330")

    def test_invalid_history_does_not_replace_existing_database(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "history.sqlite"
            history_path = root / "export" / "2026" / "08" / "20.json"
            existing = [holding(DATE_2, "SAFE", "2330", 100)]
            replace_etf_holdings(db_path, existing)
            history_path.parent.mkdir(parents=True)
            history_path.write_text('{"schema_version":999}', encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "unsupported history schema"):
                rebuild_database_from_history(root / "export", db_path)

            self.assertEqual(load_holdings(db_path, DATE_2), existing)
            self.assertFalse(db_path.with_suffix(".sqlite.rebuild.tmp").exists())


if __name__ == "__main__":
    unittest.main()
