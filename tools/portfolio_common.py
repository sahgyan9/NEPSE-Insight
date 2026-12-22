"""
Shared helpers for the portfolio analytics tools (portfolio_risk, optimize_portfolio,
portfolio_health): sector resolution, current price lookup and sector peer statistics.

Kept separate from tools/score_sector_leaders.py on purpose: that scorer is frozen for the
research paper and must not gain new imports or behaviour.
"""

from datetime import datetime
import json
import os
import statistics

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_DIR = os.path.join(ROOT, "db")
PRICES_DIR = os.path.join(DB_DIR, "prices")
QUARTERLY_DIR = os.path.join(DB_DIR, "quarterly")

# Overrides for symbols the scraped sources mislabel or do not cover.
# Everything else resolves from fundamentals.json, then the quarterly file.
SYMBOL_SECTOR = {
    "CBBL": "Microfinance", "AVYAN": "Microfinance", "JBLB": "Microfinance",
    "SKBBL": "Microfinance",
    "SNLI": "Life Insurance", "CLI": "Life Insurance",
    "HRL": "Non-Life Insurance",
    "SONA": "Manufacturing", "SHIVM": "Manufacturing",
    "NTC": "Telecom",
    "SHL": "Hotels",
    "CSBY": "Mutual Fund", "CSY": "Mutual Fund", "KDBY": "Mutual Fund",
    "MMF1": "Mutual Fund", "NBF3": "Mutual Fund", "NIBLSF": "Mutual Fund",
    "NMBSBFE": "Mutual Fund",
}


