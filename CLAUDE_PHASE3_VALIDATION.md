# Claude 驗證：Version 2.2 Phase 3

日期：2026-08-20

## 本輪範圍

新增可版本控制的文字歷史與 SQLite 重建；未加入 GitHub Actions workflow。

## 新增功能

- `active_etf_radar/history.py`
  - `export_history()` / `export_history_date()`
  - `import_history_file()`
  - `rebuild_database_from_history()`
- CLI：
  - `export-history --history-dir history`
  - `rebuild-db-from-history --history-dir history`
- 格式：`history/YYYY/MM/DD.json`，schema version 1。
- 永久 gap：`history/backfill_state.json`；暫時失敗不持久化。
- 保存：標準化 holdings、source date、PCF date、provider、warnings。
- 排除：raw path、fetched_at、SQLite、cache、秘密。
- rebuild 使用 `<db>.rebuild.tmp`；全部成功後才 `os.replace()`。

## 安全／一致性語意

- 每個 ETF／source date 以 `replace_etf_holdings()` 整檔替換。
- corrected snapshot 移除的舊股票不會殘留。
- 同日其他 ETF 不會被單一 ETF 更正刪除。
- 人工 CSV 沒有 PCF metadata 時只還原 holdings，不虛構 snapshot。
- 無效 history schema 會失敗，既有 SQLite 保持原樣，暫存 DB 清除。
- `permanent_failure` 在重建後仍存在，不會被 ephemeral runner 每次重試。
- 舊版只有 holdings table 的 SQLite 可直接 export；metadata helper 會套用冪等 schema migration。

## 驗證指令

```powershell
python -m unittest discover -v
python -m compileall active_etf_radar tests
python -m active_etf_radar.cli export-history --help
python -m active_etf_radar.cli rebuild-db-from-history --help
```

Codex 實際結果：

- Linux：`Ran 44 tests`、`OK`。
- Windows Python 3.12：`Ran 44 tests`、`OK`。
- `compileall`：exit code 0。
- 兩個 CLI help：exit code 0。

新增測試：

```text
HistoryRoundTripTests.test_export_and_rebuild_preserve_holdings_and_pcf_metadata
HistoryRoundTripTests.test_corrected_etf_replaces_stale_rows_without_removing_other_etf
HistoryRoundTripTests.test_invalid_history_does_not_replace_existing_database
```

## 實際 CLI smoke test

使用目前範例 DB：

```text
Exported history dates: 2
Rebuilt database: history_files=2; holdings=8
REPORT_CHANGED: data_date=2026-08-20
public feed schema=2; bytes=4950
```

重建後 report 的 canonical SHA 與原 DB 相同：

```text
af0b0b98e524bf15a432674d5ac89de88d79ddd9fbdab42b6423e99fd8ce6a73
```

## 尚未完成

- 尚未把範例資料匯出到 repo 的正式 `history/`；避免把測試資料誤當正式官方歷史。
- 尚未新增 GitHub Actions。
- 此工作目錄沒有 `.git` metadata，因此仍無法做 commit/push/Raw URL 驗證。
