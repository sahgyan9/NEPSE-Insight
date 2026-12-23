"""
Personalised EPS insights for the user's holdings.

Uses true trailing-twelve-month (TTM) EPS built from year-to-date net profit. The stored
quarterly field computed.eps_ttm is NOT TTM: it is the NEPSE annualized figure (year-to-date
profit scaled to a full year), which misleads after Q1 and for seasonal sectors.

Reads db/portfolio.json, db/fundamentals.json, db/quarterly/*.json, db/prices/*.json.
Writes db/eps_insights.json (gitignored: it holds personal holdings).
Read-only on the frozen research data; does not import the frozen scorer.
"""

import json
import os
import statistics
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portfolio_common as pc  # noqa: E402

OUTPUT_PATH = os.path.join(pc.DB_DIR, "eps_insights.json")

# Thresholds. Each has a one-line reason.
GROWTH_FALLING_PCT = -20.0       # a fall of a fifth or more in profit is a real change, not noise
GROWTH_RISING_PCT = 20.0         # a rise of a fifth or more is worth noticing
SEASONAL_RATIO = 1.3             # hydropower annualized EPS this far above TTM is the monsoon effect
ANNUALIZED_GAP_PCT = 30.0        # annualized vs TTM gap beyond this makes annualized EPS unreliable
EXPENSIVE_AT_COST_MULT = 2.0     # you paid over twice what the sector's typical share costs per Rs of profit
CHEAP_VS_SECTOR_MULT = 0.6       # trading at under 60% of the sector's typical P/E
PE_MIN, PE_MAX = 0.0, 500.0      # P/E outside this range is a loss or a near-zero-profit artefact
MIN_SECTOR_PEERS = 3             # a median of fewer than 3 companies says little
HISTORY_QUARTERS = 8             # two years of TTM EPS for the trend
DEFAULT_FACE_VALUE = 100.0       # NEPSE shares have a face value of Rs 100
SHARE_COUNT_OFF = 50.0           # a share count this many times off paid-up capital / 100 is a unit error

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}

METHOD = (
    "TTM EPS is profit for the last 12 months divided by shares: last full year's profit minus the "
    "same year-to-date period a year ago plus this year's year-to-date profit. Annualized EPS is the "
    "NEPSE figure that scales the year-to-date profit up to a year; it overstates seasonal firms "
    "(hydropower earns most in the monsoon quarter) and understates a weak start to the year."
)


# ---------------------------------------------------------------- pure helpers

def prev_fy(fy):
    """'2083-84' -> '2082-83'."""
    a, b = fy.split("-")
    return f"{int(a) - 1}-{(int(b) - 1) % 100:02d}"


def index_quarters(quarters):
    return {(q.get("fy"), q.get("quarter")): q for q in quarters}


def ytd(q):
    """Net profit since the fiscal year began, or None. A report with zero profit and no share
    count is an empty record from the source (STC Q1 83-84), not a company that earned nothing."""
    if not q:
        return None
    raw = q.get("raw") or {}
    v = raw.get("Net Profit")
    if not isinstance(v, (int, float)):
        return None
    if v == 0 and not raw.get("Number of Shares"):
        return None
    return float(v)


def ttm_profit(index, q):
    """Net profit for the 12 months ending at quarter q, or None when a needed
    previous-year quarter is missing."""
    cur = ytd(q)
    if cur is None:
        return None
    if q["quarter"] == 4:
        return cur
    py = prev_fy(q["fy"])
    base = ytd(index.get((py, 4)))
    same = ytd(index.get((py, q["quarter"])))
    if base is None or same is None:
        return None
    return base - same + cur


def shares_for(q, fund_shares=None):
    """Number of shares: reported count, else paid-up capital / face value, else the
    fundamentals sharesOutstanding."""
    raw = q.get("raw") or {}
    n = raw.get("Number of Shares")
    cap = raw.get("Paid Up Capital")
    by_capital = float(cap) / DEFAULT_FACE_VALUE if isinstance(cap, (int, float)) and cap > 0 else None
    if isinstance(n, (int, float)) and n > 0:
        # Some reports give the count in thousands, or a thousand times too high (SMHL, KKHC
        # Q1 83-84). A face value of Rs 10 or 50 (SHL, HATHY) is a real, smaller difference.
        if by_capital and not 1 / SHARE_COUNT_OFF < n / by_capital < SHARE_COUNT_OFF:
            return by_capital
        return float(n)
    if by_capital:
        return by_capital
    if isinstance(fund_shares, (int, float)) and fund_shares > 0:
        return float(fund_shares)
    return None


