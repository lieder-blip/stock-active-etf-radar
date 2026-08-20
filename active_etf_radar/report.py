from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


@dataclass(frozen=True)
class ReportWriteResult:
    content_changed: bool
    wrote_reports: bool
    content_sha256: str
    state_path: Path
    dispatch_path: Path
    public_feed_path: Path | None
    wrote_public_feed: bool


def write_reports(
    summary: dict,
    output_dir: Path,
    *,
    skip_unchanged: bool = False,
    public_feed_path: Path | None = None,
) -> ReportWriteResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    state_path = output_dir / "report_state.json"
    dispatch_path = output_dir / "ai_dispatch.json"
    canonical = {**summary, "report_name": "主動 ETF 法人雷達"}
    canonical_json = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    content_sha256 = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
    content_changed = _load_previous_sha256(state_path) != content_sha256
    wrote_reports = content_changed or not skip_unchanged
    checked_at = datetime.now(timezone(timedelta(hours=8))).isoformat()

    if wrote_reports:
        enriched = {**canonical, "generated_at": checked_at}
        _write_text_atomic(
            output_dir / "latest_report.json",
            json.dumps(enriched, ensure_ascii=False, separators=(",", ":")),
        )
        _write_text_atomic(output_dir / "latest_report.md", render_markdown(enriched))

    state = {
        "data_date": summary["data_date"],
        "content_sha256": content_sha256,
        "changed": content_changed,
        "wrote_reports": wrote_reports,
        "checked_at": checked_at,
    }
    _write_text_atomic(
        state_path,
        json.dumps(state, ensure_ascii=False, separators=(",", ":")),
    )
    dispatch = {
        "schema_version": 1,
        "should_invoke_ai": content_changed,
        "reason": "report_changed" if content_changed else "report_unchanged",
        "data_date": summary["data_date"],
        "content_sha256": content_sha256,
        "input_file": "latest_report.md",
        "checked_at": checked_at,
    }
    _write_text_atomic(
        dispatch_path,
        json.dumps(dispatch, ensure_ascii=False, separators=(",", ":")),
    )
    wrote_public_feed = False
    if public_feed_path is not None:
        wrote_public_feed = _write_public_feed(
            canonical,
            content_sha256,
            checked_at,
            public_feed_path,
        )
    return ReportWriteResult(
        content_changed=content_changed,
        wrote_reports=wrote_reports,
        content_sha256=content_sha256,
        state_path=state_path,
        dispatch_path=dispatch_path,
        public_feed_path=public_feed_path,
        wrote_public_feed=wrote_public_feed,
    )


def _load_previous_sha256(state_path: Path) -> str | None:
    if not state_path.is_file():
        return None
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    value = state.get("content_sha256")
    return str(value) if value else None


def _write_public_feed(
    canonical_report: dict,
    content_sha256: str,
    published_at: str,
    public_feed_path: Path,
) -> bool:
    if _load_previous_sha256(public_feed_path) == content_sha256:
        return False
    public_feed_path.parent.mkdir(parents=True, exist_ok=True)
    feed = {
        "schema_version": 2,
        "content_sha256": content_sha256,
        "published_at": published_at,
        "report": canonical_report,
    }
    _write_text_atomic(
        public_feed_path,
        json.dumps(feed, ensure_ascii=False, separators=(",", ":")),
    )
    return True


