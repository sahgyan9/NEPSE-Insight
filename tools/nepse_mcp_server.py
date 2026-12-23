"""
NEPSE Insight MCP Server (stdio)
================================
Pure-stdlib Model Context Protocol (MCP) stdio server exposing deterministic
NEPSE portfolio, valuation, sector-leader, dividend, and news analytics from
local tools/ modules and db/ files.

What it provides:
    11 MCP tools backed by tools/portfolio_common.py, portfolio_risk.py,
    portfolio_health.py, optimize_portfolio.py, realized_gains.py,
    sip_summary.py, score_sector_leaders.py, live_sector_leaders.py, and db/.

Inputs:  Reads db/ JSON files (and only refreshes db/portfolio_health.json if
         get_portfolio_health is called with refresh=true). Never calls paid APIs
         and never modifies db/portfolio.json or frozen tools/score_sector_leaders.py.
Output:  Newline-delimited JSON-RPC 2.0 responses on stdout; diagnostics on stderr.
Run:     .venv/Scripts/python.exe tools/nepse_mcp_server.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import traceback
from datetime import date, datetime, timedelta

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(TOOLS_DIR)
DB_DIR = os.path.join(ROOT_DIR, "db")

if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import live_sector_leaders as LSL  # noqa: E402
import optimize_portfolio as OP  # noqa: E402
import portfolio_common as pc  # noqa: E402
import portfolio_health as PH  # noqa: E402
import portfolio_risk as PR  # noqa: E402
import realized_gains as RG  # noqa: E402
import score_sector_leaders as SL  # noqa: E402
import sip_summary as SS  # noqa: E402

DEFAULT_ACTIVE_FY = "082-083"
DEFAULT_NEWS_DAYS = 90


def _read_json(path: str, default=None):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _parse_iso_date(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return datetime.strptime(str(text)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_any_date(text: str | None) -> date | None:
    if not text:
        return None
    s = str(text).strip()
    if not s:
        return None
    for fmt, length in (("%Y-%m-%d", 10), ("%d/%m/%Y", 10), ("%Y/%m/%d", 10)):
        try:
            return datetime.strptime(s[:length], fmt).date()
        except ValueError:
            continue
    return None


def _freshest_price(
    symbol: str,
    fundamentals: dict | None = None,
    archive: dict | list | None = None,
) -> tuple[float | None, str | None, str | None]:
    """Return (price, iso_date, source) picking the most recent positive price across
    db/prices/<SYM>.json, db/fundamentals.json, and db/fundamentals_archive/<SYM>.json.
    """
    sym = str(symbol or "").strip().upper()
    if not sym:
        return None, None, None

    # Candidates: (parsed_date, priority, price, iso_date_str, source)
    # Priority on identical date: price_history (3) > fundamentals (2) > fundamentals_archive (1)
    candidates: list[tuple[date, int, float, str | None, str]] = []

    close, close_date = pc.latest_close(sym)
    if isinstance(close, (int, float)) and close > 0:
        d_close = _parse_any_date(close_date)
        candidates.append((
            d_close or date.min,
            3,
            float(close),
            d_close.isoformat() if d_close else (str(close_date) if close_date else None),
            "price_history",
        ))

    if fundamentals is None:
        fundamentals = _read_json(os.path.join(DB_DIR, "fundamentals.json"), {}) or {}
    fund = fundamentals.get(sym) or {}
    if isinstance(fund, dict):
        for key in ("ltp", "last_traded_price", "nav"):
            val = fund.get(key)
            if isinstance(val, (int, float)) and val > 0:
                d_ltd = _parse_any_date(fund.get("lastTradeDate"))
                d_cap = _parse_any_date(fund.get("capturedAt"))
                d_fund = d_ltd or d_cap
                raw_d = fund.get("lastTradeDate") or fund.get("capturedAt")
                candidates.append((
                    d_fund or date.min,
                    2,
                    float(val),
                    d_fund.isoformat() if d_fund else (str(raw_d) if raw_d else None),
                    f"fundamentals.{key}",
                ))
                break

    if archive is None:
        archive = _read_json(os.path.join(DB_DIR, "fundamentals_archive", f"{sym}.json"), {}) or {}
    snapshots = []
    if isinstance(archive, dict):
        if isinstance(archive.get("snapshots"), list):
            snapshots = archive["snapshots"]
        elif archive.get("ltp_at_capture") is not None:
            snapshots = [archive]
    elif isinstance(archive, list):
        snapshots = archive

    for snap in snapshots:
        if not isinstance(snap, dict):
            continue
        val = snap.get("ltp_at_capture")
        if isinstance(val, (int, float)) and val > 0:
            raw_d = snap.get("captured_at")
            d_arch = _parse_any_date(raw_d)
            candidates.append((
                d_arch or date.min,
                1,
                float(val),
                d_arch.isoformat() if d_arch else (str(raw_d) if raw_d else None),
                "fundamentals_archive",
            ))

    if not candidates:
        return None, None, None

    best = max(candidates, key=lambda c: (c[0], c[1]))
    return best[2], best[3], best[4]


def _company_name_aliases(company_name: str | None) -> set[str]:
    if not company_name:
        return set()
    norm = " ".join(str(company_name).lower().split())
    if not norm:
        return set()
    aliases = {norm}
    for suf in (" limited", " ltd.", " ltd"):
        if norm.endswith(suf):
            stem = norm[:-len(suf)].strip()
            if len(stem) >= 8:
                aliases.add(stem)
            if stem.endswith(" nepal") and len(stem[:-6].strip()) >= 12:
                aliases.add(stem[:-6].strip())
    return aliases


def _matching_book_closure_warnings(
    symbol: str,
    company_name: str | None,
    events: list[dict],
    today: date | None = None,
    lookback_days: int = 14,
) -> list[dict]:
    """Return recent or upcoming book_closure events from db/news_events.json matching symbol
    or its company name in multi-company headlines (e.g., SCB tagged under SONA).
    """
    today = today or date.today()
    cutoff = today - timedelta(days=lookback_days)
    sym = symbol.upper()
    aliases = _company_name_aliases(company_name)
    sym_re = re.compile(rf"\b{re.escape(sym)}\b") if len(sym) >= 2 else None
    alias_res = [re.compile(rf"\b{re.escape(a)}\b") for a in aliases]

    matches = []
    for ev in events:
        if ev.get("event_type") != "book_closure":
            continue
        ev_date = _parse_any_date(ev.get("date"))
        fields = ev.get("fields") or {}
        bc_date = _parse_any_date(fields.get("book_close_date") or ev.get("action_date"))
        is_recent = ev_date is not None and ev_date >= cutoff
        is_upcoming = bc_date is not None and bc_date >= today
        if not (is_recent or is_upcoming):
            continue

        ev_sym = str(ev.get("symbol") or "").upper()
        raw_headline = str(ev.get("headline") or "")
        norm_headline = " ".join(raw_headline.lower().split())
        matched = (
            ev_sym == sym
            or (sym_re is not None and bool(sym_re.search(raw_headline)))
            or any(r.search(norm_headline) for r in alias_res)
        )
        if matched:
            matches.append({
                "date": ev.get("date"),
                "taggedSymbol": ev_sym,
                "actionKind": ev.get("action_kind"),
                "actionDate": ev.get("action_date"),
                "bookCloseDateAD": fields.get("book_close_date"),
                "bookCloseDateBS": fields.get("book_close_date_bs"),
                "lastBuyDate": fields.get("last_buy_date"),
                "purpose": fields.get("purpose"),
                "fiscalYear": fields.get("fiscal_year"),
                "headline": raw_headline,
                "link": ev.get("link"),
            })
    matches.sort(key=lambda x: x.get("date") or "", reverse=True)
    return matches


def _run_silent(fn, *args, **kwargs):
    """Capture any stdout from tools/ functions so JSON-RPC stdout stays clean."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        return fn(*args, **kwargs)


