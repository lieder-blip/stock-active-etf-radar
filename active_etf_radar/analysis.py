from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Mapping

from .models import Holding, HoldingDelta


RISK_ON_MIN_TOP_SECTOR_SHARE = 0.35


def calculate_deltas(
    current_date: date,
    previous_date: date,
    current: list[Holding],
    previous: list[Holding],
) -> list[HoldingDelta]:
    # An ETF missing from today's snapshot has no data, not a liquidation —
    # excluding it here stops its prior holdings from reading as a full sell-off.
    current_etf_codes = {item.etf_code for item in current}
    previous_by_key = {
        (item.etf_code, item.stock_code): item
        for item in previous
        if item.etf_code in current_etf_codes
    }
    current_by_key = {
        (item.etf_code, item.stock_code): item
        for item in current
    }
    keys = sorted(set(previous_by_key) | set(current_by_key))
    deltas: list[HoldingDelta] = []

    for key in keys:
        current_item = current_by_key.get(key)
        previous_item = previous_by_key.get(key)
        item = current_item or previous_item
        if item is None:
            continue

        current_shares = current_item.shares if current_item else 0.0
        previous_shares = previous_item.shares if previous_item else 0.0
        current_weight = current_item.weight if current_item else 0.0
        previous_weight = previous_item.weight if previous_item else 0.0
        price = current_item.close if current_item else previous_item.close

        deltas.append(
            HoldingDelta(
                source_date=current_date,
                previous_date=previous_date,
                etf_code=item.etf_code,
                etf_name=item.etf_name,
                stock_code=item.stock_code,
                stock_name=item.stock_name,
                sector=item.sector,
                shares_delta=current_shares - previous_shares,
                weight_delta=current_weight - previous_weight,
                estimated_trade_value=(current_shares - previous_shares) * price,
            )
        )

    return deltas


