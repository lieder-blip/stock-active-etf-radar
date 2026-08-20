from __future__ import annotations

import json
import time
from http.cookiejar import CookieJar
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener

from . import TransientFetchError


DEFAULT_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.7",
    "User-Agent": "stock-active-etf-radar/1.0 (+low-frequency public PCF collector)",
}


class UrllibJsonClient:
    def __init__(self, timeout: float = 30.0, retries: int = 2) -> None:
        self.timeout = timeout
        self.retries = retries
        self.cookies = CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.cookies))

    def get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> Any:
        return self._request(url, method="GET", headers=headers)

    def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> Any:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        merged = {"Content-Type": "application/json; charset=UTF-8", **(headers or {})}
        return self._request(url, method="POST", body=body, headers=merged)

    def _request(
        self,
        url: str,
        *,
        method: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        merged = {**DEFAULT_HEADERS, **(headers or {})}
        request = Request(url, data=body, headers=merged, method=method)
        last_error: Exception | None = None
        attempts = 0

        for attempt in range(self.retries + 1):
            attempts = attempt + 1
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    charset = response.headers.get_content_charset() or "utf-8"
                    return json.loads(response.read().decode(charset).lstrip("\ufeff"))
            except HTTPError as exc:
                last_error = exc
                if exc.code not in {429, 500, 502, 503, 504}:
                    break
            except (URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_error = exc
            if attempt < self.retries:
                time.sleep(2**attempt)

        detail = f"{type(last_error).__name__}: {last_error}" if last_error else "unknown error"
        raise TransientFetchError(
            f"{method} {url} failed after {attempts} attempt(s): {detail}"
        )
