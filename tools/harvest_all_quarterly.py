"""
tools/harvest_all_quarterly.py
==============================
Harvests deep quarterly financial statements, balance sheets, and ratios for
every listed company on NEPSE.

Architecture:
1. Primary Source: HamroShare Next.js RSC (https://hamroshare.com.np/company/<SYM>)
   - Yields up to 18–27 quarters of full balance sheet + safety metrics in clean JSON
   - CAR, NPL, Cost of Funds, CD Ratio, Borrowings, Equity, Deposits, Loans, ROE, EPS
2. Fallback Source: NepseAlpha Direct (curl_cffi TLS impersonation)
   - Triggered automatically if a symbol lacks historical tables on HamroShare (e.g. CLI, RNLI)
3. Non-Destructive Storage:
   - db/quarterly/<SYM>.json: Appends new quarters, deep-merges existing quarters
   - db/fundamentals_archive/<SYM>.json: Appends dated quarterly snapshots
   - db/fundamentals.json: Merges snapshot fundamentals without overwriting unrelated fields
4. Auto-Recalculates Sector Leaders:
   - Updates db/quarterly_top_performers.json via tools/score_sector_leaders.py

Usage:
    python tools/harvest_all_quarterly.py --all
    python tools/harvest_all_quarterly.py --symbols NABIL SAHAS CBBL HDL
    python tools/harvest_all_quarterly.py --limit 10
    python tools/harvest_all_quarterly.py --resume
"""

import argparse
import glob
import json
import math
import os
import re
import sys
import time
import traceback
from datetime import datetime

import httpx

# Add project root and tools to sys.path
TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(TOOLS_DIR)
sys.path.insert(0, TOOLS_DIR)
sys.path.insert(0, ROOT_DIR)

import portfolio_common
import quarterly_db
from quarterly_db import normalize_sector, upsert_quarters, load_symbol_data
import fix_quarterly_percents
import compute_derived_metrics

# Optional NepseAlpha fallback scraper
try:
    from scrape_nepsealpha_direct import (
        make_client as make_na_client,
        fetch_props,
        fetch_financials_html,
        parse_financials_table
    )
    HAVE_NEPSEALPHA = True
except ImportError:
    HAVE_NEPSEALPHA = False

# Optional ShareSansar NFRS quarterly enrichment
try:
    import enrich_sharesansar_quarterly
    HAVE_SHARESANSAR = True
except ImportError:
    HAVE_SHARESANSAR = False

DB_DIR = os.path.join(ROOT_DIR, "db")
ARCHIVE_DIR = os.path.join(DB_DIR, "fundamentals_archive")
FUNDAMENTALS_PATH = os.path.join(DB_DIR, "fundamentals.json")
STATUS_PATH = os.path.join(DB_DIR, "quarterly_sync_status.json")

HAMRO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "RSC": "1"
}

SKIP_SECTORS = {
    "mutual fund", "mutual funds", "debt", "bond", "debenture",
    "debentures", "preference shares"
}

def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


# Whole words that mark a ratio, percentage or per-share figure.
_RATIO_WORDS = {"ratio", "rate", "npl", "car", "spread", "eps", "roe", "roa", "yield", "margin", "pe", "pb", "pvb"}
_RATIO_PHRASES = ("cost of funds", "book value", "per share")


def is_ratio_or_per_share(key: str) -> bool:
    """Identify per-share metrics, percentages, and regulatory ratios that should not be scaled by 1,000.

    Matches whole words. The earlier substring test also matched "pe" in "Operating" and
    "Expenses" and "ratio" in "Operation", so those amounts were stored in thousands
    (repaired by tools/fix_quarterly_units.py, 2026-11-15).
    """
    k = key.lower()
    if "%" in k or any(phrase in k for phrase in _RATIO_PHRASES):
        return True
    return any(word in _RATIO_WORDS for word in re.findall(r"[a-z]+", k))


def lookup_company_meta(symbol: str) -> dict:
    """Find company name and sector from local databases."""
    symbol = symbol.upper()
    name = symbol
    sector = "Others"

    # Check company_symbol_map
    map_path = os.path.join(DB_DIR, "company_symbol_map.json")
    if os.path.exists(map_path):
        try:
            with open(map_path, "r", encoding="utf-8") as f:
                smap = json.load(f)
                for sec_key, items in smap.items():
                    if sec_key.startswith("_") or not isinstance(items, dict):
                        continue
                    for comp_name, sym in items.items():
                        if sym.upper() == symbol:
                            name = comp_name.title()
                            sector = normalize_sector(sec_key)
                            return {"symbol": symbol, "name": name, "sector": sector}
        except Exception:
            pass

    # Check fundamentals.json
    if os.path.exists(FUNDAMENTALS_PATH):
        try:
            with open(FUNDAMENTALS_PATH, "r", encoding="utf-8") as f:
                f_db = json.load(f)
                if symbol in f_db:
                    info = f_db[symbol]
                    name = info.get("companyName") or info.get("name") or name
                    sector = normalize_sector(info.get("sector"))
                    return {"symbol": symbol, "name": name, "sector": sector}
        except Exception:
            pass

    return {"symbol": symbol, "name": name, "sector": sector}


