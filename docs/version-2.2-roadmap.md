# 台股風險報告 Version 2.2：Active ETF 子系統 Roadmap

狀態：Phase 1／2／3／4 程式已完成，待 GitHub live 驗收與 Phase 5 接線  
建立日期：2026-08-20（Asia/Taipei）

## 1. 系統定位與邊界

本 repo `stock-active-etf-radar` 負責台股風險報告 Version 2.2 的「主動資金層」，輸出一份可獨立驗證、可供 ChatGPT Scheduled Task 讀取的 Active ETF 摘要。

```text
【市場層】TWSE / TPEx / 台積電 / 0050
        ↓
【籌碼層】外資現貨 / 外資期貨 / 融資 / 官股
        ↓
【主動資金層】stock-active-etf-radar
  ├─ ETF Flow
  ├─ Active Allocation
  ├─ Cross-Fund Consensus
  ├─ Sector Rotation
  ├─ 1D / 3D / 5D Trend
  └─ Active ETF Risk Regime
        ↓
【國際層】S&P 500 / Nasdaq / SOX / 美債 / 美元 / 油價
        ↓
ChatGPT Version 2.2
        ↓
風險燈號：🟢 🟡 🟠 🔴
```

市場、籌碼、國際層不納入本 repo。下游 ChatGPT 報告負責合併四層訊號；本 repo 不直接決定總體風險燈號。

## 2. 目前已完成

- 四檔 Active ETF universe 與官方來源 mapping。
- 群益、安聯官方 PCF 自動抓取。
- 統一投信 adapter、WAF 安全失敗與人工 CSV 備援。
- SQLite 每日快照、原始回應封存及 source/PCF date 分離。
- `daily-run`、工作日 gap 偵測、回補、永久／暫時失敗 ledger。
- TWSE 上市／上櫃產業分類 enrichment 與七天快取。
- 1D 持股差分、Top 10 加減碼、跨 ETF 買賣家數及產業輪動。
- coverage、資料落後及缺 ETF warnings。
- 四態 Active ETF regime 與 35% 正向產業集中度門檻。
- 穩定內容 SHA-256、`report_state.json` 及 `ai_dispatch.json`。
- Linux／Windows 自動化測試。

## 3. Version 2.2 尚需補齊

- ETF 股票部位總曝險（Active Allocation）。
- 最近 1／3／5 個有效交易比較區間的趨勢。
- 多日資料不足與跨期缺漏的明確狀態。
- 單一、公開、穩定的 `public/latest_report.json` schema v2。
- 可由 ephemeral GitHub Actions runner 重建的文字歷史快照。
- GitHub Actions 每日執行、補跑及發布 workflow。
- ChatGPT Scheduled Task 固定 prompt 與 SHA 去重規則。

## 4. 指標定義

### 4.1 ETF Flow

沿用持股股數差 × 估算價格的 `estimated_trade_value`，用於跨 ETF 金額加總、個股排行與產業流向。這是估算交易流量，不宣稱為官方實際成交金額。

### 4.2 Active Allocation／ETF 總曝險

同時輸出兩個維度，不混為單一指標：

1. `aggregate_stock_market_value`：所有納入 ETF 股票持倉估算市值總和，會受到 ETF AUM／申贖規模影響。
2. `average_stock_weight_pct`：先對每檔 ETF 加總股票持倉權重，再對有效 ETF 等權平均，較接近經理人股票配置程度。

每檔 ETF 另輸出自己的 `stock_weight_pct` 與估算 `stock_market_value`。不得用股數增加直接推論經理人主動提高曝險；權重變化是必要的輔助證據。

### 4.3 1D／3D／5D

- `1d`：最近 1 個有效比較區間，需要 2 個快照日期。
- `3d`：最近 3 個有效比較區間，需要 4 個快照日期。
- `5d`：最近 5 個有效比較區間，需要 6 個快照日期。
- 使用資料庫實際存在的交易快照順序，不使用日曆天；週末不算一個區間。
- 每個單日區間只納入兩端都有快照的 ETF，不得把缺資料 ETF 視為賣光。
- 窗口另外統計在全部必要日期都有快照的完整 ETF，供趨勢可信度判讀。
- 日期或 coverage 不足時輸出 `status: insufficient_data`，不得補零或宣稱連續趨勢。

每個 timeframe 至少提供：

