# Stock Active ETF Radar

台股主動式 ETF 法人雷達，用來替《每日台股分析報告 v2.2》產生 T+1 ETF 觀察摘要。

本專案不做自動交易，也不直接產生買賣建議。它每天整理主動式 ETF 的官方持股揭露，觀察整體曝險、跨 ETF 同步加減碼、產業輪動與風險狀態。

## 資料流程

```text
各投信官方 PCF JSON（或人工標準化 CSV）
  ↓
驗證 ETF、日期、重複持股與權重
  ↓
保存原始回應 + 匯入 SQLite 快照
  ↓
比較前一個可用交易日快照
  ↓
輸出 output/latest_report.json / latest_report.md
  ↓
GPT 排程加入每日台股報告 v2.2
```

`output/latest_report.json` 給排程讀取，`output/latest_report.md` 供人工檢查。原始官方回應保存在 `data/raw/<source_date>/`，預設不納入 Git。

## 官方資料來源

| ETF | 投信來源 | Provider | 來源代碼 |
| --- | --- | --- | --- |
| 00981A | 統一投信 | `ezmoney` | `fund_code=49YTW` |
| 00982A | 群益投信 | `capital` | `fund_id=399` |
| 00984A | 安聯投信 | `allianz` | `fund_no=E0001` |
| 00993A | 安聯投信 | `allianz` | `fund_no=E0002` |

來源映射集中在 `config/active_etfs.json`。正式抓取不使用第三方彙整站。

日期有兩種，不能混用：

- `source_date`：實際投資組合／NAV 日期，用於快照比較。
- `pcf_date`：PCF 公告或生效日期，只保存在抓取紀錄。

各來源分別使用統一 `TranDate`、群益 `pcf.date2`、安聯 `CNavDt` 作為 `source_date`，避免把下一日 PCF 標籤誤當持股日期。

## 快速開始

不需要第三方 Python 套件。

```powershell
python -m active_etf_radar.cli init-db
python -m active_etf_radar.cli daily-run
python -m active_etf_radar.cli build-report --skip-unchanged
```

只測試指定 ETF：

```powershell
python -m active_etf_radar.cli fetch-snapshots --only 00982A --only 00984A
```

強制刷新產業分類快取：

```powershell
python -m active_etf_radar.cli fetch-snapshots --refresh-sectors
```

查詢指定 PCF 日期：

```powershell
python -m active_etf_radar.cli fetch-snapshots --pcf-date 2026-08-20
```

若某個來源失敗，其他成功 ETF 仍會保存及入庫，但指令會回傳非零狀態，讓排程知道需要重試。報告的 coverage/warnings 也會標示缺少快照的 ETF。

`build-report` 省略 `--date` 時會自動使用資料庫最新日期。指定 `--skip-unchanged` 後，程式以不含 `generated_at` 的穩定內容計算 SHA-256；內容相同時不重寫報告，並輸出 `REPORT_UNCHANGED`。狀態保存在：

```text
output/report_state.json
```

其中 `changed=false` 代表不需要呼叫 Claude／GPT。第一次產生或資料內容改變時則為 `changed=true`，CLI 會輸出 `REPORT_CHANGED`。

同一次執行也會寫出更小、供機器判讀的 `output/ai_dispatch.json`。外部排程只需要先讀 `should_invoke_ai`；為 `true` 時再把 `input_file` 指定的 `latest_report.md` 送給模型。這讓 gate 本身不必讀完整報告，也不需要消耗模型 token。

`build-report` 現在也預設維護 `public/latest_report.json`，這是準備發布到 GitHub Raw URL、供 ChatGPT Scheduled Task 讀取的 schema v2 feed。它包含穩定 `content_sha256` 與不含 `generated_at` 的完整摘要；同一內容重跑時不修改 `published_at` 或檔案，因此不會製造無意義的 Git commit。若需改路徑可使用：

```powershell
python -m active_etf_radar.cli build-report --public-feed public/latest_report.json --skip-unchanged
```

公開 feed 不包含 SQLite、原始 PCF、sector cache、本機路徑或 API key。ChatGPT 排程應比較 `content_sha256` 與上次已處理值，而不是只依賴瞬間的 `ai_dispatch.should_invoke_ai`。

### 統一投信限制

統一官網目前可能對標準 HTTP client 回傳 WAF/self-redirect。抓取器會安全失敗並保留其他來源的結果，不會使用 origin IP、停用 TLS、繞過 CAPTCHA 或規避存取控制。待投信提供允許的 API／下載方式後，再補正式 adapter；目前可繼續使用人工 CSV 匯入 00981A。

### 估算價格精度

統一回應有持股金額，可用 `Amount / Share` 計算價格。群益與安聯持股列未提供個股收盤價，因此目前用基金淨資產 × 權重推算 `market_value`，再除以股數推算 `close`。安聯權重只到小數點後兩位，報告中的交易金額是估計值，不應視為官方成交金額。

## 人工 CSV 匯入

