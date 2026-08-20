# Claude 驗證：Version 2.2 Phase 2

日期：2026-08-20

## 本輪範圍

只新增公開 schema v2 feed；未開始文字歷史快照或 GitHub Actions。

## 已實作

- `build-report` 新增 `--public-feed`，預設 `public/latest_report.json`。
- feed 外層：
  - `schema_version: 2`
  - `content_sha256`
  - `published_at`
  - `report`
- `report` 使用與 `report_state.json` 相同的 canonical 內容，不含 `generated_at`。
- 公開 feed 使用緊湊 JSON 與原子檔案替換。
- 既有 feed SHA 相同時完全不重寫，`published_at` 也不更新。
- report 內容改變時一定更換 SHA 並重寫 feed。
- CLI 輸出 `public_feed_changed=true/false`。

## 建議驗證指令

```powershell
python -m unittest discover -v
python -m compileall active_etf_radar tests
python -m active_etf_radar.cli build-report --skip-unchanged
Get-FileHash public/latest_report.json
python -m active_etf_radar.cli build-report --skip-unchanged
Get-FileHash public/latest_report.json
```

資料不變時，第二次應輸出：

```text
REPORT_UNCHANGED
public_feed_changed=false
```

兩次 `Get-FileHash` 必須一致。

## Codex 實際結果

- Linux：`Ran 41 tests`、`OK`。
- Windows Python 3.12：`Ran 41 tests`、`OK`。
- `compileall`：exit code 0。
- `build-report --help`：exit code 0，包含 `--public-feed`。
- 實際 feed 大小：4,950 bytes。
- feed `content_sha256`：`af0b0b98e524bf15a432674d5ac89de88d79ddd9fbdab42b6423e99fd8ce6a73`。
- 由 `report` 重新 canonicalize 計算所得 SHA 完全相同。
- 同內容第二次執行公開檔案 SHA-256 完全相同，且 `public_feed_changed=false`。

## 審查重點

1. `published_at` 是否確實排除於內容 SHA。
2. 同內容執行是否完全不改公開檔案。
3. 公開 report 是否沒有 `generated_at`、本機路徑、原始 PCF 或秘密。
4. `content_sha256` 是否能由公開 `report` 獨立重算。
5. 原本 `latest_report.json`、Markdown、report_state 與 ai_dispatch 是否未退步。

## 尚未驗證

此工作目錄沒有可用 `.git` metadata，因此本輪沒有 commit、push 或 GitHub Raw URL 實測。這屬 Phase 4／5 的外部驗收，不應宣稱已完成。
