from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import date
from pathlib import Path

from .models import Holding
from .storage import (
    init_db,
    list_dates,
    load_holdings,
    permanent_backfill_states,
    record_snapshot,
    replace_etf_holdings,
    restore_permanent_backfill_states,
    snapshot_metadata_for_date,
)


HISTORY_SCHEMA_VERSION = 1


def export_history(db_path: Path, history_dir: Path) -> list[Path]:
    paths = [
        export_history_date(db_path, source_date, history_dir)
        for source_date in list_dates(db_path)
    ]
    _write_json_atomic(
        history_dir / "backfill_state.json",
        {
            "schema_version": HISTORY_SCHEMA_VERSION,
            "permanent_failures": permanent_backfill_states(db_path),
        },
    )
    return paths


def export_history_date(
    db_path: Path,
    source_date: date,
    history_dir: Path,
) -> Path:
    rows = load_holdings(db_path, source_date)
    if not rows:
        raise ValueError(f"no holdings found for {source_date}")
    metadata = snapshot_metadata_for_date(db_path, source_date)
    holdings_by_etf: dict[str, list[Holding]] = defaultdict(list)
    for item in rows:
        holdings_by_etf[item.etf_code].append(item)

    snapshots: list[dict] = []
    for etf_code in sorted(holdings_by_etf):
        holdings = holdings_by_etf[etf_code]
        meta = metadata.get(etf_code, {})
        snapshots.append(
            {
                "etf_code": etf_code,
                "etf_name": holdings[0].etf_name,
                "pcf_date": meta.get("pcf_date"),
                "provider": meta.get("provider"),
                "warnings": meta.get("warnings", []),
                "holdings": [
                    {
                        "stock_code": item.stock_code,
                        "stock_name": item.stock_name,
                        "shares": item.shares,
                        "weight": item.weight,
                        "close": item.close,
                        "market_value": item.market_value,
                        "sector": item.sector,
                    }
                    for item in holdings
                ],
            }
        )

    payload = {
        "schema_version": HISTORY_SCHEMA_VERSION,
        "source_date": source_date.isoformat(),
        "snapshots": snapshots,
    }
    path = (
        history_dir
        / f"{source_date.year:04d}"
        / f"{source_date.month:02d}"
        / f"{source_date.day:02d}.json"
    )
    _write_json_atomic(path, payload)
    return path


def import_history_file(db_path: Path, history_path: Path) -> int:
    payload = _load_history_payload(history_path)
    source_date = date.fromisoformat(payload["source_date"])
    imported = 0
    seen_etfs: set[str] = set()

    for snapshot in payload["snapshots"]:
        etf_code = _required_text(snapshot, "etf_code")
        etf_name = _required_text(snapshot, "etf_name")
        if etf_code in seen_etfs:
            raise ValueError(f"duplicate ETF {etf_code} in {history_path}")
        seen_etfs.add(etf_code)

        holdings_payload = snapshot.get("holdings")
        if not isinstance(holdings_payload, list) or not holdings_payload:
            raise ValueError(f"ETF {etf_code} has no holdings in {history_path}")
        stock_codes: set[str] = set()
        holdings: list[Holding] = []
        for item in holdings_payload:
            stock_code = _required_text(item, "stock_code")
            if stock_code in stock_codes:
                raise ValueError(
                    f"duplicate stock {stock_code} for ETF {etf_code} in {history_path}"
                )
            stock_codes.add(stock_code)
            holdings.append(
                Holding(
                    source_date=source_date,
                    etf_code=etf_code,
                    etf_name=etf_name,
                    stock_code=stock_code,
                    stock_name=_required_text(item, "stock_name"),
                    shares=_number(item, "shares"),
                    weight=_number(item, "weight"),
                    close=_number(item, "close"),
                    market_value=_number(item, "market_value"),
                    sector=str(item.get("sector") or ""),
                )
            )
        imported += replace_etf_holdings(db_path, holdings)

        pcf_text = snapshot.get("pcf_date")
        provider = snapshot.get("provider")
        if pcf_text is not None or provider is not None:
            if not pcf_text or not provider:
                raise ValueError(
                    f"ETF {etf_code} must provide both pcf_date and provider"
                )
            warnings = snapshot.get("warnings", [])
            if not isinstance(warnings, list) or not all(
                isinstance(item, str) for item in warnings
            ):
                raise ValueError(f"ETF {etf_code} warnings must be a string list")
            record_snapshot(
                db_path,
                source_date=source_date,
                etf_code=etf_code,
                pcf_date=date.fromisoformat(str(pcf_text)),
                provider=str(provider),
                raw_path=history_path,
                warnings=warnings,
            )
    return imported


def rebuild_database_from_history(history_dir: Path, db_path: Path) -> tuple[int, int]:
    paths = sorted(history_dir.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9].json"))
    if not paths:
        raise ValueError(f"no history files found under {history_dir}")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = db_path.with_suffix(db_path.suffix + ".rebuild.tmp")
    if temporary.exists():
        temporary.unlink()
    try:
        init_db(temporary)
        imported = sum(import_history_file(temporary, path) for path in paths)
        state_path = history_dir / "backfill_state.json"
        if state_path.is_file():
            restore_permanent_backfill_states(
                temporary,
                _load_backfill_state(state_path),
            )
        os.replace(temporary, db_path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return len(paths), imported


def _load_backfill_state(path: Path) -> list[dict]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"cannot read backfill state {path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != HISTORY_SCHEMA_VERSION:
        raise ValueError(f"unsupported backfill-state schema in {path}")
    states = payload.get("permanent_failures")
    if not isinstance(states, list):
        raise ValueError(f"permanent_failures must be a list in {path}")
    validated: list[dict] = []
    for item in states:
        if not isinstance(item, dict):
            raise ValueError(f"backfill-state entry must be an object in {path}")
        etf_code = _required_text(item, "etf_code")
        requested = _required_text(item, "requested_pcf_date")
        date.fromisoformat(requested)
        attempts = item.get("attempts")
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
            raise ValueError(f"invalid attempts for {etf_code} in {path}")
        validated.append(
            {
                "etf_code": etf_code,
                "requested_pcf_date": requested,
                "attempts": attempts,
                "first_attempt_at": _required_text(item, "first_attempt_at"),
                "last_attempt_at": _required_text(item, "last_attempt_at"),
                "last_error": str(item.get("last_error") or ""),
            }
        )
    return validated


def _load_history_payload(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"cannot read history file {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"history root must be an object: {path}")
    if payload.get("schema_version") != HISTORY_SCHEMA_VERSION:
        raise ValueError(f"unsupported history schema in {path}")
    try:
        date.fromisoformat(str(payload["source_date"]))
    except (KeyError, ValueError) as exc:
        raise ValueError(f"invalid source_date in {path}") from exc
    if not isinstance(payload.get("snapshots"), list) or not payload["snapshots"]:
        raise ValueError(f"history snapshots must be a non-empty list: {path}")
    return payload


def _required_text(item: dict, field: str) -> str:
    value = str(item.get(field) or "").strip()
    if not value:
        raise ValueError(f"missing {field}")
    return value


def _number(item: dict, field: str) -> float:
    value = item.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be numeric")
    return float(value)


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    os.replace(temporary, path)
