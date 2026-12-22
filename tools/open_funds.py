"""
Open-ended mutual funds of Nepal: the list, their latest NAVs and their past NAVs.

These funds are bought from and sold back to the fund manager at NAV. They do not trade on
NEPSE, so the live market feed has no price for them.

Source: ShareSansar's "Mutual Fund NAVs" page (https://www.sharesansar.com/mutual-fund-navs),
which collects what each fund manager publishes.
  latest NAVs   one request returns every fund (table "Open End", type=2)
  past NAVs     one request per fund; NIBLSF goes back to August 2021

Symbols here are the ones MeroShare uses. ShareSansar writes three of them differently, so
each fund also has its ShareSansar symbol. NMBSBFE is confirmed from a MeroShare export; the
names NICADF and NICAES come from capitals.nepsetrading.com and have not been seen in one.

Usage:
    python tools/open_funds.py             # print the latest NAV of every fund
    python tools/open_funds.py NIBLSF      # print the last 10 published NAVs of one fund

Tests: python -m pytest tools/test_sip_files.py -q
"""

import json
import os
import sys
import threading
import time
from datetime import datetime

import httpx

# symbol: (name, ShareSansar symbol, ShareSansar company id)
_FUNDS = {
    "NIBLSF": ("NIBL Sahabhagita Fund", "NIBLSF", 698),
    "SSIS": ("Siddhartha Systematic Investment Scheme", "SSIS", 1061),
    "NMBSBFE": ("NMB Saral Bachat Fund - E", "NMBSBF", 1082),
    "NICADF": ("NIC Asia Dynamic Debt Fund", "NADDF", 1037),
    "NICAES": ("NIC Asia Equity Linked Investment Scheme", "ELIS", 1462),
    "NFCF": ("Nabil Flexi Cap Fund", "NFCF", 1114),
    "NI31": ("NI 31", "NI31", 1268),
    "SLK": ("Shubha Laxmi Kosh", "SLK", 1205),
    "KSLY": ("Kumari Sunaulo Lagani Yojana", "KSLY", 1124),
    "SFF": ("Sanima Flexi Fund", "SFF", 1305),
    "PSIS": ("Prabhu Systematic Investment Scheme", "PSIS", 1231),
    "CSBY": ("Citizens Sadabahar Yojana", "CSBY", 1530),
    "GSYA": ("Garima Subarna Yojana", "GSYA", 1660),
    "MSIP": ("Machhapuchchhre SIP Yojana", "MSIP", 1605),
}
OPEN_ENDED_FUNDS = {symbol: f[0] for symbol, f in _FUNDS.items()}
_FROM_SHARESANSAR = {f[1]: symbol for symbol, f in _FUNDS.items()}

TABLE_URL = "https://www.sharesansar.com/mutual-fund-navs"
HISTORY_URL = "https://www.sharesansar.com/mutual-fund-navs-chart"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "X-Requested-With": "XMLHttpRequest"}
TABLE_TTL = 1800      # NAVs change once a day
HISTORY_TTL = 3600
MAX_CHANGE_DAYS = 4   # an older stored NAV says nothing about the latest daily change

FUNDAMENTALS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "db", "fundamentals.json")

_lock = threading.Lock()
_table = {"at": 0.0, "data": {}}
_history = {}


def canonical(symbol):
    """The symbol used in this app for a MeroShare or ShareSansar symbol; None if not such a fund."""
    s = str(symbol or "").strip().upper()
    return s if s in _FUNDS else _FROM_SHARESANSAR.get(s)


def parse_table(payload):
    """ShareSansar table reply to {symbol: {"nav", "date"}}."""
    out = {}
    for row in payload.get("data") or []:
        symbol = canonical(row.get("symbol"))
        try:
            nav = float(row.get("daily_nav_price"))
            day = datetime.strptime(str(row.get("daily_date"))[:10], "%Y-%m-%d").date().isoformat()
        except (TypeError, ValueError):
            continue
        if symbol and nav > 0:
            out[symbol] = {"nav": nav, "date": day}
    return out


