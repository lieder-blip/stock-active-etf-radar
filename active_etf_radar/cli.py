from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from .analysis import build_summary, calculate_deltas
from .collector import archive_snapshot, collect_snapshots
from .daily import run_daily_collection
from .ingest import load_holdings_csv
from .history import export_history, rebuild_database_from_history
from .report import write_reports
from .sector import load_sector_map
from .storage import (
    init_db,
    list_dates,
    load_holdings,
    previous_date,
    recent_daily_runs,
    record_snapshot,
    replace_etf_holdings,
    upsert_holdings,
)
from .universe import load_etf_universe


DEFAULT_DB = Path("data/active_etf_history.sqlite")
DEFAULT_OUTPUT = Path("output")
DEFAULT_CONFIG = Path("config/active_etfs.json")
DEFAULT_RAW = Path("data/raw")
DEFAULT_SECTOR_CACHE = Path("data/sector_map.json")
DEFAULT_RUN_LOGS = Path("data/run_logs")
DEFAULT_PUBLIC_FEED = Path("public/latest_report.json")
DEFAULT_HISTORY = Path("history")


def main() -> None:
    parser = argparse.ArgumentParser(prog="active-etf-radar")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init-db")

    ingest = subparsers.add_parser("ingest-snapshot")
    ingest.add_argument("csv_path", type=Path)

    export_parser = subparsers.add_parser("export-history")
    export_parser.add_argument("--history-dir", type=Path, default=DEFAULT_HISTORY)

    rebuild_parser = subparsers.add_parser("rebuild-db-from-history")
    rebuild_parser.add_argument("--history-dir", type=Path, default=DEFAULT_HISTORY)

    fetch = subparsers.add_parser("fetch-snapshots")
    fetch.add_argument("--pcf-date", type=date.fromisoformat)
    fetch.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    fetch.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW)
    fetch.add_argument("--sector-cache", type=Path, default=DEFAULT_SECTOR_CACHE)
    fetch.add_argument(
        "--refresh-sectors",
        action="store_true",
        help="忽略 7 天快取並刷新 TWSE 上市／上櫃產業對照表",
    )
    fetch.add_argument(
        "--only",
        action="append",
        dest="only_codes",
        metavar="ETF_CODE",
        help="只抓指定 ETF；可重複使用",
    )

    daily = subparsers.add_parser("daily-run")
    daily.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    daily.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW)
    daily.add_argument("--sector-cache", type=Path, default=DEFAULT_SECTOR_CACHE)
    daily.add_argument("--log-dir", type=Path, default=DEFAULT_RUN_LOGS)
    daily.add_argument(
        "--max-backfills",
        type=int,
        default=20,
        help="單次最多回補幾個 ETF/PCF 日期；剩餘 gap 留待下次",
    )
    daily.add_argument("--refresh-sectors", action="store_true")

    status_parser = subparsers.add_parser("daily-status")
    status_parser.add_argument("--limit", type=int, default=10)

    report = subparsers.add_parser("build-report")
    report.add_argument("--date", help="資料日期；省略時使用資料庫最新日期")
    report.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    report.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    report.add_argument(
        "--public-feed",
        type=Path,
        default=DEFAULT_PUBLIC_FEED,
        help="供 GitHub Raw／ChatGPT 排程讀取的 schema v2 公開 feed",
    )
    report.add_argument(
        "--skip-unchanged",
        action="store_true",
        help="內容雜湊未變時不重寫報告；仍更新 report_state.json 與 ai_dispatch.json",
    )

    args = parser.parse_args()

    if args.command == "init-db":
        init_db(args.db)
        print(f"Initialized database: {args.db}")
        return

    if args.command == "ingest-snapshot":
        holdings = load_holdings_csv(args.csv_path)
        count = upsert_holdings(args.db, holdings)
        print(f"Imported holdings: {count}")
        return

    if args.command == "export-history":
        paths = export_history(args.db, args.history_dir)
        print(f"Exported history dates: {len(paths)} to {args.history_dir}")
        return

    if args.command == "rebuild-db-from-history":
        file_count, holding_count = rebuild_database_from_history(
            args.history_dir,
            args.db,
        )
        print(
            f"Rebuilt database: {args.db}; history_files={file_count}; "
            f"holdings={holding_count}"
        )
        return

    if args.command == "fetch-snapshots":
        sectors = load_sector_map(
            args.sector_cache,
            force_refresh=args.refresh_sectors,
        )
        for warning in sectors.warnings:
            print(f"SECTOR WARNING: {warning}", file=sys.stderr)
        result = collect_snapshots(
            args.config,
            pcf_date=args.pcf_date,
            only_codes=set(args.only_codes) if args.only_codes else None,
            sector_map=sectors.mapping,
            sector_warnings=sectors.warnings,
        )
        imported = 0
        for snapshot in result.snapshots:
            raw_path = archive_snapshot(snapshot, args.raw_dir)
            imported += replace_etf_holdings(args.db, snapshot.holdings)
            record_snapshot(
                args.db,
                source_date=snapshot.source_date,
                etf_code=snapshot.etf_code,
                pcf_date=snapshot.pcf_date,
                provider=snapshot.provider,
                raw_path=raw_path,
                warnings=snapshot.warnings,
            )
            print(
                f"Imported {snapshot.etf_code}: {len(snapshot.holdings)} holdings "
                f"for {snapshot.source_date} (PCF {snapshot.pcf_date})"
            )
            for warning in snapshot.warnings:
                print(f"  warning: {warning}")

        print(f"Imported holdings total: {imported}")
        if result.errors:
            for code, message in result.errors.items():
                print(f"ERROR {code}: {message}", file=sys.stderr)
            raise SystemExit(1)
        return

    if args.command == "daily-run":
        result = run_daily_collection(
            db_path=args.db,
            config_path=args.config,
            raw_dir=args.raw_dir,
            sector_cache=args.sector_cache,
            log_dir=args.log_dir,
            max_backfills=args.max_backfills,
            refresh_sectors=args.refresh_sectors,
        )
        print(
            f"DAILY_RUN {result.status}: run_id={result.run_id}; "
            f"latest={result.latest_successes}; backfilled={result.backfill_successes}; "
            f"permanent_failures={result.permanent_failures}; "
            f"transient_failures={result.transient_failures}; log={result.log_path}"
        )
        for attempt in result.attempts:
            requested = attempt["requested_pcf_date"] or "latest"
            print(
                f"  {attempt['mode']} {attempt['etf_code']} {requested}: "
                f"{attempt['status']} {attempt['message']}"
            )
        if result.status in {"failed", "partial"}:
            raise SystemExit(1)
        return

    if args.command == "daily-status":
        runs = recent_daily_runs(args.db, max(1, args.limit))
        if not runs:
            print("No daily runs recorded")
            return
        for run in runs:
            print(
                f"{run['started_at']} {run['run_id']} {run['status']} "
                f"latest={run['latest_successes']} "
                f"backfilled={run['backfill_successes']} "
                f"permanent={run['permanent_failures']} "
                f"transient={run['transient_failures']} "
                f"log={run['log_path']}"
            )
        return

    if args.command == "build-report":
        all_dates = list_dates(args.db)
        if args.date:
            source_date = date.fromisoformat(args.date)
        else:
            if not all_dates:
                raise SystemExit("No snapshots found in database")
            source_date = all_dates[-1]
        prev_date = previous_date(args.db, source_date)
        if prev_date is None:
            raise SystemExit(f"No previous snapshot found before {source_date}")
        current = load_holdings(args.db, source_date)
        previous = load_holdings(args.db, prev_date)
        if not current:
            raise SystemExit(f"No holdings found for {source_date}")
        deltas = calculate_deltas(source_date, prev_date, current, previous)
        universe = load_etf_universe(args.config)
        history_dates = [item for item in all_dates if item <= source_date][-6:]
        history = {item: load_holdings(args.db, item) for item in history_dates}
        summary = build_summary(
            source_date,
            prev_date,
            current,
            previous,
            deltas,
            universe,
            history,
        )
        result = write_reports(
            summary,
            args.output,
            skip_unchanged=args.skip_unchanged,
            public_feed_path=args.public_feed,
        )
        marker = "REPORT_CHANGED" if result.content_changed else "REPORT_UNCHANGED"
        action = "wrote reports" if result.wrote_reports else "skipped report rewrite"
        print(
            f"{marker}: {action}; data_date={source_date}; "
            f"sha256={result.content_sha256}; state={result.state_path}; "
            f"dispatch={result.dispatch_path}; public_feed={result.public_feed_path}; "
            f"public_feed_changed={str(result.wrote_public_feed).lower()}"
        )
        return


if __name__ == "__main__":
    main()