def build_summary(
    current_date: date,
    previous_date: date,
    current: list[Holding],
    previous: list[Holding],
    deltas: list[HoldingDelta],
    universe: dict[str, str] | None = None,
    history: Mapping[date, list[Holding]] | None = None,
) -> dict:
    etf_exposure_delta = defaultdict(float)
    stock_summary = {}
    sector_summary = defaultdict(float)

    for delta in deltas:
        etf_exposure_delta[delta.etf_code] += delta.estimated_trade_value
        sector_summary[delta.sector or "未分類"] += delta.estimated_trade_value

        item = stock_summary.setdefault(
            delta.stock_code,
            {
                "stock_code": delta.stock_code,
                "stock_name": delta.stock_name,
                "sector": delta.sector or "未分類",
                "estimated_trade_value": 0.0,
                "buying_etf_count": 0,
                "selling_etf_count": 0,
                "etfs": [],
                "weight_delta_sum": 0.0,
                "weight_delta_count": 0,
            },
        )
        item["estimated_trade_value"] += delta.estimated_trade_value
        if delta.estimated_trade_value > 0:
            item["buying_etf_count"] += 1
        elif delta.estimated_trade_value < 0:
            item["selling_etf_count"] += 1
        if delta.estimated_trade_value != 0:
            item["etfs"].append(delta.etf_code)
        item["weight_delta_sum"] += delta.weight_delta
        item["weight_delta_count"] += 1

    top_buys = sorted(
        stock_summary.values(),
        key=lambda item: item["estimated_trade_value"],
        reverse=True,
    )[:10]
    top_sells = sorted(
        stock_summary.values(),
        key=lambda item: item["estimated_trade_value"],
    )[:10]

    increase_etfs = sum(1 for value in etf_exposure_delta.values() if value > 0)
    decrease_etfs = sum(1 for value in etf_exposure_delta.values() if value < 0)
    net_flow = sum(etf_exposure_delta.values())

    ranked_inflow = sorted(sector_summary.items(), key=lambda item: item[1], reverse=True)
    inflow = ranked_inflow[:5]
    outflow = sorted(sector_summary.items(), key=lambda item: item[1])[:5]
    positive_inflow_concentration = calculate_positive_inflow_concentration(
        ranked_inflow
    )
    regime = classify_regime(net_flow, increase_etfs, decrease_etfs, ranked_inflow)

    current_etf_codes = {item.etf_code for item in current}
    previous_etf_codes = {item.etf_code for item in previous}
    excluded_etfs = sorted(previous_etf_codes - current_etf_codes)

    if universe:
        universe_codes = set(universe)
        stale_codes = sorted(universe_codes - current_etf_codes)
        unexpected_codes = sorted(current_etf_codes - universe_codes)
        tracked_etfs = len(universe_codes)
        updated_etfs = len(universe_codes & current_etf_codes)
    else:
        stale_codes = excluded_etfs
        unexpected_codes = []
        tracked_etfs = len(current_etf_codes)
        updated_etfs = tracked_etfs

    completeness = (updated_etfs / tracked_etfs) if tracked_etfs else 0.0
    warnings = build_warnings(
        current_date=current_date,
        previous_date=previous_date,
        universe=universe,
        stale_codes=stale_codes,
        unexpected_codes=unexpected_codes,
        excluded_etfs=excluded_etfs,
    )

    multiday = build_multiday_metrics(
        history
        or {
            previous_date: previous,
            current_date: current,
        },
        universe,
    )
    warnings.extend(build_multiday_warnings(multiday["timeframes"]))

    return {
        "data_date": current_date.isoformat(),
        "previous_date": previous_date.isoformat(),
        "coverage": {
            "tracked_etfs": tracked_etfs,
            "updated_etfs": updated_etfs,
            "stale_etfs": len(stale_codes),
            "completeness": _clean_round(completeness, 4),
        },
        "market_regime": {
            "active_etf_risk": regime,
            "positive_inflow_concentration": _clean_round(
                positive_inflow_concentration, 4
            ),
            "risk_on_concentration_threshold": RISK_ON_MIN_TOP_SECTOR_SHARE,
            "summary": build_regime_summary(
                regime,
                net_flow,
                increase_etfs,
                decrease_etfs,
                positive_inflow_concentration,
            ),
        },
        "exposure": {
            "net_active_flow": _clean_round(net_flow, 2),
            "net_active_flow_yi": _clean_round(net_flow / 100_000_000, 2),
            "increase_etf_count": increase_etfs,
            "decrease_etf_count": decrease_etfs,
        },
        **multiday,
        "top_buys": [_format_stock(item) for item in top_buys if item["estimated_trade_value"] > 0],
        "top_sells": [_format_stock(item) for item in top_sells if item["estimated_trade_value"] < 0],
        "sector_rotation": {
            "inflow": [_format_sector(name, value) for name, value in inflow if value > 0],
            "outflow": [_format_sector(name, value) for name, value in outflow if value < 0],
        },
        "warnings": warnings,
    }


def build_multiday_warnings(timeframes: dict[str, dict]) -> list[dict]:
    warnings: list[dict] = []
    for label in ("1d", "3d", "5d"):
        timeframe = timeframes[label]
        if timeframe["status"] == "insufficient_data":
            warnings.append(
                {
                    "level": "info",
                    "type": "insufficient_trend_history",
                    "message": (
                        f"{label.upper()} 趨勢需要 "
                        f"{timeframe['required_comparison_count']} 個比較區間，"
                        f"目前只有 {timeframe['comparison_count']} 個，不做連續趨勢判讀。"
                    ),
                }
            )
        elif timeframe["status"] == "partial":
            coverage = timeframe["coverage"]
            warnings.append(
                {
                    "level": "warning",
                    "type": "partial_trend_coverage",
                    "message": (
                        f"{label.upper()} 趨勢只有 "
                        f"{coverage['complete_etfs']}/{coverage['tracked_etfs']} 檔 ETF "
                        "在整個窗口資料完整，結果僅代表可比較標的。"
                    ),
                }
            )
    return warnings


def build_multiday_metrics(
    history: Mapping[date, list[Holding]],
    universe: dict[str, str] | None = None,
) -> dict:
    ordered_history = {
        source_date: history[source_date]
        for source_date in sorted(history)
    }
    if not ordered_history:
        return {
            "active_allocation": _build_active_allocation([], universe),
            "timeframes": {
                label: _insufficient_timeframe(
                    [], required, len(universe) if universe else 0
                )
                for label, required in (("1d", 1), ("3d", 3), ("5d", 5))
            },
        }

    current = ordered_history[next(reversed(ordered_history))]
    return {
        "active_allocation": _build_active_allocation(current, universe),
        "timeframes": {
            label: _build_timeframe(ordered_history, universe, required)
            for label, required in (("1d", 1), ("3d", 3), ("5d", 5))
        },
    }


