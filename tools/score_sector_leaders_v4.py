"""
Sector Leaders v4 -- Fundamental-enriched sector-relative ranking (PROTOTYPE)
=============================================================================
Extends the frozen v3 scorer (`tools/score_sector_leaders.py`) without modifying
it or `quarterly_db.py`, incorporating the newly backfilled 330-company quarterly
fields and 20-session median liquidity from `db/prices/*.json`:

- BFI Profitability / Safety: adds inverted `efficiency_ratio`, inverted
  `Cost of funds`, and `Distributable Profit / Net Profit` capacity (Banks/DevBanks/Finance).
- Capital-heavy (Hydropower / Manufacturing / Hotels & Tourism / Trading): adds
  `operating_profit_margin`, `fixed_asset_turnover`, `current_ratio`, and
  `dupont_equity_multiplier` leverage hygiene.
- Insurance (Life & Non-Life): adds inverted `combined_ratio` (Safety) and
  `investment_yield` (Profitability).
- Live Liquidity: uses 20-session median turnover from `db/prices/*.json` when
  available (matching the Phase 2 backtest) instead of 1-day snapshot turnover,
  and applies `live_sector_leaders.split_stale()` to drop stale/delisted filings.

Usage:
    .venv\\Scripts\\python.exe tools\\score_sector_leaders_v4.py --top 5
    .venv\\Scripts\\python.exe tools\\score_sector_leaders_v4.py --explain NABIL SAHAS HDL NLIC
"""

import argparse
from datetime import datetime
import glob
import json
import math
import os
import statistics
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import live_sector_leaders as LSL  # noqa: E402
from tools import score_sector_leaders as SL  # noqa: E402

TURNOVER_SESSIONS = 20

PROFIT_WEIGHTS_V4 = {
    "default":          {"roe": 0.50, "roa": 0.25, "net_margin": 0.25},
    "Commercial Bank":  {"roe": 0.30, "roa": 0.30, "net_margin": 0.15, "eff_s": 0.15, "dist_cap": 0.10},
    "Development Bank": {"roe": 0.30, "roa": 0.30, "net_margin": 0.15, "eff_s": 0.15, "dist_cap": 0.10},
    "Finance":          {"roe": 0.30, "roa": 0.30, "net_margin": 0.15, "eff_s": 0.15, "dist_cap": 0.10},
    "Microfinance":     {"roe": 0.35, "roa": 0.30, "net_margin": 0.15, "eff_s": 0.20},
    "Hydropower":       {"roe": 0.30, "roa": 0.25, "net_margin": 0.15, "op_margin": 0.15, "fat": 0.15},
    "Manufacturing":    {"roe": 0.35, "roa": 0.20, "net_margin": 0.15, "op_margin": 0.15, "fat": 0.15},
    "Hotels & Tourism": {"roe": 0.35, "roa": 0.20, "net_margin": 0.15, "op_margin": 0.15, "fat": 0.15},
    "Trading":          {"roe": 0.35, "roa": 0.20, "net_margin": 0.15, "op_margin": 0.15, "fat": 0.15},
    "Life Insurance":     {"roe": 0.40, "roa": 0.20, "net_margin": 0.20, "inv_yield": 0.20},
    "Non-Life Insurance": {"roe": 0.40, "roa": 0.20, "net_margin": 0.20, "inv_yield": 0.20},
}

CAPITAL_HEAVY_SECTORS = ("Hydropower", "Manufacturing", "Hotels & Tourism", "Trading")
BFI_BANK_SECTORS = ("Commercial Bank", "Development Bank", "Finance")
INSURANCE_SECTORS = ("Life Insurance", "Non-Life Insurance")


def safety_metrics_v4(sec):
    if sec in BFI_BANK_SECTORS:
        return [("car", 0.30), ("npl_s", 0.30), ("cd_s", 0.15), ("cof_s", 0.10), ("stability", 0.15)]
    if sec == "Microfinance":
        return [("npl_s", 0.40), ("car", 0.30), ("cof_s", 0.15), ("stability", 0.15)]
    if sec in INSURANCE_SECTORS:
        return [("solvency", 0.35), ("comb_s", 0.40), ("stability", 0.25)]
    if sec in CAPITAL_HEAVY_SECTORS:
        return [("de_s", 0.35), ("em_s", 0.20), ("current_ratio", 0.20), ("stability", 0.25)]
    return [("de_s", 0.45), ("em_s", 0.15), ("stability", 0.40)]


