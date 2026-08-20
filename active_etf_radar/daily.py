from __future__ import annotations

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .collector import archive_snapshot, collect_snapshots
from .fetchers import SnapshotFetcher
from .models import FetchedSnapshot
from .sector import SectorMapResult, load_sector_map
from .storage import (
    finish_daily_run,
    list_snapshot_pcf_dates,
    permanent_backfill_dates,
    record_fetch_attempt,
    record_snapshot,
    replace_etf_holdings,
    start_daily_run,
)
from .universe import load_etf_config


@dataclass(frozen=True)
class DailyRunResult:
    run_id: str
    status: str
    latest_successes: int
    backfill_successes: int
    permanent_failures: int
    transient_failures: int
    attempts: tuple[dict, ...]
    log_path: Path

    @property
    def has_retryable_failures(self) -> bool:
        return self.transient_failures > 0


def find_missing_pcf_dates(known_dates: list[date]) -> list[date]:
    """Find missing weekdays between locally observed PCF boundaries."""
    unique = sorted(set(known_dates))
    if len(unique) < 2:
        return []
    known = set(unique)
    current = unique[0] + timedelta(days=1)
    end = unique[-1]
    missing: list[date] = []
    while current < end:
        if current.weekday() < 5 and current not in known:
            missing.append(current)
        current += timedelta(days=1)
    return missing


def run_daily_collection(
    *,
    db_path: Path,
    config_path: Path,
    raw_dir: Path,
    sector_cache: Path,
    log_dir: Path,
    max_backfills: int = 20,
    refresh_sectors: bool = False,
    fetchers: dict[str, SnapshotFetcher] | None = None,
    sector_loader: Callable[..., SectorMapResult] = load_sector_map,
    now: datetime | None = None,
) -> DailyRunResult:
    if max_backfills < 0:
        raise ValueError("max_backfills must be non-negative")
    started_at = now or datetime.now(timezone.utc)
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    run_id = f"{started_at.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    start_daily_run(db_path, run_id, started_at)

    attempts: list[dict] = []
    latest_successes = 0
    backfill_successes = 0
    permanent_failures = 0
    transient_failures = 0
    latest_failures = 0

    sectors = sector_loader(
        sector_cache,
        force_refresh=refresh_sectors,
    )
    latest = collect_snapshots(
        config_path,
        fetchers=fetchers,
        sector_map=sectors.mapping,
        sector_warnings=sectors.warnings,
    )

    for snapshot in latest.snapshots:
        try:
            _persist_snapshot(db_path, raw_dir, snapshot)
            latest_successes += 1
            _record_attempt(
                db_path,
                attempts,
                run_id=run_id,
                mode="latest",
                etf_code=snapshot.etf_code,
                status="success",
                source_date=snapshot.source_date,
                actual_pcf_date=snapshot.pcf_date,
                message="; ".join(snapshot.warnings),
            )
        except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
            latest_failures += 1
            transient_failures += 1
            _record_attempt(
                db_path,
                attempts,
                run_id=run_id,
                mode="latest",
                etf_code=snapshot.etf_code,
                status="transient_failure",
                message=f"persistence failed: {exc}",
            )

    for code, message in latest.errors.items():
        kind = latest.error_kinds.get(code, "transient")
        status = f"{kind}_failure"
        latest_failures += 1
        if kind == "permanent":
            permanent_failures += 1
        else:
            transient_failures += 1
        _record_attempt(
            db_path,
            attempts,
            run_id=run_id,
            mode="latest",
            etf_code=code,
            status=status,
            message=message,
        )

    candidates: list[tuple[date, str]] = []
    for item in load_etf_config(config_path):
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        known_dates = list_snapshot_pcf_dates(db_path, code)
        permanent_dates = permanent_backfill_dates(db_path, code)
        candidates.extend(
            (missing_date, code)
            for missing_date in find_missing_pcf_dates(known_dates)
            if missing_date not in permanent_dates
        )
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)

    for requested_date, code in candidates[:max_backfills]:
        result = collect_snapshots(
            config_path,
            pcf_date=requested_date,
            only_codes={code},
            fetchers=fetchers,
            sector_map=sectors.mapping,
            sector_warnings=sectors.warnings,
        )
        if result.snapshots:
            snapshot = result.snapshots[0]
            if snapshot.pcf_date != requested_date:
                message = (
                    f"issuer returned PCF {snapshot.pcf_date} for requested "
                    f"date {requested_date}"
                )
                permanent_failures += 1
                _record_attempt(
                    db_path,
                    attempts,
                    run_id=run_id,
                    mode="backfill",
                    etf_code=code,
                    requested_pcf_date=requested_date,
                    status="permanent_failure",
                    message=message,
                )
                continue
            try:
                _persist_snapshot(db_path, raw_dir, snapshot)
                backfill_successes += 1
                _record_attempt(
                    db_path,
                    attempts,
                    run_id=run_id,
                    mode="backfill",
                    etf_code=code,
                    requested_pcf_date=requested_date,
                    status="success",
                    source_date=snapshot.source_date,
                    actual_pcf_date=snapshot.pcf_date,
                    message="; ".join(snapshot.warnings),
                )
            except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
                transient_failures += 1
                _record_attempt(
                    db_path,
                    attempts,
                    run_id=run_id,
                    mode="backfill",
                    etf_code=code,
                    requested_pcf_date=requested_date,
                    status="transient_failure",
                    message=f"persistence failed: {exc}",
                )
            continue

        message = result.errors.get(code, "backfill returned no snapshot")
        kind = result.error_kinds.get(code, "transient")
        status = f"{kind}_failure"
        if kind == "permanent":
            permanent_failures += 1
        else:
            transient_failures += 1
        _record_attempt(
            db_path,
            attempts,
            run_id=run_id,
            mode="backfill",
            etf_code=code,
            requested_pcf_date=requested_date,
            status=status,
            message=message,
        )

    if latest_successes == 0:
        status = "failed"
    elif latest_failures or transient_failures:
        status = "partial"
    elif permanent_failures:
        status = "success_with_permanent_gaps"
    else:
        status = "success"

    finished_at = datetime.now(timezone.utc)
    try:
        log_path = _write_run_log(
            log_dir,
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            status=status,
            latest_successes=latest_successes,
            backfill_successes=backfill_successes,
            permanent_failures=permanent_failures,
            transient_failures=transient_failures,
            attempts=attempts,
        )
    except OSError as exc:
        transient_failures += 1
        status = "failed" if latest_successes == 0 else "partial"
        log_path = Path("<run-log-unavailable>")
        _record_attempt(
            db_path,
            attempts,
            run_id=run_id,
            mode="metadata",
            etf_code="RUN_LOG",
            status="transient_failure",
            message=f"cannot write JSON run log: {exc}",
        )
    finish_daily_run(
        db_path,
        run_id,
        finished_at=finished_at,
        status=status,
        latest_successes=latest_successes,
        backfill_successes=backfill_successes,
        permanent_failures=permanent_failures,
        transient_failures=transient_failures,
        log_path=log_path,
    )
    return DailyRunResult(
        run_id=run_id,
        status=status,
        latest_successes=latest_successes,
        backfill_successes=backfill_successes,
        permanent_failures=permanent_failures,
        transient_failures=transient_failures,
        attempts=tuple(attempts),
        log_path=log_path,
    )


