from __future__ import annotations

import unittest
from datetime import date
from pathlib import Path

from active_etf_radar.analysis import build_summary, calculate_deltas, classify_regime
from active_etf_radar.ingest import load_holdings_csv
from active_etf_radar.models import Holding


PREVIOUS_DATE = date(2026, 8, 19)
CURRENT_DATE = date(2026, 8, 20)
SAMPLE_CSV = Path(__file__).resolve().parents[1] / "examples" / "holdings_sample.csv"


def holding(
    source_date: date,
    etf_code: str,
    stock_code: str,
    *,
    shares: float,
    weight: float = 0.0,
    close: float = 100.0,
    stock_name: str | None = None,
    sector: str = "測試產業",
) -> Holding:
    return Holding(
        source_date=source_date,
        etf_code=etf_code,
        etf_name=f"ETF {etf_code}",
        stock_code=stock_code,
        stock_name=stock_name or f"股票 {stock_code}",
        shares=shares,
        weight=weight,
        close=close,
        market_value=shares * close,
        sector=sector,
    )


def summarize(
    current: list[Holding],
    previous: list[Holding],
    *,
    current_date: date = CURRENT_DATE,
    previous_date: date = PREVIOUS_DATE,
    universe: dict[str, str] | None = None,
) -> dict:
    deltas = calculate_deltas(current_date, previous_date, current, previous)
    return build_summary(
        current_date,
        previous_date,
        current,
        previous,
        deltas,
        universe,
    )


class CalculateDeltasTests(unittest.TestCase):
    def test_sample_csv_two_day_comparison(self) -> None:
        rows = load_holdings_csv(SAMPLE_CSV)
        previous = [row for row in rows if row.source_date == PREVIOUS_DATE]
        current = [row for row in rows if row.source_date == CURRENT_DATE]

        summary = summarize(
            current,
            previous,
            universe={
                "00981A": "統一台股增長",
                "00982A": "群益台灣強棒",
                "00984A": "安聯台灣高息",
                "00993A": "安聯台灣",
            },
        )

        self.assertEqual(summary["coverage"]["tracked_etfs"], 4)
        self.assertEqual(summary["coverage"]["updated_etfs"], 2)
        self.assertEqual(summary["coverage"]["stale_etfs"], 2)
        self.assertEqual(summary["coverage"]["completeness"], 0.5)
        self.assertEqual(summary["exposure"]["net_active_flow"], 307_500.0)
        self.assertEqual(summary["market_regime"]["active_etf_risk"], "Risk-on")

        top_buy = summary["top_buys"][0]
        self.assertEqual(top_buy["stock_code"], "3653")
        self.assertEqual(top_buy["estimated_trade_value"], 832_500.0)
        self.assertEqual(top_buy["avg_weight_delta_pp"], 0.8)

        sells = {item["stock_code"]: item for item in summary["top_sells"]}
        self.assertEqual(sells["2330"]["estimated_trade_value"], -480_000.0)
        # Shares fell, but portfolio weight rose: preserve this divergence.
        self.assertEqual(sells["2330"]["avg_weight_delta_pp"], 0.2)

    def test_missing_etf_snapshot_does_not_create_full_sell(self) -> None:
        previous = [
            holding(PREVIOUS_DATE, "00981A", "2330", shares=100),
            holding(PREVIOUS_DATE, "00982A", "8046", shares=1_200, stock_name="南電"),
        ]
        current = [holding(CURRENT_DATE, "00981A", "2330", shares=110)]

        summary = summarize(
            current,
            previous,
            universe={"00981A": "ETF 1", "00982A": "ETF 2"},
        )

        self.assertEqual(summary["top_sells"], [])
        warning_types = {item["type"] for item in summary["warnings"]}
        self.assertIn("missing_etf_snapshot", warning_types)
        self.assertIn("00982A", summary["warnings"][0]["message"])

    def test_removed_stock_is_a_full_sell_when_etf_snapshot_exists(self) -> None:
        previous = [
            holding(PREVIOUS_DATE, "00981A", "2330", shares=100),
            holding(PREVIOUS_DATE, "00981A", "8046", shares=50, close=200),
        ]
        current = [holding(CURRENT_DATE, "00981A", "2330", shares=100)]

        deltas = calculate_deltas(CURRENT_DATE, PREVIOUS_DATE, current, previous)
        removed = next(delta for delta in deltas if delta.stock_code == "8046")

        self.assertEqual(removed.shares_delta, -50)
        self.assertEqual(removed.estimated_trade_value, -10_000)


