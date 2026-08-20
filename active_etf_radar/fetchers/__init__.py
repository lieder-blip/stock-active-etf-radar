from __future__ import annotations

from datetime import date
from typing import Any, Protocol

from ..models import FetchedSnapshot


class FetchError(RuntimeError):
    """Raised when an issuer response cannot safely become a snapshot."""


class TransientFetchError(FetchError):
    """A network or upstream failure that should be retried on a later run."""


class PermanentFetchError(FetchError):
    """A request that should not be retried without changing its inputs/config."""


class SnapshotUnavailableError(PermanentFetchError):
    """The issuer explicitly has no snapshot for the requested PCF date."""


class JsonClient(Protocol):
    def get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> Any: ...

    def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> Any: ...


class SnapshotFetcher(Protocol):
    provider: str

    def fetch(
        self,
        etf_code: str,
        etf_name: str,
        source_config: dict[str, Any],
        pcf_date: date | None = None,
    ) -> FetchedSnapshot: ...


def number(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("%", "")
    if not text or text in {"-", "--", "N/A"}:
        return 0.0
    return float(text)


def iso_date(value: Any) -> date:
    text = str(value or "").strip()
    if not text:
        raise FetchError("issuer response is missing a required date")
    return date.fromisoformat(text[:10].replace("/", "-"))


def derive_value_and_close(
    *, shares: float, weight: float, fund_nav: float, market_value: float = 0.0
) -> tuple[float, float]:
    value = market_value or (fund_nav * weight / 100.0)
    close = value / shares if shares else 0.0
    return value, close