- `status`
- `start_date` / `end_date`
- `comparison_count`
- `required_comparison_count`
- `coverage`
- `net_active_flow` / `net_active_flow_yi`
- `positive_flow_days` / `negative_flow_days` / `flat_days`
- `increase_etf_count` / `decrease_etf_count`
- `average_stock_weight_delta_pp`

1D 的 Top 10、買賣 ETF count 與 sector rotation 繼續保留。若未來要加入多日個股排行榜，必須另行評估 JSON 大小與模型 token 成本。

### 4.4 多日風險解讀

資料層先提供可稽核證據，不在尚未回測前發明過度精細的交易訊號。ChatGPT 可依下列證據區分：

- 單日換股：1D 顯著，但 3D／5D 不一致或股票總權重未同步改變。
- 連續提高風險：多數日淨流入，且 3D／5D 股票總權重同步上升。
- 系統性降風險：多數日淨流出，且 3D／5D 股票總權重同步下降。
- 資料不足：任一必要窗口為 `insufficient_data` 或 coverage 過低。

在建立回測前，不新增未驗證的硬性「系統性降風險」門檻。

## 5. 公開 Feed Schema v2

GitHub 公開資料使用單一固定網址，例如：

```text
https://raw.githubusercontent.com/<OWNER>/<REPO>/main/public/latest_report.json
```

預定外層結構：

```json
{
  "schema_version": 2,
  "content_sha256": "stable-content-hash",
  "published_at": "2026-08-20T20:47:00+08:00",
  "report": {
    "data_date": "2026-08-20",
    "coverage": {},
    "active_allocation": {},
    "timeframes": {
      "1d": {},
      "3d": {},
      "5d": {}
    },
    "top_buys": [],
    "top_sells": [],
    "sector_rotation": {},
    "market_regime": {},
    "warnings": []
  }
}
```

規則：

- SHA 只根據穩定 report 內容計算，不包含 `published_at`。
- feed 採緊湊 JSON，不公開完整持股與原始 PCF。
- ChatGPT 以 `content_sha256` 和上次已處理值比較，不只依賴瞬間的 `should_invoke_ai`。
- SHA 相同時仍會啟動 Scheduled Task，但只做最小檢查，不重寫完整報告。
- 讀取失敗、資料日期落後或 coverage 不足時必須明確告警，不得猜測。

## 6. GitHub 資料持久化

不每天 commit SQLite 二進位檔。預定使用可檢視、可重建的標準化文字快照：

```text
history/YYYY/MM/DD.json（或 CSV，實作時以較容易重建及 diff 者為準）
public/latest_report.json
```

SQLite、原始 API response、sector cache、run logs 繼續留在 `.gitignore`。GitHub Actions cache 只作加速用途，不能是唯一歷史來源；workflow artifact 只保存診斷輸出，不能當永久資料庫。

歷史快照必須滿足：

- 能在空白 runner 重建 SQLite。
- 同一 ETF／日期更正後不留下已移除的舊持股。
- partial collection 不覆蓋其他 ETF 已存在的有效資料。
- 格式穩定且不包含秘密或本機路徑。

## 7. GitHub Actions Workflow

預定流程：

1. Checkout default branch。
2. 從文字歷史快照重建 SQLite。
3. 執行 `daily-run` 抓最新資料並回補 gap。
4. 00981A WAF 導致 partial 時仍繼續處理其他成功來源。
5. 匯出新增或修正的標準化快照。
6. 建立 schema v2 feed。
7. 執行測試／資料驗證。
8. 只有歷史或 feed 真正改變時才 commit/push。
9. 每日非整點執行一次，約一小時後再補跑一次暫時失敗。

GitHub Actions schedule 可能延遲或被停用，因此 run log、資料落後 warning 與人工重跑入口仍是必要功能。

## 8. ChatGPT Scheduled Task 契約

排程必須：

1. 讀取固定 Raw GitHub URL。
2. 無法讀取時回報來源錯誤，不得自行推測。
3. 檢查 `data_date` 是否落後最近應有交易日。
4. 比較 `content_sha256` 與上次已處理 SHA。
5. SHA 相同時只輸出「主動 ETF 資料無更新」。
6. SHA 不同時才分析 Active ETF 內容。
7. 記住本次 SHA 供下次比較。
8. coverage 不完整時，不得把缺 ETF 解讀成全部賣出。
9. 3D／5D 為 `insufficient_data` 時，不得宣稱連續趨勢。
10. 將本子系統視為主動資金層證據，最後再與市場、籌碼、國際層合成總風險燈號。