def ttm_eps_for(index, q, fund_shares=None):
    profit = ttm_profit(index, q)
    shares = shares_for(q, fund_shares)
    if profit is None or not shares:
        return None
    return profit / shares


def growth_info(index, q):
    """Year-on-year change in year-to-date profit: (growth_pct, state)."""
    cur = ytd(q)
    prev = ytd(index.get((prev_fy(q["fy"]), q["quarter"])))
    if cur is None or prev is None:
        return None, None
    if prev > 0:
        growth = (cur - prev) / prev * 100
        return growth, ("turned_to_loss" if cur <= 0 else "profit")
    return None, ("turned_profitable" if cur > 0 else "still_loss")


def sector_of(symbol, qdata, fundamentals):
    """Same order as portfolio_common.resolve_sector, but with the quarterly file already loaded."""
    sym = symbol.upper()
    sector = pc.SYMBOL_SECTOR.get(sym)
    if not sector:
        sector = ((fundamentals or {}).get(sym) or {}).get("sector")
    if not sector or pc.normalize_sector(sector) == "Others":
        if qdata and qdata.get("sector"):
            sector = qdata["sector"]
    return pc.normalize_sector(sector)


def eps_history(quarters, index, fund_shares, limit=HISTORY_QUARTERS):
    out = []
    for q in quarters[-limit:]:
        eps = ttm_eps_for(index, q, fund_shares)
        if eps is None:
            continue
        out.append({
            "label": q.get("quarter_label"),
            "ttm_eps": round(eps, 2),
            "annualized_eps": (q.get("computed") or {}).get("eps_ttm"),
        })
    return out


def _r(x, nd=2):
    return None if x is None else round(x, nd)


def make_flags(h, sector_median_pe):
    """Plain-English flags for one holding record (h holds numeric fields, unrounded).

    Each flag carries `code`, `severity`, the English `text`, and `params` with the raw values
    in the sentence, so the app can build it in Nepali (src/lib/epsText.ts, `eps.flag_<code>`
    templates). PROFIT_FALLING has two sentences; params.variant says which one."""
    flags = []
    ttm, ann = h["ttm_eps"], h["annualized_eps"]
    growth = h["growth_yoy_pct"]
    sector = h["sector"]

    def flag(code, severity, params, text):
        flags.append({"code": code, "severity": severity, "params": params, "text": text})

    if ttm is not None and ttm <= 0:
        flag("LOSS", "high", {"ttmEps": _r(ttm)},
             f"The company lost money over the last 12 months (EPS Rs {ttm:.2f} per share). "
             "A P/E ratio has no meaning for a loss.")
    if growth is not None and growth <= GROWTH_FALLING_PCT:
        if h.get("growth_state") == "turned_to_loss":
            flag("PROFIT_FALLING", "high", {"variant": "turned_to_loss", "growthPct": _r(growth, 1)},
                 "The company made a profit in the same period last year but a loss so far this year.")
        else:
            flag("PROFIT_FALLING", "high", {"variant": "lower", "growthPct": _r(growth, 1)},
                 f"Profit so far this year is {abs(growth):.0f}% lower than the same period last year.")
    if growth is not None and growth >= GROWTH_RISING_PCT:
        flag("PROFIT_RISING", "info", {"growthPct": _r(growth, 1)},
             f"Profit so far this year is {growth:.0f}% higher than the same period last year.")

    if ttm is not None and ann is not None and ttm != 0:
        if sector == "Hydropower" and h["quarter"] in (1, 2) and ann > SEASONAL_RATIO * ttm:
            flag("SEASONAL_ANNUALIZED", "medium", {"annualizedEps": _r(ann), "ttmEps": _r(ttm)},
                 f"Annualized EPS (Rs {ann:.2f}) is far above the 12-month EPS (Rs {ttm:.2f}). "
                 "The monsoon quarter is this sector's best, so scaling it up to a year inflates the figure. "
                 "The 12-month EPS is the better guide.")
        elif sector != "Hydropower" and abs(ann - ttm) / abs(ttm) * 100 > ANNUALIZED_GAP_PCT:
            flag("ANNUALIZED_GAP", "low", {"annualizedEps": _r(ann), "ttmEps": _r(ttm)},
                 f"Annualized EPS (Rs {ann:.2f}) differs a lot from the 12-month EPS (Rs {ttm:.2f}). "
                 "The annualized figure only scales the year so far; the 12-month figure is the better guide.")

    pac, mpe = h["pe_at_cost"], h["market_pe"]
    if sector_median_pe:
        if pac is not None and pac > EXPENSIVE_AT_COST_MULT * sector_median_pe:
            flag("EXPENSIVE_AT_COST", "medium",
                 {"peAtCost": _r(pac, 1), "sector": sector, "sectorPe": _r(sector_median_pe, 1)},
                 f"You paid {pac:.1f} times the 12-month EPS, more than twice the {sector} median P/E of "
                 f"{sector_median_pe:.1f}. Your earnings yield on cost is low for this sector.")
        if mpe is not None and mpe < CHEAP_VS_SECTOR_MULT * sector_median_pe:
            flag("CHEAP_VS_SECTOR", "info",
                 {"marketPe": _r(mpe, 1), "sector": sector, "sectorPe": _r(sector_median_pe, 1)},
                 f"The market P/E of {mpe:.1f} is well below the {sector} median of {sector_median_pe:.1f}. "
                 "Check whether profits are about to fall.")
    flags.sort(key=lambda f: SEVERITY_ORDER[f["severity"]])
    return flags


