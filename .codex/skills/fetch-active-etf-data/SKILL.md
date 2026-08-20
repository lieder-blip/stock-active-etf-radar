---
name: fetch-active-etf-data
description: Maintain, extend, or diagnose this repository's Taiwan active-ETF official holdings collectors. Use when adding an issuer adapter or ETF mapping, investigating a broken PCF response, changing source-date normalization, validating raw holdings, or updating offline fixtures and collector documentation.
---

# Fetch Active ETF Data

Use issuer-owned public PCF disclosures as the source of truth. Preserve auditability and keep network behavior low frequency.

## Workflow

1. Read `config/active_etfs.json`, `active_etf_radar/collector.py`, `active_etf_radar/sector.py`, the relevant module under `active_etf_radar/fetchers/`, and the fetcher/sector tests.
2. Read [references/sources.md](references/sources.md) when working on endpoints, mappings, or date semantics.
3. Inspect the official user-facing page and network response. Do not infer fields from a third-party aggregator.
4. Add or change an adapter behind the `SnapshotFetcher` protocol. Keep HTTP transport injectable so tests stay offline.
5. Normalize the actual portfolio/NAV date into `source_date`; retain the announcement/effective date as `pcf_date`.
6. Archive the unmodified issuer response through `archive_snapshot()` and normalize only stock holdings into `Holding`.
7. Reject empty, mixed-date, duplicate-code, negative-share, or mismatched-ETF responses. Turn plausible but suspicious conditions into warnings.
8. Add a minimal realistic fixture and parser test. Include issuer-specific authentication, table selection, date conversion, and failure behavior.
9. For unattended collection changes, verify weekday gap detection, bounded newest-first backfill, permanent no-data suppression, transient retry, and run-ledger persistence. Run the full tests, compileall, and CLI help. On this repo, also run tests with Windows Python because SQLite connection leaks can be hidden on Linux.
10. Update README source mappings and operational caveats whenever CLI behavior, dependencies, schedules, or failure modes change.
11. When report generation is part of the workflow, treat `output/ai_dispatch.json` as the machine handoff: invoke a model only when `should_invoke_ai` is true, and send only its `input_file` unless more evidence is explicitly needed.
12. For 1D/3D/5D analysis, use observed snapshot order rather than calendar days. Include an ETF only when it has snapshots on every required date in that window; otherwise mark coverage partial or insufficient instead of filling missing values with zero.
13. For an asynchronous public consumer, publish `public/latest_report.json` schema v2 and deduplicate by its stable `content_sha256`. Never refresh `published_at` or rewrite the feed when the report hash is unchanged, and never use edge-triggered `should_invoke_ai` as the sole remote-delivery signal.
14. Before running on an ephemeral worker, rebuild SQLite from versioned `history/YYYY/MM/DD.json`. Export normalized holdings plus PCF metadata after collection; never version SQLite, raw issuer payloads, local paths, or caches. Rebuild into a temporary database and replace the target only after every history file validates.
15. In GitHub Actions, preserve valid partial collection even when `daily-run` exits nonzero, but never suppress test, rebuild, export, or report failures. Stage only `history/` and `public/latest_report.json`; upload operational logs as expiring diagnostics rather than committing them.

## Guardrails

- Do not scrape `zdsetf.com` as the production upstream; use it only for manual cross-checking unless written permission exists.
- Do not bypass WAFs, CAPTCHAs, TLS verification, authentication, robots restrictions, or explicit automated-access limits.
- Do not make live network access part of unit tests. Use an explicit, low-frequency smoke test separately.
- Do not silently substitute the PCF date for the underlying holdings date.
- Do not combine prior holdings with an ETF that failed today; let coverage warnings report the missing snapshot.
- Do not claim inferred prices are official closes. When an issuer omits price, derive the estimate from market value or NAV weight and document its precision.
- Preserve partial successes, but return a nonzero CLI status if any configured ETF fails so schedulers can retry.
- Keep report hashes independent of `generated_at`; otherwise every run falsely appears changed and wastes AI tokens.
- Keep Risk-on auditable: positive net flow and breadth are insufficient unless the largest positive sector is at least 35% of all positive sector inflows, calculated before truncating the displayed ranking.
- Cache TWSE sector metadata for seven days; on refresh failure preserve stale enrichment and propagate its age through snapshot warnings.
- Do not assume a historical rolling-window length. Derive gaps between locally observed PCF boundaries, cap requests per run, and persist explicit unavailable dates so they are not queried forever.

## Adding a source

- Put stable issuer IDs in `config/active_etfs.json`, not scattered hard-coded mappings.
- Return `FetchedSnapshot` with provider, dates, identity, holdings, raw payload, and precision warnings.
- Share only generic parsing helpers. Keep issuer response knowledge inside its adapter.
- Confirm that stock tables are not confused with futures, bonds, cash, or creation/redemption basket metadata.
- Prefer public JSON or downloadable tabular data over browser automation. Use browser automation only when the normal public workflow requires it and terms permit it.