def tool_get_portfolio_summary(args: dict) -> dict:
    portfolio = _read_json(os.path.join(DB_DIR, "portfolio.json"), {}) or {}
    fundamentals = _read_json(os.path.join(DB_DIR, "fundamentals.json"), {}) or {}
    holdings = portfolio.get("holdings") or []
    transactions = portfolio.get("transactions") or []

    rows = []
    total_cost = 0.0
    total_value = 0.0
    by_sector: dict[str, dict] = {}

    for h in holdings:
        sym = str(h.get("symbol", "")).upper()
        qty = float(h.get("quantity") or 0)
        avg_cost = float(h.get("avgCost") or 0)
        price, price_date, price_source = _freshest_price(sym, fundamentals=fundamentals)
        if price is None:
            price = avg_cost
            price_source = "cost"
            price_date = None
        sector = pc.resolve_sector(sym, fundamentals)
        cost_val = qty * avg_cost
        mkt_val = qty * price
        pnl = mkt_val - cost_val
        pnl_pct = (pnl / cost_val * 100.0) if cost_val > 0 else None

        total_cost += cost_val
        total_value += mkt_val
        sec_entry = by_sector.setdefault(sector, {"sector": sector, "value": 0.0, "cost": 0.0, "count": 0})
        sec_entry["value"] += mkt_val
        sec_entry["cost"] += cost_val
        sec_entry["count"] += 1

        fund = fundamentals.get(sym) or {}
        rows.append({
            "symbol": sym,
            "name": h.get("name") or fund.get("companyName"),
            "sector": sector,
            "quantity": qty,
            "avgCost": round(avg_cost, 2),
            "currentPrice": round(price, 2),
            "priceSource": price_source,
            "priceDate": price_date,
            "costValue": round(cost_val, 2),
            "marketValue": round(mkt_val, 2),
            "unrealizedPnl": round(pnl, 2),
            "unrealizedPnlPct": round(pnl_pct, 2) if pnl_pct is not None else None,
            "peRatio": fund.get("peRatio"),
            "pbRatio": fund.get("pbRatio"),
            "eps": fund.get("eps"),
        })

    for r in rows:
        r["weightPct"] = round((r["marketValue"] / total_value * 100.0), 2) if total_value > 0 else 0.0
    rows.sort(key=lambda x: x["marketValue"], reverse=True)

    sectors = []
    for s in by_sector.values():
        sectors.append({
            "sector": s["sector"],
            "count": s["count"],
            "cost": round(s["cost"], 2),
            "value": round(s["value"], 2),
            "weightPct": round((s["value"] / total_value * 100.0), 2) if total_value > 0 else 0.0,
        })
    sectors.sort(key=lambda x: x["value"], reverse=True)

    total_pnl = total_value - total_cost
    return {
        "asOf": date.today().isoformat(),
        "holdingCount": len(rows),
        "transactionCount": len(transactions),
        "totalCost": round(total_cost, 2),
        "totalMarketValue": round(total_value, 2),
        "totalUnrealizedPnl": round(total_pnl, 2),
        "totalUnrealizedPnlPct": round(total_pnl / total_cost * 100.0, 2) if total_cost > 0 else None,
        "sectors": sectors,
        "holdings": rows,
    }


def tool_get_portfolio_health(args: dict) -> dict:
    refresh = bool(args.get("refresh", False))
    health_path = os.path.join(DB_DIR, "portfolio_health.json")
    if refresh or not os.path.exists(health_path):
        _run_silent(PH.calculate_health)
    data = _read_json(health_path)
    if not data:
        return {"error": "No portfolio health data available (check db/portfolio.json)."}
    return data


def tool_get_portfolio_risk(args: dict) -> dict:
    portfolio = _read_json(os.path.join(DB_DIR, "portfolio.json"), {}) or {}
    fundamentals = _read_json(os.path.join(DB_DIR, "fundamentals.json"), {}) or {}
    if not portfolio.get("holdings"):
        return {"error": "No holdings found in db/portfolio.json."}
    return _run_silent(PR.analyze, portfolio, fundamentals)