必要欄位：

- `source_date`
- `etf_code`
- `stock_code`
- `stock_name`
- `shares`
- `weight`
- `close`

建議欄位：`etf_name`、`market_value`、`sector`。範例見 `examples/holdings_sample.csv`。

為了讓自動化測試能直接比較兩日差分，範例 CSV 刻意把兩個日期放在同一檔；正式每日自動抓取仍是一個 PCF 日期一份官方快照。

```powershell
python -m active_etf_radar.cli ingest-snapshot examples/holdings_sample.csv
```

## 自動產業分類

`fetch-snapshots` 會以 TWSE 公開 ISIN 頁面的上市及上櫃資料，自動把股票代號補成文字產業分類。對照表快取於 `data/sector_map.json`，有效期 7 天，因此一般每日抓取不會重複請求 TWSE。

若刷新失敗但舊快取仍存在，ETF 持股仍會使用舊快取完成入庫，並在 snapshot warnings 標示對照表已逾期幾天。查不到的股票維持空字串，由分析層歸入「未分類」。`ingest-snapshot` 不套用 enrichment，CSV 中人工填寫的 sector 不會被覆蓋。

## 每日排程

`daily-run` 是無人值守進入點。每次先抓所有 ETF 最新快照，再依 SQLite 中每檔 ETF 已知最早／最新 PCF 日期，找出中間缺少的工作日並回補。它不假設「只能回溯 10 天」；實測群益至少可查到 2025-05-22，沒有發現固定 10 天限制。

為避免一次大量請求，預設每次最多回補 20 個 ETF／PCF 日期；剩餘 gap 下次繼續：

```powershell
python -m active_etf_radar.cli daily-run --max-backfills 20
```

來源明確回覆指定日期查無資料時，會寫入 `backfill_state` 永久狀態，不再反覆查詢；網路、逾時、429、5xx 與統一 WAF 則記為暫時失敗，下次仍重試。單一 ETF／日期失敗不會阻擋其他項目。

每次執行同時留下 SQLite `daily_runs`、`fetch_attempts`、`backfill_state`，以及方便人工查看的 `data/run_logs/<run_id>.json`。查最近狀態：

```powershell
python -m active_etf_radar.cli daily-status --limit 10
```

## 可重建文字歷史

SQLite 與原始 PCF 不適合每天 commit 到 Git。`export-history` 會把所有已入庫日期匯出成穩定、緊湊的 `history/YYYY/MM/DD.json`，包含標準化持股、PCF 日期、provider 與 warnings，但不包含 raw path、抓取時間或秘密：

```powershell
python -m active_etf_radar.cli export-history
```

在 GitHub Actions 的空白 runner 或災難恢復時，可重建 SQLite：

```powershell
python -m active_etf_radar.cli --db data/active_etf_history.sqlite rebuild-db-from-history
```

重建會先寫入同目錄暫存 SQLite；所有歷史檔驗證及匯入都成功後才原子替換目標資料庫。若任一檔案無效，原資料庫保持不變。同一 ETF／日期使用整檔替換，因此更正後已移除的股票不會殘留；同日其他 ETF 仍各自保存。

`history/backfill_state.json` 另保存來源已明確宣告查無資料的永久 gap，避免 ephemeral runner 每次重建後忘記狀態、無限重試同一日期。暫時性失敗不寫入此檔，下一次仍會再試。

`history/` 是預定納入 Git 的可恢復資料來源；`data/*.sqlite`、`data/raw/`、cache 與 run logs 仍維持忽略。手動 CSV 匯入若沒有 PCF metadata，持股可以重建，但不會虛構 snapshot／PCF 紀錄。

各投信公布時間不完全一致，不要假設 17:30 全部到齊。建議在 Asia/Taipei 20:45 執行一次，暫時失敗時於一小時後再執行。SQLite 整檔快照替換與原始檔覆寫都是冪等的。

### Windows Task Scheduler

Windows 工作排程器的程式可設為虛擬環境 Python，參數例如：

```text
-m active_etf_radar.cli daily-run
```

「開始位置」必須設為 repo 根目錄；觸發時間設每日 20:45，並可設定失敗後 60 分鐘重試。目前統一投信仍被 WAF 阻擋，因此其他三檔成功入庫後，`daily-run` 仍會以 exit code 1 提醒資料不完整；細節看 `daily-status` 或 JSON log。

### cron

Linux/macOS 可在 crontab 使用（路徑請換成實際位置）：

```cron
45 20 * * 1-5 cd /path/to/stock-active-etf-radar && /path/to/python -m active_etf_radar.cli daily-run >> data/daily-run.stdout.log 2>&1
```

本專案只提供指令與紀錄，不會自行修改作業系統排程。抓取完成後，再執行 `build-report --skip-unchanged`，並由 repo 外的報告排程讀取 `ai_dispatch.json`。

建議的低 token PowerShell gate：

