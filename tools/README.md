# Tools Index

Deterministic Python scripts and tests powering the NEPSE Portfolio Insight pipeline and MCP integration.

## MCP & Portfolio Analytics

- `nepse_mcp_server.py` — Pure-stdlib MCP stdio server exposing 11 deterministic NEPSE tools (`get_portfolio_summary`, `get_portfolio_health`, `get_portfolio_risk`, `get_portfolio_optimization`, `get_realized_gains`, `get_sip_summary`, `get_sector_leaders`, `get_company_profile`, `get_dividends`, `get_recent_news`, `simulate_deployment`). Run via `.venv\Scripts\python.exe tools/nepse_mcp_server.py`.
- `test_nepse_mcp_server.py` — Protocol and tool integration tests for `nepse_mcp_server.py`.
- `portfolio_common.py`, `portfolio_health.py`, `portfolio_risk.py`, `optimize_portfolio.py`, `realized_gains.py`, `sip_summary.py` — Portfolio analytics, risk, valuation, realized CGT, and SIP XIRR engines.
- `score_sector_leaders.py`, `backtest_sector_leaders.py`, `forward_test_sector_leaders.py` — Frozen research-grade sector-leader scoring and validation scripts.
- `sensitivity_phase2_inputs.py` — Exploratory, not pre-registered: how much the Phase 2 backtest depends on the signal-day price basis (adjusted vs quoted) and on the EPS definition. Reads data and frozen code from fixed git commits; writes `.tmp/sens_phase2/report.md` and `results.json`. Run: `.venv\Scripts\python.exe tools/sensitivity_phase2_inputs.py`.
- `score_sector_leaders_v4.py`, `live_sector_leaders.py`, `test_score_sector_leaders_v4.py`, `test_live_sector_leaders.py` — v4 sector-leader scorer (BFI efficiency/cost of funds/distributable capacity, capital-heavy operating margin/current ratio/fixed-asset turnover/equity multiplier, insurance combined ratio/investment yield, 20-session median liquidity), live `db/quarterly_top_performers.json` Top-5 exporter, and unit tests.
- `today_recommendations.py`, `test_today_recommendations.py` — Deterministic local-DB recommendation & verdict engine (`BUY`/`TACTICAL`/`WATCH`/`AVOID`, risk flags, FY `082-083` dividend/book-closure warnings, 10-kitta deployment plans) plus daily snapshot history store (`db/recommendation_history.json`) and live price-change enrichment backing `GET /api/recommendations` and `GET /api/recommendations/history`, with unit & Flask integration tests.
- `eps_insights.py`, `compute_derived_metrics.py`, `recompute_valuation_ratios.py` — True TTM EPS, liquidity/solvency/efficiency/cash-flow derived ratios, and valuation ratio recalculation tools.
- `quarterly_benchmarks.py` — Aggregates latest valid quarter per symbol across `db/quarterly/*.json` into sector medians, interquartile ranges (P25–P75), and outlier-filtered sector leaders backing `GET /api/quarterly/benchmarks`.
- `enrich_sharesansar_quarterly.py` — Fetches ShareSansar `/company-quarterly-report` NFRS tables (`Depreciation`, `Finance Cost`, `Trade Receivables`, `Inventories`, `Cash & Cash Equivalents`, `Operating Expenses`, `Profit Before Tax`) using `curl_cffi` TLS impersonation and merges them non-destructively into `db/quarterly/<SYM>.json`.
- `test_derived_ratios_and_benchmarks.py` — Unit and Flask API integration tests for derived ratio fixes/additions, ShareSansar HTML parsing/enrichment, PDF NFRS field retention, and outlier-filtered sector benchmarks.
- `quarterly_top_performers.py` — Rank top-performing companies by sector from quarterly DB.

## Right Shares, Corporate Actions & Data Ingestion

| Script | Purpose | Inputs | Outputs | How to Run |
| --- | --- | --- | --- | --- |
| `scrape_right_shares.py` | Scrape NEPSE right share issues (ratio, issue price, book closure, open/close/listing dates, manager, links) from HamroShare | HamroShare `/investment/upcoming-ipos` (`RSC: 1`), existing `db/right_shares.json` | Non-destructively merged `db/right_shares.json` keyed by symbol | `python tools/scrape_right_shares.py` |
| `scrape_dividends.py` | Fetch bonus & cash dividend announcements (HamroShare bulk + NepaliPaisa fallback) | `db/portfolio.json`, `db/dividend_data.json` | Merged `db/dividend_data.json` | `python tools/scrape_dividends.py` |
| `lookup_dividend.py` | Query dividend records from local DB | `db/dividend_data.json` | Filtered dividend output | `python tools/lookup_dividend.py` |
| `fetch_mutual_fund_nav.py` | Fetch weekly/monthly mutual fund NAVs | `db/portfolio.json` | Mutual fund NAV JSON/stdout | `python tools/fetch_mutual_fund_nav.py` |
| `open_funds.py` | The 14 open-ended funds: latest and past NAVs from ShareSansar | Network | `db/fundamentals.json` (when used by the app) | `python tools/open_funds.py [SYMBOL]` |
| `sip_files.py` | Read SIP entries from a SIP statement CSV or a Meroshare Transaction History CSV | File text | Entries for review; saves nothing | Used by `portfolio_db.py` |
| `sip_entry.py` | Add or remove SIP entries in the portfolio | `db/portfolio.json` data | Transactions and holding | Used by `portfolio_db.py` |
| `scrape_sharesansar_news.py` | Fetch company-specific news headlines from ShareSansar | Symbol argument(s) | Merged `db/news.json` | `python tools/scrape_sharesansar_news.py NICA` |
| `extract_news_events.py` | Extract structured events from scraped news headlines | `db/news.json` | Structured news events | `python tools/extract_news_events.py` |
| `scrape_fundamentals_direct.py` | Scrape stock fundamentals from NepseAlpha directly | — | Fundamentals DB | `python tools/scrape_fundamentals_direct.py` |
| `archive_fundamentals.py` | Collect full-market fundamentals archive quarterly | — | Quarterly archive | `python tools/archive_fundamentals.py` |
| `nepse_notifier.py` | Mon-Fri background NEPSE market, dividend, right-share, AGM, and health monitor with anti-spam state, sleep-gap catch-up, `--json-events` stream for Windows Tray, and `--simulate` | Read-only `db/*.json`, `db/notification_config.json` | `db/notification_state.json`, CLI / NDJSON events, optional Telegram | `python tools/nepse_notifier.py --simulate --dry-run` |

## Publishing


## Tests

- `test_right_shares.py` — Unit and endpoint tests for right share scraping, ratio parsing, and eligibility calculation.
- `test_nepse_notifier.py` — Unit tests for NPT schedule/holiday gating, sleep-gap catch-up, book-closure/ex-div math, health diffing, deduplication/daily cap, and `--simulate`.
- Run core backend tests with:

```bash
# One run at a time: some tests write to db/ and put it back (tools/conftest.py refuses a second run)
python -m pytest tools/test_data_integrity.py tools/test_financial_math.py tools/test_right_shares.py -q
```