# ---------------------------------------------------------------- build

def _load_quarterly_files(quarterly_dir):
    out = {}
    if not os.path.isdir(quarterly_dir):
        return out
    for name in sorted(os.listdir(quarterly_dir)):
        if not name.endswith(".json"):
            continue
        data = pc.load_json(os.path.join(quarterly_dir, name))
        if data and data.get("quarters"):
            out[name[:-5].upper()] = data
    return out


def compute_sector_median_pe(qfiles, fundamentals, price_fn):
    """Median TTM P/E per sector across every company with a price, using 0 < P/E < 500
    and at least MIN_SECTOR_PEERS companies."""
    by_sector = {}
    for sym, data in qfiles.items():
        sector = sector_of(sym, data, fundamentals)
        if sector in ("Mutual Fund", "Others", "Debt"):
            continue
        price, _ = price_fn(sym)
        if not price:
            continue
        quarters = data["quarters"]
        latest = quarters[-1]
        fund_shares = ((fundamentals or {}).get(sym) or {}).get("sharesOutstanding")
        eps = ttm_eps_for(index_quarters(quarters), latest, fund_shares)
        if eps is None or eps <= 0:
            continue
        pe = price / eps
        if PE_MIN < pe < PE_MAX:
            by_sector.setdefault(sector, []).append(pe)
    return {s: statistics.median(v) for s, v in by_sector.items() if len(v) >= MIN_SECTOR_PEERS}


def build_holding(hold, data, fundamentals, sector_median, price_fn):
    sym = hold["symbol"].upper()
    quarters = data["quarters"]
    index = index_quarters(quarters)
    latest = quarters[-1]
    fund_shares = ((fundamentals or {}).get(sym) or {}).get("sharesOutstanding")
    sector = sector_of(sym, data, fundamentals)

    shares = shares_for(latest, fund_shares)
    cur_ytd = ytd(latest)
    if shares is None:
        return None, "NO_SHARES"
    if cur_ytd is None:
        return None, "NO_PROFIT"

    profit = ttm_profit(index, latest)
    ttm = profit / shares if profit is not None else None
    ann = (latest.get("computed") or {}).get("eps_ttm")
    growth, gstate = growth_info(index, latest)
    price, price_date = price_fn(sym)

    qty = float(hold.get("quantity") or 0)
    cost = float(hold.get("avgCost") or 0)
    positive = ttm is not None and ttm > 0

    rec = {
        "symbol": sym,
        "company": hold.get("company") or data.get("company_name") or sym,
        "sector": sector,
        "latest_quarter": latest.get("quarter_label"),
        "fy": latest["fy"],
        "quarter": latest["quarter"],
        "shares": shares,
        "ytd_profit": cur_ytd,
        "ttm_profit": profit,
        "ttm_eps": ttm,
        "annualized_eps": ann,
        "growth_yoy_pct": growth,
        "growth_state": gstate,
        "price": price,
        "price_date": price_date,
        "market_pe": price / ttm if (positive and price) else None,
        "market_earnings_yield_pct": ttm / price * 100 if (ttm is not None and price) else None,
        "sector_median_pe": sector_median,
        "avg_cost": cost,
        "quantity": qty,
        "pe_at_cost": cost / ttm if (positive and cost > 0) else None,
        "earnings_yield_on_cost_pct": ttm / cost * 100 if (ttm is not None and cost > 0) else None,
        "share_of_yearly_profit": qty * ttm if ttm is not None else None,
        "payback_years": cost / ttm if (positive and cost > 0) else None,
        "gain_pct": (price - cost) / cost * 100 if (price and cost > 0) else None,
        "eps_history": eps_history(quarters, index, fund_shares),
    }
    # notes: plain English (older readers); note_items: same notes with code and params.
    note_items = []
    if ttm is None:
        note_items.append({"code": "ONLY_ANNUALIZED", "params": {}, "text": "only annualized EPS available"})
    rec["notes"] = [n["text"] for n in note_items]
    rec["note_items"] = note_items
    rec["flags"] = make_flags(rec, sector_median)

    for k in ("shares", "ytd_profit", "ttm_profit"):
        rec[k] = _r(rec[k], 0)
    for k in ("ttm_eps", "annualized_eps", "market_pe", "sector_median_pe", "pe_at_cost",
              "payback_years", "price", "avg_cost", "share_of_yearly_profit"):
        rec[k] = _r(rec[k], 2)
    for k in ("growth_yoy_pct", "market_earnings_yield_pct", "earnings_yield_on_cost_pct", "gain_pct"):
        rec[k] = _r(rec[k], 1)
    return rec, None