def load_sync_status() -> dict:
    if os.path.exists(STATUS_PATH):
        try:
            with open(STATUS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "status": "idle",
        "last_sync": None,
        "total": 0,
        "synced": 0,
        "current_symbol": None,
        "errors": []
    }


def save_sync_status(status_dict: dict):
    try:
        os.makedirs(DB_DIR, exist_ok=True)
        with open(STATUS_PATH, "w", encoding="utf-8") as f:
            json.dump(status_dict, f, indent=2)
    except Exception as e:
        print(f"[sync_status] Failed to write status: {e}")


def get_market_universe(client: httpx.Client) -> list:
    """Fetch complete list of tradeable operating companies from HamroShare live-market."""
    print("[universe] Fetching live market universe from HamroShare...")
    stocks = {}
    try:
        r = client.get("https://hamroshare.com.np/nepse/live-market", headers=HAMRO_HEADERS, timeout=12.0)
        if r.status_code == 200:
            text = r.text
            # Match standard array rows or securityId object rows
            row_matches = re.findall(r'\{"securityId":"\d+","securityName":"[^"]+","symbol":"[A-Z0-9]+"[^}]*\}', text)
            for rm in row_matches:
                try:
                    item = json.loads(rm)
                    sym = (item.get("symbol") or "").upper()
                    sec_name = item.get("securityName")
                    sec = normalize_sector(item.get("sector"), name=sec_name)
                    if sym and sec not in ("Mutual Fund", "Debt"):
                        stocks[sym] = {
                            "symbol": sym,
                            "name": sec_name or sym,
                            "sector": sec,
                            "ltp": _num(item.get("lastTradedPrice") or item.get("ltp") or item.get("closePrice")),
                            "change_pct": _num(item.get("percentageChange") or item.get("changePct")),
                            "high52": _num(item.get("fiftyTwoWeekHigh") or item.get("highPrice")),
                            "low52": _num(item.get("fiftyTwoWeekLow") or item.get("lowPrice")),
                            "volume": _num(item.get("totalTradeQuantity") or item.get("volume")),
                            "turnover": _num(item.get("totalTradeValue") or item.get("totalTurnover") or item.get("turnover")),
                        }
                except Exception:
                    pass

            matches = re.findall(r'\[\{"symbol":"[A-Z0-9]+"[^\]]*\}\]', text)
            for m in matches:
                try:
                    arr = json.loads(m)
                    for item in arr:
                        sym = (item.get("symbol") or "").upper()
                        sec_name = item.get("name") or item.get("companyName")
                        sec = normalize_sector(item.get("sector"), name=sec_name)
                        if sym and sec not in ("Mutual Fund", "Debt"):
                            stocks[sym] = {
                                "symbol": sym,
                                "name": sec_name or sym,
                                "sector": sec,
                                "ltp": _num(item.get("lastTradedPrice") or item.get("ltp") or item.get("closePrice")),
                                "change_pct": _num(item.get("percentageChange") or item.get("changePct")),
                                "high52": _num(item.get("fiftyTwoWeekHigh")),
                                "low52": _num(item.get("fiftyTwoWeekLow")),
                                "volume": _num(item.get("totalTradeQuantity") or item.get("volume")),
                                "turnover": _num(item.get("totalTurnover") or item.get("turnover")),
                            }
                except Exception:
                    pass
    except Exception as e:
        print(f"[universe] HamroShare live-market fetch error: {e}")

    # Merge with symbols from db/company_symbol_map.json
    map_path = os.path.join(DB_DIR, "company_symbol_map.json")
    if os.path.exists(map_path):
        try:
            with open(map_path, "r", encoding="utf-8") as f:
                smap = json.load(f)
                for sec_key, items in smap.items():
                    if sec_key.startswith("_"):
                        continue
                    if isinstance(items, dict):
                        for name, sym in items.items():
                            sym = sym.upper()
                            if sym and sym not in stocks:
                                stocks[sym] = {
                                    "symbol": sym,
                                    "name": name.title(),
                                    "sector": normalize_sector(sec_key),
                                }
        except Exception as e:
            print(f"[universe] company_symbol_map parse error: {e}")

    # Merge with existing fundamentals.json symbols
    if os.path.exists(FUNDAMENTALS_PATH):
        try:
            with open(FUNDAMENTALS_PATH, "r", encoding="utf-8") as f:
                f_db = json.load(f)
                for sym, info in f_db.items():
                    sym = sym.upper()
                    sec = info.get("sector")
                    if normalize_sector(sec) in ("Mutual Fund", "Debt"):
                        continue
                    if sym not in stocks:
                        stocks[sym] = {
                            "symbol": sym,
                            "name": info.get("companyName") or info.get("name") or sym,
                            "sector": normalize_sector(sec),
                            "ltp": _num(info.get("ltp")),
                            "high52": _num(info.get("high52")),
                            "low52": _num(info.get("low52")),
                        }
        except Exception:
            pass

    symbols_list = sorted(stocks.values(), key=lambda x: x["symbol"])
    print(f"[universe] Found {len(symbols_list)} listed operating companies.")
    return symbols_list


