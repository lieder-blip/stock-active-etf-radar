# ChatGPT Scheduled Task：Active ETF 資料契約

將下方 prompt 加入既有「每日台股報告 Version 2.2」排程，並先替換 `<OWNER>`、`<REPO>`、`<DEFAULT_BRANCH>`。

```text
【Active ETF 主動資金層】

先讀取以下固定網址：
https://raw.githubusercontent.com/<OWNER>/<REPO>/<DEFAULT_BRANCH>/public/latest_report.json

讀取與去重規則：

1. 只把這份 JSON 視為 Active ETF 主動資金層，不要拿它取代市場層、籌碼層或國際層。
2. 若 HTTP 失敗、JSON 無法解析、schema_version 不是 2、content_sha256 缺少，明確標示「Active ETF 資料來源失敗」，不得自行猜測持股或沿用舊數字冒充今日資料。
3. 比較 content_sha256 與本排程上一次成功處理並記錄的 ETF_SHA。
4. SHA 相同時，不重寫 Active ETF 完整分析；只在報告中簡短標示「Active ETF 資料無更新」，並保留其他市場層分析。
5. SHA 不同時才分析 report，完成後在回覆末尾保留機器可辨識但簡短的 `ETF_SHA: <content_sha256>`，供下次比較。
6. published_at 只代表 feed 發布時間；持股判讀一律使用 report.data_date、previous_date 及 timeframe 日期。

資料品質規則：

7. 先讀 coverage、warnings、active_allocation.status，以及 timeframes.1d/3d/5d.status。
8. missing ETF 不得解讀為全部賣出；partial 只代表 coverage.complete_etf_codes 所列的可比較 ETF。
9. timeframe.status=insufficient_data 時，不得宣稱該期間連續加碼或連續降風險；金額為 null 不是 0。
10. estimated_trade_value、net_active_flow 與 aggregate_stock_market_value 都是估算值，不得描述成官方成交金額。
11. 若 data_date 明顯落後本次報告應使用的最近交易日，標示資料落後。遇台股假日但無可靠交易日曆時，說明不確定性，不要硬判過期。

分析順序：

12. 先看 active_allocation.average_stock_weight_pct 與各 timeframe.average_stock_weight_delta_pp，判斷經理人股票配置是否提高或下降。
13. 再看 1D/3D/5D net_active_flow、positive_flow_days、negative_flow_days 與 allocation breadth。
14. 用 top_buys/top_sells 的 buying_etf_count、selling_etf_count 判斷 Cross-Fund Consensus。
15. 用 sector_rotation 與 market_regime 判斷產業輪動及 Active ETF 單層風險狀態。
16. 判讀口徑：
    - 只有 1D 顯著、3D/5D 不一致或配置權重未同步：較像單日換股。
    - 多數日淨流入且 3D/5D 股票配置同步上升：支持連續提高風險。
    - 多數日淨流出且 3D/5D 股票配置同步下降：支持系統性降低風險。
    - coverage 或歷史不足：只陳述可觀察事實，不下連續趨勢結論。
17. Active ETF market_regime 只是主動資金層證據；最後風險燈號 🟢🟡🟠🔴 必須再與市場、籌碼、國際層共同決定。
```

## 上線前人工驗證

1. 在一般瀏覽器無登入開啟 Raw URL。
2. 確認 JSON 的 `schema_version` 為 2。
3. 第一次執行 Task 應完成分析並留下 `ETF_SHA`。
4. 同一 SHA 再執行一次，應只標示 Active ETF 無更新。
5. 用測試 branch 修改 report 後再執行，應重新分析並更新 `ETF_SHA`。
6. 暫時讓 URL 回傳 404，確認 Task 告警而不虛構資料。