def _build_active_allocation(
    current: list[Holding],
    universe: dict[str, str] | None,
) -> dict:
    holdings_by_etf: dict[str, list[Holding]] = defaultdict(list)
    for item in current:
        if universe and item.etf_code not in universe:
            continue
        holdings_by_etf[item.etf_code].append(item)

    tracked_codes = sorted(universe) if universe else sorted(holdings_by_etf)
    available_codes = [code for code in tracked_codes if code in holdings_by_etf]
    by_etf: list[dict] = []
    total_market_value = 0.0
    stock_weights: list[float] = []

    for code in tracked_codes:
        rows = holdings_by_etf.get(code, [])
        if not rows:
            by_etf.append(
                {
                    "etf_code": code,
                    "etf_name": universe.get(code, "") if universe else "",
                    "status": "missing",
                    "stock_weight_pct": None,
                    "estimated_stock_market_value": None,
                    "estimated_stock_market_value_yi": None,
                }
            )
            continue

        stock_weight = sum(item.weight for item in rows)
        market_value = sum(item.market_value for item in rows)
        total_market_value += market_value
        stock_weights.append(stock_weight)
        by_etf.append(
            {
                "etf_code": code,
                "etf_name": rows[0].etf_name,
                "status": "available",
                "stock_weight_pct": _clean_round(stock_weight, 4),
                "estimated_stock_market_value": _clean_round(market_value, 2),
                "estimated_stock_market_value_yi": _clean_round(
                    market_value / 100_000_000, 4
                ),
            }
        )

    tracked_count = len(tracked_codes)
    available_count = len(available_codes)
    return {
        "status": (
            "complete"
            if tracked_count and available_count == tracked_count
            else "partial"
            if available_count
            else "insufficient_data"
        ),
        "tracked_etfs": tracked_count,
        "available_etfs": available_count,
        "completeness": _clean_round(
            available_count / tracked_count if tracked_count else 0.0,
            4,
        ),
        "average_stock_weight_pct": (
            _clean_round(sum(stock_weights) / len(stock_weights), 4)
            if stock_weights
            else None
        ),
        "aggregate_stock_market_value": _clean_round(total_market_value, 2),
        "aggregate_stock_market_value_yi": _clean_round(
            total_market_value / 100_000_000, 4
        ),
        "by_etf": by_etf,
    }