def parse_hamroshare_response(symbol: str, text: str) -> tuple:
    """Parse HamroShare company page RSC stream into structured quarters + snapshot."""
    matches = re.findall(r'\[\{[^{}]*"fyq"[^\]]*\}\]', text)
    if not matches:
        return [], {}

    try:
        raw_quarters = json.loads(matches[0])
    except Exception:
        return [], {}

    # Extract report snapshot metadata
    report_match = re.search(r'"report":(\{.*?"bonus":\{.*?\}\})', text)
    report_data = json.loads(report_match.group(1)) if report_match else {}

    # Extract sector and company name if present in text
    sec_match = re.search(r'"sector":\s*"([^"]+)"', text)
    extracted_sec = normalize_sector(sec_match.group(1)) if sec_match else None

    name_match = re.search(r'"companyName":\s*"([^"]+)"', text)
    extracted_name = name_match.group(1) if name_match else None

    # Extract general stock header metadata (peers, sector, high/low, lastPrice)
    peers_match = re.search(r'\{"symbol":"' + symbol + r'".*?"turnover":([0-9.]+)\}', text)
    stock_meta = {}
    if peers_match:
        try:
            stock_meta = json.loads(peers_match.group(0))
        except Exception:
            pass

    quarters = []
    for row in raw_quarters:
        fyq = row.get("fyq")
        if not fyq:
            continue
        m = re.match(r'(\d{3})-(\d{3})Q(\d)', fyq)
        if not m:
            continue
        fy = f"20{m.group(1)[1:]}-{m.group(2)[1:]}"
        short_fy = f"{m.group(1)[1:]}-{m.group(2)[1:]}"
        q = int(m.group(3))

        raw_dict = {}
        ordered_keys = []
        for k, v in row.items():
            if k == "fyq" or v is None:
                continue
            ordered_keys.append(k)
            num_v = _num(v)
            if num_v is not None:
                if is_ratio_or_per_share(k):
                    raw_dict[k] = round(num_v, 2)
                elif k == "Number of Shares":
                    raw_dict[k] = num_v
                else:
                    # HamroShare numbers are in thousands (000'), convert to raw Rs
                    raw_dict[k] = round(num_v * 1000.0, 2)

        eps = raw_dict.get("EPS Reported") or raw_dict.get("EPS(Rs.)") or raw_dict.get("EPS")
        bvps = raw_dict.get("Book Value Reported") or raw_dict.get("Book Value(Rs.)") or raw_dict.get("Book Value")
        roe = raw_dict.get("ROE Reported") or raw_dict.get("ROE") or raw_dict.get("ROE %")
        roa = raw_dict.get("ROA Reported") or raw_dict.get("ROA") or raw_dict.get("ROA %")
        net_profit = raw_dict.get("Net Profit")
        revenue = (raw_dict.get("Revenue") or
                   raw_dict.get("Revenue from Operations") or
                   raw_dict.get("Revenue from Operation") or
                   raw_dict.get("Revenue from Contract with Customers") or
                   raw_dict.get("Interest Income") or
                   raw_dict.get("Total Operating Income") or
                   raw_dict.get("Net Premium") or
                   raw_dict.get("Gross Premium"))

        computed = {
            "eps_ttm": eps,
            "bvps": bvps,
            "roe_ttm": roe,
            "roa_ttm": roa,
            "net_profit_till_qtr": net_profit,
            "revenue_till_qtr": revenue,
            "net_profit_ttm": net_profit,
            "revenue_ttm": revenue,
        }
        if eps and bvps and eps > 0 and bvps > 0:
            computed["graham_number"] = round(math.sqrt(22.5 * eps * bvps), 2)

        quarters.append({
            "symbol": symbol.upper(),
            "fy": fy,
            "quarter": q,
            "quarter_label": f"Q{q} {short_fy}",
            "parsed_at": datetime.now().isoformat(),
            "raw": raw_dict,
            "raw_keys_order": ordered_keys,
            "computed": computed,
            "yoy": {}
        })

    # Sort quarters chronologically oldest -> newest to compute accurate YoY growth
    quarters.sort(key=quarterly_db._sort_key)

    # Compute YoY growth across the quarters: compare quarter i with quarter i-4
    for i in range(len(quarters)):
        curr_raw = quarters[i]["raw"]
        curr_comp = quarters[i]["computed"]
        yoy = {}
        if i >= 4:
            prev_raw = quarters[i - 4]["raw"]
            prev_comp = quarters[i - 4]["computed"]

            for k in ("eps_ttm", "bvps", "net_profit_ttm", "revenue_ttm"):
                v_curr = curr_comp.get(k)
                v_prev = prev_comp.get(k)
                if v_curr is not None and v_prev is not None and v_prev != 0:
                    yoy[k] = round(((v_curr - v_prev) / abs(v_prev)) * 100.0, 2)

            for k, v_curr in curr_raw.items():
                if k in prev_raw:
                    v_prev = prev_raw[k]
                    if v_curr is not None and v_prev is not None and v_prev != 0:
                        yoy[k] = round(((v_curr - v_prev) / abs(v_prev)) * 100.0, 2)

        quarters[i]["yoy"] = yoy

    # Build snapshot dict
    snapshot = {}
    if quarters:
        latest = quarters[-1]
        c = latest["computed"]
        r = latest["raw"]
        ltp = _num(stock_meta.get("lastPrice"))
        eps_v = c.get("eps_ttm")
        bvps_v = c.get("bvps")
        pe_v = _num(report_data.get("peRatio")) or (round(ltp / eps_v, 2) if (ltp and eps_v and eps_v > 0) else None)
        pb_v = _num(report_data.get("pvb")) or (round(ltp / bvps_v, 2) if (ltp and bvps_v and bvps_v > 0) else None)

        snapshot = {
            "reported_quarter": f"{latest['fy']}-Q{latest['quarter']}",
            "fiscal_year": latest["fy"],
            "quarter": latest["quarter"],
            "ltp_at_capture": ltp,
            "pe_ratio": pe_v,
            "pb_ratio": pb_v,
            "eps_ttm": eps_v,
            "book_value": bvps_v,
            "roe": c.get("roe_ttm"),
            "roa": c.get("roa_ttm"),
            "graham_number": c.get("graham_number"),
            "net_profit_ttm": c.get("net_profit_ttm"),
            "revenue_ttm": c.get("revenue_ttm"),
            "shares_outstanding": r.get("Number of Shares"),
            "week52_high": _num(stock_meta.get("fiftyTwoWeekHigh")),
            "week52_low": _num(stock_meta.get("fiftyTwoWeekLow")),
            "trade_turnover": _num(stock_meta.get("turnover")),
            "captured_at": datetime.now().strftime("%Y-%m-%d"),
            "sector": extracted_sec,
            "name": extracted_name,
        }

    return quarters, snapshot


