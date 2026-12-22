"""
Today's NEPSE Deployment Recommendations & Verdict Engine
=========================================================
Deterministic, local-DB-only stock screening, verdict classification, risk
flagging, and 10-kitta capital deployment sizing for the Intelligence tab and
`GET /api/recommendations`.

Reuses:
    - tools/score_sector_leaders_v4.py (v4 sector-relative multi-factor scoring)
    - tools/nepse_mcp_server.py (_freshest_price, _matching_book_closure_warnings,
      _enrich_dividend_row, tool_simulate_deployment)
    - tools/portfolio_common.py (sector resolution, valuation ratios)
    - db/{portfolio,fundamentals,dividend_data,eps_insights,news_events,
          portfolio_health,portfolio_risk}.json and db/quarterly/<SYM>.json

Never modifies db/portfolio.json, db/manual_dividends.json, or frozen
tools/score_sector_leaders.py, and never performs live network calls.

Usage:
    .venv\\Scripts\\python.exe tools\\today_recommendations.py --budget 10000 --limit 15
    .venv\\Scripts\\python.exe tools\\today_recommendations.py --budget 20000 --exclude SANIMA,SHL --json
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import os
import sys
from datetime import date, datetime

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(TOOLS_DIR)
DB_DIR = os.path.join(ROOT_DIR, "db")

if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import live_sector_leaders as LSL  # noqa: E402
import nepse_mcp_server as MCP  # noqa: E402
import portfolio_common as pc  # noqa: E402
import portfolio_risk as PR  # noqa: E402
import score_sector_leaders as SL  # noqa: E402
import score_sector_leaders_v4 as V4  # noqa: E402

ACTIVE_FY = "082-083"
FEE_RATE = 0.004
DP_FEE = 25.0
RECOMMENDATION_HISTORY_PATH = os.path.join(DB_DIR, "recommendation_history.json")


def _clean_num(val, nd: int = 2) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, nd)


def _read_json(path: str, default=None):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _run_silent(fn, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        return fn(*args, **kwargs)


def _sector_weight_key(sector: str | None) -> str:
    """Align sector names between quarterly_db ('Hotels & Tourism') and portfolio_common ('Hotels')."""
    if not sector:
        return "Others"
    if sector == "Hotels & Tourism":
        return "Hotels"
    return sector


def _latest_quarter(symbol: str) -> dict | None:
    doc = _read_json(os.path.join(DB_DIR, "quarterly", f"{symbol}.json"), {}) or {}
    qs = doc.get("quarters") or []
    if not qs:
        return None
    qs_sorted = sorted(qs, key=lambda q: (q.get("fy", ""), q.get("quarter", 0)))
    return qs_sorted[-1]


def _build_safety_block(
    symbol: str,
    sector: str,
    metrics: dict,
    last_q: dict | None,
    fund: dict,
) -> dict:
    raw = (last_q or {}).get("raw") or {}
    car = _clean_num(metrics.get("car") if metrics.get("car") is not None else SL.num(fund.get("car")))
    npl = _clean_num(metrics.get("npl") if metrics.get("npl") is not None else SL.num(fund.get("npl")))
    cd = _clean_num(metrics.get("cd") if metrics.get("cd") is not None else SL.num(fund.get("cdRatio")))
    solvency = _clean_num(metrics.get("solvency"))
    combined = _clean_num(metrics.get("combined_ratio"))
    de = _clean_num(metrics.get("de"))
    current_ratio = _clean_num(metrics.get("current_ratio"))
    eff_ratio = _clean_num(metrics.get("efficiency_ratio"))
    cof = _clean_num(metrics.get("cost_of_funds"))

    dp = SL.num(raw.get("Distributable Profit"))
    shares = SL.num(raw.get("Number of Shares"))
    dist_per_share = _clean_num(dp / shares, 2) if (dp is not None and shares is not None and shares > 0) else None
    if dist_per_share is not None and abs(dist_per_share) < 0.05:
        dist_per_share = 0.0

    parts: list[str] = []
    if sector in V4.BFI_BANK_SECTORS or sector == "Microfinance":
        if car is not None:
            parts.append(f"CAR {car:.1f}%")
        if npl is not None:
            parts.append(f"NPL {npl:.2f}%")
        if cd is not None:
            parts.append(f"CD {cd:.1f}%")
        if cof is not None:
            parts.append(f"CoF {cof:.2f}%")
        if dist_per_share is not None:
            parts.append(f"Dist/sh Rs {dist_per_share:.1f}")
    elif sector in V4.INSURANCE_SECTORS:
        if solvency is not None:
            parts.append(f"Solvency {solvency:.2f}x")
        if combined is not None:
            parts.append(f"Combined {combined:.1f}%")
    else:
        if de is not None:
            parts.append(f"D/E {de:.2f}x")
        if current_ratio is not None:
            parts.append(f"CR {current_ratio:.2f}x")
        opm = _clean_num(metrics.get("operating_profit_margin"))
        if opm is not None:
            parts.append(f"OPM {opm:.1f}%")

    summary = " | ".join(parts) if parts else "Limited safety disclosures"
    return {
        "summary": summary,
        "car": car,
        "npl": npl,
        "cdRatio": cd,
        "solvency": solvency,
        "combinedRatio": combined,
        "debtToEquity": de,
        "currentRatio": current_ratio,
        "efficiencyRatio": eff_ratio,
        "costOfFunds": cof,
        "distributablePerShare": dist_per_share,
    }


def _build_dividend_block(
    symbol: str,
    company_name: str | None,
    price: float | None,
    price_date: str | None,
    price_source: str | None,
    div_db: dict,
    events: list[dict],
    today: date,
) -> dict:
    raw_divs = (div_db.get(symbol) or {}).get("dividends") or []
    sorted_divs = sorted(raw_divs, key=lambda d: str(d.get("fiscalYear") or ""), reverse=True)
    recent5 = sorted_divs[:5]
    hist_stats = SL.dividend_stats(recent5)
    avg5_cash = _clean_num(hist_stats.get("cash_avg5")) or 0.0
    avg5_bonus = _clean_num(hist_stats.get("stock_avg5")) or 0.0
    years_paid = sum(1 for d in recent5 if (SL.num(d.get("totalPercent")) or 0.0) > 0)
    if recent5:
        history_summary = f"Paid {years_paid}/{len(recent5)} yrs (5y avg: {avg5_bonus:.1f}% bonus + {avg5_cash:.1f}% cash)"
    else:
        history_summary = "No dividend history on file"

    bc_warnings = MCP._matching_book_closure_warnings(symbol, company_name, events, today=today)
    fy_row = next((d for d in raw_divs if d.get("fiscalYear") == ACTIVE_FY), None)

    bonus_pct = 0.0
    cash_pct = 0.0
    total_pct = 0.0
    cash_yield_pct = None
    est_total_yield_pct = None
    bc_ad = ""
    bc_bs = ""
    status = "none"
    warning = None

    if fy_row:
        enriched, is_open = MCP._enrich_dividend_row(fy_row, price, price_date, price_source, today=today)
        bonus_pct = _clean_num(enriched.get("bonusPct")) or 0.0
        cash_pct = _clean_num(enriched.get("cashPercent")) or 0.0
        total_pct = _clean_num(enriched.get("totalPercent")) or round(bonus_pct + cash_pct, 2)
        cash_yield_pct = _clean_num(enriched.get("cashYieldPct"))
        est_total_yield_pct = _clean_num(enriched.get("estTotalYieldPct"))
        bc_ad = str(enriched.get("bookClosureDateAD") or "").strip()
        bc_bs = str(enriched.get("bookClosureDateBS") or "").strip()

        if not bc_ad and bc_warnings:
            bc_ad = str(bc_warnings[0].get("bookCloseDateAD") or "").strip()
            if not bc_bs:
                bc_bs = str(bc_warnings[0].get("bookCloseDateBS") or "").strip()

        bc_parsed = MCP._parse_any_date(bc_ad)
        if bc_parsed is not None and bc_parsed <= today:
            status = "closed"
        elif is_open:
            status = "open"
        else:
            status = "closed"

        if bc_warnings:
            w0 = bc_warnings[0]
            w_bc = MCP._parse_any_date(w0.get("bookCloseDateAD") or w0.get("actionDate"))
            if w_bc == today:
                warning = (
                    f"Book closure TODAY ({w_bc.isoformat()}) — ex-dividend; "
                    f"last buy date was {w0.get('lastBuyDate') or 'prior session'} ({w0.get('headline')})"
                )
            elif w_bc is not None and w_bc < today:
                warning = f"Book closure passed ({w_bc.isoformat()}) — ex-dividend ({w0.get('headline')})"
            elif w_bc is not None and (w_bc - today).days <= 7:
                warning = (
                    f"Imminent book closure on {w_bc.isoformat()} "
                    f"(last buy {w0.get('lastBuyDate') or 'check notice'}): {w0.get('headline')}"
                )
            else:
                warning = f"{w0.get('date')}: {w0.get('headline')}"
        elif bc_parsed is not None:
            if bc_parsed == today:
                warning = f"Book closure TODAY ({bc_parsed.isoformat()}) — ex-dividend; ineligible if bought today."
            elif 0 < (bc_parsed - today).days <= 14:
                warning = f"Upcoming book closure on {bc_parsed.isoformat()}" + (f" ({bc_bs})" if bc_bs else "")
    elif bc_warnings:
        w0 = bc_warnings[0]
        bc_ad = str(w0.get("bookCloseDateAD") or "").strip()
        bc_bs = str(w0.get("bookCloseDateBS") or "").strip()
        warning = f"{w0.get('date')}: {w0.get('headline')}"

    return {
        "fiscalYear": ACTIVE_FY,
        "bonusPct": bonus_pct,
        "cashPct": cash_pct,
        "totalPct": total_pct,
        "cashYieldPct": cash_yield_pct,
        "estTotalYieldPct": est_total_yield_pct,
        "status": status,
        "bookClosureDateAD": bc_ad,
        "bookClosureDateBS": bc_bs,
        "avg5CashPct": avg5_cash,
        "avg5BonusPct": avg5_bonus,
        "historySummary": history_summary,
        "warning": warning,
    }


def _compute_single_deployment(
    price: float | None,
    budget: float,
    held_shares: float,
    held_value: float,
    held_sector_value: float,
    portfolio_total_value: float,
) -> dict:
    if price is None or price <= 0 or budget <= DP_FEE:
        shares = 0
    else:
        max_sh = int((budget - DP_FEE) / (price * (1.0 + FEE_RATE)))
        shares = max(0, (max_sh // 10) * 10)
        while shares >= 10 and (shares * price * (1.0 + FEE_RATE) + DP_FEE) > budget:
            shares -= 10

    if shares > 0 and price is not None and price > 0:
        gross_equity = round(shares * price, 2)
        est_fees_dp = round(gross_equity * FEE_RATE + DP_FEE, 2)
        total_cash = round(gross_equity + est_fees_dp, 2)
    else:
        gross_equity = 0.0
        est_fees_dp = 0.0
        total_cash = 0.0

    cash_buffer = round(budget - total_cash, 2)
    post_buy_total = portfolio_total_value + gross_equity
    post_buy_shares = held_shares + shares
    post_buy_weight_pct = (
        round((held_value + gross_equity) / post_buy_total * 100.0, 2) if post_buy_total > 0 else 0.0
    )
    post_buy_sector_weight_pct = (
        round((held_sector_value + gross_equity) / post_buy_total * 100.0, 2) if post_buy_total > 0 else 0.0
    )

    odd_reasons: list[str] = []
    if shares == 0:
        if price is None or price <= 0:
            odd_reasons.append("missing live/reference price")
        else:
            min_10_cost = round(10 * price * (1.0 + FEE_RATE) + DP_FEE, 2)
            odd_reasons.append(f"10 kitta requires ~Rs {min_10_cost:,.0f} (exceeds Rs {budget:,.0f} budget)")
    elif int(round(post_buy_shares)) % 10 != 0 or abs(post_buy_shares - round(post_buy_shares)) > 1e-6:
        odd_reasons.append(f"post-buy holding ({post_buy_shares:g}) is not a 10-kitta multiple")

    return {
        "shares": shares,
        "grossEquity": gross_equity,
        "estFeesAndDp": est_fees_dp,
        "totalCash": total_cash,
        "cashBuffer": cash_buffer,
        "postBuyWeightPct": post_buy_weight_pct,
        "postBuySectorWeightPct": post_buy_sector_weight_pct,
        "oddLotWarning": "; ".join(odd_reasons) if odd_reasons else None,
    }


def _evaluate_verdict(
    *,
    symbol: str,
    sector: str,
    held: bool,
    current_sector_weight_pct: float,
    v4_item: dict | None,
    v4_excluded_reasons: list[str] | None,
    stale_period: str | None,
    price: float | None,
    pe_ttm: float | None,
    pe_reported: float | None,
    pb: float | None,
    roe: float | None,
    eps_ttm: float | None,
    eps_reported: float | None,
    eps_growth: float | None,
    rev_growth: float | None,
    profit_growth: float | None,
    turnover_20d: float | None,
    safety: dict,
    dividend: dict,
    deployment: dict,
) -> tuple[str, str, list[str], list[str]]:
    reasons: list[str] = []
    risk_flags: list[str] = []

    if stale_period:
        risk_flags.append(f"Stale quarterly filing ({stale_period})")
    if v4_excluded_reasons:
        risk_flags.extend(v4_excluded_reasons)
    if price is None or price <= 0:
        risk_flags.append("Missing valid market price")

    npl = safety.get("npl")
    car = safety.get("car")
    car_min = SL.MIN_CAR.get(sector)
    if npl is not None:
        if npl >= 5.0:
            risk_flags.append(f"High NPL ({npl:.2f}% >= 5.0% NRB watch)")
        elif npl >= 4.5:
            risk_flags.append(f"Elevated NPL ({npl:.2f}% >= 4.5%)")
    if car_min is not None and car is not None and car < car_min:
        risk_flags.append(f"CAR {car:.2f}% below {car_min:.1f}% NRB floor")

    if profit_growth is not None and profit_growth < 0:
        risk_flags.append(f"Negative YoY profit growth ({profit_growth:.1f}%)")
    if rev_growth is not None and rev_growth < 0:
        risk_flags.append(f"Negative YoY revenue growth ({rev_growth:.1f}%)")

    if pe_ttm is None or pe_ttm <= 0:
        risk_flags.append("Negative or unavailable TTM P/E")
    elif pe_ttm > 50:
        risk_flags.append(f"Extreme TTM P/E ({pe_ttm:.1f}x > 50x)")

    if pb is not None and pb > 10:
        risk_flags.append(f"Extreme P/B ({pb:.1f}x > 10x)")

    # Monsoon / seasonal Q1 EPS trap: reported annualized EPS >> true TTM EPS
    monsoon_trap = False
    if eps_reported is not None and eps_ttm is not None and eps_ttm > 0 and eps_reported > 1.3 * eps_ttm:
        monsoon_trap = True
        risk_flags.append(
            f"Seasonal/annualized EPS gap (reported {eps_reported:.2f} > 1.3x TTM {eps_ttm:.2f})"
        )

    sector_n = (v4_item or {}).get("sector_n")
    if sector_n is not None and sector_n <= 3:
        risk_flags.append(f"Thin sector sample (n={sector_n} <= 3)")

    if deployment["postBuyWeightPct"] >= 8.0:
        risk_flags.append(f"Post-buy position concentration {deployment['postBuyWeightPct']:.1f}% >= 8%")

    if deployment["oddLotWarning"]:
        risk_flags.append(f"Lot/sizing note: {deployment['oddLotWarning']}")

    if turnover_20d is not None and turnover_20d < 500_000:
        risk_flags.append(f"Low 20d median liquidity (Rs {turnover_20d:,.0f} < 500k)")

    if dividend["warning"]:
        risk_flags.append(dividend["warning"])
    if dividend["status"] == "closed" and dividend["totalPct"] > 0:
        risk_flags.append(f"FY {ACTIVE_FY} dividend ({dividend['totalPct']:.1f}%) is ex-dividend / closed")

    ex_dividend_today = bool(dividend["warning"] and "Book closure TODAY" in dividend["warning"])

    # Determine Verdict
    score = (v4_item or {}).get("score")
    rank = (v4_item or {}).get("sector_rank")

    hard_avoid = (
        bool(stale_period)
        or bool(v4_excluded_reasons)
        or price is None
        or price <= 0
        or score is None
        or pe_ttm is None
        or pe_ttm <= 0
        or pe_ttm > 65.0
        or (pb is not None and pb > 10.0)
        or (npl is not None and npl >= 5.0)
        or score < 45.0
    )

    if hard_avoid:
        verdict = "AVOID"
        verdict_label = "Avoid"
    elif ex_dividend_today:
        verdict = "WATCH"
        verdict_label = "Watch"
    else:
        open_div = dividend["status"] == "open" and (dividend["estTotalYieldPct"] or 0.0) >= 2.0
        clean_value = (
            pe_ttm <= 32.0
            and (pb is None or pb <= 5.5)
            and (npl is None or npl < 4.5)
            and not monsoon_trap
            and score >= 60.0
        )
        # Prefer Diversifier for underweight sectors (<8% portfolio weight)
        is_underweight_sector = current_sector_weight_pct < 8.0
        if clean_value and deployment["shares"] >= 10 and (sector_n is None or sector_n > 3 or score >= 68.0):
            verdict = "BUY"
            if is_underweight_sector and not held:
                verdict_label = "Diversifier"
            elif (rank is not None and rank <= 2) or score >= 65.0:
                verdict_label = "Core Pick"
            else:
                verdict_label = "Diversifier" if is_underweight_sector else "Core Pick"
        elif open_div and score >= 52.0 and pe_ttm <= 50.0 and (pb is None or pb <= 8.0) and (npl is None or npl < 4.8):
            verdict = "TACTICAL"
            verdict_label = "Tactical Dividend"
        else:
            verdict = "WATCH"
            verdict_label = "Watch"

    # Build positive / explanatory reasons
    if v4_item:
        ck = v4_item.get("checklist") or {}
        reasons.append(
            f"v4 Sector Rank #{rank}/{sector_n} in {sector} (score {score:.1f}, "
            f"checklist {ck.get('passed')}/{ck.get('assessable')})"
        )
    if pe_ttm is not None and pb is not None:
        reasons.append(
            f"Valuation: TTM P/E {pe_ttm:.1f}x, P/B {pb:.2f}x"
            + (f", ROE {roe:.1f}%" if roe is not None else "")
        )
    if safety["summary"] and safety["summary"] != "Limited safety disclosures":
        reasons.append(f"Safety: {safety['summary']}")
    if dividend["status"] == "open" and dividend["totalPct"] > 0:
        reasons.append(
            f"Open FY {ACTIVE_FY} dividend: {dividend['bonusPct']:.1f}% bonus + {dividend['cashPct']:.1f}% cash "
            f"(est. total yield {dividend['estTotalYieldPct']:.1f}%, BC {dividend['bookClosureDateAD'] or 'TBD'})"
        )
    elif dividend["avg5BonusPct"] > 0 or dividend["avg5CashPct"] > 0:
        reasons.append(dividend["historySummary"])

    if verdict == "BUY" and current_sector_weight_pct < 8.0 and not held:
        reasons.append(f"Adds diversification to underweight {sector} ({current_sector_weight_pct:.1f}% current weight)")

    return verdict, verdict_label, reasons, risk_flags


def _build_bundle_plans(
    candidates: list[dict],
    budget: float,
    today: date,
) -> list[dict]:
    """Construct up to 3 actionable 10-kitta deployment plans using tool_simulate_deployment."""
    buy_pool = [c for c in candidates if c["verdict"] == "BUY" and c["deployment"]["shares"] >= 10]
    tactical_pool = [c for c in candidates if c["verdict"] == "TACTICAL" and c["deployment"]["shares"] >= 10]
    actionable = buy_pool + tactical_pool
    if not actionable:
        return []

    plans: list[dict] = []
    used_single_syms: set[str] = set()

    def _sim(bundle_id: str, title: str, rationale: str, syms: list[str]) -> dict | None:
        sim = _run_silent(MCP.tool_simulate_deployment, {"budget": budget, "candidates": syms})
        if not isinstance(sim, dict) or "error" in sim:
            return None
        orders = sim.get("orders") or []
        if not orders or any((o.get("shares") or 0) < 10 for o in orders):
            return None
        return {
            "id": bundle_id,
            "title": title,
            "rationale": rationale,
            "budget": sim["budget"],
            "grossEquity": sim["grossEquity"],
            "estFeesAndDp": sim["estFeesAndDp"],
            "totalCashNeeded": sim["totalCashNeeded"],
            "remainingBuffer": sim["remainingBuffer"],
            "orders": orders,
        }

    # Plan 1: Core Single Pick (prefer Core Pick, else top BUY, else top TACTICAL)
    core_pick = next((c for c in buy_pool if c["verdictLabel"] == "Core Pick"), actionable[0])
    p1 = _sim(
        "core_single",
        f"Core Single Pick: {core_pick['symbol']}",
        f"Concentrate Rs {budget:,.0f} into top-ranked {core_pick['symbol']} ({core_pick['sector']}, v4 score {core_pick['v4Score']}).",
        [core_pick["symbol"]],
    )
    if p1:
        plans.append(p1)
        used_single_syms.add(core_pick["symbol"])

    # Plan 2: Balanced Value + Catalyst Split (when budget >= 15000 and 2 affordable picks exist)
    if budget >= 15000.0 and len(actionable) >= 2:
        first = core_pick
        second = next(
            (c for c in tactical_pool if c["symbol"] != first["symbol"]),
            None,
        ) or next(
            (c for c in buy_pool if c["symbol"] != first["symbol"] and c["sector"] != first["sector"]),
            None,
        ) or next(
            (c for c in actionable if c["symbol"] != first["symbol"]),
            None,
        )
        if second is not None:
            p2 = _sim(
                "balanced_split",
                f"Balanced Split: {first['symbol']} + {second['symbol']}",
                f"Split Rs {budget:,.0f} across value leader {first['symbol']} and "
                f"{'dividend catalyst' if second['verdict'] == 'TACTICAL' else second['sector']} {second['symbol']}.",
                [first["symbol"], second["symbol"]],
            )
            if p2:
                plans.append(p2)

    # Plan 3: Diversifier Pick (distinct symbol from Plan 1, preferring Diversifier / lowest sector weight)
    div_candidates = sorted(
        [c for c in actionable if c["symbol"] not in used_single_syms],
        key=lambda c: (
            0 if c["verdictLabel"] == "Diversifier" else 1,
            c["deployment"]["postBuySectorWeightPct"],
            -(c["v4Score"] or 0.0),
        ),
    )
    if div_candidates:
        div_pick = div_candidates[0]
        p3 = _sim(
            "diversifier_single",
            f"Diversifier Pick: {div_pick['symbol']}",
            f"Reduce sector concentration by deploying Rs {budget:,.0f} into {div_pick['symbol']} ({div_pick['sector']}).",
            [div_pick["symbol"]],
        )
        if p3:
            plans.append(p3)

    return plans


def build_recommendations(
    budget: float = 10000.0,
    exclude: list[str] | None = None,
    limit: int = 15,
    today: date | None = None,
) -> dict:
    """Build deterministic NEPSE recommendations, risk flags, and 10-kitta deployment plans."""
    today = today or date.today()
    budget = float(budget)
    limit = max(1, min(int(limit), 50))
    excluded_list = sorted({str(s).strip().upper() for s in (exclude or []) if str(s).strip()})
    excluded_set = set(excluded_list)

    portfolio = _read_json(os.path.join(DB_DIR, "portfolio.json"), {}) or {}
    fundamentals = _read_json(os.path.join(DB_DIR, "fundamentals.json"), {}) or {}
    div_db = _read_json(os.path.join(DB_DIR, "dividend_data.json"), {}) or {}
    eps_insights = _read_json(os.path.join(DB_DIR, "eps_insights.json"), {}) or {}
    events_db = _read_json(os.path.join(DB_DIR, "news_events.json"), {}) or {}
    events = events_db.get("events") or []
    health_doc = _read_json(os.path.join(DB_DIR, "portfolio_health.json"), {}) or {}
    risk_doc = _read_json(os.path.join(DB_DIR, "portfolio_risk.json"), {}) or {}

    if not risk_doc and (portfolio.get("holdings") or []):
        risk_doc = _run_silent(PR.analyze, portfolio, fundamentals) or {}

    kept, stale = _run_silent(V4.load_universe_v4, max_behind=LSL.MAX_QUARTERS_BEHIND)
    v4_results, _leaders, v4_excluded = _run_silent(V4.score_universe_v4, kept, top_n=5)

    # Portfolio holdings & sector weights
    holdings = portfolio.get("holdings") or []
    held_qty: dict[str, float] = {}
    held_val: dict[str, float] = {}
    held_sector_val: dict[str, float] = {}
    total_value = 0.0
    for h in holdings:
        sym = str(h.get("symbol") or "").strip().upper()
        if not sym:
            continue
        qty = float(h.get("quantity") or 0.0)
        avg_cost = float(h.get("avgCost") or 0.0)
        p, _, _ = MCP._freshest_price(sym, fundamentals=fundamentals)
        if p is None:
            p = avg_cost
        val = qty * p
        sec_key = _sector_weight_key(pc.resolve_sector(sym, fundamentals))
        held_qty[sym] = held_qty.get(sym, 0.0) + qty
        held_val[sym] = held_val.get(sym, 0.0) + val
        held_sector_val[sec_key] = held_sector_val.get(sec_key, 0.0) + val
        total_value += val

    watchlist_syms = {
        str(w.get("symbol") if isinstance(w, dict) else w).strip().upper()
        for w in (portfolio.get("watchlist") or [])
        if (w.get("symbol") if isinstance(w, dict) else w)
    }
    eps_map = {
        str(h.get("symbol") or "").strip().upper(): h
        for h in (eps_insights.get("holdings") or [])
        if h.get("symbol")
    }

    # Open FY 082-083 dividend symbols to guarantee coverage of tactical catalysts
    fy_div_syms: set[str] = set()
    for sym, entry in div_db.items():
        if any(d.get("fiscalYear") == ACTIVE_FY for d in (entry.get("dividends") or [])):
            fy_div_syms.add(sym.upper())

    pool_syms = (set(v4_results.keys()) | set(held_qty.keys()) | watchlist_syms | fy_div_syms) - excluded_set

    evaluated: list[dict] = []
    for sym in sorted(pool_syms):
        fund = fundamentals.get(sym) or {}
        v4_item = v4_results.get(sym)
        sector = (v4_item or {}).get("sector") or pc.resolve_sector(sym, fundamentals)
        if sector in ("Mutual Fund", "Debt"):
            continue

        last_q = _latest_quarter(sym)
        q_raw = (last_q or {}).get("raw") or {}
        q_comp = (last_q or {}).get("computed") or {}
        v4_metrics = (v4_item or {}).get("metrics") or {}
        eps_ins = eps_map.get(sym) or {}

        name = (
            (v4_item or {}).get("name")
            or fund.get("companyName")
            or (div_db.get(sym) or {}).get("companyName")
            or eps_ins.get("company")
            or sym
        )
        price, price_date, price_source = MCP._freshest_price(sym, fundamentals=fundamentals)

        eps_ttm = _clean_num(
            v4_metrics.get("eps_ttm")
            if v4_metrics.get("eps_ttm") is not None
            else (q_comp.get("eps_ttm") if q_comp.get("eps_ttm") is not None else eps_ins.get("ttm_eps"))
        )
        eps_reported = _clean_num(
            SL.num(q_raw.get("EPS Reported"))
            if SL.num(q_raw.get("EPS Reported")) is not None
            else SL.num(fund.get("eps"))
        )
        bvps = _clean_num(
            v4_metrics.get("bvps")
            if v4_metrics.get("bvps") is not None
            else (q_comp.get("bvps") if q_comp.get("bvps") is not None else SL.num(fund.get("bookValue")))
        )
        roe = _clean_num(
            v4_metrics.get("roe")
            if v4_metrics.get("roe") is not None
            else (q_comp.get("roe_ttm") if q_comp.get("roe_ttm") is not None else SL.num(fund.get("roe")))
        )

        pe_ttm, pb = pc.valuation_ratios(eps_ttm, bvps, price)
        pe_reported, _ = pc.valuation_ratios(eps_reported, bvps, price)
        pe_ttm = _clean_num(pe_ttm)
        pe_reported = _clean_num(pe_reported)
        pb = _clean_num(pb)

        turnover_20d = _clean_num(v4_metrics.get("turnover"))
        eps_growth = _clean_num(v4_metrics.get("eps_growth"))
        rev_growth = _clean_num(v4_metrics.get("rev_growth"))
        profit_growth = _clean_num(v4_metrics.get("profit_growth"))
        net_margin = _clean_num(v4_metrics.get("net_margin"))

        sec_key = _sector_weight_key(sector)
        curr_sec_val = held_sector_val.get(sec_key, 0.0)
        curr_sec_weight_pct = round(curr_sec_val / total_value * 100.0, 2) if total_value > 0 else 0.0
        sym_held_qty = held_qty.get(sym, 0.0)
        sym_held_val = held_val.get(sym, 0.0)
        sym_held_weight_pct = round(sym_held_val / total_value * 100.0, 2) if total_value > 0 else 0.0

        safety = _build_safety_block(sym, sector, v4_metrics, last_q, fund)
        dividend = _build_dividend_block(sym, name, price, price_date, price_source, div_db, events, today)
        deployment = _compute_single_deployment(
            price=price,
            budget=budget,
            held_shares=sym_held_qty,
            held_value=sym_held_val,
            held_sector_value=curr_sec_val,
            portfolio_total_value=total_value,
        )

        verdict, verdict_label, reasons, risk_flags = _evaluate_verdict(
            symbol=sym,
            sector=sector,
            held=sym in held_qty,
            current_sector_weight_pct=curr_sec_weight_pct,
            v4_item=v4_item,
            v4_excluded_reasons=v4_excluded.get(sym),
            stale_period=stale.get(sym),
            price=price,
            pe_ttm=pe_ttm,
            pe_reported=pe_reported,
            pb=pb,
            roe=roe,
            eps_ttm=eps_ttm,
            eps_reported=eps_reported,
            eps_growth=eps_growth,
            rev_growth=rev_growth,
            profit_growth=profit_growth,
            turnover_20d=turnover_20d,
            safety=safety,
            dividend=dividend,
            deployment=deployment,
        )

        evaluated.append({
            "symbol": sym,
            "name": name,
            "sector": sector,
            "held": sym in held_qty,
            "heldShares": sym_held_qty,
            "heldWeightPct": sym_held_weight_pct,
            "watchlist": sym in watchlist_syms,
            "v4Score": (v4_item or {}).get("score"),
            "composite": (v4_item or {}).get("composite"),
            "coverage": (v4_item or {}).get("coverage"),
            "sectorRank": (v4_item or {}).get("sector_rank"),
            "sectorCount": (v4_item or {}).get("sector_n"),
            "period": (v4_item or {}).get("period") or (f"{last_q.get('fy')}-Q{last_q.get('quarter')}" if last_q else None),
            "pillars": (v4_item or {}).get("pillars") or {},
            "checklist": (v4_item or {}).get("checklist") or {"passed": 0, "assessable": 0, "items": []},
            "price": _clean_num(price),
            "priceDate": price_date,
            "priceSource": price_source,
            "peTtm": pe_ttm,
            "peReported": pe_reported,
            "pb": pb,
            "roe": roe,
            "epsTtm": eps_ttm,
            "epsReported": eps_reported,
            "bvps": bvps,
            "turnover20d": turnover_20d,
            "epsGrowth": eps_growth,
            "revGrowth": rev_growth,
            "profitGrowth": profit_growth,
            "netMargin": net_margin,
            "keySafety": safety,
            "dividend": dividend,
            "verdict": verdict,
            "verdictLabel": verdict_label,
            "reasons": reasons,
            "riskFlags": risk_flags,
            "deployment": deployment,
        })

    verdict_order = {"BUY": 0, "TACTICAL": 1, "WATCH": 2, "AVOID": 3}

    def _sort_key(c: dict):
        affordable_pen = 0 if c["deployment"]["shares"] >= 10 else 1
        return (
            verdict_order.get(c["verdict"], 9),
            affordable_pen,
            -(c["v4Score"] if c["v4Score"] is not None else -1.0),
            1 if c["held"] else 0,
            -(c["dividend"]["estTotalYieldPct"] or 0.0),
            c["symbol"],
        )

    evaluated.sort(key=_sort_key)

    # Keep candidates focused on actionable picks + top watchlist items (and fill with evaluated if fewer)
    primary = [c for c in evaluated if c["verdict"] in ("BUY", "TACTICAL", "WATCH")]
    if len(primary) < limit:
        primary = evaluated
    candidates = primary[:limit]

    # Notable rejections / cautionary high-rank or open-dividend names
    notable_rejected = [
        c for c in evaluated
        if c["verdict"] in ("AVOID", "WATCH")
        and (
            c["dividend"]["status"] == "open"
            or bool(c["dividend"]["warning"])
            or (c["sectorRank"] is not None and c["sectorRank"] <= 3)
            or c["held"]
            or c["watchlist"]
        )
    ]
    notable_rejected.sort(
        key=lambda c: (
            0 if c["verdict"] == "AVOID" else 1,
            0 if (c["dividend"]["status"] == "open" or c["dividend"]["warning"]) else 1,
            c["sectorRank"] if c["sectorRank"] is not None else 999,
            -(c["v4Score"] or 0.0),
            c["symbol"],
        )
    )
    rejected_sample = []
    for c in notable_rejected[:8]:
        one_line = c["riskFlags"][0] if c["riskFlags"] else (
            c["reasons"][0] if c["reasons"] else "Did not meet Buy/Tactical criteria"
        )
        rejected_sample.append({
            "symbol": c["symbol"],
            "name": c["name"],
            "sector": c["sector"],
            "sectorRank": c["sectorRank"],
            "v4Score": c["v4Score"],
            "verdict": c["verdict"],
            "verdictLabel": c["verdictLabel"],
            "price": c["price"],
            "dividendStatus": c["dividend"]["status"],
            "reason": one_line,
        })

    deployments = _build_bundle_plans(evaluated, budget=budget, today=today)

    p_risk = risk_doc.get("portfolio") or {}
    m_risk = risk_doc.get("market") or {}
    p_vol = p_risk.get("volatility")
    m_vol = m_risk.get("volatility")

    portfolio_summary = {
        "totalValue": round(total_value, 2),
        "holdingCount": len(holdings),
        "healthScore": health_doc.get("overallScore"),
        "healthGrade": health_doc.get("grade"),
        "volatilityPct": round(p_vol * 100.0, 2) if isinstance(p_vol, (int, float)) else None,
        "marketVolatilityPct": round(m_vol * 100.0, 2) if isinstance(m_vol, (int, float)) else None,
        "beta": _clean_num(p_risk.get("beta")),
    }

    return {
        "asOf": today.isoformat(),
        "budget": round(budget, 2),
        "excluded": excluded_list,
        "screenedCount": len(evaluated),
        "portfolio": portfolio_summary,
        "candidates": candidates,
        "deployments": deployments,
        "rejectedSample": rejected_sample,
    }


def _read_history_entries(history_path: str) -> list[dict]:
    raw = _read_json(history_path, default=[])
    if isinstance(raw, list):
        return [e for e in raw if isinstance(e, dict)]
    if isinstance(raw, dict) and isinstance(raw.get("snapshots"), list):
        return [e for e in raw["snapshots"] if isinstance(e, dict)]
    return []


def save_recommendation_snapshot(
    payload: dict,
    history_path: str | None = None,
    max_entries: int = 90,
) -> dict:
    """Persist a compact daily recommendation snapshot, upserting by (date|budget|excluded)."""
    history_path = history_path or RECOMMENDATION_HISTORY_PATH
    as_of = str(payload.get("asOf") or date.today().isoformat())
    budget = round(float(payload.get("budget") or 0.0), 2)
    sorted_excluded = sorted({str(s).strip().upper() for s in (payload.get("excluded") or []) if str(s).strip()})
    snap_id = f"{as_of}|{int(round(budget))}|{','.join(sorted_excluded)}"

    compact_deployments: list[dict] = []
    for dp in payload.get("deployments") or []:
        orders = dp.get("orders") or []
        compact_orders = [
            {
                "symbol": o.get("symbol"),
                "sector": o.get("sector"),
                "shares": o.get("shares"),
                "refPrice": _clean_num(o.get("refPrice")),
                "totalCashNeeded": _clean_num(o.get("totalCashNeeded")),
            }
            for o in orders
        ]
        odd_warn = dp.get("oddLotWarning")
        if odd_warn is None:
            warns = [str(o.get("oddLotWarning")) for o in orders if o.get("oddLotWarning")]
            odd_warn = "; ".join(warns) if warns else None
        compact_deployments.append({
            "id": dp.get("id"),
            "title": dp.get("title"),
            "rationale": dp.get("rationale"),
            "orders": compact_orders,
            "grossEquity": _clean_num(dp.get("grossEquity")),
            "estFeesAndDp": _clean_num(dp.get("estFeesAndDp")),
            "totalCashNeeded": _clean_num(dp.get("totalCashNeeded")),
            "remainingBuffer": _clean_num(dp.get("remainingBuffer")),
            "oddLotWarning": odd_warn,
        })

    compact_candidates: list[dict] = []
    for c in payload.get("candidates") or []:
        safety = c.get("keySafety") or {}
        div = c.get("dividend") or {}
        dep = c.get("deployment") or {}

        if isinstance(div, dict) and (div.get("totalPct") or 0) > 0:
            div_summary = (
                f"FY {div.get('fiscalYear') or ACTIVE_FY}: "
                f"{float(div.get('bonusPct') or 0):.1f}% bonus + {float(div.get('cashPct') or 0):.1f}% cash"
            )
            if div.get("bookClosureDateAD"):
                div_summary += f" (BC {div['bookClosureDateAD']})"
        elif isinstance(div, dict) and div.get("historySummary"):
            div_summary = div.get("historySummary")
        else:
            div_summary = c.get("dividendSummary") or "No dividend history on file"

        compact_candidates.append({
            "symbol": c.get("symbol"),
            "sector": c.get("sector"),
            "sectorRank": c.get("sectorRank"),
            "v4Score": _clean_num(c.get("v4Score")),
            "price": _clean_num(c.get("price")),
            "priceDate": c.get("priceDate"),
            "peTtm": _clean_num(c.get("peTtm")),
            "peReported": _clean_num(c.get("peReported")),
            "pb": _clean_num(c.get("pb")),
            "roe": _clean_num(c.get("roe")),
            "keySafetySummary": safety.get("summary") if isinstance(safety, dict) else c.get("keySafetySummary"),
            "dividendSummary": div_summary,
            "dividendStatus": div.get("status") if isinstance(div, dict) else c.get("dividendStatus"),
            "verdict": c.get("verdict"),
            "verdictLabel": c.get("verdictLabel"),
            "shares": dep.get("shares") if isinstance(dep, dict) else c.get("shares"),
            "totalCash": _clean_num(dep.get("totalCash") if isinstance(dep, dict) else c.get("totalCash")),
            "reasons": list((c.get("reasons") or [])[:2]),
            "riskFlags": list((c.get("riskFlags") or [])[:2]),
        })

    snapshot = {
        "id": snap_id,
        "date": as_of,
        "savedAt": datetime.now().isoformat(timespec="seconds"),
        "budget": budget,
        "excluded": sorted_excluded,
        "portfolio": payload.get("portfolio"),
        "deployments": compact_deployments,
        "candidates": compact_candidates,
    }

    existing = [e for e in _read_history_entries(history_path) if e.get("id") != snap_id]
    entries = [snapshot] + existing
    entries.sort(key=lambda e: (str(e.get("date") or ""), str(e.get("savedAt") or "")), reverse=True)
    if max_entries is not None and max_entries > 0:
        entries = entries[: int(max_entries)]

    parent_dir = os.path.dirname(os.path.abspath(history_path))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    tmp_path = f"{history_path}.{os.getpid()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2, ensure_ascii=False, allow_nan=False)
    os.replace(tmp_path, history_path)

    return snapshot


def load_recommendation_history(
    history_path: str | None = None,
    date_filter: str | None = None,
    limit: int = 30,
) -> dict:
    """Load stored snapshots and enrich candidates/orders with current price comparison."""
    history_path = history_path or RECOMMENDATION_HISTORY_PATH
    entries = _read_history_entries(history_path)
    if date_filter:
        df = str(date_filter).strip()
        entries = [e for e in entries if str(e.get("date") or "").strip() == df]

    if limit is not None:
        entries = entries[: max(1, int(limit))]

    fundamentals = _read_json(os.path.join(DB_DIR, "fundamentals.json"), {}) or {}
    price_cache: dict[str, tuple[float | None, str | None]] = {}

    def _current_price(sym: str | None) -> tuple[float | None, str | None]:
        key = str(sym or "").strip().upper()
        if not key:
            return None, None
        if key not in price_cache:
            p_now, p_date, _ = MCP._freshest_price(key, fundamentals=fundamentals)
            price_cache[key] = (_clean_num(p_now), p_date)
        return price_cache[key]

    def _calc_change_pct(price_now: float | None, price_then) -> float | None:
        p_then = _clean_num(price_then)
        if price_now is not None and p_then is not None and price_now > 0 and p_then > 0:
            return round((price_now / p_then - 1.0) * 100.0, 2)
        return None

    enriched_snapshots: list[dict] = []
    for snap in entries:
        snap_copy = dict(snap)

        new_cands = []
        for c in snap.get("candidates") or []:
            c_copy = dict(c)
            p_now, p_now_date = _current_price(c_copy.get("symbol"))
            c_copy["priceNow"] = p_now
            c_copy["priceNowDate"] = p_now_date
            c_copy["priceChangePct"] = _calc_change_pct(p_now, c_copy.get("price"))
            new_cands.append(c_copy)
        snap_copy["candidates"] = new_cands

        new_deps = []
        for dp in snap.get("deployments") or []:
            dp_copy = dict(dp)
            new_orders = []
            for o in dp.get("orders") or []:
                o_copy = dict(o)
                p_now, p_now_date = _current_price(o_copy.get("symbol"))
                o_copy["priceNow"] = p_now
                o_copy["priceNowDate"] = p_now_date
                o_copy["priceChangePct"] = _calc_change_pct(p_now, o_copy.get("refPrice"))
                new_orders.append(o_copy)
            dp_copy["orders"] = new_orders
            new_deps.append(dp_copy)
        snap_copy["deployments"] = new_deps

        enriched_snapshots.append(snap_copy)

    return {"count": len(enriched_snapshots), "snapshots": enriched_snapshots}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--budget", type=float, default=10000.0)
    ap.add_argument("--exclude", default="", help="Comma-separated symbols to exclude")
    ap.add_argument("--limit", type=int, default=15)
    ap.add_argument("--json", action="store_true", help="Print full JSON payload")
    args = ap.parse_args()

    excl = [s.strip() for s in args.exclude.split(",") if s.strip()] if args.exclude else None
    res = build_recommendations(budget=args.budget, exclude=excl, limit=args.limit)
    if args.json:
        print(json.dumps(res, indent=2))
        return

    p = res["portfolio"]
    print(f"asOf={res['asOf']} budget=Rs {res['budget']:,.0f} portfolio=Rs {p['totalValue']:,.0f} "
          f"holdings={p['holdingCount']} health={p['healthScore']} ({p['healthGrade']}) beta={p['beta']}")
    print("\nTop candidates:")
    for c in res["candidates"]:
        d = c["deployment"]
        print(f"  {c['symbol']:<7} [{c['verdict']:<8} / {c['verdictLabel']:<17}] score={c['v4Score']} "
              f"P/E={c['peTtm']} P/B={c['pb']} sh={d['shares']} cash=Rs {d['totalCash']:,.0f} "
              f"div={c['dividend']['status']}({c['dividend']['totalPct']}%) flags={len(c['riskFlags'])}")
    print("\nDeployments:")
    for dp in res["deployments"]:
        print(f"  - {dp['title']}: cash=Rs {dp['totalCashNeeded']:,.0f} buf=Rs {dp['remainingBuffer']:,.0f}")
    print("\nRejected sample:")
    for r in res["rejectedSample"]:
        print(f"  - {r['symbol']} ({r['verdict']}): {r['reason']}")


if __name__ == "__main__":
    main()