## 9. 分階段實作與驗收

### Phase 1：多日分析核心（已完成）

- 實作最近 1／3／5 比較區間。
- 實作 Active Allocation。
- 補正常五日、週末、缺日期、缺 ETF、資料不足測試。
- 驗收：Linux 與 Windows 全測試通過，舊 1D 結果不退步。

完成紀錄（2026-08-20）：已加入 Active Allocation、完整窗口 cohort、1D／3D／5D、逐日序列、partial／insufficient warnings 及 Markdown 呈現。Linux、Windows Python 3.12 均為 41 tests OK，`compileall` 正常。

### Phase 2：公開 Feed（已完成）

- 實作 schema v2 與穩定 SHA。
- 產生 `public/latest_report.json`。
- 測試 timestamp 不會造成假更新、內容改變一定換 SHA。
- 驗收：單一 Raw URL 足以提供 ChatGPT 所需 Active ETF 資訊。

完成紀錄（2026-08-20）：`build-report` 預設建立 `public/latest_report.json` schema v2。公開 report 不含 `generated_at`；同 SHA 不重寫 feed，內容變動必定更換 SHA。離線測試驗證 SHA 可由 report 獨立重算；實際檔案約 4.95 KB，連跑兩次第二次為 `public_feed_changed=false`。Raw URL 實測須待真正 Git remote。

### Phase 3：可重建歷史（已完成）

- 定義並實作文字歷史快照 export/import。
- 驗證空白 SQLite 可完整重建。
- 驗證 corrected snapshot 與 partial snapshot 行為。
- 驗收：不依賴 Actions cache 也能恢復資料。

完成紀錄（2026-08-20）：新增 schema v1 `history/YYYY/MM/DD.json`、`history/backfill_state.json`、`export-history` 與 `rebuild-db-from-history`。重建採暫存 SQLite 成功後原子替換；保留 holdings、PCF date、provider、warnings 及永久 gap，排除 raw path/fetched_at。測試涵蓋 round-trip、永久失敗狀態、corrected ETF 移除 stale rows、partial 同日其他 ETF 保留、無效歷史不覆蓋既有 DB。實際 CLI 將範例 2 日／8 筆 holdings 重建並成功產出相同報告 SHA。

### Phase 4：GitHub Actions（程式已完成，待 live 驗收）

- 新增每日執行與補跑 workflow。
- 正確處理 `daily-run` partial exit code。
- 只有資料變動時 commit。
- 上傳診斷 artifact，但不以 artifact 充當資料庫。
- 驗收：手動 workflow dispatch 及至少一次真實 schedule/live API smoke test。

完成紀錄（2026-08-20）：新增台北時間 20:47 主跑／21:47 補跑 workflow、workflow_dispatch、write permission、concurrency、sector cache、history rebuild、partial-safe collection、export、條件式 report、離線測試、14 日診斷 artifact 與最小範圍 commit。加入兩個 workflow contract tests，Linux／Windows 均為 46 tests OK。因目前工作目錄無 Git remote，workflow dispatch、branch protection、bot push 與 Raw URL 尚未 live 驗收，Phase 4 不能標成完全上線。

### Phase 5：ChatGPT 接線與交接

- 完成 Scheduled Task prompt。
- 更新 README、`docs/spec.md` 與專案 skill。
- 實測 GitHub Raw URL、相同 SHA 跳過、新 SHA 觸發、stale/coverage warning。
- 產出 Claude 驗證報告。

## 10. 已知限制與非本輪範圍

- 00981A 統一投信仍受 WAF 阻擋；不得規避存取控制。
- GitHub-hosted runner 也可能被投信 WAF 或限流阻擋。
- 此工作目錄目前沒有可用 `.git` metadata；可先完成程式與 workflow，實際 push／Raw URL 驗證需在真正的 Git clone 執行。
- flow-adjusted active effect、回測、dashboard、通知，以及市場／籌碼／國際層仍是後續工作。

## 11. 下一步

下一步是 Phase 5 live 接線：在正式 GitHub repo 執行 `workflow_dispatch`，驗證 bot push、匿名 Raw URL、Scheduled Task 的相同 SHA 跳過／新 SHA 觸發，以及 stale／coverage warning。