def _build_timeframe(
    history: Mapping[date, list[Holding]],
    universe: dict[str, str] | None,
    required_comparisons: int,
) -> dict:
    dates = list(history)
    required_dates = required_comparisons + 1
    if len(dates) < required_dates:
        tracked_codes = (
            set(universe)
            if universe
            else {
                item.etf_code
                for source_date in dates
                for item in history[source_date]
            }
        )
        return _insufficient_timeframe(
            dates,
            required_comparisons,
            len(tracked_codes),
        )

    window_dates = dates[-required_dates:]
    codes_by_date = {
        source_date: {
            item.etf_code
            for item in history[source_date]
            if not universe or item.etf_code in universe
        }
        for source_date in window_dates
    }
    tracked_codes = set(universe) if universe else set().union(*codes_by_date.values())
    complete_codes = set(tracked_codes)
    for source_date in window_dates:
        complete_codes &= codes_by_date[source_date]

    tracked_count = len(tracked_codes)
    complete_count = len(complete_codes)
    completeness = complete_count / tracked_count if tracked_count else 0.0
    if not complete_codes:
        result = _insufficient_timeframe(
            window_dates,
            required_comparisons,
            tracked_count,
        )
        result["coverage"] = {
            "tracked_etfs": tracked_count,
            "complete_etfs": 0,
            "completeness": 0.0,
            "complete_etf_codes": [],
        }
        return result

    daily: list[dict] = []
    etf_flow = defaultdict(float)
    positive_flow_days = 0
    negative_flow_days = 0
    flat_days = 0

    for previous_date, current_date in zip(window_dates, window_dates[1:]):
        previous = [
            item for item in history[previous_date] if item.etf_code in complete_codes
        ]
        current = [
            item for item in history[current_date] if item.etf_code in complete_codes
        ]
        deltas = calculate_deltas(
            current_date,
            previous_date,
            current,
            previous,
        )
        day_flow = sum(item.estimated_trade_value for item in deltas)
        for item in deltas:
            etf_flow[item.etf_code] += item.estimated_trade_value
        if day_flow > 0:
            positive_flow_days += 1
        elif day_flow < 0:
            negative_flow_days += 1
        else:
            flat_days += 1

        previous_weight = _average_stock_weight(previous, complete_codes)
        current_weight = _average_stock_weight(current, complete_codes)
        daily.append(
            {
                "previous_date": previous_date.isoformat(),
                "data_date": current_date.isoformat(),
                "net_active_flow": _clean_round(day_flow, 2),
                "net_active_flow_yi": _clean_round(day_flow / 100_000_000, 4),
                "average_stock_weight_delta_pp": _clean_round(
                    current_weight - previous_weight, 4
                ),
            }
        )

    start_rows = [
        item for item in history[window_dates[0]] if item.etf_code in complete_codes
    ]
    end_rows = [
        item for item in history[window_dates[-1]] if item.etf_code in complete_codes
    ]
    allocation_delta = _average_stock_weight(
        end_rows, complete_codes
    ) - _average_stock_weight(start_rows, complete_codes)
    total_flow = sum(item["net_active_flow"] for item in daily)

    allocation_delta_by_etf = {
        code: _stock_weight_for_etf(end_rows, code)
        - _stock_weight_for_etf(start_rows, code)
        for code in complete_codes
    }
    return {
        "status": "complete" if complete_count == tracked_count else "partial",
        "start_date": window_dates[0].isoformat(),
        "end_date": window_dates[-1].isoformat(),
        "comparison_count": required_comparisons,
        "required_comparison_count": required_comparisons,
        "coverage": {
            "tracked_etfs": tracked_count,
            "complete_etfs": complete_count,
            "completeness": _clean_round(completeness, 4),
            "complete_etf_codes": sorted(complete_codes),
        },
        "net_active_flow": _clean_round(total_flow, 2),
        "net_active_flow_yi": _clean_round(total_flow / 100_000_000, 4),
        "positive_flow_days": positive_flow_days,
        "negative_flow_days": negative_flow_days,
        "flat_days": flat_days,
        "increase_etf_count": sum(1 for value in etf_flow.values() if value > 0),
        "decrease_etf_count": sum(1 for value in etf_flow.values() if value < 0),
        "average_stock_weight_delta_pp": _clean_round(allocation_delta, 4),
        "allocation_increase_etf_count": sum(
            1 for value in allocation_delta_by_etf.values() if value > 0
        ),
        "allocation_decrease_etf_count": sum(
            1 for value in allocation_delta_by_etf.values() if value < 0
        ),
        "daily": daily,
    }


def _insufficient_timeframe(
    dates: list[date],
    required_comparisons: int,
    tracked_etfs: int = 0,
) -> dict:
    comparison_count = min(max(len(dates) - 1, 0), required_comparisons)
    return {
        "status": "insufficient_data",
        "start_date": dates[0].isoformat() if dates else None,
        "end_date": dates[-1].isoformat() if dates else None,
        "comparison_count": comparison_count,
        "required_comparison_count": required_comparisons,
        "coverage": {
            "tracked_etfs": tracked_etfs,
            "complete_etfs": 0,
            "completeness": 0.0,
            "complete_etf_codes": [],
        },
        "net_active_flow": None,
        "net_active_flow_yi": None,
        "positive_flow_days": 0,
        "negative_flow_days": 0,
        "flat_days": 0,
        "increase_etf_count": 0,
        "decrease_etf_count": 0,
        "average_stock_weight_delta_pp": None,
        "allocation_increase_etf_count": 0,
        "allocation_decrease_etf_count": 0,
        "daily": [],
    }


def _average_stock_weight(rows: list[Holding], etf_codes: set[str]) -> float:
    return sum(_stock_weight_for_etf(rows, code) for code in etf_codes) / len(
        etf_codes
    )


def _stock_weight_for_etf(rows: list[Holding], etf_code: str) -> float:
    return sum(item.weight for item in rows if item.etf_code == etf_code)


