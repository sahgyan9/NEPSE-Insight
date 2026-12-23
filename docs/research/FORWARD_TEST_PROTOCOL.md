# Forward test protocol: Sector Leaders (out-of-sample)

Written 2026-11-08, **before** the first recorded forward run. Changing a rule below after a
record exists must be entered in the deviation log at the end, with the date and the reason.

## Why a forward test

The Phase 2 backtest ([PHASE2_PREREGISTRATION.md](PHASE2_PREREGISTRATION.md),
[PHASE2_RESULTS.md](PHASE2_RESULTS.md)) is not a true holdout: the scorer's weights were set in
September 2026 by someone who knew the 2022-2026 period. The only clean test is forward: the
frozen rules pick stocks on future dates, the picks are written down with a timestamp before
their returns exist, and they are scored later with the same method as the backtest.

## Frozen code

| File | Role | SHA-256 (CRLF normalised to LF) |
|---|---|---|
| `tools/score_sector_leaders.py` | scorer, frozen v3 (since 2026-11-15; see the log) | `bc87cc97f2013bbaa299cd67928b4826f0310d759798d8c7a091c231ff916be1` |
| `quarterly_db.py` | sector naming | `14c723ec2de32ba6a2415ef44e8285ac7cbf5c8b7a3cce7c751dbfb88cf338a2` |

These are the values in `FROZEN` in `tools/backtest_sector_leaders.py`. The recording tool calls
`check_frozen()` and refuses to run if either file differs. Any change to either file, or to
`FROZEN`, is a deviation and goes in the log below.

The point-in-time record builder and the evaluation code live in
`tools/backtest_sector_leaders.py` (`build_record`, `score_at`, `evaluate_period`, `summarize`)
and are shared with the backtest, so both use exactly one implementation. On 2026-11-08 the
backtest loop was split into these helpers; the regenerated Phase 2 output at lags 45, 60 and 90
was byte-identical to the output before the split. Each forward record stores the SHA-256 of
`tools/backtest_sector_leaders.py` and `tools/forward_test_sector_leaders.py` as they were when
the record was made. A later change to how records are built or evaluated is a deviation.

## Rules (identical to Phase 2 at the primary lag)

- **Report availability:** a quarterly report is used only if `quarter_end + 60 days <= signal date`.
- **Signal:** the close of the last trading session on or before the rebalance date.
- **Entry:** the close of the next session after the signal session (no same-day look-ahead).
- **Exit:** the entry session of the next rebalance date.
- **Point-in-time inputs:** as in the Phase 2 table: the 8 most recent known quarters for the EPS
  trend, P/E, P/B and Graham discount from the signal-day close, median turnover over the last
  20 sessions, the 7-day stale-price gate, and only dividends announced on or before the signal date.
- **Portfolio:** top 3 per sector by the frozen score (frozen tie-break), equal weight.
- **Returns:** adjusted closes. A stock that stops trading inside a period is valued at its last
  close and then held as cash.
- **Costs:** 0.5% per side on traded weight. The first forward period starts from cash (a full
  buy); later periods trade from the drifted weights of the previous period. Results are reported
  gross and net.
- **Benchmarks:** (a) sector-matched equal weight of eligible stocks (primary), (b) equal weight
  of all eligible stocks, (c) equal weight of every stock with a non-stale price.