def _parse_nepsealpha_fy(fy: str) -> tuple[str, str]:
    """Convert '082-083' -> ('2082-83', '82-83')."""
    fy_parts = (fy or "").split("-")
    if len(fy_parts) == 2 and len(fy_parts[0]) >= 2 and len(fy_parts[1]) >= 2:
        full_fy = f"20{fy_parts[0][-2:]}-{fy_parts[1][-2:]}"
        short_fy = f"{fy_parts[0][-2:]}-{fy_parts[1][-2:]}"
        return full_fy, short_fy
    return fy, fy


def _pct_from_nepsealpha(val):
    """NepseAlpha stores percentages as decimals (0.2338 -> 23.38) with 0.0 as N/A sentinel."""
    v = _num(val)
    if v is None or v == 0:
        return None
    return round(v * 100.0, 2)


def parse_nepsealpha_props(symbol: str, props: dict, fin_data: dict | None = None,
                           ordered_keys: list | None = None, bs_yoy: dict | None = None) -> tuple:
    """Extract all 8 quarters of TTM ratios, PE/PB/PS, YoY growths, and snapshot from NepseAlpha props."""
    growths = props.get("quartesGrowths") or []
    pepbps = props.get("otherQuartGrowths") or []
    master = props.get("masterData") or {}
    funda = props.get("funda_table") or {}
    stock_info = props.get("stock_info") or {}
    latest_price = props.get("latestPrice") or {}
    shares = _num(master.get("shares_outstnading"))

    fin_data = fin_data or {}
    ordered_keys = ordered_keys or []
    bs_yoy = bs_yoy or {}

    by_quarter = {}
    date_to_quarter = {}
    for item in growths:
        fy_raw = item.get("fiscal_year")
        q = item.get("quarter")
        if not fy_raw or not q:
            continue
        full_fy, _ = _parse_nepsealpha_fy(fy_raw)
        k = f"{full_fy}-Q{int(q)}"
        by_quarter.setdefault(k, {})[item.get("particulars")] = item.get("value")
        if item.get("financial_date"):
            date_to_quarter[item["financial_date"]] = k

    # Ensure quarters present only in financials-menu are also represented
    for k in fin_data:
        by_quarter.setdefault(k, {})

    ratios_by_quarter = {}
    for row in pepbps:
        k = date_to_quarter.get(row.get("date"))
        if k:
            ratios_by_quarter[k] = row

    quarters = []
    for fq_k, g_dict in by_quarter.items():
        parts = fq_k.rsplit("-Q", 1)
        fy = parts[0]
        q = int(parts[1])
        short_fy = fy[2:] if fy.startswith("20") else fy

        raw = fin_data.get(fq_k, {})
        rq = ratios_by_quarter.get(fq_k) or {}

        bvps_total = _num(g_dict.get("bvps"))
        bvps_val = round(bvps_total / shares, 2) if (bvps_total is not None and shares) else _num(raw.get("Book Value Reported"))

        eps_val = _num(g_dict.get("eps_ttm"))
        if eps_val is not None:
            eps_val = round(eps_val, 2)
        else:
            eps_val = _num(raw.get("EPS Reported"))

        roe_val = _pct_from_nepsealpha(g_dict.get("roe_ttm"))
        if roe_val is None:
            roe_val = _num(raw.get("ROE Reported"))

        roa_val = _pct_from_nepsealpha(g_dict.get("roa_ttm"))
        if roa_val is None:
            roa_val = _num(raw.get("ROA Reported"))

        computed = {
            "pe_ratio": round(_num(rq.get("pe_ratio")), 2) if _num(rq.get("pe_ratio")) is not None else None,
            "pb_ratio": round(_num(rq.get("pb_ratio")), 2) if _num(rq.get("pb_ratio")) is not None else None,
            "ps_ratio": round(_num(rq.get("ps")), 2) if _num(rq.get("ps")) is not None else None,
            "roe_ttm": roe_val,
            "roa_ttm": roa_val,
            "net_margin": _pct_from_nepsealpha(g_dict.get("net_margin_ttm")),
            "asset_turnover": _pct_from_nepsealpha(g_dict.get("asset_turnover_ttm")),
            "eps_ttm": eps_val,
            "bvps": bvps_val,
            "net_profit_till_qtr": _num(g_dict.get("net_profit_till_qtr")),
            "revenue_till_qtr": _num(g_dict.get("revenue_till_qtr")),
            "net_profit_ttm": _num(g_dict.get("net_profit_ttm")),
            "revenue_ttm": _num(g_dict.get("revenue_ttm")),
        }
        if computed["eps_ttm"] and computed["bvps"] and computed["eps_ttm"] > 0 and computed["bvps"] > 0:
            computed["graham_number"] = round(math.sqrt(22.5 * computed["eps_ttm"] * computed["bvps"]), 2)

        yoy = dict(bs_yoy)
        for na_key, out_key in (
            ("eps_yoy_growth", "eps_ttm"),
            ("bvps_yoy_growth", "bvps"),
            ("netprofitqtrly_yoy_growth", "net_profit_till_qtr"),
            ("revenuetillqtr_yoy_growth", "revenue_till_qtr"),
            ("netprofitttmqtrl_yoy_growth", "net_profit_ttm"),
            ("revenuettm_yoy_growth", "revenue_ttm"),
        ):
            yv = _pct_from_nepsealpha(g_dict.get(na_key))
            if yv is not None:
                yoy[out_key] = yv

        quarters.append({
            "symbol": symbol.upper(),
            "fy": fy,
            "quarter": q,
            "quarter_label": f"Q{q} {short_fy}",
            "parsed_at": datetime.now().isoformat(),
            "raw": raw,
            "raw_keys_order": ordered_keys,
            "computed": {k: v for k, v in computed.items() if v is not None},
            "yoy": yoy,
        })

    quarters.sort(key=quarterly_db._sort_key)

    snapshot = {}
    if quarters:
        latest = quarters[-1]
        c = latest["computed"]
        ltp = _num(funda.get("ltp")) or _num(latest_price.get("close")) or _num(latest_price.get("ltp"))
        snapshot = {
            "reported_quarter": f"{latest['fy']}-Q{latest['quarter']}",
            "fiscal_year": latest["fy"],
            "quarter": latest["quarter"],
            "ltp_at_capture": ltp,
            "pe_ratio": c.get("pe_ratio") or _num(funda.get("pe_ratio")),
            "pb_ratio": c.get("pb_ratio") or _num(funda.get("pb_ratio")),
            "eps_ttm": c.get("eps_ttm"),
            "book_value": c.get("bvps"),
            "roe": c.get("roe_ttm"),
            "roa": c.get("roa_ttm"),
            "net_margin_ttm": c.get("net_margin"),
            "graham_number": c.get("graham_number"),
            "net_profit_ttm": c.get("net_profit_ttm"),
            "revenue_ttm": c.get("revenue_ttm"),
            "shares_outstanding": shares,
            "week52_high": _num(master.get("_52_weeks_hi")),
            "week52_low": _num(master.get("_52_weeks_lo")),
            "captured_at": datetime.now().strftime("%Y-%m-%d"),
            "sector": normalize_sector(stock_info.get("formatted_sector") or stock_info.get("sector")),
            "name": stock_info.get("full_name"),
        }

    return quarters, snapshot