def build_warnings(
    current_date: date,
    previous_date: date,
    universe: dict[str, str] | None,
    stale_codes: list[str],
    unexpected_codes: list[str],
    excluded_etfs: list[str],
) -> list[dict]:
    warnings: list[dict] = []

    if stale_codes:
        label = ", ".join(
            f"{code}({universe[code]})" if universe and universe.get(code) else code
            for code in stale_codes
        )
        warnings.append(
            {
                "level": "warning",
                "type": "missing_etf_snapshot",
                "message": f"以下 ETF 今日缺少快照，已從比較中排除：{label}",
            }
        )
    elif not universe and excluded_etfs:
        # No confirmed universe to check against, but we can still see ETFs
        # that dropped out of today's ingest versus yesterday's snapshot.
        warnings.append(
            {
                "level": "warning",
                "type": "missing_etf_snapshot",
                "message": f"以下 ETF 於前一快照存在，但今日未收到資料，已從比較中排除：{', '.join(excluded_etfs)}",
            }
        )

    if unexpected_codes:
        warnings.append(
            {
                "level": "info",
                "type": "unlisted_etf",
                "message": f"以下 ETF 代碼不在已確認清單內，請確認是否為新增標的或代碼誤植：{', '.join(unexpected_codes)}",
            }
        )

    gap_days = (current_date - previous_date).days
    if gap_days > 4:
        warnings.append(
            {
                "level": "warning",
                "type": "large_snapshot_gap",
                "message": f"前一筆快照為 {previous_date.isoformat()}，距今 {gap_days} 天，差分結果可能不具參考性。",
            }
        )

    return warnings


def classify_regime(
    net_flow: float,
    increase_etfs: int,
    decrease_etfs: int,
    inflow: list[tuple[str, float]],
) -> str:
    has_positive_rotation = any(value > 0 for _, value in inflow)
    positive_inflow_concentration = calculate_positive_inflow_concentration(inflow)
    if decrease_etfs > increase_etfs and net_flow < 0:
        return "Defensive" if has_positive_rotation else "Risk-off"
    if (
        increase_etfs > decrease_etfs
        and net_flow > 0
        and positive_inflow_concentration >= RISK_ON_MIN_TOP_SECTOR_SHARE
    ):
        return "Risk-on"
    return "Neutral"


def calculate_positive_inflow_concentration(
    sector_flows: list[tuple[str, float]],
) -> float:
    positive_flows = [value for _, value in sector_flows if value > 0]
    if not positive_flows:
        return 0.0
    return max(positive_flows) / sum(positive_flows)


def build_regime_summary(
    regime: str,
    net_flow: float,
    increase_etfs: int,
    decrease_etfs: int,
    positive_inflow_concentration: float,
) -> str:
    direction = "淨加碼" if net_flow > 0 else "淨減碼" if net_flow < 0 else "變化有限"
    return (
        f"主動 ETF 整體呈現{direction}，"
        f"ETF breadth 為 {increase_etfs} 增／{decrease_etfs} 減，"
        f"最大正向產業占正向流入 {positive_inflow_concentration:.0%}，"
        f"目前判定為 {regime}。"
    )


def _format_stock(item: dict) -> dict:
    value = item["estimated_trade_value"]
    weight_delta_count = item["weight_delta_count"]
    avg_weight_delta = (
        item["weight_delta_sum"] / weight_delta_count if weight_delta_count else 0.0
    )
    return {
        "stock_code": item["stock_code"],
        "stock_name": item["stock_name"],
        "sector": item["sector"],
        "estimated_trade_value": _clean_round(value, 2),
        "estimated_trade_value_yi": _clean_round(value / 100_000_000, 2),
        # Weight is already normalized to each ETF's AUM, so unlike the dollar
        # amount above it isn't inflated by passive subscription-driven buying —
        # a rough read on manager conviction rather than raw flow size.
        "avg_weight_delta_pp": _clean_round(avg_weight_delta, 2),
        "buying_etf_count": item["buying_etf_count"],
        "selling_etf_count": item["selling_etf_count"],
        "etfs": sorted(set(item["etfs"])),
    }


def _format_sector(name: str, value: float) -> dict:
    return {
        "sector": name,
        "estimated_trade_value": _clean_round(value, 2),
        "estimated_trade_value_yi": _clean_round(value / 100_000_000, 2),
    }


def _clean_round(value: float, digits: int) -> float:
    rounded = round(value, digits)
    return 0.0 if rounded == 0 else rounded
