from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .fetchers import FetchError, PermanentFetchError, SnapshotFetcher
from .fetchers.allianz import AllianzFetcher
from .fetchers.capital import CapitalFetcher
from .fetchers.ezmoney import EzmoneyFetcher
from .models import FetchedSnapshot
from .universe import load_etf_config


@dataclass(frozen=True)
class CollectionResult:
    snapshots: list[FetchedSnapshot]
    errors: dict[str, str]
    error_kinds: dict[str, str]


def collect_snapshots(
    config_path: Path,
    *,
    pcf_date: date | None = None,
    only_codes: set[str] | None = None,
    fetchers: dict[str, SnapshotFetcher] | None = None,
    sector_map: dict[str, str] | None = None,
    sector_warnings: tuple[str, ...] = (),
) -> CollectionResult:
    registry = fetchers or {
        "capital": CapitalFetcher(),
        "allianz": AllianzFetcher(),
        "ezmoney": EzmoneyFetcher(),
    }
    snapshots: list[FetchedSnapshot] = []
    errors: dict[str, str] = {}
    error_kinds: dict[str, str] = {}

    for item in load_etf_config(config_path):
        code = str(item.get("code") or "").strip()
        if only_codes and code not in only_codes:
            continue
        name = str(item.get("name") or "").strip()
        source = item.get("source") or {}
        provider = str(source.get("provider") or "").strip()
        fetcher = registry.get(provider)
        if not code or not fetcher:
            errors[code or "<missing-code>"] = f"unsupported or missing provider: {provider!r}"
            error_kinds[code or "<missing-code>"] = "permanent"
            continue
        try:
            snapshot = validate_snapshot(fetcher.fetch(code, name, source, pcf_date))
            if sector_map is not None:
                snapshot = enrich_snapshot_sectors(
                    snapshot,
                    sector_map,
                    shared_warnings=sector_warnings,
                )
            snapshots.append(snapshot)
        except (FetchError, KeyError, TypeError, ValueError) as exc:
            errors[code] = str(exc)
            error_kinds[code] = (
                "permanent" if isinstance(exc, PermanentFetchError) else "transient"
            )

    if only_codes:
        configured = {item.get("code") for item in load_etf_config(config_path)}
        for missing in sorted(only_codes - configured):
            errors[missing] = "ETF code is not present in config"
            error_kinds[missing] = "permanent"
    return CollectionResult(
        snapshots=snapshots,
        errors=errors,
        error_kinds=error_kinds,
    )


def validate_snapshot(snapshot: FetchedSnapshot) -> FetchedSnapshot:
    if not snapshot.holdings:
        raise FetchError(f"{snapshot.etf_code}: issuer returned no stock holdings")
    codes: set[str] = set()
    for row in snapshot.holdings:
        if not row.stock_code:
            raise FetchError(f"{snapshot.etf_code}: holding has an empty stock code")
        if row.stock_code in codes:
            raise FetchError(f"{snapshot.etf_code}: duplicate stock code {row.stock_code}")
        codes.add(row.stock_code)
        if row.source_date != snapshot.source_date:
            raise FetchError(f"{snapshot.etf_code}: holding date does not match snapshot date")
        if row.shares <= 0 or row.weight < 0 or row.close < 0:
            raise FetchError(f"{snapshot.etf_code}: invalid values for {row.stock_code}")

    warnings = list(snapshot.warnings)
    weight_sum = sum(row.weight for row in snapshot.holdings)
    if not 50.0 <= weight_sum <= 105.0:
        warnings.append(f"股票權重合計 {weight_sum:.2f}%，請確認現金部位或來源欄位。")
    if snapshot.pcf_date < snapshot.source_date:
        warnings.append("PCF 日期早於實際持股日期，請確認來源日期定義。")
    return replace(snapshot, warnings=tuple(warnings))


def enrich_snapshot_sectors(
    snapshot: FetchedSnapshot,
    sector_map: dict[str, str],
    *,
    shared_warnings: tuple[str, ...] = (),
) -> FetchedSnapshot:
    holdings = []
    missing_codes: list[str] = []
    for row in snapshot.holdings:
        sector = row.sector or sector_map.get(row.stock_code, "")
        holdings.append(replace(row, sector=sector) if sector != row.sector else row)
        if not sector:
            missing_codes.append(row.stock_code)

    warnings = [*snapshot.warnings, *shared_warnings]
    if missing_codes:
        warnings.append(
            "以下股票代號查無官方產業分類：" + ", ".join(sorted(set(missing_codes)))
        )
    return replace(snapshot, holdings=holdings, warnings=tuple(warnings))


def archive_snapshot(snapshot: FetchedSnapshot, raw_dir: Path) -> Path:
    target_dir = raw_dir / snapshot.source_date.isoformat()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{snapshot.etf_code}-{snapshot.provider}.json"
    temporary = target.with_suffix(".json.tmp")
    document: dict[str, Any] = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "provider": snapshot.provider,
        "etf_code": snapshot.etf_code,
        "etf_name": snapshot.etf_name,
        "source_date": snapshot.source_date.isoformat(),
        "pcf_date": snapshot.pcf_date.isoformat(),
        "warnings": list(snapshot.warnings),
        "response": snapshot.raw_payload,
    }
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporary, target)
    return target