```powershell
python -m active_etf_radar.cli build-report --skip-unchanged
$dispatch = Get-Content output/ai_dispatch.json -Raw | ConvertFrom-Json
if (-not $dispatch.should_invoke_ai) {
    exit 0
}

# 只有 should_invoke_ai=true 時，才把 output/$dispatch.input_file 交給 Claude／GPT。
```

`latest_report.json` 使用緊湊 JSON；若模型只需要撰寫文字報告，優先傳入較小的 `latest_report.md`，不要傳原始 PCF、SQLite 或完整持股。

### GitHub Actions

`.github/workflows/update-active-etf-feed.yml` 提供 GitHub-hosted unattended workflow：台北時間週一至週五 20:47 主跑、21:47 補跑，也支援手動 `workflow_dispatch`。它會從 `history/` 重建 SQLite、執行 `daily-run`、保留 partial 成功、匯出文字歷史、建立公開 feed、跑離線測試，最後只 commit `history/` 與 `public/latest_report.json`。

使用前在 GitHub repository 設定：

1. Actions 必須啟用。
2. `Settings → Actions → General → Workflow permissions` 允許 workflow 寫入 repository contents。
3. 若 default branch 有 protection rule，必須允許 `github-actions[bot]` 推送，或改成由 workflow 建 PR。
4. 先手動執行一次 workflow，檢查群益／安聯 live API、commit 權限及 artifact；不要只等第一次 schedule。

第一次執行若只有一個快照日期，只會保存 history，不會捏造 1D 報告；第二個有效日期後才建立 feed。統一投信 WAF 仍會讓 collection 顯示 partial，但不阻斷其他三檔。sector map 透過 Actions cache 延續七天快取；cache 失效時仍可由官方 TWSE 頁面重建。

公開 repo 的固定網址為：

```text
https://raw.githubusercontent.com/<OWNER>/<REPO>/<DEFAULT_BRANCH>/public/latest_report.json
```

ChatGPT Scheduled Task 的完整契約與可貼上 prompt 見 [`docs/chatgpt-scheduled-task-prompt.md`](docs/chatgpt-scheduled-task-prompt.md)。

## 風險狀態判定

Risk-on 同時要求整體估算淨流入為正、增加曝險的 ETF 多於減少者，以及最大正向產業占全部正向產業流入至少 35%。集中度使用完整產業清單計算，不受報告只顯示前五名影響。實際比率與門檻會寫在 `market_regime.positive_inflow_concentration` 及 `risk_on_concentration_threshold`；若 breadth 與淨流入雖正向、產業資金卻過度分散，狀態維持 Neutral。

## Active Allocation 與多日趨勢

報告的 `active_allocation` 同時提供股票部位估算總額，以及各 ETF 股票權重總和的等權平均。前者會受到 ETF 規模／申贖影響；後者較接近經理人配置股票的程度。兩者必須搭配判讀，不能把股數增加直接視為主動提高風險。

`timeframes` 提供 1D、3D、5D；分別需要最近 1、3、5 個有效比較區間，也就是 2、4、6 個實際快照日期。它依資料庫快照順序計算，不把週末算成交易日。只有在整個窗口每個必要日期都有資料的 ETF 才參與該窗口，避免 ETF 中途缺快照造成假買賣。

狀態有三種：

- `complete`：universe 內所有 ETF 在整個窗口完整。
- `partial`：仍有可比較 ETF，但並非全部完整；warning 會列出完整家數。
- `insufficient_data`：日期區間或可比較 ETF 不足，流量與權重變化輸出 `null`，不得推論連續趨勢。

每個窗口另外輸出正／負／持平日數、累積淨流量、流量增加／減少 ETF 數、平均股票配置變化及逐日序列，供下游區分單日換股與連續降低風險。

## 自動化測試

測試完全使用離線 fixture，不會在 CI 連線投信官網：

```powershell
python -m unittest discover -v
python -m compileall active_etf_radar tests
python -m active_etf_radar.cli --help
```

本專案特別要求在 Windows Python 重跑測試，避免 SQLite 未關閉連線在 Linux 可通過、Windows 卻因檔案鎖定失敗。若 repo 有 Windows 虛擬環境：

```powershell
.venv\Scripts\python.exe -m unittest discover -v
```

## 專案 Skill

`.codex/skills/fetch-active-etf-data/` 提供維護官方來源 adapter 的可重用流程，包括日期正規化、法遵護欄、離線測試與 live smoke test 原則。新增投信或排查來源時可指定 `$fetch-active-etf-data`。

## Version 2.2 Roadmap

本 repo 定位為台股風險報告 Version 2.2 的「主動資金層」。Active Allocation、1D／3D／5D、多日資料品質、GitHub 公開 feed 與 ChatGPT Scheduled Task 的已確認定義及分階段驗收條件，記錄於 [`docs/version-2.2-roadmap.md`](docs/version-2.2-roadmap.md)。後續依 Phase 1 至 Phase 5 逐步實作，不把市場、籌碼及國際層混入本 repo。
