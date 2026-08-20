from __future__ import annotations

import sqlite3
import json
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable

from .models import Holding


SCHEMA = """
CREATE TABLE IF NOT EXISTS holdings (
    source_date TEXT NOT NULL,
    etf_code TEXT NOT NULL,
    etf_name TEXT NOT NULL,
    stock_code TEXT NOT NULL,
    stock_name TEXT NOT NULL,
    shares REAL NOT NULL,
    weight REAL NOT NULL,
    close REAL NOT NULL,
    market_value REAL NOT NULL,
    sector TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source_date, etf_code, stock_code)
);

CREATE INDEX IF NOT EXISTS idx_holdings_date_etf
ON holdings (source_date, etf_code);

CREATE INDEX IF NOT EXISTS idx_holdings_stock
ON holdings (stock_code, source_date);

CREATE TABLE IF NOT EXISTS snapshots (
    source_date TEXT NOT NULL,
    etf_code TEXT NOT NULL,
    pcf_date TEXT NOT NULL,
    provider TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    raw_path TEXT NOT NULL,
    warnings TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (source_date, etf_code)
);

CREATE INDEX IF NOT EXISTS idx_snapshots_etf_pcf
ON snapshots (etf_code, pcf_date);

CREATE TABLE IF NOT EXISTS daily_runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    latest_successes INTEGER NOT NULL DEFAULT 0,
    backfill_successes INTEGER NOT NULL DEFAULT 0,
    permanent_failures INTEGER NOT NULL DEFAULT 0,
    transient_failures INTEGER NOT NULL DEFAULT 0,
    log_path TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS fetch_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    attempted_at TEXT NOT NULL,
    mode TEXT NOT NULL,
    etf_code TEXT NOT NULL,
    requested_pcf_date TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    source_date TEXT,
    actual_pcf_date TEXT,
    message TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_fetch_attempts_run
ON fetch_attempts (run_id, id);

CREATE TABLE IF NOT EXISTS backfill_state (
    etf_code TEXT NOT NULL,
    requested_pcf_date TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    first_attempt_at TEXT NOT NULL,
    last_attempt_at TEXT NOT NULL,
    last_error TEXT NOT NULL,
    PRIMARY KEY (etf_code, requested_pcf_date)
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path) -> None:
    with closing(connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)


def upsert_holdings(db_path: Path, holdings: Iterable[Holding]) -> int:
    rows = [
        (
            item.source_date.isoformat(),
            item.etf_code,
            item.etf_name,
            item.stock_code,
            item.stock_name,
            item.shares,
            item.weight,
            item.close,
            item.market_value,
            item.sector,
        )
        for item in holdings
    ]
    with closing(connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.executemany(
            """
            INSERT INTO holdings (
                source_date, etf_code, etf_name, stock_code, stock_name,
                shares, weight, close, market_value, sector
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_date, etf_code, stock_code) DO UPDATE SET
                etf_name = excluded.etf_name,
                stock_name = excluded.stock_name,
                shares = excluded.shares,
                weight = excluded.weight,
                close = excluded.close,
                market_value = excluded.market_value,
                sector = excluded.sector
            """,
            rows,
        )
    return len(rows)


def replace_etf_holdings(db_path: Path, holdings: Iterable[Holding]) -> int:
    """Replace one ETF/date snapshot so a corrected re-fetch cannot leave stale rows."""
    items = list(holdings)
    if not items:
        raise ValueError("cannot replace an ETF snapshot with no holdings")
    keys = {(item.source_date, item.etf_code) for item in items}
    if len(keys) != 1:
        raise ValueError("replacement holdings must belong to one ETF and source date")
    source_date, etf_code = next(iter(keys))
    rows = [
        (
            item.source_date.isoformat(),
            item.etf_code,
            item.etf_name,
            item.stock_code,
            item.stock_name,
            item.shares,
            item.weight,
            item.close,
            item.market_value,
            item.sector,
        )
        for item in items
    ]
    with closing(connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute(
            "DELETE FROM holdings WHERE source_date = ? AND etf_code = ?",
            (source_date.isoformat(), etf_code),
        )
        conn.executemany(
            """
            INSERT INTO holdings (
                source_date, etf_code, etf_name, stock_code, stock_name,
                shares, weight, close, market_value, sector
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
    return len(rows)


def record_snapshot(
    db_path: Path,
    *,
    source_date: date,
    etf_code: str,
    pcf_date: date,
    provider: str,
    raw_path: Path,
    warnings: Iterable[str] = (),
) -> None:
    with closing(connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute(
            """
            INSERT INTO snapshots (
                source_date, etf_code, pcf_date, provider,
                fetched_at, raw_path, warnings
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_date, etf_code) DO UPDATE SET
                pcf_date = excluded.pcf_date,
                provider = excluded.provider,
                fetched_at = excluded.fetched_at,
                raw_path = excluded.raw_path,
                warnings = excluded.warnings
            """,
            (
                source_date.isoformat(),
                etf_code,
                pcf_date.isoformat(),
                provider,
                datetime.now(timezone.utc).isoformat(),
                str(raw_path),
                json.dumps(list(warnings), ensure_ascii=False),
            ),
        )


def list_snapshot_pcf_dates(db_path: Path, etf_code: str) -> list[date]:
    with closing(connect(db_path)) as conn:
        conn.executescript(SCHEMA)
        rows = conn.execute(
            """
            SELECT DISTINCT pcf_date FROM snapshots
            WHERE etf_code = ?
            ORDER BY pcf_date
            """,
            (etf_code,),
        ).fetchall()
    return [date.fromisoformat(row["pcf_date"]) for row in rows]


def permanent_backfill_dates(db_path: Path, etf_code: str) -> set[date]:
    with closing(connect(db_path)) as conn:
        conn.executescript(SCHEMA)
        rows = conn.execute(
            """
            SELECT requested_pcf_date FROM backfill_state
            WHERE etf_code = ? AND status = 'permanent_failure'
            """,
            (etf_code,),
        ).fetchall()
    return {date.fromisoformat(row["requested_pcf_date"]) for row in rows}


def permanent_backfill_states(db_path: Path) -> list[dict]:
    with closing(connect(db_path)) as conn:
        conn.executescript(SCHEMA)
        rows = conn.execute(
            """
            SELECT etf_code, requested_pcf_date, attempts,
                   first_attempt_at, last_attempt_at, last_error
            FROM backfill_state
            WHERE status = 'permanent_failure'
            ORDER BY etf_code, requested_pcf_date
            """
        ).fetchall()
    return [dict(row) for row in rows]


def restore_permanent_backfill_states(db_path: Path, states: list[dict]) -> None:
    rows = [
        (
            item["etf_code"],
            item["requested_pcf_date"],
            "permanent_failure",
            item["attempts"],
            item["first_attempt_at"],
            item["last_attempt_at"],
            item["last_error"],
        )
        for item in states
    ]
    with closing(connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute("DELETE FROM backfill_state WHERE status = 'permanent_failure'")
        conn.executemany(
            """
            INSERT INTO backfill_state (
                etf_code, requested_pcf_date, status, attempts,
                first_attempt_at, last_attempt_at, last_error
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )


def start_daily_run(db_path: Path, run_id: str, started_at: datetime) -> None:
    with closing(connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute(
            """
            INSERT INTO daily_runs (run_id, started_at, status)
            VALUES (?, ?, 'running')
            """,
            (run_id, started_at.isoformat()),
        )


def finish_daily_run(
    db_path: Path,
    run_id: str,
    *,
    finished_at: datetime,
    status: str,
    latest_successes: int,
    backfill_successes: int,
    permanent_failures: int,
    transient_failures: int,
    log_path: Path,
) -> None:
    with closing(connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute(
            """
            UPDATE daily_runs SET
                finished_at = ?, status = ?, latest_successes = ?,
                backfill_successes = ?, permanent_failures = ?,
                transient_failures = ?, log_path = ?
            WHERE run_id = ?
            """,
            (
                finished_at.isoformat(),
                status,
                latest_successes,
                backfill_successes,
                permanent_failures,
                transient_failures,
                str(log_path),
                run_id,
            ),
        )


def record_fetch_attempt(
    db_path: Path,
    *,
    run_id: str,
    attempted_at: datetime,
    mode: str,
    etf_code: str,
    requested_pcf_date: date | None,
    status: str,
    source_date: date | None = None,
    actual_pcf_date: date | None = None,
    message: str = "",
) -> None:
    requested_text = requested_pcf_date.isoformat() if requested_pcf_date else ""
    with closing(connect(db_path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute(
            """
            INSERT INTO fetch_attempts (
                run_id, attempted_at, mode, etf_code, requested_pcf_date,
                status, source_date, actual_pcf_date, message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                attempted_at.isoformat(),
                mode,
                etf_code,
                requested_text,
                status,
                source_date.isoformat() if source_date else None,
                actual_pcf_date.isoformat() if actual_pcf_date else None,
                message,
            ),
        )
        if mode != "backfill" or requested_pcf_date is None:
            return
        if status == "success":
            conn.execute(
                "DELETE FROM backfill_state WHERE etf_code = ? AND requested_pcf_date = ?",
                (etf_code, requested_text),
            )
        elif status in {"permanent_failure", "transient_failure"}:
            conn.execute(
                """
                INSERT INTO backfill_state (
                    etf_code, requested_pcf_date, status, attempts,
                    first_attempt_at, last_attempt_at, last_error
                ) VALUES (?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(etf_code, requested_pcf_date) DO UPDATE SET
                    status = excluded.status,
                    attempts = backfill_state.attempts + 1,
                    last_attempt_at = excluded.last_attempt_at,
                    last_error = excluded.last_error
                """,
                (
                    etf_code,
                    requested_text,
                    status,
                    attempted_at.isoformat(),
                    attempted_at.isoformat(),
                    message,
                ),
            )


def recent_daily_runs(db_path: Path, limit: int = 10) -> list[dict]:
    with closing(connect(db_path)) as conn:
        conn.executescript(SCHEMA)
        rows = conn.execute(
            """
            SELECT * FROM daily_runs
            ORDER BY started_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def fetch_attempts_for_run(db_path: Path, run_id: str) -> list[dict]:
    with closing(connect(db_path)) as conn:
        conn.executescript(SCHEMA)
        rows = conn.execute(
            """
            SELECT * FROM fetch_attempts
            WHERE run_id = ?
            ORDER BY id
            """,
            (run_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def list_dates(db_path: Path) -> list[date]:
    with closing(connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT DISTINCT source_date FROM holdings ORDER BY source_date"
        ).fetchall()
    return [date.fromisoformat(row["source_date"]) for row in rows]


def load_holdings(db_path: Path, source_date: date) -> list[Holding]:
    with closing(connect(db_path)) as conn:
        rows = conn.execute(
            """
            SELECT * FROM holdings
            WHERE source_date = ?
            ORDER BY etf_code, stock_code
            """,
            (source_date.isoformat(),),
        ).fetchall()
    return [_row_to_holding(row) for row in rows]


def snapshot_metadata_for_date(db_path: Path, source_date: date) -> dict[str, dict]:
    with closing(connect(db_path)) as conn:
        conn.executescript(SCHEMA)
        rows = conn.execute(
            """
            SELECT etf_code, pcf_date, provider, warnings
            FROM snapshots
            WHERE source_date = ?
            ORDER BY etf_code
            """,
            (source_date.isoformat(),),
        ).fetchall()
    return {
        row["etf_code"]: {
            "pcf_date": row["pcf_date"],
            "provider": row["provider"],
            "warnings": json.loads(row["warnings"]),
        }
        for row in rows
    }


def previous_date(db_path: Path, source_date: date) -> date | None:
    with closing(connect(db_path)) as conn:
        row = conn.execute(
            """
            SELECT source_date FROM holdings
            WHERE source_date < ?
            ORDER BY source_date DESC
            LIMIT 1
            """,
            (source_date.isoformat(),),
        ).fetchone()
    if row is None:
        return None
    return date.fromisoformat(row["source_date"])


def _row_to_holding(row: sqlite3.Row) -> Holding:
    return Holding(
        source_date=date.fromisoformat(row["source_date"]),
        etf_code=row["etf_code"],
        etf_name=row["etf_name"],
        stock_code=row["stock_code"],
        stock_name=row["stock_name"],
        shares=row["shares"],
        weight=row["weight"],
        close=row["close"],
        market_value=row["market_value"],
        sector=row["sector"],
    )
