# Claude 驗證：Version 2.2 Phase 1

日期：2026-08-20

## 本輪範圍

只完成 Active ETF 多日分析核心，未開始 GitHub 公開 feed 或 Actions workflow。

## 已實作

- `active_allocation`
  - universe coverage 與 available/missing ETF。
  - 各 ETF 股票權重總和與估算股票市值。
  - 有效 ETF 等權平均股票配置。
  - 股票部位估算總額。
- `timeframes.1d/3d/5d`
  - 使用最近 1/3/5 個實際比較區間，不用日曆天。
  - 只納入在整個窗口所有必要日期都有快照的 ETF。
  - `complete`／`partial`／`insufficient_data`。
  - coverage、累積淨流量、正負平日數、流量 breadth、配置 breadth、平均股票配置變化及 daily series。
- warnings
  - `partial_trend_coverage`
  - `insufficient_trend_history`
- Markdown 新增「多日趨勢」與「各 ETF 股票配置」。
- CLI `build-report` 載入截至目標日最近六個快照日期。

## 建議重點審查

1. 3D／5D 是否應以實際存在的快照順序，而不是日曆日計算。
2. ETF 中途缺快照時，整檔從該窗口排除是否符合保守口徑。
3. `aggregate_stock_market_value` 與 `average_stock_weight_pct` 是否清楚區分 AUM 效果與配置效果。
4. 資料不足時使用 `null`，沒有補零或宣稱五日趨勢。
5. 舊 1D Top 10、sector rotation、coverage 與 missing-ETF protection 是否未退步。

## 驗證指令

```powershell
python -m unittest discover -v
python -m compileall active_etf_radar tests
python -m active_etf_radar.cli build-report --skip-unchanged
```

Codex 實際結果：Linux 與 Windows Python 3.12 均為 `Ran 41 tests`、`OK`；`compileall` exit code 0。

本輪新增測試名稱：

```text
ActiveAllocationTests.test_current_allocation_reports_equal_weighted_stock_exposure
ActiveAllocationTests.test_missing_universe_etf_is_explicit_in_allocation
TimeframeTests.test_etf_missing_inside_window_is_excluded_from_entire_trend
TimeframeTests.test_insufficient_history_never_pretends_to_have_three_or_five_days
TimeframeTests.test_one_three_and_five_day_windows_use_observed_trading_dates
TimeframeTests.test_partial_and_insufficient_windows_emit_explicit_warnings
```

## 目前範例輸出預期

範例 SQLite 只有兩天及兩檔 ETF，因此應看到：

- `active_allocation.status = partial`
- `timeframes.1d.status = partial`
- `timeframes.3d.status = insufficient_data`
- `timeframes.5d.status = insufficient_data`
- 3D／5D `net_active_flow = null`

這是正確的資料不足呈現，不是功能失敗。