def load_json(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def normalize_sector(sector):
    if not sector:
        return "Others"
    s = sector.strip().lower()
    if s in ("unknown", "n/a", ""):
        return "Others"
    if "bank" in s:
        return "Development Bank" if "development" in s else "Commercial Bank"
    if "microfinance" in s or "laghubitta" in s:
        return "Microfinance"
    # Non-life must be tested before life: "non-life insurance" contains "life insurance".
    if "non-life" in s or "non life" in s or "reinsurance" in s:
        return "Non-Life Insurance"
    if "insurance" in s:
        return "Life Insurance"
    if "hydro" in s:
        return "Hydropower"
    if "manufactur" in s or "distiller" in s or "cement" in s:
        return "Manufacturing"
    if "hotel" in s or "tourism" in s:
        return "Hotels"
    if "invest" in s:
        return "Investment"
    if "trad" in s or "oil" in s:
        return "Trading"
    if "telecom" in s or "phone" in s or "communication" in s:
        return "Telecom"
    if "mutual" in s or "fund" in s:
        return "Mutual Fund"
    if "finance" in s:
        return "Finance"
    return sector.strip().title()


def resolve_sector(symbol, fundamentals=None):
    sym = symbol.upper()
    sector = SYMBOL_SECTOR.get(sym)
    if not sector and fundamentals:
        sector = (fundamentals.get(sym) or {}).get("sector")
    if not sector or normalize_sector(sector) == "Others":
        q = load_json(os.path.join(QUARTERLY_DIR, f"{sym}.json"))
        if q and q.get("sector"):
            sector = q["sector"]
    return normalize_sector(sector)


def latest_close(symbol):
    """Last traded close and its date from db/prices, or (None, None)."""
    data = load_json(os.path.join(PRICES_DIR, f"{symbol.upper()}.json"))
    if not data:
        return None, None
    rows = (data.get("raw") or data.get("adjusted") or {}).get("rows") or []
    for row in reversed(rows):
        if len(row) >= 5 and row[4] and row[4] > 0:
            return float(row[4]), row[0]
    return None, None


def _parse_date(value):
    """Parse YYYY-MM-DD, ISO timestamps, or DD/MM/YYYY strings into a date object, or None."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
    for fmt in ("%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _fundamentals_date(fund):
    """Return (date_obj, date_str) from lastTradeDate, falling back to capturedAt."""
    for key in ("lastTradeDate", "capturedAt"):
        raw = fund.get(key)
        parsed = _parse_date(raw)
        if parsed is not None:
            return parsed, parsed.isoformat()
    return None, fund.get("lastTradeDate") or fund.get("capturedAt")


def _resolve_price_with_date(symbol, fund, keys=("ltp", "last_traded_price", "nav")):
    """Pick the fresher positive price between db/prices/ and a fundamentals record.

    Returns (price, date_str, source). Prefers fundamentals only when it has a
    parseable date strictly newer than db/prices/'s latest close date.
    """
    close, close_date = latest_close(symbol)

    fund_val, fund_key = None, None
    if isinstance(fund, dict):
        for key in keys:
            val = fund.get(key)
            if isinstance(val, (int, float)) and val > 0:
                fund_val, fund_key = float(val), key
                break

    fund_date, fund_date_str = _fundamentals_date(fund) if fund_val is not None else (None, None)

    if close:
        close_dt = _parse_date(close_date)
        if fund_val is not None and fund_date is not None and close_dt is not None and fund_date > close_dt:
            return fund_val, fund_date_str, f"fundamentals_{fund_key}"
        return close, close_date, "price_history"

    if fund_val is not None:
        return fund_val, fund_date_str, fund_key

    return None, None, None


def current_price(symbol, avg_cost, fundamentals=None):
    """Best available current price: (price, source). Source says how much to trust it."""
    fund = (fundamentals or {}).get(symbol.upper()) or {}
    price, _price_date, source = _resolve_price_with_date(
        symbol, fund, keys=("ltp", "last_traded_price", "nav")
    )
    if price is not None:
        return price, source
    return float(avg_cost or 0.0), "cost"


def valuation_ratios(eps, book_value, price):
    """(P/E, P/B) from a single price. A ratio is None when it cannot be formed:
    no positive price, EPS of exactly zero, or non-positive book value.
    A loss (negative EPS) gives a negative P/E, the convention the scorers expect."""
    if not isinstance(price, (int, float)) or price <= 0:
        return None, None
    pe = round(price / eps, 2) if isinstance(eps, (int, float)) and eps != 0 else None
    pb = (round(price / book_value, 2)
          if isinstance(book_value, (int, float)) and book_value > 0 else None)
    return pe, pb


def recompute_ratios(symbol, record):
    """Rewrite record["peRatio"] / ["pbRatio"] from the record's own eps / bookValue.

    The source sites publish a P/E built on their own EPS figure, which lags or differs
    from the quarterly EPS we store (NIMB: eps 0.53 from the new Q1 report, site P/E 14.81
    still on an EPS near 13.8). Copying that number leaves P/E disagreeing with EPS, so
    both ratios are derived here from one price: the fresher of db/prices and the
    record's captured ltp (lastTradeDate / capturedAt). ratioPrice / ratioPriceDate
    record which price was used. With no usable price, or no numeric eps, the record
    is left as it was.
    """
    price, price_date, _source = _resolve_price_with_date(symbol, record, keys=("ltp",))
    if not price:
        return record
    pe, pb = valuation_ratios(record.get("eps"), record.get("bookValue"), price)
    if isinstance(record.get("eps"), (int, float)):
        record["peRatio"] = pe
    if pb is not None:
        record["pbRatio"] = pb
    record["ratioPrice"] = round(price, 2)
    record["ratioPriceDate"] = price_date
    return record


def sector_medians(fundamentals):
    """Median P/E and P/B per sector over profitable companies. Medians, not means:
    a handful of P/E 300+ outliers otherwise drag a sector 'average' far above its typical firm."""
    pe, pb = {}, {}
    for sym, fund in (fundamentals or {}).items():
        if not isinstance(fund, dict):
            continue
        sector = resolve_sector(sym, fundamentals)
        if sector in ("Mutual Fund", "Others", "Debt"):
            continue
        p = fund.get("peRatio")
        b = fund.get("pbRatio")
        if isinstance(p, (int, float)) and 0 < p < 500:
            pe.setdefault(sector, []).append(p)
        if isinstance(b, (int, float)) and 0 < b < 100:
            pb.setdefault(sector, []).append(b)
    out = {}
    for sector in set(pe) | set(pb):
        out[sector] = {
            "pe": statistics.median(pe[sector]) if len(pe.get(sector, [])) >= 2 else None,
            "pb": statistics.median(pb[sector]) if len(pb.get(sector, [])) >= 2 else None,
            "count": len(pe.get(sector, [])),
        }
    return out
