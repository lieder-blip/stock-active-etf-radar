# 主動 ETF 法人雷達規格

## 報告定位

「主動 ETF 法人雷達」是《每日台股分析報告 v2.2》的新增觀察層，定位為專業資金配置變化的先行觀察，不是跟單買賣清單。

它應該幫助每日報告回答：

1. 主動 ETF 經理人是否正在降低股票曝險？
2. 加碼與減碼是否具有跨 ETF 共識？
3. 市場是全面撤退，還是產業內部輪動？
4. ETF 訊號是否需要調整 v2.2 風險燈號？

## 版本範圍

### MVP

- 台股主動式 ETF 清單
- 每日持股快照保存
- 投信官方 PCF 自動抓取（群益、安聯；統一保留安全失敗與人工匯入）
- 每日無人值守執行、動態 gap 偵測與批次回補
- 永久／暫時失敗 ledger 與 JSON run log
- 原始來源回應保存與 PCF 日期紀錄
- source_date 驗證
- 個股 1D 差分
- ETF 股票部位 Active Allocation
- 1D / 3D / 5D 有效比較區間與逐日趨勢
- ETF breadth
- 個股加碼／減碼排行榜
- 產業流入／流出
- `latest_report.json`
- `latest_report.md`
- 穩定內容 SHA-256 與 AI 呼叫 gate

### 延後項目

- 統一投信允許的自動下載流程（目前官網 WAF 阻擋標準 HTTP client）
- flow-adjusted active effect
- 經回測驗證的多日趨勢評分門檻
- 回測
- dashboard
- 通知或監控

## 快照日期與估值

`source_date` 一律代表實際投資組合／NAV 日期；PCF 公告或生效日期另存為 `pcf_date`，不得用來取代差分日期。來源欄位對照為統一 `TranDate`、群益 `pcf.date2`、安聯 `CNavDt`。

若投信回應沒有個股收盤價，`market_value` 與 `close` 可由基金淨資產及持股權重推估，但必須在抓取紀錄產生精度 warning。安聯權重僅到小數點後兩位，相關金額只作排序估算。

## 每日累積與回補

`daily-run` 先抓全部最新資料，再針對每檔 ETF 的本地 PCF 日期上下界，尋找中間缺少的週一至週五日期。gap 範圍由本地成功快照動態形成，不寫死來源只能回溯幾天；單次回補數量受 `--max-backfills` 限制，優先處理較新的 gap。

官方明確回覆指定日期查無資料時記為 `permanent_failure`，後續不再請求；網路、逾時、限流或上游伺服器錯誤記為 `transient_failure`，下次重試。假日可能成為永久缺檔紀錄，但不影響其他 ETF 或日期。

執行摘要、逐項 attempt、回補狀態分別保存在 SQLite 的 `daily_runs`、`fetch_attempts`、`backfill_state`，另輸出 `data/run_logs/<run_id>.json`。實測群益歷史資料至少可回到 2025-05-22，未證實存在固定 10 天滾動窗口。

## 可重建文字歷史

Git 版控使用 `history/YYYY/MM/DD.json`，不 commit SQLite 或原始 PCF。每個 history 檔包含 `schema_version=1`、單一 `source_date` 及按 ETF 分組的標準化 holdings；若該 ETF 來自自動抓取，另保留 `pcf_date`、`provider` 與 warnings。不得輸出 raw path、fetched timestamp、本機路徑或秘密。

`history/backfill_state.json` 保存 `permanent_failure` 日期、attempt count、時間與最後錯誤，使 ephemeral runner 不會反覆請求官方已明確宣告不存在的日期。`transient_failure` 不持久化，仍應在下次執行重試。

重建必須在同目錄暫存 SQLite 完成所有 schema 驗證與匯入，再以原子替換更新目標 DB；錯誤時保持原 DB。ETF／日期以整檔替換，避免 corrected snapshot 留下舊股票；partial collection 匯出時仍保留資料庫內同日其他 ETF 的有效快照。沒有 PCF metadata 的人工匯入只重建 holdings，不虛構 snapshots。

## 產業分類 enrichment

自動抓取路徑以 TWSE ISIN 上市（`strMode=2`）及上櫃（`strMode=4`）公開頁面的文字「產業別」欄位補入 `Holding.sector`。Big5/MS950 HTML parser 同時接受代號與名稱間的 `@`、全形空白及一般空白。

