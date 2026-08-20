from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "update-active-etf-feed.yml"
GITIGNORE = ROOT / ".gitignore"


class GitHubWorkflowContractTests(unittest.TestCase):
    def test_workflow_preserves_partial_results_and_publishes_only_safe_files(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")

        self.assertIn('timezone: "Asia/Taipei"', text)
        self.assertIn("contents: write", text)
        self.assertIn("rebuild-db-from-history", text)
        self.assertIn("daily-run --max-backfills 20", text)
        self.assertIn("set +e", text)
        self.assertIn("export-history", text)
        self.assertIn("build-report --skip-unchanged", text)
        self.assertIn("python -m unittest discover -v", text)
        self.assertIn("if [ -d history ]", text)
        self.assertIn("git add -- history", text)
        self.assertIn("git add -- public/latest_report.json", text)
        self.assertNotIn("git add -- data", text)
        self.assertNotIn("active_etf_history.sqlite\n", text)

    def test_workflow_has_primary_and_retry_schedules_without_overlap(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")

        self.assertIn('cron: "47 20 * * 1-5"', text)
        self.assertIn('cron: "47 21 * * 1-5"', text)
        self.assertIn("group: active-etf-daily-update", text)
        self.assertIn("cancel-in-progress: false", text)

    def test_runtime_dispatch_files_are_not_tracked(self) -> None:
        ignored = {
            line.strip()
            for line in GITIGNORE.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }

        self.assertIn("output/report_state.json", ignored)
        self.assertIn("output/ai_dispatch.json", ignored)


if __name__ == "__main__":
    unittest.main()