def _persist_snapshot(db_path: Path, raw_dir: Path, snapshot: FetchedSnapshot) -> None:
    raw_path = archive_snapshot(snapshot, raw_dir)
    replace_etf_holdings(db_path, snapshot.holdings)
    record_snapshot(
        db_path,
        source_date=snapshot.source_date,
        etf_code=snapshot.etf_code,
        pcf_date=snapshot.pcf_date,
        provider=snapshot.provider,
        raw_path=raw_path,
        warnings=snapshot.warnings,
    )


def _record_attempt(
    db_path: Path,
    attempts: list[dict],
    *,
    run_id: str,
    mode: str,
    etf_code: str,
    status: str,
    requested_pcf_date: date | None = None,
    source_date: date | None = None,
    actual_pcf_date: date | None = None,
    message: str = "",
) -> None:
    attempted_at = datetime.now(timezone.utc)
    item = {
        "attempted_at": attempted_at.isoformat(),
        "mode": mode,
        "etf_code": etf_code,
        "requested_pcf_date": (
            requested_pcf_date.isoformat() if requested_pcf_date else None
        ),
        "status": status,
        "source_date": source_date.isoformat() if source_date else None,
        "actual_pcf_date": actual_pcf_date.isoformat() if actual_pcf_date else None,
        "message": message,
    }
    attempts.append(item)
    record_fetch_attempt(
        db_path,
        run_id=run_id,
        attempted_at=attempted_at,
        mode=mode,
        etf_code=etf_code,
        requested_pcf_date=requested_pcf_date,
        status=status,
        source_date=source_date,
        actual_pcf_date=actual_pcf_date,
        message=message,
    )


def _write_run_log(
    log_dir: Path,
    *,
    run_id: str,
    started_at: datetime,
    finished_at: datetime,
    status: str,
    latest_successes: int,
    backfill_successes: int,
    permanent_failures: int,
    transient_failures: int,
    attempts: list[dict],
) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{run_id}.json"
    temporary = path.with_suffix(".json.tmp")
    document = {
        "run_id": run_id,
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "status": status,
        "latest_successes": latest_successes,
        "backfill_successes": backfill_successes,
        "permanent_failures": permanent_failures,
        "transient_failures": transient_failures,
        "attempts": attempts,
    }
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporary, path)
    return path