PILLAR_METRICS_V4 = {
    "P": lambda sec: list(PROFIT_WEIGHTS_V4.get(sec, PROFIT_WEIGHTS_V4["default"]).items()),
    "G": SL.PILLAR_METRICS["G"],
    "Y": SL.PILLAR_METRICS["Y"],
    "V": SL.PILLAR_METRICS["V"],
}


def enrich_record_from_quarter(rec, last_q):
    """Attach v4 fundamental metrics from a single quarter dict onto `rec` (mutates & returns rec)."""
    if not last_q:
        return rec
    num = SL.num
    r = last_q.get("raw") or {}
    c = last_q.get("computed") or {}

    def raw_first(*keys):
        for k in keys:
            v = num(r.get(k))
            if v is not None:
                return v
        return None

    # BFI metrics
    eff = num(c.get("efficiency_ratio"))
    if eff is None:
        toi = raw_first("Total Operating Income", "Revenue")
        op_p = raw_first("Operating Profit")
        if toi and toi > 0 and op_p is not None:
            eff = ((toi - op_p) / toi) * 100.0
    rec["efficiency_ratio"] = eff

    rec["cost_of_funds"] = raw_first("Cost of funds", "Cost of Funds", "cost_of_funds")

    dp = raw_first("Distributable Profit")
    np_ = raw_first("Net Profit")
    rec["distributable_capacity"] = SL.clip(dp / np_, -0.5, 1.5) if (dp is not None and np_ is not None and np_ > 0) else None

    # Capital-heavy / non-BFI metrics
    opm = num(c.get("operating_profit_margin"))
    if opm is None:
        op_p = raw_first("Operating Profit", "Total Operating Profit")
        rev_cum = raw_first("Revenue", "Revenue from Operations", "Revenue from Operation",
                            "Revenue from Contract with Customers", "Interest Income", "Total Operating Income")
        if op_p is not None and rev_cum and rev_cum > 0:
            opm = (op_p / rev_cum) * 100.0
    rec["operating_profit_margin"] = opm

    ca = raw_first("Current Assets")
    cl = raw_first("Current Liabilities")
    rec["current_ratio"] = (ca / cl) if (ca is not None and cl is not None and cl > 0) else None

    fat = num(c.get("fixed_asset_turnover"))
    if fat is None:
        rev_fat = num(c.get("revenue_ttm")) or raw_first(
            "Revenue", "Revenue from Operations", "Revenue from Operation", "Revenue from Contract with Customers"
        )
        ta = raw_first("Total Assets")
        if rev_fat and ta and ca is not None and (ta - ca) > 0:
            fat = rev_fat / (ta - ca)
    rec["fixed_asset_turnover"] = fat

    em = num(c.get("dupont_equity_multiplier"))
    if em is None:
        ta = raw_first("Total Assets")
        te = raw_first("Total Equity")
        if ta is not None and te is not None and te > 0:
            em = ta / te
    rec["equity_multiplier"] = em

    # Insurance metrics
    comb = num(c.get("combined_ratio"))
    if comb is None:
        nc = raw_first("Net Claim Payment")
        np_prem = raw_first("Net Premium")
        me = raw_first("Management Expenses") or 0.0
        if nc is not None and np_prem is not None and np_prem > 0:
            comb = ((nc + me) / np_prem) * 100.0
    rec["combined_ratio"] = comb
    rec["investment_yield"] = num(c.get("investment_yield"))

    return rec