- **Selection measure:** sector-neutral rank IC (Spearman between score and next-period return
  minus the sector's mean return), using every eligible company's score.

## Rebalance calendar

The rebalance date of a Nepali fiscal quarter is its 60-day availability date,
`quarter_end(fy, q) + 60 days`, with `quarter_end` from `tools/report_availability.py`
(exact conversion with `nepali_datetime`). The first forward rebalance is FY 2083-84 Q1.

| # | Fiscal quarter | Quarter end | Rebalance date | Weekday |
|---|---|---|---|---|
| 1 | 2083-84 Q1 | 2026-10-17 | **2026-12-16** | Wed |
| 2 | 2083-84 Q2 | 2027-01-14 | **2027-03-15** | Mon |
| 3 | 2083-84 Q3 | 2027-04-13 | **2027-06-12** | Sat |
| 4 | 2083-84 Q4 | 2027-07-16 | **2027-09-14** | Tue |
| 5 | 2084-85 Q1 | 2027-10-16 | **2027-12-15** | Wed |

`python tools/forward_test_sector_leaders.py calendar` prints these and later dates. When a
rebalance date is not a trading day (for example 2027-06-12, a Saturday), the signal session is
the last session before it, as in the backtest.

## Recording

1. Refresh the inputs first: prices (`tools/fetch_price_history.py`) and quarterly reports.
2. Run `python tools/forward_test_sector_leaders.py record --date <rebalance date>` once the
   price data contains the entry session (the session after the signal session). The tool
   refuses to record when it does not, because until a later session exists the tool cannot
   tell whether the last stored day is really the signal session. It also refuses when fewer
   than 80% of the usual number of symbols have a close on the signal session (a partial
   price refresh). Over the 500 sessions before 2026-11-08 the lowest ratio was 90%.
3. The record is written to `db/research/forward_test/<rebalance date>.json`. It holds: the
   fiscal quarter, signal and entry sessions, the next rebalance date, every holding with its
   score and sector rank, every eligible company's score and pillars (needed for the IC), every
   excluded company with its gate reasons, the universe with each company's stale-price flag,
   the frozen hashes, the code hashes, a SHA-256 fingerprint of the `db/quarterly`, `db/prices`
   and `db/dividend_data.json` contents used, the git commit, and the UTC creation time.
4. Records are append-only. The tool refuses to overwrite an existing file. A mistaken record
   is not edited or deleted; a correction is a new deviation-log entry.
5. Commit the record and push it to the remote repository on the day it is made. The push time
   on the remote host is a timestamp that does not depend on this machine's clock.
6. **Deadline.** A record should be made within 7 days of the rebalance date. One made more than
   14 days after is flagged `late` in the file and listed in the deviation log. The tool refuses
   to make a live record on or after the next rebalance date, because by then a large part of
   the period's return is known.

The tool refuses to write a rebalance date before 2026-12-16 into the live folder. Past dates
can be recorded only into another folder (`--out-dir`), for validation.

### What differs from the backtest, by design

The backtest scored past dates with today's data. A forward record uses the data that exists on
the day it is made. A company that has not published its report by then is scored on its
previous report, which is what an investor would have seen. A company listed after Phase 2 joins
the universe once it has a report in `db/quarterly` and prices in `db/prices`. These differences
make the forward test more realistic, not less; they are not deviations.

## Evaluation

`python tools/forward_test_sector_leaders.py evaluate` reads every record, and for each one
whose exit session is now in `db/prices` computes the period's portfolio and benchmark returns,
cost and IC with `evaluate_period` (the backtest's code), using the holdings, eligible scores and
universe stored in the record. Holdings are never re-scored. Periods are chained in date order
for the cost calculation. If a rebalance date has no record, the next period starts from cash
again, and the gap is a deviation. Output: `.tmp/forward_test_summary.json` and a printed table.

## Analysis plan

- **Primary measures:** mean sector-neutral IC, and mean excess return of the gross portfolio
  over the sector-matched benchmark, per period.
- **First report:** after 4 complete periods (records 1 to 4 above; the fourth period ends at the
  entry session after 2027-12-15). With 4 periods no significance test has useful power, so the
  first report is descriptive: each period's numbers, the means, and how they compare with the
  backtest (mean IC 0.076 over 15 periods; 0.012 over the first 8 and 0.148 over the last 7).
- **Continuation:** the test keeps running after the first report. Every completed period is
  reported; the test is not stopped or restarted because of its results.
- **Reading:** a positive forward IC near the recent backtest level would support the signal
  being real rather than design knowledge; an IC near zero would support the opposite. Either
  way the result is stated with its sample size.

## Validation run (2026-11-08, before any live record)

`record --date 2026-06-12 --out-dir <temp folder>` was run for the last complete Phase 2 period
and compared with `.tmp/backtest/sector_leaders_lag60.json` (regenerated the same day). Result:
the 33 holdings match exactly, in the same order; signal (2026-06-12), entry (2026-06-15) and
exit (2026-09-15) sessions match; universe 314, eligible 178 and excluded 136 match. `evaluate`
on that record reproduced the backtest's gross return, all three benchmarks, excess return and
IC (0.3149) to the last floating-point digit. Only the cost differs (0.50% against 0.23%), by
design: a forward chain starts from cash, while the backtest carried weights from the previous
quarter. The validation record was not written to `db/research/forward_test/`.

## Known limitations

- **Short horizon:** about 4 periods per year.
- **Data revisions:** if a provider later revises a past price, the evaluation uses the revised
  adjusted series, as the backtest does. The fingerprint and git commit in each record show
  which data the picks were based on.
- **Restatements:** a report published late or restated after the record is not used for that
  record; this is intended (see "What differs from the backtest").

## Deviation log

### 2026-11-14: stored P/E in the snapshot archive disagrees with stored EPS (reported, not changed)

**What was found.** The harvester (`tools/harvest_all_quarterly.py`) writes each snapshot's
`pe_ratio` / `pb_ratio` as published by HamroShare (`report.peRatio`) or NepseAlpha
(`funda_table.pe_ratio`). Those sites compute P/E on their own EPS figure, which lags the
quarterly `eps_ttm` stored in the same snapshot. In the latest snapshot of each
`db/fundamentals_archive/*.json` file, 45 of 306 checkable companies have a `pe_ratio` more than
25% away from price / `eps_ttm`, and 8 have the wrong sign. Example: NIMB 2083-84 Q1 stores
`eps_ttm` 0.53 with `pe_ratio` 14.81; at the 2026-11-06 close of 205.1 the P/E is 387.

**What it touches.** Only `load_universe()` in the frozen scorer, which takes `pe` / `pb` from the
latest archive snapshot and from `computed.pe_ratio` in `db/quarterly`. That path drives the live
Sector Leaders ranking shown in the app.

**Effect on the Phase 2 backtest and on this forward test.** None. `build_record()` in
`tools/backtest_sector_leaders.py` computes `pe = price / eps_ttm` and `pb = price / bvps` from the
signal-day close and does not read `pe_ratio` from the archive. Forward records use the same
builder.

**Status.** No data, code or `FROZEN` hash was changed. The app-facing `db/fundamentals.json`
was repaired the same day (P/E and P/B re-derived from close and stored EPS / book value by
`portfolio_common.recompute_ratios`), and both scrapers now derive the ratios that way. Whether to
repair the archive snapshots (and so the live ranking) is an open decision; doing so changes
`load_universe()` inputs, not the frozen code.

### 2026-11-15: scorer re-frozen as v3, and bank ratio data corrected (before any record)

**What changed.** The scorer was re-frozen as v3 (profit growth in the Growth pillar; cash and
bonus dividends ranked separately in Payout). `build_record()` in
`tools/backtest_sector_leaders.py` was changed by the same patch so the backtest and the live
loader compute the dividend fields identically. Separately, bank ratios that the source serves
100 times too large (CAR 11.12 as 1112) were corrected in `db/quarterly`, and the harvester now
repairs them after every upsert. Both are recorded in the deviation log of
[PHASE2_PREREGISTRATION.md](PHASE2_PREREGISTRATION.md).

**Why now.** No forward record exists yet; the first is due on 2026-12-16. Changing the rule set
now keeps the forward record under one rule set. v3 was proposed after an exploratory look at
backtest returns, so the forward test, not the backtest, is its test.

**Effect.** The frozen table above holds the v3 hash. Forward records store the hashes of
`tools/backtest_sector_leaders.py` and `tools/forward_test_sector_leaders.py` as they are at
recording time, so every record carries the v3 code. The data correction makes NICA and SFCL
eligible again; they had been excluded on NPL values of 981% and 809%.

### 2026-12-22: first record made (rebalance 2026-12-16); two input issues reported, not changed

**Record.** `db/research/forward_test/2026-12-16.json`, created 2026-12-22 16:48:49 UTC, 6 days
after the rebalance date (not late). Signal 2026-12-16, entry 2026-12-17; 35 holdings from 187
eligible of 326 companies; 278 had a 2083-84 Q1 report. Quarterly reports were refreshed on 16
and 22 December and prices on 22 December; the inputs are committed as `4a0aa2d`, and the tests
passed on them (420, 1 skipped). Because the record was made on day 6, prices for the entry
session and three later sessions already existed. The refreshed data was accepted on data checks
and counts alone, before any pick was written or read.

**Issue 1: trailing EPS changed definition after the Phase 2 run.** The harvest pipeline was
changed on 26 November (`c26e142`; data in `bdf5be8`). Against the data just before it,
`computed.eps_ttm` differs by more than 1% in 1,292 of 4,911 quarter rows (220 companies). In the
Phase 2 data (`05c8ffe`) a Q1-Q3 row usually held the source's annualised year-to-date EPS (1,366
of 1,451 rows checked); this record uses the trailing 12-month value. `build_record()` reads the
field for P/E, the Graham discount and the EPS trend, so the forward inputs are not defined
exactly as the Phase 2 inputs were. The source's `EPS Reported` stays in `db/quarterly`, so this
period can be re-scored on the old definition as a sensitivity check.

**Issue 2: the signal-day price is restated for later corporate actions.** `build_record()` takes
the signal-day close from the adjusted price series. Between the signal date and the day of the
record, corporate-action adjustments restated the 16 December close of 13 companies (6 eligible,
3 holdings), so their P/E, P/B and Graham discount use a price that differs from the one quoted
that day. In the 22 December refresh the source also restated book value per share for DDBL,
LLBS, MAKAR, MSLB, NHDL, PRIN, SHIVAM, SHIVM and SHL, and did not restate EPS. Phase 2 used the
same function, so each past signal close there is restated for every later action: a possible
look-ahead in the backtest. Its size has not been measured.

**Status.** No code, rule or `FROZEN` hash was changed, and the record is left as written.