def parse_history(payload):
    """ShareSansar chart reply to {ISO date: NAV}."""
    out = {}
    for row in payload if isinstance(payload, list) else []:
        try:
            day = datetime.strptime(str(row["date"])[:10], "%Y-%m-%d").date().isoformat()
            nav = float(row["value"])
        except (KeyError, TypeError, ValueError):
            continue
        if nav > 0:
            out[day] = nav
    return out


def latest_navs(timeout=8.0):
    """{symbol: {"nav", "date"}} for every fund, fetched at most once per TABLE_TTL.

    The last good table is returned when the site cannot be reached ({} if there is none).
    """
    with _lock:
        if _table["data"] and time.time() - _table["at"] < TABLE_TTL:
            return _table["data"]
        try:
            r = httpx.get(TABLE_URL, params={"draw": 1, "start": 0, "length": 50, "type": 2},
                          headers=HEADERS, timeout=timeout, follow_redirects=True)
            r.raise_for_status()
            data = parse_table(r.json())
        except (httpx.HTTPError, ValueError) as e:
            print(f"[open_funds] NAV table not available: {e}")
            data = {}
        if data:
            _table.update(at=time.time(), data=data)
            try:
                save_navs(data)
            except (OSError, ValueError) as e:
                print(f"[open_funds] NAVs not saved: {e}")
        return _table["data"]


def nav_history(symbol, timeout=20.0):
    """{ISO date: NAV} of one fund, or {} when it is not available."""
    symbol = canonical(symbol)
    if not symbol:
        return {}
    kept = _history.get(symbol)
    if kept and time.time() - kept[0] < HISTORY_TTL:
        return kept[1]
    try:
        r = httpx.get(HISTORY_URL, params={"id": _FUNDS[symbol][2], "criteria": "DAILY"},
                      headers=HEADERS, timeout=timeout, follow_redirects=True)
        r.raise_for_status()
        data = parse_history(r.json())
    except (httpx.HTTPError, ValueError) as e:
        print(f"[open_funds] NAV history of {symbol} not available: {e}")
        return kept[1] if kept else {}
    if data:
        _history[symbol] = (time.time(), data)
    return data


def _stored_day(entry):
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(entry.get("navDate") or "")[:10], fmt).date()
        except ValueError:
            continue
    return None


def merge_navs(db, navs):
    """Put newer NAVs into the fundamentals dict. Returns True when something changed.

    The change is worked out only against a NAV published shortly before; otherwise it is left
    empty rather than shown as zero.
    """
    changed = False
    for symbol, latest in navs.items():
        entry = db.get(symbol) if isinstance(db.get(symbol), dict) else {}
        day = datetime.strptime(latest["date"], "%Y-%m-%d").date()
        stored = _stored_day(entry)
        if stored and entry.get("nav") and stored >= day:
            continue
        change = pct = None
        if stored and entry.get("nav") and (day - stored).days <= MAX_CHANGE_DAYS:
            before = float(entry["nav"])
            change, pct = round(latest["nav"] - before, 4), round((latest["nav"] / before - 1) * 100, 2)
        db[symbol] = {**entry, "nav": latest["nav"], "navDate": latest["date"], "navChange": change,
                      "navChangePct": pct, "lastTradeDate": latest["date"], "last_traded_price": latest["nav"],
                      "sector": "Mutual Fund", "capturedAt": datetime.now().isoformat()}
        changed = True
    return changed


def save_navs(navs, path=None):
    path = path or FUNDAMENTALS_PATH
    with open(path, encoding="utf-8-sig") as f:
        db = json.load(f)
    if not merge_navs(db, navs):
        return False
    tmp = path + ".navs.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2)
    os.replace(tmp, path)
    return True


if __name__ == "__main__":
    if len(sys.argv) > 1:
        for d, v in sorted(nav_history(sys.argv[1]).items())[-10:]:
            print(d, v)
    else:
        save_navs = lambda *_: False  # noqa: E731  (printing must not write)
        for s, n in latest_navs().items():
            print(f"{s:8} {n['nav']:>7.2f}  {n['date']}  {OPEN_ENDED_FUNDS[s]}")