def compute_20d_median_turnovers(prices_dir=None, sessions=TURNOVER_SESSIONS):
    """Compute trailing 20-session median turnover (NPR) per symbol from `db/prices/*.json`.

    Uses `raw.rows` when non-empty and falls back to `adjusted.rows` when `raw.rows` is empty.
    Symbols with zero price rows are omitted (caller keeps `None` rather than marking 0 turnover).
    """
    pdir = prices_dir or os.path.join(SL.DB, "prices")
    turn_by_sym = {}
    cal = set()
    for path in glob.glob(os.path.join(pdir, "*.json")):
        if os.path.basename(path).startswith("_"):
            continue
        doc = SL.load_json(path, {})
        if not doc:
            continue
        sym = (doc.get("symbol") or os.path.basename(path)[:-5]).upper()
        rows = ((doc.get("raw") or {}).get("rows") or []) or ((doc.get("adjusted") or {}).get("rows") or [])
        if not rows:
            continue
        turn = {}
        for row in rows:
            if len(row) >= 6 and row[0]:
                turn[row[0]] = (row[4] or 0.0) * (row[5] or 0.0)
                cal.add(row[0])
        if turn:
            turn_by_sym[sym] = turn

    if not cal:
        return {}
    window = sorted(cal)[-sessions:]
    return {sym: statistics.median(turn.get(d, 0.0) for d in window) for sym, turn in turn_by_sym.items()}


def load_universe_v4(max_behind=LSL.MAX_QUARTERS_BEHIND):
    """Load the live universe, apply stale-report filtering, enrich v4 fields, and apply 20d median turnover."""
    recs = SL.load_universe()
    kept, stale = LSL.split_stale(recs, max_behind=max_behind)

    for sym, rec in kept.items():
        qpath = os.path.join(SL.DB, "quarterly", f"{sym}.json")
        doc = SL.load_json(qpath, {})
        qs = sorted((doc.get("quarters") or []), key=lambda q: (q.get("fy", ""), q.get("quarter", 0)))
        if qs:
            enrich_record_from_quarter(rec, qs[-1])

    LSL.refresh_valuation(kept)

    turnovers = compute_20d_median_turnovers()
    for sym, rec in kept.items():
        if sym in turnovers:
            rec["turnover"] = turnovers[sym]

    return kept, stale


def build_metric_table_v4(recs):
    """v4 metric table: inherits all v3 metrics and adds sign-adjusted v4 metrics."""
    t = SL.build_metric_table(recs)
    for sym, r in recs.items():
        row = t[sym]
        eff = r.get("efficiency_ratio")
        row["eff_s"] = (-SL.clip(eff, -50.0, 200.0)) if eff is not None else None
        cof = r.get("cost_of_funds")
        row["cof_s"] = (-cof) if cof is not None else None
        row["dist_cap"] = r.get("distributable_capacity")
        opm = r.get("operating_profit_margin")
        row["op_margin"] = SL.clip(opm, -100.0, 100.0) if opm is not None else None
        cr = r.get("current_ratio")
        row["current_ratio"] = SL.clip(cr, 0.0, 5.0) if cr is not None else None
        row["fat"] = r.get("fixed_asset_turnover")
        em = r.get("equity_multiplier")
        row["em_s"] = (-em) if em is not None else None
        comb = r.get("combined_ratio")
        row["comb_s"] = (-SL.clip(comb, 0.0, 300.0)) if comb is not None else None
        invy = r.get("investment_yield")
        row["inv_yield"] = SL.clip(invy, 0.0, 30.0) if invy is not None else None
    return t