def _parse_nepsealpha_financials_table(parsed_table) -> tuple[dict, list, dict]:
    """Parse NepseAlpha /ajax/financials-menu table into (fin_data, ordered_keys, bs_yoy)."""
    fin_data = {}
    ordered_keys = []
    bs_yoy = {}
    if not parsed_table:
        return fin_data, ordered_keys, bs_yoy

    hdr, rows = parsed_table
    col_to_key = {}
    for i, h in enumerate(hdr):
        m = re.match(r'.*?(\d{3})-(\d{3})Q(\d).*?', h)
        if m:
            fy = f"20{m.group(1)[1:]}-{m.group(2)[1:]}"
            q = int(m.group(3))
            col_to_key[i] = f"{fy}-Q{q}"

    yoy_col = next((i for i, h in enumerate(hdr) if "yoy" in h.lower()), -1)
    for r in rows:
        if not r or not r[0]:
            continue
        label = r[0]
        if label not in ordered_keys:
            ordered_keys.append(label)
        if yoy_col != -1 and yoy_col < len(r):
            y_val = _num(r[yoy_col].replace("%", "").replace(",", ""))
            if y_val is not None:
                bs_yoy[label] = y_val
        for i, cell in enumerate(r):
            if i in col_to_key:
                fq_k = col_to_key[i]
                fin_data.setdefault(fq_k, {})
                val = _num(cell.replace("%", "").replace(",", ""))
                if val is not None:
                    lower = label.lower()
                    if "%" in cell or "shares" in lower or is_ratio_or_per_share(label):
                        fin_data[fq_k][label] = val
                    else:
                        fin_data[fq_k][label] = val * 1000.0
    return fin_data, ordered_keys, bs_yoy


