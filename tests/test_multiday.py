from __future__ import annotations

import unittest
from datetime import date

from active_etf_radar.analysis import build_multiday_metrics, build_multiday_warnings
from active_etf_radar.models import Holding


DATES = [
    date(2026, 8, 13),
    date(2026, 8, 14),
    date(2026, 8, 17),
    date(2026, 8, 18),
    date(2026, 8, 19),
    date(2026, 8, 20),
]


def holding(
    source_date: date,
    etf_code: str,
    shares: float,
    weight: float,
) -> Holding:
    return Holding(
        source_date=source_date,
        etf_code=etf_code,
        etf_name=f"ETF {etf_code}",
        stock_code="2330" if etf_code == "A" else "2317",
        stock_name="台積電" if etf_code == "A" else "鴻海",
        shares=shares,
        weight=weight,
        close=100,
        market_value=shares * 100,
        sector="半導體業" if etf_code == "A" else "其他電子業",
    )


def six_day_history() -> dict[date, list[Holding]]:
    return {
        source_date: [
            holding(source_date, "A", 100 + index * 10, 50 + index),
            holding(source_date, "B", 200 - index * 5, 80),
        ]
        for index, source_date in enumerate(DATES)
    }


class ActiveAllocationTests(unittest.TestCase):
    def test_current_allocation_reports_equal_weighted_stock_exposure(self) -> None:
        result = build_multiday_metrics(six_day_history(), {"A": "ETF A", "B": "ETF B"})
        allocation = result["active_allocation"]

        self.assertEqual(allocation["status"], "complete")
        self.assertEqual(allocation["average_stock_weight_pct"], 67.5)
        self.assertEqual(allocation["aggregate_stock_market_value"], 32_500.0)
        by_code = {item["etf_code"]: item for item in allocation["by_etf"]}
        self.assertEqual(by_code["A"]["stock_weight_pct"], 55.0)
        self.assertEqual(by_code["B"]["stock_weight_pct"], 80.0)

    def test_missing_universe_etf_is_explicit_in_allocation(self) -> None:
        result = build_multiday_metrics(
            six_day_history(),
            {"A": "ETF A", "B": "ETF B", "C": "ETF C"},
        )
        allocation = result["active_allocation"]
        missing = next(item for item in allocation["by_etf"] if item["etf_code"] == "C")

        self.assertEqual(allocation["status"], "partial")
        self.assertEqual(allocation["available_etfs"], 2)
        self.assertEqual(allocation["completeness"], 0.6667)
        self.assertEqual(missing["status"], "missing")
        self.assertIsNone(missing["stock_weight_pct"])


class TimeframeTests(unittest.TestCase):
    def test_one_three_and_five_day_windows_use_observed_trading_dates(self) -> None:
        result = build_multiday_metrics(six_day_history(), {"A": "ETF A", "B": "ETF B"})

        one_day = result["timeframes"]["1d"]
        three_day = result["timeframes"]["3d"]
        five_day = result["timeframes"]["5d"]

        self.assertEqual(one_day["start_date"], "2026-08-19")
        self.assertEqual(one_day["net_active_flow"], 500.0)
        self.assertEqual(one_day["average_stock_weight_delta_pp"], 0.5)

        self.assertEqual(three_day["start_date"], "2026-08-17")
        self.assertEqual(three_day["comparison_count"], 3)
        self.assertEqual(three_day["net_active_flow"], 1_500.0)

        self.assertEqual(five_day["start_date"], "2026-08-13")
        self.assertEqual(five_day["end_date"], "2026-08-20")
        self.assertEqual(five_day["comparison_count"], 5)
        self.assertEqual(five_day["positive_flow_days"], 5)
        self.assertEqual(five_day["negative_flow_days"], 0)
        self.assertEqual(five_day["net_active_flow"], 2_500.0)
        self.assertEqual(five_day["increase_etf_count"], 1)
        self.assertEqual(five_day["decrease_etf_count"], 1)
        self.assertEqual(five_day["average_stock_weight_delta_pp"], 2.5)
        self.assertEqual(five_day["allocation_increase_etf_count"], 1)
        self.assertEqual(five_day["allocation_decrease_etf_count"], 0)

    def test_insufficient_history_never_pretends_to_have_three_or_five_days(self) -> None:
        history = {key: six_day_history()[key] for key in DATES[-2:]}
        result = build_multiday_metrics(history, {"A": "ETF A", "B": "ETF B"})

        self.assertEqual(result["timeframes"]["1d"]["status"], "complete")
        for label, required in (("3d", 3), ("5d", 5)):
            timeframe = result["timeframes"][label]
            self.assertEqual(timeframe["status"], "insufficient_data")
            self.assertEqual(timeframe["comparison_count"], 1)
            self.assertEqual(timeframe["required_comparison_count"], required)
            self.assertIsNone(timeframe["net_active_flow"])
            self.assertEqual(timeframe["daily"], [])

    def test_etf_missing_inside_window_is_excluded_from_entire_trend(self) -> None:
        history = {key: list(six_day_history()[key]) for key in DATES[-4:]}
        missing_date = DATES[-3]
        history[missing_date] = [
            item for item in history[missing_date] if item.etf_code != "B"
        ]

        timeframe = build_multiday_metrics(
            history,
            {"A": "ETF A", "B": "ETF B"},
        )["timeframes"]["3d"]

        self.assertEqual(timeframe["status"], "partial")
        self.assertEqual(timeframe["coverage"]["complete_etfs"], 1)
        self.assertEqual(timeframe["coverage"]["complete_etf_codes"], ["A"])
        self.assertEqual(timeframe["net_active_flow"], 3_000.0)
        self.assertEqual(timeframe["positive_flow_days"], 3)
        self.assertEqual(timeframe["increase_etf_count"], 1)
        self.assertEqual(timeframe["decrease_etf_count"], 0)

    def test_partial_and_insufficient_windows_emit_explicit_warnings(self) -> None:
        history = {key: list(six_day_history()[key]) for key in DATES[-4:]}
        history[DATES[-3]] = [
            item for item in history[DATES[-3]] if item.etf_code != "B"
        ]
        timeframes = build_multiday_metrics(
            history,
            {"A": "ETF A", "B": "ETF B"},
        )["timeframes"]

        warnings = build_multiday_warnings(timeframes)
        warning_types = [item["type"] for item in warnings]

        self.assertIn("partial_trend_coverage", warning_types)
        self.assertIn("insufficient_trend_history", warning_types)
        partial = next(
            item for item in warnings if item["type"] == "partial_trend_coverage"
        )
        self.assertIn("1/2 檔 ETF", partial["message"])


if __name__ == "__main__":
    unittest.main()