def portfolio_block(holdings):
    use = [h for h in holdings if h["ttm_eps"] is not None]
    profit = sum(h["quantity"] * h["ttm_eps"] for h in use)
    cost = sum(h["quantity"] * h["avg_cost"] for h in use)
    priced = [h for h in use if h["price"]]
    mkt_profit = sum(h["quantity"] * h["ttm_eps"] for h in priced)
    mkt_value = sum(h["quantity"] * h["price"] for h in priced)
    return {
        "holdings_counted": len(use),
        "share_of_yearly_profit": _r(profit, 0),
        "total_cost": _r(cost, 0),
        "total_market_value": _r(mkt_value, 0),
        "earnings_yield_on_cost_pct": _r(profit / cost * 100, 2) if cost > 0 else None,
        "market_earnings_yield_pct": _r(mkt_profit / mkt_value * 100, 2) if mkt_value > 0 else None,
        "pe_at_cost": _r(cost / profit, 2) if profit > 0 and cost > 0 else None,
        "market_pe": _r(mkt_value / mkt_profit, 2) if mkt_profit > 0 and mkt_value > 0 else None,
    }


SKIP_REASONS = {
    "MUTUAL_FUND": "mutual fund, no earnings per share",
    "NO_QUARTERLY": "no quarterly report data",
    "NO_SHARES": "number of shares not available",
    "NO_PROFIT": "net profit not available in the latest quarter",
}


def skip(symbol, code):
    """A skipped holding: English `reason` (unchanged wording) plus `reason_code` for the app."""
    return {"symbol": symbol, "reason": SKIP_REASONS[code], "reason_code": code}


def build_insights(portfolio, fundamentals, quarterly_dir, price_fn=pc.latest_close):
    """Pure: reads inputs, returns the insights dict, writes nothing."""
    qfiles = _load_quarterly_files(quarterly_dir)
    medians = compute_sector_median_pe(qfiles, fundamentals, price_fn)

    holdings, skipped = [], []
    for hold in (portfolio or {}).get("holdings", []):
        sym = (hold.get("symbol") or "").upper()
        if not sym:
            continue
        data = qfiles.get(sym)
        sector = sector_of(sym, data, fundamentals)
        if sector == "Mutual Fund":
            skipped.append(skip(sym, "MUTUAL_FUND"))
            continue
        if not data:
            skipped.append(skip(sym, "NO_QUARTERLY"))
            continue
        rec, reason = build_holding(hold, data, fundamentals, medians.get(sector), price_fn)
        if rec is None:
            skipped.append(skip(sym, reason))
        else:
            holdings.append(rec)

    holdings.sort(key=lambda h: (min((SEVERITY_ORDER[f["severity"]] for f in h["flags"]), default=9), h["symbol"]))
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "method": METHOD,
        "sector_median_pe": {k: round(v, 2) for k, v in sorted(medians.items())},
        "portfolio": portfolio_block(holdings),
        "holdings": holdings,
        "skipped": skipped,
    }


def main():
    portfolio = pc.load_json(os.path.join(pc.DB_DIR, "portfolio.json")) or {"holdings": []}
    fundamentals = pc.load_json(os.path.join(pc.DB_DIR, "fundamentals.json")) or {}
    result = build_insights(portfolio, fundamentals, pc.QUARTERLY_DIR)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(f"Wrote {OUTPUT_PATH}: {len(result['holdings'])} holdings, {len(result['skipped'])} skipped")


if __name__ == "__main__":
    main()