def fetch_nepsealpha_data(symbol: str, na_client=None, include_financials: bool = False) -> tuple:
    """Fetch NepseAlpha TTM ratios (and optionally financials-menu raw table)."""
    if not HAVE_NEPSEALPHA:
        return [], {}

    own_client = na_client is None
    client = na_client or make_na_client()
    try:
        props = fetch_props(client, symbol)
        fin_data, ordered_keys, bs_yoy = {}, [], {}
        if include_financials:
            html = fetch_financials_html(client, symbol)
            parsed_table = parse_financials_table(html)
            fin_data, ordered_keys, bs_yoy = _parse_nepsealpha_financials_table(parsed_table)
        return parse_nepsealpha_props(symbol, props, fin_data=fin_data, ordered_keys=ordered_keys, bs_yoy=bs_yoy)
    except Exception as e:
        print(f"  [{symbol}] NepseAlpha fetch error: {e}")
        return [], {}
    finally:
        if own_client:
            client.close()


def fallback_nepsealpha_fetch(symbol: str, na_client=None) -> tuple:
    """Fallback fetch via NepseAlpha direct client if HamroShare lacks historical tables."""
    print(f"  [{symbol}] Falling back to NepseAlpha direct fetch...")
    return fetch_nepsealpha_data(symbol, na_client=na_client, include_financials=True)


def upsert_archive_snapshot(symbol: str, company_name: str, sector: str, snapshot: dict):
    """Update or append to db/fundamentals_archive/<SYM>.json."""
    if not snapshot or not snapshot.get("reported_quarter"):
        return
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    path = os.path.join(ARCHIVE_DIR, f"{symbol.upper()}.json")
    doc = {"symbol": symbol.upper(), "full_name": company_name, "sector": sector, "snapshots": []}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                doc = json.load(f)
        except Exception:
            pass

    doc["symbol"] = symbol.upper()
    if company_name:
        doc["full_name"] = company_name
    if sector:
        doc["sector"] = sector

    snaps = doc.setdefault("snapshots", [])
    existing = next((s for s in snaps if s.get("reported_quarter") == snapshot.get("reported_quarter")), None)
    if existing:
        existing.update(snapshot)
    else:
        snaps.append(snapshot)

    snaps.sort(key=lambda s: (s.get("fiscal_year", ""), s.get("quarter", 0)))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)