class CoverageAndWarningTests(unittest.TestCase):
    def test_universe_etf_missing_on_both_days_is_stale(self) -> None:
        previous = [holding(PREVIOUS_DATE, "00981A", "2330", shares=100)]
        current = [holding(CURRENT_DATE, "00981A", "2330", shares=110)]

        summary = summarize(
            current,
            previous,
            universe={"00981A": "ETF 1", "00999A": "從未匯入的 ETF"},
        )

        self.assertEqual(
            summary["coverage"],
            {
                "tracked_etfs": 2,
                "updated_etfs": 1,
                "stale_etfs": 1,
                "completeness": 0.5,
            },
        )
        warning = next(
            item for item in summary["warnings"] if item["type"] == "missing_etf_snapshot"
        )
        self.assertIn("00999A(從未匯入的 ETF)", warning["message"])

    def test_unlisted_current_etf_emits_warning_without_inflating_coverage(self) -> None:
        previous = [holding(PREVIOUS_DATE, "00981A", "2330", shares=100)]
        current = [
            holding(CURRENT_DATE, "00981A", "2330", shares=100),
            holding(CURRENT_DATE, "UNKNOWN", "3653", shares=10),
        ]

        summary = summarize(current, previous, universe={"00981A": "ETF 1"})

        self.assertEqual(summary["coverage"]["tracked_etfs"], 1)
        self.assertEqual(summary["coverage"]["updated_etfs"], 1)
        self.assertEqual(summary["coverage"]["completeness"], 1.0)
        warning = next(
            item for item in summary["warnings"] if item["type"] == "unlisted_etf"
        )
        self.assertEqual(warning["level"], "info")
        self.assertIn("UNKNOWN", warning["message"])

    def test_snapshot_gap_over_four_days_emits_warning(self) -> None:
        previous_date = date(2026, 8, 14)
        previous = [holding(previous_date, "00981A", "2330", shares=100)]
        current = [holding(CURRENT_DATE, "00981A", "2330", shares=110)]

        summary = summarize(
            current,
            previous,
            previous_date=previous_date,
            universe={"00981A": "ETF 1"},
        )

        warning = next(
            item for item in summary["warnings"] if item["type"] == "large_snapshot_gap"
        )
        self.assertEqual(warning["level"], "warning")
        self.assertIn("6 天", warning["message"])

    def test_four_day_snapshot_gap_does_not_warn(self) -> None:
        previous_date = date(2026, 8, 16)
        previous = [holding(previous_date, "00981A", "2330", shares=100)]
        current = [holding(CURRENT_DATE, "00981A", "2330", shares=110)]

        summary = summarize(
            current,
            previous,
            previous_date=previous_date,
            universe={"00981A": "ETF 1"},
        )

        self.assertNotIn("large_snapshot_gap", {item["type"] for item in summary["warnings"]})


class ClassifyRegimeTests(unittest.TestCase):
    def test_risk_on(self) -> None:
        self.assertEqual(classify_regime(100, 3, 1, [("半導體", 100)]), "Risk-on")

    def test_positive_but_dispersed_sector_inflows_are_neutral(self) -> None:
        self.assertEqual(
            classify_regime(
                100,
                3,
                1,
                [("半導體", 25), ("電子零組件", 25), ("金融", 25), ("航運", 25)],
            ),
            "Neutral",
        )

    def test_risk_on_concentration_uses_all_positive_sectors(self) -> None:
        flows = [("領先產業", 34)] + [(f"產業 {index}", 11) for index in range(1, 7)]
        self.assertEqual(classify_regime(100, 3, 1, flows), "Neutral")

    def test_defensive_when_positive_rotation_remains(self) -> None:
        self.assertEqual(
            classify_regime(-100, 1, 3, [("散熱", 20), ("半導體", -120)]),
            "Defensive",
        )

    def test_risk_off_without_positive_rotation(self) -> None:
        self.assertEqual(
            classify_regime(-100, 1, 3, [("半導體", -100)]),
            "Risk-off",
        )

    def test_neutral_for_mixed_breadth(self) -> None:
        self.assertEqual(classify_regime(100, 2, 2, [("半導體", 100)]), "Neutral")


if __name__ == "__main__":
    unittest.main()