def score_universe_v4(recs, top_n=3):
    """Score `recs` using v4 sector-specific metrics while preserving v3 gates, shrinkage, and tie-breaking."""
    eligible = {s: r for s, r in recs.items() if not SL.gate(r)}
    excluded = {s: SL.gate(r) for s, r in recs.items() if SL.gate(r)}
    table = build_metric_table_v4(eligible)

    metrics = set()
    for v in table.values():
        metrics.update(v.keys())
    market_pct = {m: SL.percentile_ranks({s: table[s].get(m) for s in table}) for m in metrics}
    by_sector = defaultdict(list)
    for s, r in eligible.items():
        by_sector[r["sector"]].append(s)
    sector_pct = {
        sec: {m: SL.percentile_ranks({s: table[s].get(m) for s in syms}) for m in metrics}
        for sec, syms in by_sector.items()
    }

    results = {}
    for s, r in eligible.items():
        sec = r["sector"]
        n = len(by_sector[sec])
        w_sec = n / (n + SL.SHRINK_K)

        def pct(m):
            sp = sector_pct[sec][m].get(s)
            mp = market_pct[m].get(s)
            if sp is None and mp is None:
                return None
            if sp is None:
                return mp
            if mp is None:
                return sp
            return w_sec * sp + (1.0 - w_sec) * mp

        pillars, completeness = {}, {}
        for name, fn in PILLAR_METRICS_V4.items():
            val, comp = SL.wmean([(pct(m), w) for m, w in fn(sec)])
            pillars[name], completeness[name] = val, comp
        val, comp = SL.wmean([(pct(m), w) for m, w in safety_metrics_v4(sec)])
        pillars["S"], completeness["S"] = val, comp

        weights = SL.SECTOR_WEIGHTS.get(sec, SL.DEFAULT_WEIGHTS)
        comp_items = []
        for k in weights:
            if pillars[k] is not None:
                comp_items.append(weights[k] * pillars[k])
            else:
                default_val = 35.0 if k == "S" and ("Bank" in sec or sec in ("Finance", "Microfinance")) else 50.0
                comp_items.append(weights[k] * default_val)
        composite = sum(comp_items)
        data_cov = sum(weights[k] * completeness[k] for k in weights)
        final = composite * (0.80 + 0.20 * data_cov)

        metric_keys = (
            "eps_ttm", "bvps", "roe", "roa", "net_margin", "pe", "pb",
            "eps_growth", "rev_growth", "consistency", "eps_cv",
            "car", "npl", "cd", "solvency", "de",
            "payout_ratio", "div_yield", "bonus_avg5",
            "profit_growth", "cash_avg5", "stock_avg5",
            "turnover", "days_since_trade", "history_depth",
            "efficiency_ratio", "cost_of_funds", "distributable_capacity",
            "operating_profit_margin", "current_ratio", "fixed_asset_turnover",
            "equity_multiplier", "combined_ratio", "investment_yield",
        )
        results[s] = {
            "symbol": s, "name": r.get("name"), "sector": sec, "period": r.get("period"),
            "score": round(final, 1), "composite": round(composite, 1),
            "coverage": round(data_cov, 2), "sector_n": n, "shrink_w": round(w_sec, 2),
            "pillars": {k: (round(v, 1) if v is not None else None) for k, v in pillars.items()},
            "checklist": SL.checklist(r),
            "metrics": {k: r.get(k) for k in metric_keys},
        }

    leaders = {}
    for sec, syms in by_sector.items():
        ranked = sorted(
            (results[s] for s in syms),
            key=lambda x: (x["score"], x["checklist"]["passed"], x["metrics"]["turnover"] or 0),
            reverse=True,
        )
        for i, x in enumerate(ranked):
            x["sector_rank"] = i + 1
        leaders[sec] = ranked[:top_n]
    return results, leaders, excluded


def _clean_export_num(val, nd=2):
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, nd)