def merge_fundamentals_json(symbol: str, meta: dict, snapshot: dict):
    """Non-destructively merge newly harvested fields into db/fundamentals.json."""
    os.makedirs(DB_DIR, exist_ok=True)
    data = {}
    if os.path.exists(FUNDAMENTALS_PATH):
        try:
            with open(FUNDAMENTALS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            pass

    record = data.setdefault(symbol.upper(), {})
    if meta.get("name"):
        record["companyName"] = meta["name"]
    if meta.get("sector"):
        record["sector"] = meta["sector"]

    for k_snap, k_fund in [
        ("ltp_at_capture", "ltp"),
        ("pe_ratio", "peRatio"),
        ("pb_ratio", "pbRatio"),
        ("eps_ttm", "eps"),
        ("book_value", "bookValue"),
        ("roe", "roe"),
        ("roa", "roa"),
        ("shares_outstanding", "sharesOutstanding"),
        ("week52_high", "high52"),
        ("week52_low", "low52"),
        ("trade_turnover", "tradeTurnover"),
        ("captured_at", "capturedAt"),
    ]:
        v = snapshot.get(k_snap)
        if v is not None:
            record[k_fund] = v

    # The snapshot's P/E is the source site's own figure; derive it from the EPS just
    # stored so the two cannot disagree. The archive snapshot keeps the source value.
    portfolio_common.recompute_ratios(symbol, record)

    with open(FUNDAMENTALS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def harvest_symbol(client: httpx.Client, symbol_meta: dict, force: bool = False,
                   max_age_days: int = 7, na_client=None, enrich_nepsealpha: bool = True,
                   enrich_sharesansar: bool = True) -> bool:
    """Harvest one symbol using HamroShare primary + NepseAlpha TTM enrichment/fallback."""
    symbol = symbol_meta["symbol"].upper()
    comp_name = symbol_meta.get("name") or symbol
    sec = symbol_meta.get("sector") or "Others"

    # Check freshness
    q_data = load_symbol_data(symbol)
    if not force and q_data.get("last_updated"):
        try:
            last_dt = datetime.fromisoformat(q_data["last_updated"])
            age_days = (datetime.now() - last_dt).total_seconds() / 86400.0
            if age_days < max_age_days and len(q_data.get("quarters", [])) >= 4:
                return True
        except Exception:
            pass

    # 1. Primary Fetch: HamroShare RSC (deep 18-27Q raw balance sheet + bank safety metrics)
    quarters, snapshot = [], {}
    try:
        url = f"https://hamroshare.com.np/company/{symbol}"
        resp = client.get(url, headers=HAMRO_HEADERS, timeout=12.0)
        if resp.status_code == 200:
            quarters, snapshot = parse_hamroshare_response(symbol, resp.text)
    except Exception as e:
        print(f"  [{symbol}] HamroShare fetch error: {e}")

    # 2. NepseAlpha Enrichment / Fallback (8Q TTM ratios, PE/PB/PS, ROA, Net Margin, YoY)
    na_quarters, na_snapshot = [], {}
    if not quarters:
        quarters, snapshot = fallback_nepsealpha_fetch(symbol, na_client=na_client)
    elif enrich_nepsealpha and HAVE_NEPSEALPHA:
        na_quarters, na_snapshot = fetch_nepsealpha_data(symbol, na_client=na_client, include_financials=False)
        if na_quarters:
            hs_keys = {(q["fy"], q["quarter"]) for q in quarters}
            # If NepseAlpha has a newer quarter missing from HamroShare, also pull financials-menu raw rows
            if any((nq["fy"], nq["quarter"]) not in hs_keys and quarterly_db._sort_key(nq) > quarterly_db._sort_key(quarters[-1]) for nq in na_quarters):
                na_quarters, na_snapshot = fetch_nepsealpha_data(symbol, na_client=na_client, include_financials=True)
            for k, v in na_snapshot.items():
                if v is not None and (snapshot.get(k) is None or k in ("roa", "net_margin_ttm", "net_profit_ttm", "revenue_ttm")):
                    snapshot[k] = v

    if not quarters:
        print(f"  [{symbol}] No quarterly data available from HamroShare or NepseAlpha.")
        return False

    if snapshot.get("sector"):
        sec = snapshot["sector"]
    if snapshot.get("name") and (comp_name == symbol or not comp_name or len(snapshot["name"]) > len(comp_name)):
        comp_name = snapshot["name"]
    sec = normalize_sector(sec, name=comp_name)

    # 3. Non-destructive Ingestion
    upsert_quarters(symbol, quarters, company_name=comp_name, sector=sec)
    if na_quarters:
        upsert_quarters(symbol, na_quarters, company_name=comp_name, sector=sec)
    # The source sometimes serves bank ratios without the decimal point (CAR 11.12 as 1112);
    # the upsert above writes them back, so repair the file after every harvest.
    pct_changes = fix_quarterly_percents.fix_file(quarterly_db._db_path(symbol))
    if pct_changes:
        print(f"  [{symbol}] Divided {sum(len(c['raw']) for c in pct_changes)} ratio value(s) stored x100 by 100.")
    # Best-effort ShareSansar NFRS enrichment (Depreciation, Finance Cost, Trade Receivables, etc.)
    if enrich_sharesansar and HAVE_SHARESANSAR:
        try:
            enrich_sharesansar_quarterly.enrich_symbol(symbol, compute=False)
        except Exception as ss_err:
            print(f"  [{symbol}] ShareSansar enrichment skipped: {ss_err}")
    # Populate derived ratios (DuPont, earnings yield, PEG, interest coverage, fixed asset turnover, etc.)
    compute_derived_metrics.calculate_derived_metrics([symbol])
    upsert_archive_snapshot(symbol, comp_name, sec, snapshot)
    symbol_meta["sector"] = sec
    symbol_meta["name"] = comp_name
    merge_fundamentals_json(symbol, symbol_meta, snapshot)

    latest_q = (na_quarters or quarters)[-1]
    print(f"  [{symbol}] Successfully synced {len(quarters)} quarters"
          f"{f' + {len(na_quarters)} NepseAlpha ratio quarters' if na_quarters else ''} "
          f"(latest: {latest_q['quarter_label']}).")
    return True


def run_harvest(symbols: list | None = None, limit: int | None = None,
                resume: bool = False, force: bool = False, max_age_days: int = 7,
                enrich_nepsealpha: bool = True, enrich_sharesansar: bool = True) -> dict:
    """Run full or targeted harvest with checkpointing."""
    status = load_sync_status()
    status["status"] = "running"
    save_sync_status(status)

    failures = []
    success_count = 0

    na_client = make_na_client() if (enrich_nepsealpha and HAVE_NEPSEALPHA) else None
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            # Determine universe
            if symbols:
                universe = [lookup_company_meta(s) for s in symbols]
            else:
                universe = get_market_universe(client)
                # Prioritize active portfolio holdings at the front of the universe
                try:
                    portfolio_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "db", "portfolio.json")
                    if os.path.exists(portfolio_file):
                        with open(portfolio_file, "r", encoding="utf-8") as pf:
                            p_data = json.load(pf)
                        port_syms = {h["symbol"].upper() for h in p_data.get("holdings", []) if h.get("symbol")}
                        port_items = [u for u in universe if u["symbol"].upper() in port_syms]
                        other_items = [u for u in universe if u["symbol"].upper() not in port_syms]
                        universe = port_items + other_items
                except Exception:
                    pass

            if limit and limit > 0:
                universe = universe[:limit]

            status["total"] = len(universe)
            save_sync_status(status)

            # Check existing progress if resume
            start_idx = 0
            if resume and status.get("current_symbol"):
                curr = status["current_symbol"]
                for idx, item in enumerate(universe):
                    if item["symbol"] == curr:
                        start_idx = idx
                        break

            print(f"[harvest] Starting sync for {len(universe)} symbols (from index {start_idx})...")
            for i in range(start_idx, len(universe)):
                item = universe[i]
                sym = item["symbol"]
                status["current_symbol"] = sym
                status["synced"] = i

                # Periodic status save
                if i % 5 == 0:
                    save_sync_status(status)

                try:
                    ok = harvest_symbol(
                        client,
                        item,
                        force=force,
                        max_age_days=max_age_days,
                        na_client=na_client,
                        enrich_nepsealpha=enrich_nepsealpha,
                        enrich_sharesansar=enrich_sharesansar,
                    )
                    if ok:
                        success_count += 1
                    else:
                        failures.append(sym)
                except Exception as e:
                    print(f"  [{sym}] Harvest exception: {e}")
                    traceback.print_exc()
                    failures.append(sym)

                time.sleep(0.5 if enrich_nepsealpha else 0.3)  # Polite delay
    finally:
        if na_client is not None:
            na_client.close()

    status["status"] = "idle"
    status["last_sync"] = datetime.now().isoformat()
    status["synced"] = len(universe)
    status["errors"] = failures
    status["current_symbol"] = None
    save_sync_status(status)

    print(f"\n[harvest] Finished! Success: {success_count}, Failures: {len(failures)}")
    if failures:
        print(f"[harvest] Failed symbols: {', '.join(failures[:20])}")

    # Recalculate Sector Leaders
    try:
        import live_sector_leaders
        print("[harvest] Refreshing Sector Leaders / Intelligence rankings...")
        live_sector_leaders.export(top_n=3)
    except Exception as e:
        print(f"[harvest] Failed to export sector leaders: {e}")

    return {
        "total": len(universe),
        "success": success_count,
        "failed": len(failures),
        "failures": failures
    }


def main():
    parser = argparse.ArgumentParser(description="Harvest NEPSE quarterly financial statements and ratios.")
    parser.add_argument("--all", action="store_true", help="Harvest all listed operating companies")
    parser.add_argument("--symbols", nargs="*", help="Specific stock symbols to harvest")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of companies to harvest")
    parser.add_argument("--resume", action="store_true", help="Resume from last checkpoint")
    parser.add_argument("--force", action="store_true", help="Force refresh even if recently fetched")
    parser.add_argument("--max-age-days", type=int, default=7, help="Max age in days before re-harvesting")
    parser.add_argument("--skip-nepsealpha", action="store_true", help="Skip NepseAlpha ratio enrichment (HamroShare only)")
    parser.add_argument("--skip-sharesansar", action="store_true", help="Skip ShareSansar NFRS enrichment")
    args = parser.parse_args()

    symbols = [s.upper() for s in args.symbols] if args.symbols else None
    run_harvest(
        symbols=symbols,
        limit=args.limit,
        resume=args.resume,
        force=args.force,
        max_age_days=args.max_age_days,
        enrich_nepsealpha=not args.skip_nepsealpha,
        enrich_sharesansar=not args.skip_sharesansar,
    )


if __name__ == "__main__":
    main()