def tool_get_portfolio_optimization(args: dict) -> dict:
    portfolio = _read_json(os.path.join(DB_DIR, "portfolio.json"), {}) or {}
    fundamentals = _read_json(os.path.join(DB_DIR, "fundamentals.json"), {}) or {}
    holdings = portfolio.get("holdings") or []
    if not holdings:
        return {"error": "No holdings found in db/portfolio.json."}
    risk = _run_silent(PR.analyze, portfolio, fundamentals)
    if "error" in risk:
        return risk
    p = risk["portfolio"]
    warnings = _run_silent(OP.valuation_checks, holdings, fundamentals)
    return {
        "totalValue": p["value"],
        "holdingCount": p["holdingCount"],
        "volatilityScore": p["volatility"],
        "riskLevel": risk.get("riskLevel"),
        "marketVolatility": risk["market"]["volatility"],
        "sectorExposure": [
            {"sector": s["sector"], "weight": s["weight"], "riskShare": s["riskShare"]}
            for s in risk["sectors"]
        ],
        "valuationWarnings": warnings,
        "riskFindings": risk.get("findings", []),
    }


def tool_get_realized_gains(args: dict) -> dict:
    return _run_silent(RG.load_summary)


def tool_get_sip_summary(args: dict) -> dict:
    return _run_silent(SS.load_summary)


def tool_get_sector_leaders(args: dict) -> dict:
    top_n = max(1, min(int(args.get("top_n", 3)), 20))
    sector_filter = (args.get("sector") or "").strip().lower()
    symbol_filter = (args.get("symbol") or "").strip().upper()
    include_stale = bool(args.get("include_stale", False))

    recs = _run_silent(SL.load_universe)
    if include_stale:
        kept, stale = recs, {}
    else:
        kept, stale = _run_silent(LSL.split_stale, recs, LSL.MAX_QUARTERS_BEHIND)
    LSL.refresh_valuation(kept)

    results, leaders, excluded = _run_silent(SL.score_universe, kept, top_n)

    if symbol_filter:
        if symbol_filter in stale:
            return {
                "symbol": symbol_filter,
                "status": "STALE_REPORT",
                "latestPeriod": stale[symbol_filter],
                "maxQuartersBehind": LSL.MAX_QUARTERS_BEHIND,
            }
        if symbol_filter in excluded:
            return {
                "symbol": symbol_filter,
                "status": "EXCLUDED",
                "reasons": excluded[symbol_filter],
            }
        item = results.get(symbol_filter)
        if not item:
            return {"symbol": symbol_filter, "status": "NOT_IN_UNIVERSE"}
        return {"symbol": symbol_filter, "status": "ELIGIBLE", "details": item}

    filtered_leaders = {}
    for sec, items in leaders.items():
        if sector_filter and sector_filter not in sec.lower():
            continue
        filtered_leaders[sec] = items

    return {
        "universeCount": len(recs),
        "eligibleCount": len(results),
        "excludedCount": len(excluded),
        "staleReportCount": len(stale),
        "sectors": filtered_leaders,
    }


def _with_news_book_closure(row: dict, symbol: str, company_name: str | None, events: list[dict]) -> dict:
    """Fill a missing book closure date from a dividend notice for the same fiscal year."""
    if _parse_any_date(row.get("bookClosureDateAD")):
        return row
    digits = re.findall(r"\d+", str(row.get("fiscalYear") or ""))
    for w in _matching_book_closure_warnings(symbol, company_name, events, lookback_days=400):
        fy = re.findall(r"\d+", str(w.get("fiscalYear") or ""))
        same_fy = len(fy) == 2 and len(digits) == 2 and fy[0][-3:] == digits[0][-3:]
        if w.get("purpose") == "dividend" and same_fy and _parse_any_date(w.get("bookCloseDateAD")):
            return {**row, "bookClosureDateAD": w["bookCloseDateAD"], "bookClosureDateBS": w.get("bookCloseDateBS") or "",
                    "bookClosureSource": "news"}
    return row


def _enrich_dividend_row(
    row: dict,
    price: float | None,
    price_date: str | None,
    price_source: str | None,
    today: date | None = None,
) -> tuple[dict, bool]:
    """Return (enriched_row, is_open) with yield metrics computed on NEPSE Rs. 100 par value:
    cashYieldPct = (cashPercent / price) * 100, netCashYieldPct = cashYieldPct * 0.95,
    estTotalYieldPct = ((cashPercent + (bonusPercent / 100) * price) / price) * 100.
    """
    today = today or date.today()
    cash_pct = float(row.get("cashPercent") or 0.0)
    bonus_pct = float(row.get("bonusPercent") or 0.0)

    cash_yield = None
    net_cash_yield = None
    est_total_yield = None
    if isinstance(price, (int, float)) and price > 0:
        cash_yield = round((cash_pct / price) * 100.0, 2)
        net_cash_yield = round(cash_yield * 0.95, 2)
        est_total_yield = round(((cash_pct + (bonus_pct / 100.0) * price) / price) * 100.0, 2)

    bc_date = _parse_any_date(row.get("bookClosureDateAD"))
    raw_status = str(row.get("status", "")).strip()
    # A passed book closure means the dividend can no longer be bought, whatever the source's
    # status says: HamroShare leaves 0 or -1 for weeks after the date (API, NMB in Nov 2026).
    is_open = bc_date >= today if bc_date is not None else raw_status.lower() != "closed"

    enriched = dict(row)
    enriched.update({
        "refPrice": round(price, 2) if isinstance(price, (int, float)) and price > 0 else None,
        "priceDate": price_date,
        "priceSource": price_source,
        "cashYieldPct": cash_yield,
        "netCashYieldPct": net_cash_yield,
        "bonusPct": round(bonus_pct, 4),
        "estTotalYieldPct": est_total_yield,
        "isOpen": is_open,
    })
    return enriched, is_open


