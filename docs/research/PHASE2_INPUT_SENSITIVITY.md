# Phase 2: how much two input choices matter

**Exploratory, not pre-registered.** Done 2026-12-23, after the Phase 2 results and the first
forward record. No rule, frozen file, result or forward record was changed. The price finding is
an error against the pre-registered rule and is logged, with corrected figures, in the deviation
log of [PHASE2_PREREGISTRATION.md](PHASE2_PREREGISTRATION.md) (2026-12-23 entry).

Run again with `.venv\Scripts\python.exe tools/sensitivity_phase2_inputs.py` (all tables go to
`.tmp/sens_phase2/`). It reads data and code from fixed commits, and its "as published" run
reproduces the headline rows of [PHASE2_RESULTS.md](PHASE2_RESULTS.md) for v2 and v3.

## What was wrong

1. **Signal-day price (look-ahead).** `build_record()` takes it from the bonus/rights adjusted
   series, which restates a past close for issues made later. In the Phase 2 data the per-share
   figures are not restated: in quarters later followed by an issue, book value per share matches
   the share count of that time in 1,802 of 1,847 rows, EPS in 1,789 of 1,843. The two do not
   match. At lag 60, 1,605 of 4,044 company-dates used a price more than 1% from the quote,
   typically about 13% below it, and so did 320 of 487 picks.
   Example: DDBL on 2022-12-15 was quoted at 1,019; the backtest used 699. At lag 60 that made its
   P/E 14.1 instead of 20.5 (at lag 45, on a newer report, 20.4 instead of 29.7).
2. **EPS definition.** Phase 2 used the year-to-date EPS annualised (stored value equal to the
   reported one in 4,183 of 4,277 quarters). Since 26 November (`c26e142`) recent quarters hold a
   trailing 12-month value.

## Effect on v2, the pre-registered result

Picks changed is at lag 60. IC and excess are given for lags 45 / 60 / 90; excess is the mean per
quarter against the sector-matched benchmark.

| Variant | Picks changed | Mean IC | Mean excess (%) |
|---|---|---|---|
| As published | - | 0.088 / 0.074 / 0.078 | +0.50 / -0.15 / -0.01 |
| Price quoted that day | 21 of 487 | 0.085 / 0.070 / 0.075 | +0.33 / -0.14 / -0.06 |
| Price on the report's share basis | 20 of 487 | 0.085 / 0.071 / 0.076 | +0.33 / -0.15 / -0.08 |
| Reported EPS | 4 of 487 | 0.092 / 0.079 / 0.083 | +0.52 / -0.15 / +0.01 |
| Report-basis price and reported EPS | 23 of 487 | 0.090 / 0.076 / 0.081 | +0.34 / -0.15 / -0.06 |

"Report's share basis" is the quoted price put back onto the share count of the report it is
divided by. It differs from the quote only when an issue fell between quarter end and signal date.
It is a refinement the pre-registration does not mention; the pre-registered rule is the quoted
close ("recomputed from the signal-date close"). The two give nearly the same figures.

v3 moves the same way: with report-basis price, mean IC falls by 0.002 to 0.004 and mean excess by
0.09 to 0.14 points per quarter (22 to 27 picks of about 490 change).

In this table the only paired difference beyond about two standard errors is the lag-45 excess
return in the three rows that change the price (t -2.0 to -2.3). Over both scorers, all variants
and all lags, 5 of 84 paired differences pass that mark, about what chance alone would give.

## Re-running on today's data

Data of the first forward record (`4a0aa2d`), v2:

| Variant | Picks changed | Mean IC | Mean excess (%) |
|---|---|---|---|
| Code and choices unchanged (against Phase 2 data) | 60 of 487 | 0.084 / 0.074 / 0.060 | +0.41 / -0.04 / +0.07 |
| Reported EPS (against the row above) | 35 of 506 | 0.088 / 0.079 / 0.076 | +0.16 / -0.19 / +0.12 |

- The trailing 12-month values exist only for recent quarters (picks differ almost only from the
  2025-06 rebalance on), so the backtest cannot test that definition over all 15 periods.
- Today's `computed.bvps` is partly restated for later issues: 437 of 1,984 rows followed by an
  issue, against 27 of 1,847 in the Phase 2 data. A re-run on today's data adds that look-ahead.

## What the paper should state (decided 2026-12-23)

- Give the quoted-close figures as the corrected Phase 2 result (v2), with the as-run figures
  beside them, and say the error was found after the results were known.
- The reading is unchanged: no evidence of outperformance, and a weak, borderline selection signal
  concentrated in the last 7 periods.
- Say that Phase 2 used annualised year-to-date EPS and the forward test uses trailing 12 months,
  and report forward periods under both.
- Name the data commit (`05c8ffe`) for reproduction.

## Still open

- The 2026-12-16 record has not been re-scored under either choice. The record itself stays as is.
