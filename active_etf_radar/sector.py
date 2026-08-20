from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


LISTED_URL = "https://isin.twse.com.tw/isin/C_public.jsp?strMode=2"
OTC_URL = "https://isin.twse.com.tw/isin/C_public.jsp?strMode=4"


class SectorMapError(RuntimeError):
    """Raised when the official sector pages cannot be downloaded or parsed."""


class HtmlClient(Protocol):
    def get_bytes(self, url: str) -> bytes: ...


class UrllibHtmlClient:
    def __init__(self, timeout: float = 30.0, retries: int = 2) -> None:
        self.timeout = timeout
        self.retries = retries

    def get_bytes(self, url: str) -> bytes:
        request = Request(
            url,
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "zh-TW,zh;q=0.9",
                "User-Agent": (
                    "stock-active-etf-radar/1.0 "
                    "(+weekly public TWSE sector-map refresh)"
                ),
            },
            method="GET",
        )
        last_error: Exception | None = None
        attempts = 0
        for attempt in range(self.retries + 1):
            attempts = attempt + 1
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    return response.read()
            except HTTPError as exc:
                last_error = exc
                if exc.code not in {429, 500, 502, 503, 504}:
                    break
            except (URLError, TimeoutError) as exc:
                last_error = exc
            if attempt < self.retries:
                time.sleep(2**attempt)

        detail = f"{type(last_error).__name__}: {last_error}" if last_error else "unknown error"
        raise SectorMapError(
            f"GET {url} failed after {attempts} attempt(s): {detail}"
        )


@dataclass(frozen=True)
class SectorMapResult:
    mapping: dict[str, str]
    warnings: tuple[str, ...]
    updated_at: datetime | None
    refreshed: bool


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._in_cell = False
        self._cell_parts: list[str] = []
        self._row: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        lowered = tag.lower()
        if lowered == "tr":
            self._row = []
        elif lowered == "td":
            self._in_cell = True
            self._cell_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered == "td":
            text = " ".join("".join(self._cell_parts).split())
            self._row.append(text)
            self._in_cell = False
        elif lowered == "tr" and self._row:
            self.rows.append(self._row)


def fetch_sector_map(client: HtmlClient | None = None) -> dict[str, str]:
    http = client or UrllibHtmlClient()
    mapping: dict[str, str] = {}
    for url in (LISTED_URL, OTC_URL):
        page_mapping = parse_sector_html(http.get_bytes(url))
        if not page_mapping:
            raise SectorMapError(f"TWSE ISIN page returned no sector mappings: {url}")
        mapping.update(page_mapping)
    return mapping


def parse_sector_html(payload: bytes, encoding: str = "cp950") -> dict[str, str]:
    try:
        text = payload.decode(encoding)
    except UnicodeDecodeError as exc:
        raise SectorMapError(f"cannot decode TWSE ISIN page as {encoding}: {exc}") from exc

    parser = _TableParser()
    parser.feed(text)
    mapping: dict[str, str] = {}
    for row in parser.rows:
        if len(row) < 5:
            continue
        market = row[3].strip()
        sector = row[4].strip()
        if not sector or not (market == "上櫃" or market.startswith("上市")):
            continue
        code = re.split(r"[@\s\u3000]+", row[0].strip(), maxsplit=1)[0]
        if code and code != "有價證券代號及名稱":
            mapping[code] = sector
    return mapping


def load_sector_map(
    cache_path: Path,
    *,
    max_age_days: int = 7,
    force_refresh: bool = False,
    fetcher: Callable[[], dict[str, str]] = fetch_sector_map,
    now: datetime | None = None,
) -> SectorMapResult:
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    cached_map, updated_at = _read_cache(cache_path)
    age_days = _age_days(current_time, updated_at)

    if cached_map and not force_refresh and age_days is not None and age_days <= max_age_days:
        return SectorMapResult(cached_map, (), updated_at, False)

    try:
        mapping = fetcher()
        if not mapping:
            raise SectorMapError("sector refresh returned an empty mapping")
        _write_cache(cache_path, mapping, current_time)
        return SectorMapResult(mapping, (), current_time, True)
    except (SectorMapError, HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        if cached_map:
            age_text = str(age_days) if age_days is not None else "未知"
            warning = f"產業對照表已 {age_text} 天未更新（刷新失敗：{exc}）"
            return SectorMapResult(cached_map, (warning,), updated_at, False)
        warning = f"產業對照表無可用快取（刷新失敗：{exc}）"
        return SectorMapResult({}, (warning,), None, False)


def _read_cache(cache_path: Path) -> tuple[dict[str, str], datetime | None]:
    if not cache_path.is_file():
        return {}, None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        raw_map = data.get("map")
        updated_text = data.get("updated_at")
        if not isinstance(raw_map, dict) or not updated_text:
            return {}, None
        mapping = {
            str(code): str(sector)
            for code, sector in raw_map.items()
            if str(code) and str(sector)
        }
        updated_at = datetime.fromisoformat(str(updated_text).replace("Z", "+00:00"))
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        return mapping, updated_at
    except (json.JSONDecodeError, OSError, TypeError, ValueError):
        return {}, None


def _write_cache(cache_path: Path, mapping: dict[str, str], updated_at: datetime) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
    document = {
        "updated_at": updated_at.astimezone(timezone.utc).isoformat(),
        "map": dict(sorted(mapping.items())),
    }
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    os.replace(temporary, cache_path)


def _age_days(now: datetime, updated_at: datetime | None) -> int | None:
    if updated_at is None:
        return None
    seconds = max(0.0, (now - updated_at.astimezone(now.tzinfo)).total_seconds())
    return int(seconds // 86_400)
