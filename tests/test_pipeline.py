from __future__ import annotations

import json
import io
import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

from active_etf_radar import storage
from active_etf_radar import cli
from active_etf_radar.analysis import build_summary, calculate_deltas
from active_etf_radar.ingest import load_holdings_csv
from active_etf_radar.report import write_reports
from active_etf_radar.storage import load_holdings, previous_date, upsert_holdings
from active_etf_radar.universe import load_etf_universe


ROOT = Path(__file__).resolve().parents[1]


class ReportPipelineTests(unittest.TestCase):
    def test_sample_csv_to_sqlite_and_reports(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            work_dir = Path(temp_dir)
            db_path = work_dir / "history.sqlite"
            output_dir = work_dir / "output"
            public_feed_path = work_dir / "public" / "latest_report.json"
            target_date = date(2026, 8, 20)

            imported = upsert_holdings(
                db_path,
                load_holdings_csv(ROOT / "examples" / "holdings_sample.csv"),
            )
            prior_date = previous_date(db_path, target_date)

            self.assertEqual(imported, 8)
            self.assertEqual(prior_date, date(2026, 8, 19))
            assert prior_date is not None

            current = load_holdings(db_path, target_date)
            previous = load_holdings(db_path, prior_date)
            deltas = calculate_deltas(target_date, prior_date, current, previous)
            summary = build_summary(
                target_date,
                prior_date,
                current,
                previous,
                deltas,
                load_etf_universe(ROOT / "config" / "active_etfs.json"),
            )
            first_write = write_reports(
                summary,
                output_dir,
                skip_unchanged=True,
                public_feed_path=public_feed_path,
            )

            json_path = output_dir / "latest_report.json"
            markdown_path = output_dir / "latest_report.md"
            self.assertTrue(json_path.is_file())
            self.assertTrue(markdown_path.is_file())
            self.assertTrue(first_write.content_changed)
            self.assertTrue(first_write.wrote_reports)
            self.assertTrue(first_write.wrote_public_feed)

            json_text = json_path.read_text(encoding="utf-8")
            report = json.loads(json_text)
            self.assertNotIn("\n", json_text)
            self.assertEqual(report["data_date"], "2026-08-20")
            self.assertEqual(report["previous_date"], "2026-08-19")
            self.assertEqual(report["coverage"]["completeness"], 0.5)
            self.assertEqual(report["active_allocation"]["status"], "partial")
            self.assertEqual(report["timeframes"]["1d"]["status"], "partial")
            self.assertEqual(
                report["timeframes"]["3d"]["status"], "insufficient_data"
            )
            self.assertEqual(
                report["timeframes"]["5d"]["status"], "insufficient_data"
            )
            self.assertEqual(report["report_name"], "主動 ETF 法人雷達")
            self.assertIn("generated_at", report)

            public_text = public_feed_path.read_text(encoding="utf-8")
            public_feed = json.loads(public_text)
            self.assertNotIn("\n", public_text)
            self.assertEqual(public_feed["schema_version"], 2)
            self.assertNotIn("generated_at", public_feed["report"])
            canonical = json.dumps(
                public_feed["report"],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            self.assertEqual(
                public_feed["content_sha256"],
                hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            )

            markdown = markdown_path.read_text(encoding="utf-8")
            self.assertIn("# 主動 ETF 法人雷達", markdown)
            self.assertIn("資料完整率：50%", markdown)
            self.assertIn("## 多日趨勢", markdown)
            self.assertIn("3D｜資料不足｜1/3 個比較區間", markdown)
            self.assertIn("### 各 ETF 股票配置", markdown)
            self.assertIn("00984A", markdown)

            second_write = write_reports(
                summary,
                output_dir,
                skip_unchanged=True,
                public_feed_path=public_feed_path,
            )
            state = json.loads(
                (output_dir / "report_state.json").read_text(encoding="utf-8")
            )
            self.assertFalse(second_write.content_changed)
            self.assertFalse(second_write.wrote_reports)
            self.assertFalse(second_write.wrote_public_feed)
            self.assertFalse(state["changed"])
            self.assertEqual(json_path.read_text(encoding="utf-8"), json_text)
            self.assertEqual(public_feed_path.read_text(encoding="utf-8"), public_text)
            dispatch = json.loads(
                (output_dir / "ai_dispatch.json").read_text(encoding="utf-8")
            )
            self.assertEqual(dispatch["schema_version"], 1)
            self.assertFalse(dispatch["should_invoke_ai"])
            self.assertEqual(dispatch["reason"], "report_unchanged")
            self.assertEqual(dispatch["input_file"], "latest_report.md")

            changed_summary = json.loads(json.dumps(summary))
            changed_summary["exposure"]["net_active_flow"] += 1
            changed_write = write_reports(
                changed_summary,
                output_dir,
                skip_unchanged=True,
                public_feed_path=public_feed_path,
            )
            changed_feed = json.loads(public_feed_path.read_text(encoding="utf-8"))
            self.assertTrue(changed_write.wrote_public_feed)
            self.assertNotEqual(
                changed_feed["content_sha256"], public_feed["content_sha256"]
            )

    def test_build_report_uses_latest_date_and_emits_change_marker(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            work_dir = Path(temp_dir)
            db_path = work_dir / "history.sqlite"
            output_dir = work_dir / "output"
            upsert_holdings(
                db_path,
                load_holdings_csv(ROOT / "examples" / "holdings_sample.csv"),
            )
            argv = [
                "active-etf-radar",
                "--db",
                str(db_path),
                "build-report",
                "--output",
                str(output_dir),
                "--config",
                str(ROOT / "config" / "active_etfs.json"),
                "--public-feed",
                str(work_dir / "public" / "latest_report.json"),
                "--skip-unchanged",
            ]

            with patch("sys.argv", argv), io.StringIO() as output, redirect_stdout(output):
                cli.main()
                first_output = output.getvalue()
            with patch("sys.argv", argv), io.StringIO() as output, redirect_stdout(output):
                cli.main()
                second_output = output.getvalue()

            self.assertIn("REPORT_CHANGED", first_output)
            self.assertIn("data_date=2026-08-20", first_output)
            self.assertIn("REPORT_UNCHANGED", second_output)
            self.assertIn("skipped report rewrite", second_output)

    def test_storage_operations_close_their_connections(self) -> None:
        rows = load_holdings_csv(ROOT / "examples" / "holdings_sample.csv")

        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "history.sqlite"
            storage.init_db(db_path)
            storage.upsert_holdings(db_path, rows)

            operations = [
                lambda: storage.init_db(db_path),
                lambda: storage.upsert_holdings(db_path, rows[:1]),
                lambda: storage.list_dates(db_path),
                lambda: storage.load_holdings(db_path, date(2026, 8, 20)),
                lambda: storage.previous_date(db_path, date(2026, 8, 20)),
                lambda: storage.snapshot_metadata_for_date(
                    db_path, date(2026, 8, 20)
                ),
                lambda: storage.permanent_backfill_states(db_path),
                lambda: storage.restore_permanent_backfill_states(db_path, []),
                lambda: storage.replace_etf_holdings(db_path, rows[:2]),
                lambda: storage.record_snapshot(
                    db_path,
                    source_date=date(2026, 8, 20),
                    etf_code="00981A",
                    pcf_date=date(2026, 8, 21),
                    provider="test",
                    raw_path=Path("raw.json"),
                ),
            ]

            real_connect = storage.connect
            for operation in operations:
                with self.subTest(operation=operation):
                    opened_connections: list[sqlite3.Connection] = []

                    def tracked_connect(path: Path) -> sqlite3.Connection:
                        connection = real_connect(path)
                        opened_connections.append(connection)
                        return connection

                    with patch.object(storage, "connect", side_effect=tracked_connect):
                        operation()

                    self.assertEqual(len(opened_connections), 1)
                    with self.assertRaises(sqlite3.ProgrammingError):
                        opened_connections[0].execute("SELECT 1")

    def test_replace_snapshot_removes_rows_missing_from_corrected_fetch(self) -> None:
        rows = [
            row
            for row in load_holdings_csv(ROOT / "examples" / "holdings_sample.csv")
            if row.source_date == date(2026, 8, 20) and row.etf_code == "00981A"
        ]
        self.assertGreater(len(rows), 1)

        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "history.sqlite"
            storage.replace_etf_holdings(db_path, rows)
            storage.replace_etf_holdings(db_path, rows[:1])
            saved = storage.load_holdings(db_path, date(2026, 8, 20))

        self.assertEqual(saved, rows[:1])


if __name__ == "__main__":
    unittest.main()