def _write_text_atomic(path: Path, content: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    os.replace(temporary, path)


def render_markdown(summary: dict) -> str:
    lines = [
        "# 主動 ETF 法人雷達",
        "",
        f"資料日期：{summary['data_date']}",
        f"前一快照：{summary['previous_date']}",
        f"風險狀態：{summary['market_regime']['active_etf_risk']}",
        "",
        "## 總覽",
        "",
        summary["market_regime"]["summary"],
        "",
        f"- 總淨流量：{_amount_text(summary['exposure']['net_active_flow'])}",
        f"- Breadth：{summary['exposure']['increase_etf_count']} 增／{summary['exposure']['decrease_etf_count']} 減",
        f"- ETF 平均股票配置：{_optional_percent(summary['active_allocation']['average_stock_weight_pct'])}",
        f"- 股票部位估算總額：{_amount_text(summary['active_allocation']['aggregate_stock_market_value'])}",
        f"- 資料完整率：{summary['coverage']['completeness']:.0%}"
        f"（追蹤 {summary['coverage']['tracked_etfs']} 檔／缺資料 {summary['coverage']['stale_etfs']} 檔）",
        "",
        "## 警示",
        "",
    ]
    lines.extend(_warning_lines(summary["warnings"]))
    lines += [
        "",
        "## 多日趨勢",
        "",
    ]
    lines.extend(_timeframe_lines(summary["timeframes"]))
    lines += [
        "",
        "### 各 ETF 股票配置",
        "",
    ]
    lines.extend(_allocation_lines(summary["active_allocation"]["by_etf"]))
    lines += [
        "",
        "## 法人共同加碼",
        "",
    ]
    lines.extend(_stock_lines(summary["top_buys"]))
    lines.extend(["", "## 法人共同減碼", ""])
    lines.extend(_stock_lines(summary["top_sells"]))
    lines.extend(["", "## 產業資金流", "", "### 流入", ""])
    lines.extend(_sector_lines(summary["sector_rotation"]["inflow"]))
    lines.extend(["", "### 流出", ""])
    lines.extend(_sector_lines(summary["sector_rotation"]["outflow"]))
    lines.append("")
    return "\n".join(lines)


def _warning_lines(items: list[dict]) -> list[str]:
    if not items:
        return ["- 無警示"]
    return [f"- [{item['level']}] {item['message']}" for item in items]


def _timeframe_lines(timeframes: dict[str, dict]) -> list[str]:
    lines: list[str] = []
    for label in ("1d", "3d", "5d"):
        item = timeframes[label]
        if item["status"] == "insufficient_data":
            lines.append(
                f"- {label.upper()}｜資料不足｜"
                f"{item['comparison_count']}/{item['required_comparison_count']} 個比較區間"
            )
            continue
        coverage = item["coverage"]
        lines.append(
            f"- {label.upper()}｜{item['status']}｜"
            f"淨流量 {_amount_text(item['net_active_flow'])}｜"
            f"正／負／平 {item['positive_flow_days']}/{item['negative_flow_days']}/{item['flat_days']} 日｜"
            f"平均股票配置 {item['average_stock_weight_delta_pp']:+.2f}pp｜"
            f"完整 ETF {coverage['complete_etfs']}/{coverage['tracked_etfs']}"
        )
    return lines


def _allocation_lines(items: list[dict]) -> list[str]:
    if not items:
        return ["- 無可用 ETF 配置資料"]
    lines: list[str] = []
    for item in items:
        if item["status"] == "missing":
            lines.append(f"- {item['etf_code']} {item['etf_name']}｜缺資料")
        else:
            lines.append(
                f"- {item['etf_code']} {item['etf_name']}｜"
                f"股票配置 {item['stock_weight_pct']:.2f}%｜"
                f"估算市值 {_amount_text(item['estimated_stock_market_value'])}"
            )
    return lines


def _stock_lines(items: list[dict]) -> list[str]:
    if not items:
        return ["- 無明顯訊號"]
    return [
        (
            f"- {item['stock_name']} {item['stock_code']}｜"
            f"{_amount_text(item['estimated_trade_value'])}｜"
            f"{item['buying_etf_count']} 買／{item['selling_etf_count']} 賣｜"
            f"權重變化 {item['avg_weight_delta_pp']:+.2f}pp｜"
            f"{item['sector']}"
        )
        for item in items
    ]


def _sector_lines(items: list[dict]) -> list[str]:
    if not items:
        return ["- 無明顯訊號"]
    return [
        f"- {item['sector']}｜{_amount_text(item['estimated_trade_value'])}"
        for item in items
    ]


def _amount_text(value: float) -> str:
    if abs(value) >= 100_000_000:
        return f"{round(value / 100_000_000, 2)} 億"
    return f"{round(value / 10_000, 2)} 萬"


def _optional_percent(value: float | None) -> str:
    return f"{value:.2f}%" if value is not None else "資料不足"