def export_top_performers_v4(output_path=None, top_n=5, max_behind=LSL.MAX_QUARTERS_BEHIND):
    """Score the live universe with v4 and write db/quarterly_top_performers.json."""
    if output_path is None:
        output_path = os.path.join(SL.DB, "quarterly_top_performers.json")
    kept, stale = load_universe_v4(max_behind=max_behind)
    results, leaders, excluded = score_universe_v4(kept, top_n=top_n)

    period_key = "Active (Multi-Factor Leaders v4)"
    period_data = {}
    for sec, stocks in leaders.items():
        if sec in ("Debt", "Mutual Fund"):
            continue
        stock_list = []
        for s in stocks:
            m = s.get("metrics", {})
            div_y = _clean_export_num((m.get("div_yield") or 0.0) * 100.0, 2) if m.get("div_yield") else 0.0
            stock_list.append({
                "symbol": s["symbol"],
                "name": s.get("name"),
                "sector": s["sector"],
                "score": s["score"],
                "composite": s["composite"],
                "coverage": s["coverage"],
                "rank": s["sector_rank"],
                "period": s.get("period"),
                "roe": _clean_export_num(m.get("roe")) or 0.0,
                "roa": _clean_export_num(m.get("roa")) or 0.0,
                "eps": _clean_export_num(m.get("eps_ttm")) or 0.0,
                "bvps": _clean_export_num(m.get("bvps")) or 0.0,
                "pe": _clean_export_num(m.get("pe")) or 0.0,
                "pb": _clean_export_num(m.get("pb")) or 0.0,
                "epsGrowth": _clean_export_num(m.get("eps_growth")) or 0.0,
                "revGrowth": _clean_export_num(m.get("rev_growth")) or 0.0,
                "profitGrowth": _clean_export_num(m.get("profit_growth")) or 0.0,
                "netMargin": _clean_export_num(m.get("net_margin")) or 0.0,
                "divYield": div_y,
                "pillars": s.get("pillars", {}),
                "checklist": s.get("checklist", {}),
                "turnover": _clean_export_num(m.get("turnover")) or 0.0,
                "historyDepth": m.get("history_depth") or 1,
                "efficiencyRatio": _clean_export_num(m.get("efficiency_ratio")),
                "costOfFunds": _clean_export_num(m.get("cost_of_funds")),
                "combinedRatio": _clean_export_num(m.get("combined_ratio")),
                "operatingProfitMargin": _clean_export_num(m.get("operating_profit_margin")),
                "currentRatio": _clean_export_num(m.get("current_ratio")),
                "equityMultiplier": _clean_export_num(m.get("equity_multiplier")),
                "distributableCapacity": _clean_export_num(m.get("distributable_capacity"), 3),
            })
        period_data[sec] = stock_list

    payload = {
        "generatedAt": datetime.now().isoformat(),
        "latestPeriod": period_key,
        "algorithm": "Sector Leaders Multi-Factor v4 (BFI Efficiency/CoF, CapEx OPM/CR/FAT/EM, Insurance Combined/Yield, 20d Liquidity)",
        "periods": {
            period_key: period_data,
        },
        "excludedCount": len(excluded),
        "eligibleCount": len(results),
        "staleReportCount": len(stale),
        "staleReports": dict(sorted(stale.items())),
        "maxQuartersBehind": max_behind,
    }

    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"[score_sector_leaders_v4] Exported v4 top {top_n} performers to {output_path}")
    return payload


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--explain", nargs="*", default=[])
    ap.add_argument("--json", default=None)
    ap.add_argument("--show-excluded", action="store_true")
    args = ap.parse_args()

    kept, stale = load_universe_v4()
    results, leaders, excluded = score_universe_v4(kept, top_n=args.top)
    print(f"universe={len(kept) + len(stale)} kept={len(kept)} stale={len(stale)} eligible={len(results)} excluded={len(excluded)}")
    for sec in sorted(leaders, key=lambda s: -sum(1 for r in results.values() if r["sector"] == s)):
        n = sum(1 for r in results.values() if r["sector"] == sec)
        w = leaders[sec][0]["shrink_w"] if leaders[sec] else "-"
        print(f"\n== {sec} (eligible n={n}, shrink w={w})")
        for x in leaders[sec]:
            p = x["pillars"]
            print(
                f"  #{x['sector_rank']} {x['symbol']:<8} score={x['score']:5.1f} cov={x['coverage']:.2f} "
                f"P={SL.fmt(p['P'])} G={SL.fmt(p['G'])} S={SL.fmt(p['S'])} Y={SL.fmt(p['Y'])} V={SL.fmt(p['V'])} "
                f"check={x['checklist']['passed']}/{x['checklist']['assessable']} hist={x['metrics']['history_depth']}q"
            )

    for sym in args.explain:
        sym = sym.upper()
        if sym in stale:
            print(f"\n{sym}: STALE -> latest report {stale[sym]}")
            continue
        if sym in excluded:
            print(f"\n{sym}: EXCLUDED -> {excluded[sym]}")
            continue
        x = results.get(sym)
        if not x:
            print(f"\n{sym}: not in universe")
            continue
        print(f"\n---- {sym} ({x['sector']}, period {x['period']}) rank #{x['sector_rank']} score {x['score']} ----")
        print("  pillars:", x["pillars"], "coverage", x["coverage"], "shrink_w", x["shrink_w"])
        print("  metrics:", {k: (round(v, 3) if isinstance(v, float) else v) for k, v in x["metrics"].items()})

    if args.show_excluded:
        print("\nexcluded:")
        for s, why in sorted(excluded.items()):
            print(f"  {s}: {'; '.join(why)}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"leaders": leaders, "all": results, "excluded": excluded, "stale": stale}, f, indent=2, default=str)
        print(f"\nwrote {args.json}")


if __name__ == "__main__":
    main()