對照表快取在 `data/sector_map.json`，預設超過 7 天才刷新。刷新失敗時沿用舊快取並加入逾期 warning；沒有分類的代號維持空字串，交由 `build_summary()` 歸入「未分類」。手動 CSV 匯入不執行 enrichment。

## 風險狀態

第一版使用四段狀態：

| 狀態 | 條件概念 |
| --- | --- |
| Risk-on | 多數 ETF 增加曝險，產業流入集中且正向 |
| Neutral | 曝險變化小，買賣分歧 |
| Defensive | 多數 ETF 降曝險，但仍有明確產業加碼 |
| Risk-off | 多數 ETF 降曝險，且減碼廣泛、缺少有效輪動 |

Risk-on 的「集中且正向」定量為：整體估算淨流入大於 0、增加曝險 ETF 數多於減少者，且最大正向產業流入 ÷ 所有正向產業流入合計至少為 35%。計算使用完整產業集合，不只使用輸出排行榜前五名。`market_regime` 同時輸出 `positive_inflow_concentration` 與 `risk_on_concentration_threshold` 供稽核。

## Active Allocation 與多日窗口

`active_allocation.aggregate_stock_market_value` 是當日有效 ETF 股票持倉估算市值總和，會受到基金 AUM 與申贖影響。`average_stock_weight_pct` 是先對每檔 ETF 加總股票權重，再對有效 ETF 等權平均，作為主動股票配置的輔助指標。`by_etf` 必須保留每檔 ETF 的 available/missing 狀態，不以 0 代替缺資料。

`timeframes.1d/3d/5d` 分別使用最近 1/3/5 個有效比較區間，需要 2/4/6 個實際快照日期。窗口計算只納入在全部必要日期都有快照的 ETF；中途缺快照的 ETF 從整個窗口排除。`status` 為 `complete`、`partial` 或 `insufficient_data`；資料不足時金額及權重變化為 `null`，不得補零。

每個窗口輸出累積估算淨流量、正／負／持平日數、流量增加／減少 ETF 數、股票配置增加／減少 ETF 數、平均股票配置百分點變化、coverage、完整 ETF 代碼及逐日序列。目前只提供可稽核證據，不在回測前加入硬性的「系統性降風險」評分門檻。

## 給 GPT 排程的 JSON 原則

`latest_report.json` 必須小、穩定、可直接引用。不要輸出完整持股明細，只輸出每日報告需要判讀的摘要。

JSON 採緊湊格式以減少模型輸入 token。`build-report --skip-unchanged` 對不含 `generated_at` 的內容計算 SHA-256，結果寫入 `output/report_state.json`，並另寫最小本機交接契約 `output/ai_dispatch.json`。省略 `--date` 時使用 SQLite 最新快照日期。

公開 GitHub／ChatGPT feed 為 `public/latest_report.json`，外層固定包含 `schema_version=2`、`content_sha256`、`published_at` 與 `report`。`report` 不含 `generated_at`；SHA 以排序 key、緊湊 JSON 的 report 內容計算。若既有公開 feed 的 SHA 相同，程式不得重寫檔案或刷新 `published_at`。非同步 ChatGPT Scheduled Task 以 SHA 與上次已處理值比較，不使用 edge-triggered `should_invoke_ai` 作為唯一依據。

必要區塊：

- `data_date`
- `generated_at`
- `coverage`
- `market_regime`
- `exposure`
- `active_allocation`
- `timeframes`
- `top_buys`
- `top_sells`
- `sector_rotation`
- `warnings`

## coverage 與 warnings

`coverage` 以 `config/active_etfs.json` 的已確認 ETF 清單為分母，`stale_etfs` 是清單中今日沒收到快照的檔數，`completeness = updated_etfs / tracked_etfs`。若當日某檔 ETF 完全沒有快照，該檔在前一日的所有持股會直接從差分比較中排除，不會被當成「賣光」。

`warnings` 是物件陣列，每筆為 `{"level": "warning" | "info", "type": "...", "message": "..."}`，目前涵蓋：

- `missing_etf_snapshot`：已確認清單中的 ETF 今日缺少快照
- `unlisted_etf`：今日資料出現不在已確認清單內的 ETF 代碼
- `large_snapshot_gap`：前一快照與今日間隔超過 4 天，差分可能不具參考性
- `partial_trend_coverage`：多日窗口只有部分 ETF 在所有必要日期完整
- `insufficient_trend_history`：沒有足夠比較區間，不做 3D／5D 等連續趨勢判讀