def _compact_quarter(q: dict) -> dict:
    computed = q.get("computed") or {}
    raw = q.get("raw") or {}
    yoy = q.get("yoy") or {}
    raw_pick = {}
    for k in (
        "Net Profit",
        "Revenue",
        "Total Operating Income",
        "Interest Income",
        "EPS Reported",
        "Book Value Reported",
        "CAR",
        "NPL",
        "Credit To Deposit Ratio",
        "Solvency Ratio",
    ):
        if raw.get(k) is not None:
            raw_pick[k] = raw[k]
    yoy_pick = {
        k: yoy[k]
        for k in ("eps_ttm", "net_profit_ttm", "revenue_ttm", "Net Profit")
        if yoy.get(k) is not None
    }
    return {
        "fy": q.get("fy"),
        "quarter": q.get("quarter"),
        "quarter_label": q.get("quarter_label"),
        "eps_ttm": computed.get("eps_ttm"),
        "bvps": computed.get("bvps"),
        "roe_ttm": computed.get("roe_ttm"),
        "roa_ttm": computed.get("roa_ttm"),
        "net_profit_ttm": computed.get("net_profit_ttm"),
        "revenue_ttm": computed.get("revenue_ttm"),
        "net_margin": computed.get("net_margin"),
        "qoq_profit_momentum": computed.get("qoq_profit_momentum"),
        "raw": raw_pick,
        "yoy": yoy_pick,
    }


def _build_company_profile(
    symbol: str,
    compact: bool,
    fundamentals: dict,
    medians_map: dict,
    eps_insights: dict,
    div_db: dict,
    manual_divs: dict,
    events: list[dict],
    today: date,
) -> dict:
    fund = fundamentals.get(symbol) or {}
    archive = _read_json(os.path.join(DB_DIR, "fundamentals_archive", f"{symbol}.json"), {}) or {}
    quarterly = _read_json(os.path.join(DB_DIR, "quarterly", f"{symbol}.json"), {}) or {}
    price_data = _read_json(os.path.join(DB_DIR, "prices", f"{symbol}.json"), {}) or {}

    sector = pc.resolve_sector(symbol, fundamentals)
    medians = medians_map.get(sector)
    close, close_date = pc.latest_close(symbol)
    eff_price, eff_price_date, eff_price_source = _freshest_price(symbol, fundamentals=fundamentals, archive=archive)

    q_all = quarterly.get("quarters") or quarterly.get("data") or []
    if not isinstance(q_all, list):
        q_all = []

    eps_holding = None
    for h in eps_insights.get("holdings") or []:
        if str(h.get("symbol", "")).upper() == symbol:
            eps_holding = h
            break

    eps_val = fund.get("eps")
    if eps_val is None and q_all:
        eps_val = (q_all[-1].get("computed") or {}).get("eps_ttm")
    if eps_val is None and eps_holding:
        eps_val = eps_holding.get("ttm_eps")

    bvps_val = fund.get("bookValue") if fund.get("bookValue") is not None else fund.get("bvps")
    if bvps_val is None and q_all:
        bvps_val = (q_all[-1].get("computed") or {}).get("bvps")

    pe_recomputed, pb_recomputed = pc.valuation_ratios(eps_val, bvps_val, eff_price)

    manual_for_sym = [
        e for e in (manual_divs.get("entries") or [])
        if str(e.get("symbol", "")).upper() == symbol and not e.get("disabled")
    ]
    raw_divs = (div_db.get(symbol) or {}).get("dividends", [])
    company_name = fund.get("companyName") or fund.get("name") or (div_db.get(symbol) or {}).get("companyName")
    bc_warnings = _matching_book_closure_warnings(symbol, company_name, events, today=today)
    news_limit = 5 if compact else 10
    news_res = tool_get_recent_news({"symbol": symbol, "days": DEFAULT_NEWS_DAYS, "limit": news_limit})

    if compact:
        latest_div = None
        if raw_divs:
            picked = next((d for d in raw_divs if d.get("fiscalYear") == DEFAULT_ACTIVE_FY), raw_divs[0])
            picked = _with_news_book_closure(picked, symbol, company_name, events)
            latest_div, _ = _enrich_dividend_row(picked, eff_price, eff_price_date, eff_price_source, today=today)
        return {
            "symbol": symbol,
            "companyName": company_name,
            "sector": sector,
            "reportedQuarter": fund.get("reportedQuarter") or (q_all[-1].get("quarter_label") if q_all else None),
            "eps": eps_val,
            "bookValue": bvps_val,
            "roe": fund.get("roe"),
            "car": fund.get("car"),
            "npl": fund.get("npl"),
            "effectivePrice": round(eff_price, 2) if eff_price is not None else None,
            "effectivePriceDate": eff_price_date,
            "effectivePriceSource": eff_price_source,
            "peRatio": pe_recomputed,
            "pbRatio": pb_recomputed,
            "sectorMedians": medians,
            "epsInsight": eps_holding,
            "quarterlyCount": len(q_all),
            "recentQuarters": [_compact_quarter(q) for q in q_all[-2:]],
            "latestDividend": latest_div,
            "manualDividends": manual_for_sym,
            "bookClosureWarnings": bc_warnings,
            "recentNews": news_res.get("items", []),
        }

    raw_rows = (price_data.get("raw") or price_data.get("adjusted") or {}).get("rows") or []
    recent_prices = raw_rows[-10:] if isinstance(raw_rows, list) else []

    return {
        "symbol": symbol,
        "companyName": company_name,
        "sector": sector,
        "sectorMedians": medians,
        "latestClose": {"price": close, "date": close_date},
        "effectivePrice": round(eff_price, 2) if eff_price is not None else None,
        "effectivePriceDate": eff_price_date,
        "effectivePriceSource": eff_price_source,
        "peRatio": pe_recomputed,
        "pbRatio": pb_recomputed,
        "recentPriceRows": recent_prices,
        "fundamentals": fund or None,
        "archiveSnapshot": archive or None,
        "quarterlyCount": len(q_all),
        "recentQuarters": q_all[-8:],
        "epsInsight": eps_holding,
        "dividends": raw_divs[:6],
        "manualDividends": manual_for_sym,
        "bookClosureWarnings": bc_warnings,
        "recentNews": news_res.get("items", []),
    }


