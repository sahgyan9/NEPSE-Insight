"""
Live Sector Leaders export for the app (Intelligence / Sector Picks).

What it builds: db/quarterly_top_performers.json, the same file and format as
tools/score_sector_leaders.py --export, with one extra rule applied before scoring:
a company whose latest quarterly report is more than MAX_QUARTERS_BEHIND quarters
older than the newest report in the universe is dropped.

Why: the frozen scorer has no report-age gate, and its price and turnover gates pass
when those fields are missing. Companies that merged or delisted years ago (AIL, SIL,
NCCB, JLI, RHPC, ...) still have a 2079-80 report and no price in the snapshot archive,
so they were ranked on three-year-old numbers. The backtest and forward test are not
affected: they build records from a real last trade at the signal date.

It also refreshes the valuation before scoring (refresh_valuation): the P/E and P/B in the
quarterly files were worked out by the source site at an older price, and for a few companies
from a 12-month profit that contradicts the company's own reports.

Kept outside tools/score_sector_leaders.py on purpose: that file is frozen by hash for
the research paper (see FROZEN in tools/backtest_sector_leaders.py).

Inputs:  same as score_sector_leaders.load_universe() (db/fundamentals_archive, db/quarterly, ...)
Output:  db/quarterly_top_performers.json (adds "staleReportCount" and "staleReports")
Run:     .venv/Scripts/python.exe tools/live_sector_leaders.py [--top 3] [--show-stale]
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eps_insights as EI  # noqa: E402
import portfolio_common as pc  # noqa: E402
import score_sector_leaders as SL  # noqa: E402

# Q4 (annual) reports come out late, so one or two quarters behind is normal.
MAX_QUARTERS_BEHIND = 2
# The site's 12-month profit is replaced when it is further than this from the company's reports.
PROFIT_TOLERANCE = 0.05

_PERIOD = re.compile(r"^(\d{4})-\d{2}-Q([1-4])$")


def period_index(period):
    """'2083-84-Q1' -> 2083*4 + 0. None when the period string is not recognised."""
    m = _PERIOD.match(str(period or ""))
    return int(m.group(1)) * 4 + int(m.group(2)) - 1 if m else None


def split_stale(recs, max_behind=MAX_QUARTERS_BEHIND):
    """(kept, stale). stale maps symbol -> its latest period. A record with an
    unreadable period is kept (the frozen gates still apply to it)."""
    idx = {s: period_index(r.get("period")) for s, r in recs.items()}
    known = [i for i in idx.values() if i is not None]
    if not known:
        return dict(recs), {}
    newest = max(known)
    kept, stale = {}, {}
    for s, r in recs.items():
        if idx[s] is not None and newest - idx[s] > max_behind:
            stale[s] = r.get("period")
        else:
            kept[s] = r
    return kept, stale


def refresh_valuation(recs, quarterly_dir=None, fundamentals=None, price_fn=None):
    """Recompute EPS, P/E, P/B and the Graham discount of live records, in place.

    One price (the latest close, or a newer quote in fundamentals.json) and one EPS (net profit
    of the last 12 months from the company's reports / shares) are used for all of them, so the
    figures shown together agree. Without the reports needed for that, the stored EPS is kept.
    ROE, ROA, net margin and growth are replaced only where the stored 12-month profit
    contradicts the reports by more than PROFIT_TOLERANCE.
    Never used by the backtest or the forward test, which build their own records."""
    quarterly_dir = quarterly_dir or os.path.join(SL.DB, "quarterly")
    if fundamentals is None:
        fundamentals = SL.load_json(os.path.join(SL.DB, "fundamentals.json"), {}) or {}
    price_fn = price_fn or (lambda sym, fund: pc._resolve_price_with_date(sym, fund)[0])
    for sym, rec in recs.items():
        fund = fundamentals.get(sym) or {}
        doc = SL.load_json(os.path.join(quarterly_dir, f"{sym}.json"), {}) or {}
        qs = sorted(doc.get("quarters") or [], key=lambda q: (q.get("fy", ""), q.get("quarter", 0)))
        if qs:
            _use_reported_profit(rec, qs, fund.get("sharesOutstanding"))
        price = price_fn(sym, fund)
        if not price:
            continue
        eps, bvps = rec.get("eps_ttm"), rec.get("bvps")
        rec["ltp"] = price
        rec["pe"], rec["pb"] = pc.valuation_ratios(eps, bvps, price)
        graham = (22.5 * eps * bvps) ** 0.5 if (eps or 0) > 0 and (bvps or 0) > 0 else None
        rec["graham_discount"] = graham / price - 1.0 if graham else None
    return recs


def _use_reported_profit(rec, qs, fund_shares):
    last, index = qs[-1], EI.index_quarters(qs)
    profit, eps = EI.ttm_profit(index, last), EI.ttm_eps_for(index, last, fund_shares)
    if profit is None or eps is None:
        return
    rec["eps_ttm"] = round(eps, 2)
    stored = SL.num((last.get("computed") or {}).get("net_profit_ttm"))
    if stored is not None and abs(stored - profit) <= PROFIT_TOLERANCE * abs(profit):
        return
    raw = last.get("raw") or {}
    revenue = SL.num((last.get("computed") or {}).get("revenue_ttm"))
    for key, base in (("roe", SL.num(raw.get("Total Equity"))), ("roa", SL.num(raw.get("Total Assets"))), ("net_margin", revenue)):
        if base and base > 0:
            rec[key] = round(profit / base * 100.0, 2)
    before = index.get((EI.prev_fy(last["fy"]), last["quarter"]))
    old = EI.ttm_profit(index, before) if before else None
    old_eps = EI.ttm_eps_for(index, before) if before else None
    rec["profit_growth"] = round((profit - old) / old * 100.0, 2) if old and old > 0 else None
    rec["eps_growth"] = round((eps - old_eps) / old_eps * 100.0, 2) if old_eps and old_eps > 0 else None


def export(output_path=None, top_n=5, max_behind=MAX_QUARTERS_BEHIND):
    if output_path is None:
        output_path = os.path.join(SL.DB, "quarterly_top_performers.json")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    from tools import score_sector_leaders_v4 as V4

    payload = V4.export_top_performers_v4(output_path=output_path, top_n=top_n, max_behind=max_behind)
    stale = payload.get("staleReports", {})
    print(f"[live_sector_leaders] dropped {len(stale)} companies with reports more than "
          f"{max_behind} quarters old (v4 top {top_n})")
    return payload, stale


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--show-stale", action="store_true")
    args = ap.parse_args()
    _, stale = export(top_n=args.top)
    if args.show_stale:
        for s, p in sorted(stale.items()):
            print(f"  {s}: latest report {p}")


if __name__ == "__main__":
    main()
