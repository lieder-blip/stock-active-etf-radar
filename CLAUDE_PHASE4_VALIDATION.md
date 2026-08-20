# Claude 驗證：Version 2.2 Phase 4

日期：2026-08-20

## 本輪內容

新增 `.github/workflows/update-active-etf-feed.yml` 與 workflow contract tests。由於本工作目錄沒有 Git remote，本輪只宣稱「workflow 程式完成」，不宣稱已在 GitHub 上線。

## Workflow 行為

- `workflow_dispatch` 手動入口。
- Asia/Taipei 週一至週五 20:47 主跑、21:47 retry。
- `contents: write`，concurrency 不取消正在執行的資料更新。
- `actions/checkout@v6`、`actions/setup-python@v6`、Python 3.12。
- `actions/cache@v5` 保存 sector map cache。
- 從 versioned history 重建成功快照與永久 backfill state；首次無日期 history 時 init-db。
- `daily-run` 非零不立刻停止，使 00981A partial 下其他成功 ETF 仍可 export。
- export、build-report、測試的錯誤不會被吞掉。
- 只有至少兩個日期才 build report；首次一天不捏造比較。
- `actions/upload-artifact@v7` 保存 14 天診斷資料。
- Git 只 stage `history/` 與 `public/latest_report.json`。
- 無資料差異時不 commit；有差異時 bot commit、rebase、push default branch。

## Codex 驗證

```text
Linux:  Ran 46 tests ... OK
Windows Python 3.12: Ran 46 tests ... OK
compileall: exit 0
```

新增測試：

```text
GitHubWorkflowContractTests.test_workflow_preserves_partial_results_and_publishes_only_safe_files
GitHubWorkflowContractTests.test_workflow_has_primary_and_retry_schedules_without_overlap
```

## Claude 建議審查重點

1. `daily-run` partial 被保留，但真正 export/build/test failure 是否仍會讓 job failed。
2. 初次只有一天 history 是否不會產假 1D 報告。
3. stage 範圍是否確實沒有 SQLite、raw、cache、logs。
4. branch concurrent update 時 commit → pull --rebase → push 是否合理。
5. GitHub 目前是否接受 schedule 的 `timezone: Asia/Taipei` 語法及選用 action major versions。

## 必須在 GitHub 做的 live 驗收

- Repository Actions write permission。
- Branch protection 是否允許 bot push。
- 手動 workflow_dispatch。
- 群益／安聯在 GitHub runner IP 的 live API。
- 00981A partial 行為。
- history/public commit。
- Raw URL 匿名讀取。
- 至少一次真正 schedule 與 21:47 retry。