def tool_get_company_profile(args: dict) -> dict:
    raw_symbols = args.get("symbols")
    single_sym = str(args.get("symbol") or "").strip().upper()

    is_batch = raw_symbols is not None
    if is_batch:
        if not isinstance(raw_symbols, list):
            return {"error": "Parameter 'symbols' must be an array of NEPSE symbols."}
        seen = set()
        sym_list = []
        for s in raw_symbols:
            su = str(s or "").strip().upper()
            if su and su not in seen:
                seen.add(su)
                sym_list.append(su)
        if not sym_list:
            return {"error": "Parameter 'symbols' must contain at least one non-empty symbol."}
        if len(sym_list) > 20:
            return {"error": f"Maximum 20 symbols allowed per batch call (got {len(sym_list)})."}
    elif single_sym:
        sym_list = [single_sym]
    else:
        return {"error": "Parameter 'symbol' or 'symbols' is required."}

    compact_arg = args.get("compact")
    compact = bool(compact_arg) if compact_arg is not None else is_batch

    fundamentals = _read_json(os.path.join(DB_DIR, "fundamentals.json"), {}) or {}
    medians_map = pc.sector_medians(fundamentals)
    eps_insights = _read_json(os.path.join(DB_DIR, "eps_insights.json"), {}) or {}
    div_db = _read_json(os.path.join(DB_DIR, "dividend_data.json"), {}) or {}
    manual_divs = _read_json(os.path.join(DB_DIR, "manual_dividends.json"), {}) or {}
    events_db = _read_json(os.path.join(DB_DIR, "news_events.json"), {}) or {}
    events = events_db.get("events") or []
    today = date.today()

    if not is_batch:
        return _build_company_profile(
            sym_list[0], compact, fundamentals, medians_map, eps_insights, div_db, manual_divs, events, today
        )

    profiles = [
        _build_company_profile(sym, compact, fundamentals, medians_map, eps_insights, div_db, manual_divs, events, today)
        for sym in sym_list
    ]
    return {
        "count": len(profiles),
        "compact": compact,
        "profiles": profiles,
    }


def tool_get_dividends(args: dict) -> dict:
    symbol_filter = (args.get("symbol") or "").strip().upper()
    fy = (args.get("fiscal_year") or DEFAULT_ACTIVE_FY).strip()
    status_filter = str(args.get("status") or "all").strip().lower()
    if status_filter not in ("all", "open", "closed"):
        return {"error": "Parameter 'status' must be one of 'all', 'open', or 'closed'."}
    sort_by = str(args.get("sort_by") or "symbol").strip().lower()
    if sort_by not in ("symbol", "total_percent", "cash_yield", "total_yield", "book_closure"):
        return {"error": "Parameter 'sort_by' must be one of 'symbol', 'total_percent', 'cash_yield', 'total_yield', 'book_closure'."}
    limit = max(1, min(int(args.get("limit", 200)), 500))

    div_db = _read_json(os.path.join(DB_DIR, "dividend_data.json"), {}) or {}
    manual_divs = _read_json(os.path.join(DB_DIR, "manual_dividends.json"), {}) or {}
    portfolio = _read_json(os.path.join(DB_DIR, "portfolio.json"), {}) or {}
    fundamentals = _read_json(os.path.join(DB_DIR, "fundamentals.json"), {}) or {}
    events_db = _read_json(os.path.join(DB_DIR, "news_events.json"), {}) or {}
    events = events_db.get("events") or []
    today = date.today()

    held_symbols = {str(h.get("symbol", "")).upper() for h in portfolio.get("holdings") or []}
    held_only = bool(args.get("held_only", False))

    results = []
    symbols = [symbol_filter] if symbol_filter else sorted(div_db.keys())
    for sym in symbols:
        if held_only and sym not in held_symbols:
            continue
        entry = div_db.get(sym) or {}
        divs = entry.get("dividends") or []
        if fy.lower() != "all":
            divs = [d for d in divs if d.get("fiscalYear") == fy]
        if not divs:
            continue

        price, price_date, price_source = _freshest_price(sym, fundamentals=fundamentals)
        company_name = entry.get("companyName") or (fundamentals.get(sym) or {}).get("companyName")
        enriched_divs = []
        for d in divs:
            d = _with_news_book_closure(d, sym, company_name, events)
            enriched, is_open = _enrich_dividend_row(d, price, price_date, price_source, today=today)
            if status_filter == "open" and not is_open:
                continue
            if status_filter == "closed" and is_open:
                continue
            enriched_divs.append(enriched)

        if not enriched_divs:
            continue

        bc_warnings = _matching_book_closure_warnings(sym, company_name, events, today=today)
        results.append({
            "symbol": sym,
            "companyName": company_name,
            "held": sym in held_symbols,
            "refPrice": round(price, 2) if isinstance(price, (int, float)) and price > 0 else None,
            "priceDate": price_date,
            "priceSource": price_source,
            "bookClosureWarnings": bc_warnings,
            "dividends": enriched_divs,
        })

    def _sort_key(item: dict):
        sym = item["symbol"]
        divs_list = item["dividends"]
        if sort_by == "total_percent":
            best_tot = max((float(d.get("totalPercent") or 0.0) for d in divs_list), default=0.0)
            return (-best_tot, sym)
        if sort_by == "cash_yield":
            vals = [d["cashYieldPct"] for d in divs_list if d.get("cashYieldPct") is not None]
            return (0, -max(vals), sym) if vals else (1, 0.0, sym)
        if sort_by == "total_yield":
            vals = [d["estTotalYieldPct"] for d in divs_list if d.get("estTotalYieldPct") is not None]
            return (0, -max(vals), sym) if vals else (1, 0.0, sym)
        if sort_by == "book_closure":
            dates = [
                d["bookClosureDateAD"]
                for d in divs_list
                if _parse_any_date(d.get("bookClosureDateAD")) is not None
            ]
            if not dates:
                dates = [
                    w["bookCloseDateAD"]
                    for w in item.get("bookClosureWarnings") or []
                    if _parse_any_date(w.get("bookCloseDateAD")) is not None
                ]
            return (0, min(dates), sym) if dates else (1, "9999-99-99", sym)
        return (sym,)

    results.sort(key=_sort_key)

    manual_overrides = []
    for e in manual_divs.get("entries") or []:
        if e.get("disabled"):
            continue
        sym = str(e.get("symbol", "")).upper()
        if symbol_filter and sym != symbol_filter:
            continue
        if held_only and sym not in held_symbols:
            continue
        if fy.lower() != "all" and e.get("fiscalYear") != fy:
            continue
        manual_overrides.append(e)

    sliced = results[:limit]
    return {
        "fiscalYear": fy,
        "status": status_filter,
        "sortBy": sort_by,
        "limit": limit,
        "yieldFormula": "NEPSE Rs. 100 par: cashYieldPct = (cashPercent / refPrice) * 100; netCashYieldPct = cashYieldPct * 0.95; estTotalYieldPct = ((cashPercent + (bonusPercent / 100) * refPrice) / refPrice) * 100",
        "count": len(results),
        "returnedCount": len(sliced),
        "companies": sliced,
        "manualOverrides": manual_overrides,
    }


