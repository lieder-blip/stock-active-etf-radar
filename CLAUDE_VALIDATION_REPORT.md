# Codex 完成交接／Claude 驗證清單

日期：2026-08-20（Asia/Taipei）

## 本輪完成

1. 補齊 Risk-on 的產業集中度條件。
   - `active_etf_radar/analysis.py` 定義門檻為 35%。
   - 條件為：`net_flow > 0`、增加曝險 ETF 多於減少者、最大正向產業占全部正向產業流入至少 35%。
   - 集中度使用完整產業集合計算，不受報告只輸出前五名影響。
   - JSON 新增 `market_regime.positive_inflow_concentration` 與 `risk_on_concentration_threshold`。
2. 完成低 token 的下游交接契約。
   - `build-report` 每次都原子寫入 `output/ai_dispatch.json`。
   - 下游只讀 `should_invoke_ai`；為 true 才讀 `input_file` 並呼叫模型。
   - 連跑兩次驗證：第一次 `REPORT_CHANGED`／true，第二次 `REPORT_UNCHANGED`／false。
3. 更新 README、`docs/spec.md` 與 `.codex/skills/fetch-active-etf-data/`。
4. 重新產生 `output/latest_report.json`、`latest_report.md`、`report_state.json`、`ai_dispatch.json`。
5. 補上前一輪 Claude 指出的回補邊界測試：來源回傳的 PCF 日期若與請求日期不同，必須永久記錄、不保存錯誤快照，且後續不重試。

## 建議 Claude 驗證指令

在 repo 根目錄執行：

```powershell
python -m unittest discover -v
python -m compileall active_etf_radar tests
python -m active_etf_radar.cli --help
python -m active_etf_radar.cli build-report --skip-unchanged
Get-Content output/ai_dispatch.json -Raw | ConvertFrom-Json
```

最後兩行在目前範例資料未變時應看到 `REPORT_UNCHANGED`，且 `should_invoke_ai` 為 `false`。

## Codex 實際測試結果

Linux `python3` 與 Windows Python 3.12 各自執行完整 suite，兩邊結果均為：`Ran 35 tests`、`OK`。Windows 執行時正常清除所有暫存 SQLite，未出現 WinError 32。

```text
CalculateDeltasTests.test_missing_etf_snapshot_does_not_create_full_sell ... ok
CalculateDeltasTests.test_removed_stock_is_a_full_sell_when_etf_snapshot_exists ... ok
CalculateDeltasTests.test_sample_csv_two_day_comparison ... ok
ClassifyRegimeTests.test_defensive_when_positive_rotation_remains ... ok
ClassifyRegimeTests.test_neutral_for_mixed_breadth ... ok
ClassifyRegimeTests.test_positive_but_dispersed_sector_inflows_are_neutral ... ok
ClassifyRegimeTests.test_risk_off_without_positive_rotation ... ok
ClassifyRegimeTests.test_risk_on ... ok
ClassifyRegimeTests.test_risk_on_concentration_uses_all_positive_sectors ... ok
CoverageAndWarningTests.test_four_day_snapshot_gap_does_not_warn ... ok
CoverageAndWarningTests.test_snapshot_gap_over_four_days_emits_warning ... ok
CoverageAndWarningTests.test_universe_etf_missing_on_both_days_is_stale ... ok
CoverageAndWarningTests.test_unlisted_current_etf_emits_warning_without_inflating_coverage ... ok
DailyRunTests.test_daily_run_fetches_latest_and_backfills_detected_gap ... ok
DailyRunTests.test_mismatched_backfill_pcf_date_is_permanent_and_not_saved ... ok
DailyRunTests.test_permanent_gap_is_not_retried_but_transient_gap_is ... ok
GapDetectionTests.test_gap_detection_skips_weekends_without_fixed_lookback_window ... ok
CollectorTests.test_archive_wraps_raw_response_with_dates ... ok
CollectorTests.test_collection_keeps_success_when_another_provider_fails ... ok
CollectorTests.test_duplicate_stock_code_is_rejected ... ok
ParserTests.test_allianz_explicit_no_data_is_permanent_for_requested_date ... ok
ParserTests.test_allianz_rejects_response_for_different_etf ... ok
ParserTests.test_allianz_selects_stock_table_and_sends_xsrf_header ... ok
ParserTests.test_capital_explicit_no_data_is_permanent_for_requested_date ... ok
ParserTests.test_capital_uses_underlying_date_and_precise_weight ... ok
ParserTests.test_ezmoney_converts_roc_dates_and_uses_reported_amount ... ok
ReportPipelineTests.test_build_report_uses_latest_date_and_emits_change_marker ... ok
ReportPipelineTests.test_replace_snapshot_removes_rows_missing_from_corrected_fetch ... ok
ReportPipelineTests.test_sample_csv_to_sqlite_and_reports ... ok
ReportPipelineTests.test_storage_operations_close_their_connections ... ok
SectorCacheTests.test_expired_cache_falls_back_when_refresh_fails ... ok
SectorCacheTests.test_fresh_cache_avoids_network_request ... ok
SectorEnrichmentTests.test_stale_fallback_enriches_known_code_and_propagates_warnings ... ok
SectorParserTests.test_fetch_merges_listed_and_otc_official_pages ... ok
SectorParserTests.test_parser_decodes_big5_and_supports_at_fullwidth_and_normal_spaces ... ok
```

`compileall` 與 CLI help 均 exit code 0。

## 仍未完成／不應宣稱完成

- 00981A：統一投信公開頁對標準 HTTP client 仍有 WAF/self-redirect。TWSE 規範要求由投信官網每日揭露；本輪沒有找到可驗證、匿名的集中式官方持股 API。現況維持安全失敗、下次重試及人工 `ingest-snapshot`，未繞過保護機制。
- 作業系統排程：README 已提供 Windows Task Scheduler 與 cron 指令，但依任務約定未擅自在使用者機器註冊。
- repo 外的 Claude/GPT 工作：repo 已提供 `ai_dispatch.json` 契約；外部排程是否真的遵守 gate，必須在該排程端驗證。
- 規格刻意延後：flow-adjusted active effect、3D/5D 趨勢、回測、dashboard、通知／監控。這些不是本輪缺陷修補範圍。

## 官方來源查核結論

TWSE 的 ETF 說明與規範把每日實際投資組合揭露責任放在投信公司網站。找到的 ETF 申贖作業平台資料屬作業功能，沒有證據可當成匿名公開 API，因此沒有拿它替代統一投信來源。