def tool_simulate_deployment(args: dict) -> dict:
    raw_budget = args.get("budget")
    if raw_budget is None or not isinstance(raw_budget, (int, float)) or float(raw_budget) <= 0:
        return {"error": "Parameter 'budget' must be a positive number."}
    budget = float(raw_budget)

    raw_candidates = args.get("candidates")
    if not isinstance(raw_candidates, list) or not raw_candidates:
        return {"error": "Parameter 'candidates' must be a non-empty array of symbols or {symbol, shares?} objects."}

    fee_rate = float(args.get("fee_rate", 0.004))
    dp_fee = float(args.get("dp_fee", 25.0))
    if fee_rate < 0 or dp_fee < 0:
        return {"error": "Parameters 'fee_rate' and 'dp_fee' must be non-negative."}

    parsed_candidates = []
    for item in raw_candidates:
        if isinstance(item, str):
            sym = item.strip().upper()
            explicit_shares = None
        elif isinstance(item, dict):
            sym = str(item.get("symbol") or "").strip().upper()
            explicit_shares = item.get("shares")
        else:
            return {"error": "Each candidate must be a symbol string or {symbol, shares?} object."}
        if not sym:
            return {"error": "Candidate symbol cannot be empty."}
        if explicit_shares is not None:
            if not isinstance(explicit_shares, (int, float)) or int(explicit_shares) < 0:
                return {"error": f"Invalid shares for {sym}: {explicit_shares}"}
            explicit_shares = int(explicit_shares)
        parsed_candidates.append({"symbol": sym, "explicitShares": explicit_shares})

    portfolio = _read_json(os.path.join(DB_DIR, "portfolio.json"), {}) or {}
    fundamentals = _read_json(os.path.join(DB_DIR, "fundamentals.json"), {}) or {}
    div_db = _read_json(os.path.join(DB_DIR, "dividend_data.json"), {}) or {}
    events_db = _read_json(os.path.join(DB_DIR, "news_events.json"), {}) or {}
    events = events_db.get("events") or []
    today = date.today()

    held_qty_map: dict[str, float] = {}
    held_val_map: dict[str, float] = {}
    held_sector_val: dict[str, float] = {}
    current_portfolio_value = 0.0
    for h in portfolio.get("holdings") or []:
        sym = str(h.get("symbol", "")).upper()
        qty = float(h.get("quantity") or 0)
        avg_cost = float(h.get("avgCost") or 0)
        p, _, _ = _freshest_price(sym, fundamentals=fundamentals)
        if p is None:
            p = avg_cost
        val = qty * p
        sec = pc.resolve_sector(sym, fundamentals)
        held_qty_map[sym] = held_qty_map.get(sym, 0.0) + qty
        held_val_map[sym] = held_val_map.get(sym, 0.0) + val
        held_sector_val[sec] = held_sector_val.get(sec, 0.0) + val
        current_portfolio_value += val

    # Resolve prices for all candidates
    cand_info = []
    explicit_cash_used = 0.0
    unsized_count = 0
    for c in parsed_candidates:
        sym = c["symbol"]
        price, price_date, price_source = _freshest_price(sym, fundamentals=fundamentals)
        sec = pc.resolve_sector(sym, fundamentals)
        if c["explicitShares"] is not None:
            sh = c["explicitShares"]
            if price is not None and sh > 0:
                gross = sh * price
                fees = gross * fee_rate + dp_fee
                explicit_cash_used += gross + fees
        else:
            unsized_count += 1
        cand_info.append({
            "symbol": sym,
            "explicitShares": c["explicitShares"],
            "price": price,
            "priceDate": price_date,
            "priceSource": price_source,
            "sector": sec,
        })

    remaining_for_unsized = max(0.0, budget - explicit_cash_used)
    per_unsized_slice = (remaining_for_unsized / unsized_count) if unsized_count > 0 else 0.0

    # First pass: determine shares, gross, fees for each order
    raw_orders = []
    added_sym_gross: dict[str, float] = {}
    added_sym_shares: dict[str, int] = {}
    added_sector_gross: dict[str, float] = {}
    total_gross = 0.0
    total_fees_dp = 0.0

    for c in cand_info:
        sym = c["symbol"]
        price = c["price"]
        if c["explicitShares"] is not None:
            shares = c["explicitShares"]
        elif price is not None and price > 0 and per_unsized_slice > dp_fee:
            max_sh = int((per_unsized_slice - dp_fee) / (price * (1.0 + fee_rate)))
            shares = (max_sh // 10) * 10
            while shares >= 10 and (shares * price * (1.0 + fee_rate) + dp_fee) > per_unsized_slice:
                shares -= 10
        else:
            shares = 0

        if price is not None and price > 0 and shares > 0:
            gross = shares * price
            fees = gross * fee_rate + dp_fee
        else:
            gross = 0.0
            fees = 0.0
        cash_needed = gross + fees

        total_gross += gross
        total_fees_dp += fees
        added_sym_gross[sym] = added_sym_gross.get(sym, 0.0) + gross
        added_sym_shares[sym] = added_sym_shares.get(sym, 0) + shares
        added_sector_gross[c["sector"]] = added_sector_gross.get(c["sector"], 0.0) + gross

        raw_orders.append({
            "c": c,
            "shares": shares,
            "gross": gross,
            "fees": fees,
            "cash_needed": cash_needed,
        })

    post_buy_portfolio_value = current_portfolio_value + total_gross
    total_cash_needed = total_gross + total_fees_dp
    remaining_buffer = budget - total_cash_needed

    orders = []
    for ro in raw_orders:
        c = ro["c"]
        sym = c["symbol"]
        price = c["price"]
        shares = ro["shares"]
        held_qty = held_qty_map.get(sym, 0.0)
        post_buy_shares = held_qty + added_sym_shares[sym]

        odd_reasons = []
        if shares % 10 != 0:
            odd_reasons.append(f"order shares ({shares}) not a 10-kitta multiple")
        if int(round(post_buy_shares)) % 10 != 0 or abs(post_buy_shares - round(post_buy_shares)) > 1e-6:
            odd_reasons.append(f"post-buy holding ({post_buy_shares:g}) not a 10-kitta multiple")
        odd_lot_warning = "; ".join(odd_reasons) if odd_reasons else None

        post_sym_val = held_val_map.get(sym, 0.0) + added_sym_gross[sym]
        post_sec_val = held_sector_val.get(c["sector"], 0.0) + added_sector_gross[c["sector"]]
        post_weight = round(post_sym_val / post_buy_portfolio_value * 100.0, 2) if post_buy_portfolio_value > 0 else 0.0
        post_sec_weight = round(post_sec_val / post_buy_portfolio_value * 100.0, 2) if post_buy_portfolio_value > 0 else 0.0

        div_entry = div_db.get(sym) or {}
        fy_divs = [d for d in (div_entry.get("dividends") or []) if d.get("fiscalYear") == DEFAULT_ACTIVE_FY]
        fy082_083_div = None
        company_name = (fundamentals.get(sym) or {}).get("companyName") or div_entry.get("companyName")
        if fy_divs:
            row = _with_news_book_closure(fy_divs[0], sym, company_name, events)
            fy082_083_div, _ = _enrich_dividend_row(row, price, c["priceDate"], c["priceSource"], today=today)

        bc_warnings = _matching_book_closure_warnings(sym, company_name, events, today=today)
        bc_warning = None
        if bc_warnings:
            w0 = bc_warnings[0]
            bc_warning = (
                f"{w0.get('date')}: {w0.get('headline')} "
                f"(bookClose={w0.get('bookCloseDateAD') or w0.get('actionDate') or 'TBD'})"
            )
        elif fy082_083_div and fy082_083_div.get("bookClosureDateAD"):
            bc_d = _parse_any_date(fy082_083_div["bookClosureDateAD"])
            if bc_d is not None and 0 <= (bc_d - today).days <= 14:
                bc_warning = f"Upcoming book closure on {fy082_083_div['bookClosureDateAD']} ({fy082_083_div.get('bookClosureDateBS') or ''})"

        orders.append({
            "symbol": sym,
            "companyName": company_name,
            "sector": c["sector"],
            "refPrice": round(price, 2) if price is not None else None,
            "priceDate": c["priceDate"],
            "priceSource": c["priceSource"],
            "shares": shares,
            "grossEquity": round(ro["gross"], 2),
            "estFeesAndDp": round(ro["fees"], 2),
            "totalCashNeeded": round(ro["cash_needed"], 2),
            "oddLotWarning": odd_lot_warning,
            "heldQty": held_qty,
            "postBuyShares": post_buy_shares,
            "postBuyWeightPct": post_weight,
            "postBuySectorWeightPct": post_sec_weight,
            "fy082_083_dividend": fy082_083_div,
            "bookClosureWarning": bc_warning,
        })

    return {
        "asOf": today.isoformat(),
        "budget": round(budget, 2),
        "feeRate": fee_rate,
        "dpFee": dp_fee,
        "grossEquity": round(total_gross, 2),
        "estFeesAndDp": round(total_fees_dp, 2),
        "totalCashNeeded": round(total_cash_needed, 2),
        "remainingBuffer": round(remaining_buffer, 2),
        "overBudget": remaining_buffer < -0.01,
        "currentPortfolioValue": round(current_portfolio_value, 2),
        "postBuyPortfolioValue": round(post_buy_portfolio_value, 2),
        "orders": orders,
    }


def tool_get_recent_news(args: dict) -> dict:
    symbol_filter = (args.get("symbol") or "").strip().upper()
    days = max(1, min(int(args.get("days", DEFAULT_NEWS_DAYS)), DEFAULT_NEWS_DAYS))
    limit = max(1, min(int(args.get("limit", 25)), 100))
    cutoff = date.today() - timedelta(days=days)

    events_db = _read_json(os.path.join(DB_DIR, "news_events.json"), {}) or {}
    news_db = _read_json(os.path.join(DB_DIR, "news.json"), {}) or {}

    items = []
    seen = set()

    for ev in events_db.get("events") or []:
        sym = str(ev.get("symbol") or "").upper()
        if symbol_filter and sym != symbol_filter:
            continue
        d = _parse_iso_date(ev.get("date"))
        if not d or d < cutoff:
            continue
        key = (sym, ev.get("headline"), ev.get("date"))
        seen.add(key)
        items.append({
            "symbol": sym,
            "date": ev.get("date"),
            "eventType": ev.get("event_type"),
            "headline": ev.get("headline"),
            "link": ev.get("link"),
            "source": "news_events",
        })

    for sym, articles in news_db.items():
        sym_u = str(sym).upper()
        if symbol_filter and sym_u != symbol_filter:
            continue
        if not isinstance(articles, list):
            continue
        for art in articles:
            d = _parse_iso_date(art.get("date"))
            if not d or d < cutoff:
                continue
            key = (sym_u, art.get("headline"), art.get("date"))
            if key in seen:
                continue
            seen.add(key)
            items.append({
                "symbol": sym_u,
                "date": art.get("date"),
                "eventType": None,
                "headline": art.get("headline"),
                "link": art.get("link"),
                "source": "news",
            })

    items.sort(key=lambda x: x.get("date") or "", reverse=True)
    return {
        "cutoffDate": cutoff.isoformat(),
        "lookbackDays": days,
        "count": len(items[:limit]),
        "items": items[:limit],
    }


TOOLS = [
    {
        "name": "get_portfolio_summary",
        "description": "Return current NEPSE portfolio holdings, weights, sector breakdown, cost basis, current prices, and unrealized P&L from local db/.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_get_portfolio_summary,
    },
    {
        "name": "get_portfolio_health",
        "description": "Return the 5-pillar NEPSE portfolio health score, warnings, and recommendations (set refresh=true to recompute).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "refresh": {"type": "boolean", "description": "Recompute health score from current db/ before returning."}
            },
            "additionalProperties": False,
        },
        "handler": tool_get_portfolio_health,
    },
    {
        "name": "get_portfolio_risk",
        "description": "Compute annualized volatility, beta vs equal-weight NEPSE index, drawdown, VaR, XIRR, correlation findings, and sector risk-share.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_get_portfolio_risk,
    },
    {
        "name": "get_portfolio_optimization",
        "description": "Run sector-relative P/E valuation warnings (OVERVALUED, UNDERVALUED, LOSS_MAKING) and portfolio risk findings.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_get_portfolio_optimization,
    },
    {
        "name": "get_realized_gains",
        "description": "Compute FIFO realized capital gains/losses and short-term (<365d, 7.5% CGT) vs long-term (5% CGT) breakdown across sold shares.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_get_realized_gains,
    },
    {
        "name": "get_sip_summary",
        "description": "Compute open-ended mutual fund SIP summary (cash paid, demat vs statement units, NAV gain, XIRR).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_get_sip_summary,
    },
    {
        "name": "get_sector_leaders",
        "description": "Rank operating NEPSE companies per sector (QJM/Piotroski + NRB safety gates + Bayesian shrinkage) excluding stale reports.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "top_n": {"type": "integer", "description": "Top N leaders per sector (default 3, max 20)."},
                "sector": {"type": "string", "description": "Optional sector substring filter (e.g. 'Commercial Bank', 'Hydropower')."},
                "symbol": {"type": "string", "description": "Optional single NEPSE symbol to explain score/exclusions."},
                "include_stale": {"type": "boolean", "description": "Include companies with reports >2 quarters old (default false)."},
            },
            "additionalProperties": False,
        },
        "handler": tool_get_sector_leaders,
    },
    {
        "name": "get_company_profile",
        "description": "Get aggregated NEPSE fundamentals, freshest price & recomputed P/E and P/B, sector medians, quarterly reports, TTM EPS insight, dividends, book-closure alerts, and 90-day news for a single symbol or a batch of up to 20 symbols.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Single NEPSE ticker symbol, e.g. NABIL, SAHAS, CBBL."},
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 20,
                    "description": "Batch of up to 20 NEPSE ticker symbols. Defaults compact=true.",
                },
                "compact": {
                    "type": "boolean",
                    "description": "Return compact summary with latest 2 quarters instead of 8 full raw/yoy blobs (defaults false for single symbol, true for symbols batch).",
                },
            },
            "additionalProperties": False,
        },
        "handler": tool_get_company_profile,
    },
    {
        "name": "get_dividends",
        "description": "Query NEPSE dividend history, yields (Rs. 100 par: cashYieldPct = cashPercent/price*100, netCashYieldPct = 0.95*cashYieldPct, estTotalYieldPct = (cashPercent + bonusPercent/100*price)/price*100), book-closure status/warnings, and manual overrides. Defaults to active FY 082-083.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Optional NEPSE symbol filter."},
                "fiscal_year": {"type": "string", "description": "Fiscal year e.g. '082-083' (default), '081-082', or 'all'."},
                "held_only": {"type": "boolean", "description": "Restrict to currently held symbols in db/portfolio.json."},
                "status": {
                    "type": "string",
                    "enum": ["all", "open", "closed"],
                    "description": "Filter by eligibility status: 'all' (default), 'open' (missing/future book closure or status 0/-1), or 'closed'.",
                },
                "sort_by": {
                    "type": "string",
                    "enum": ["symbol", "total_percent", "cash_yield", "total_yield", "book_closure"],
                    "description": "Sort order (default 'symbol').",
                },
                "limit": {"type": "integer", "description": "Max companies returned (default 200, max 500)."},
            },
            "additionalProperties": False,
        },
        "handler": tool_get_dividends,
    },
    {
        "name": "get_recent_news",
        "description": "Return structured NEPSE corporate events and news within a max 90-day lookback cutoff.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Optional NEPSE ticker symbol filter."},
                "days": {"type": "integer", "description": "Lookback days (1 to 90, default 90)."},
                "limit": {"type": "integer", "description": "Max items returned (1 to 100, default 25)."},
            },
            "additionalProperties": False,
        },
        "handler": tool_get_recent_news,
    },
    {
        "name": "simulate_deployment",
        "description": "Simulate deploying a NPR cash budget across candidate NEPSE stocks with 10-kitta sizing, brokerage+SEBON fees, DP fee, post-buy portfolio/sector weights, FY 082-083 dividend, and book-closure warnings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "budget": {"type": "number", "description": "Total NPR cash budget to deploy (> 0)."},
                "candidates": {
                    "type": "array",
                    "items": {
                        "oneOf": [
                            {"type": "string"},
                            {
                                "type": "object",
                                "properties": {
                                    "symbol": {"type": "string"},
                                    "shares": {"type": "integer"},
                                },
                                "required": ["symbol"],
                                "additionalProperties": False,
                            },
                        ]
                    },
                    "description": "List of ticker strings or {symbol, shares?} objects. Omitting shares sizes the largest 10-kitta multiple fitting equal budget split.",
                },
                "fee_rate": {"type": "number", "description": "Brokerage + SEBON fee rate (default 0.004)."},
                "dp_fee": {"type": "number", "description": "DP fee per order in NPR (default 25.0)."},
            },
            "required": ["budget", "candidates"],
            "additionalProperties": False,
        },
        "handler": tool_simulate_deployment,
    },
]

TOOL_HANDLERS = {t["name"]: t["handler"] for t in TOOLS}


def handle_request(msg: dict) -> dict | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized" or req_id is None:
        return None

    if method == "initialize":
        proto = params.get("protocolVersion") or "2024-11-05"
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "nepse-insight", "version": "1.0.0"},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": t["name"],
                        "description": t["description"],
                        "inputSchema": t["inputSchema"],
                    }
                    for t in TOOLS
                ]
            },
        }

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        handler = TOOL_HANDLERS.get(name)
        if not handler:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {name}"},
            }
        try:
            payload = handler(arguments)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False, default=str)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main():
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue

        resp = handle_request(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False, default=str) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
