"""
Read SIP entries from the two files a person can download:

  SIP statement (CSV, from the fund manager)
      "#","NAV Date","NAV","Unit","Total with NAV","Charges","Total Amount"
      Exact: every instalment with its NAV, units and charge. It does not name the fund and has
      no dividend units. The layout is NIMB Ace Capital's; other managers may differ.

  MeroShare "Transaction History" (CSV)
      Has the purchase date, whole units only and no NAV, but also the units received as
      dividend ("DREP") and the present balance, for every fund in the account.

Working out a MeroShare purchase
  Units are bought at the last NAV published BEFORE the purchase date. With that NAV, the
  credited whole units leave a window about one NAV wide (some Rs. 10) for the amount paid, and
  an instalment is a round hundred, so at most one amount fits. The exact units then follow:
  (amount - charge) / NAV, cut to 2 decimals. Checked against a real fund statement: every
  instalment came out identical.
  When no NAV was published for some days, the list may lack the one that was used. Other NAVs
  within a week are then tried, but accepted only if they give an amount already established by
  the other instalments. Anything still unexplained is returned as a problem, not guessed.

Nothing here reads or writes the portfolio. Used by portfolio_db.py (POST /api/sip/read-file).

Tests: python -m pytest tools/test_sip_files.py -q
"""

import csv
import io
import math
import os
import re
import sys
from collections import Counter
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import open_funds  # noqa: E402

CHARGE = 5.0          # DP charge per instalment, as on the NIBLSF statement
NEARBY_DAYS = 7
MAX_CHARS = 2_000_000
_PUR_RE = re.compile(r"\bPUR\s+(\d{2})-(\d{2})-(\d{4})\b")
_FY_RE = re.compile(r"\b(2\d{3})-(\d{2})\b")


class FileError(ValueError):
    """The file cannot be used. `code` tells the page which message to show."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _number(text):
    raw = str(text or "").replace(",", "").strip()
    if raw in ("", "-"):
        return 0.0
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("not finite")
    return value


def _day(text):
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(str(text or "").strip()[:10], fmt).date()
        except ValueError:
            continue
    return None


def _cut(value):
    """Cut to 2 decimals, as the statement does (no rounding up)."""
    return math.floor(value * 100 + 1e-6) / 100


def read_rows(text):
    """('statement' | 'meroshare', rows as dicts with lower-case keys)"""
    if not isinstance(text, str) or not text.strip():
        raise FileError("empty")
    if len(text) > MAX_CHARS:
        raise FileError("too_big")
    try:
        table = [r for r in csv.reader(io.StringIO(text.lstrip("﻿"))) if any(c.strip() for c in r)]
    except csv.Error:
        raise FileError("unknown")
    for i, header in enumerate(table[:10]):
        keys = [" ".join(c.lower().split()) for c in header]
        if {"scrip", "credit quantity", "debit quantity", "history description"} <= set(keys):
            kind = "meroshare"
        elif "nav" in keys and {"unit", "units"} & set(keys) and {"nav date", "date"} & set(keys):
            kind = "statement"
        else:
            continue
        return kind, [dict(zip(keys, r)) for r in table[i + 1:]]
    raise FileError("unknown")


def read_statement(rows):
    entries, problems = [], []
    for r in rows:
        day = _day(r.get("nav date") or r.get("date"))
        if not day:
            continue  # a totals line
        try:
            nav = _number(r.get("nav"))
            units = _number(r.get("unit", r.get("units")))
            charge = _number(r.get("charges", r.get("charge")))
            total = _number(r.get("total amount"))
        except ValueError:
            nav = units = charge = total = 0.0
        if nav <= 0 or units <= 0 or charge < 0 or (total and abs(units * nav + charge - total) > 1):
            problems.append({"date": day.isoformat(), "units": units, "reason": "figures"})
            continue
        entries.append({"kind": "instalment", "date": day.isoformat(), "units": units, "nav": nav,
                        "charge": charge, "origin": "statement"})
    return entries, problems


def statement_fits(entries, history):
    """Whether the NAVs on the statement are this fund's: True, False, or None when unknown."""
    if not history:
        return None
    days = sorted(history)
    seen = matched = 0
    for e in entries:
        near = [history[d] for d in _around(days, _day(e["date"]))]
        if near:
            seen += 1
            matched += any(abs(n - e["nav"]) < 0.005 for n in near)
    return None if seen == 0 else matched / seen >= 0.5


def _around(days, when):
    """Published dates within a week of `when`, the last one before it first, then by distance."""
    near = [d for d in days if abs((_day(d) - when).days) <= NEARBY_DAYS]
    before = [d for d in near if _day(d) < when]
    first = before[-1:]
    return first + sorted((d for d in near if d not in first), key=lambda d: abs((_day(d) - when).days))


def _round_amount(whole_units, nav):
    """The one multiple of Rs. 100 that buys this many whole units at this NAV, or None."""
    low, high = whole_units * nav + CHARGE, (whole_units + 1) * nav + CHARGE
    amount = math.ceil(low / 100 - 1e-9) * 100
    if amount >= high or amount + 100 < high or amount <= CHARGE:
        return None
    return amount if math.floor(_cut((amount - CHARGE) / nav) + 1e-6) == whole_units else None


def work_out_purchases(purchases, history):
    """purchases: [(date, whole units)]. Returns (entries, problems)."""
    days = sorted(history)
    found = {}
    for i, (when, units) in enumerate(purchases):
        around = _around(days, when)
        if around and _day(around[0]) < when:
            amount = _round_amount(units, history[around[0]])
            if amount:
                found[i] = (amount, history[around[0]])
    usual = Counter(a for a, _ in found.values())
    entries, problems = [], []
    for i, (when, units) in enumerate(purchases):
        if i not in found:
            for d in _around(days, when):
                amount = _round_amount(units, history[d])
                if amount and amount in usual:
                    found[i] = (amount, history[d])
                    break
        if i not in found:
            problems.append({"date": when.isoformat(), "units": units, "reason": "nav" if history else "no_history"})
            continue
        amount, nav = found[i]
        entries.append({"kind": "instalment", "date": when.isoformat(), "units": _cut((amount - CHARGE) / nav),
                        "nav": nav, "charge": CHARGE, "origin": "meroshare"})
    return entries, problems


def read_meroshare(rows, history_of):
    """{symbol: {"entries", "problems", "balance"}} for each open-ended fund bought by SIP.

    history_of: function giving {ISO date: NAV} for a symbol.
    """
    funds = {}
    for r in rows:
        symbol = open_funds.canonical(r.get("scrip"))
        day = _day(r.get("transaction date"))
        if not symbol or not day:
            continue
        try:
            credit, debit = _number(r.get("credit quantity")), _number(r.get("debit quantity"))
        except ValueError:
            continue
        f = funds.setdefault(symbol, {"purchases": [], "entries": [], "problems": [], "balance": 0.0})
        f["balance"] += credit - debit
        text = " ".join(str(r.get("history description") or "").upper().split())
        bought = _PUR_RE.search(text)
        if debit > 0:
            f["problems"].append({"date": day.isoformat(), "units": debit, "reason": "units_out"})
        elif bought:
            try:
                when = date(int(bought[3]), int(bought[2]), int(bought[1]))
            except ValueError:
                when = day
            f["purchases"].append((when, credit))
        elif " DREP " in f" {text} ":
            fy = _FY_RE.search(text)
            f["entries"].append({"kind": "dividend_units", "date": day.isoformat(), "units": credit,
                                 "fiscalYear": f"{fy[1]}/{fy[2]}" if fy else "", "origin": "meroshare"})
        elif not text.startswith("INITIAL PUBLIC OFFERING"):
            f["problems"].append({"date": day.isoformat(), "units": credit, "reason": "unknown"})
    out = {}
    for symbol, f in funds.items():
        if not f["purchases"] and not f["entries"]:
            continue  # held, but not by SIP
        worked, problems = work_out_purchases(sorted(f["purchases"]), history_of(symbol))
        out[symbol] = {"entries": sorted(f["entries"] + worked, key=lambda e: e["date"]),
                       "problems": sorted(f["problems"] + problems, key=lambda p: p["date"]),
                       "balance": f["balance"]}
    return out


def drop_saved(entries, saved_rows):
    """Leave out entries already saved. Both files describe the same purchases, one with whole
    units, so they are matched by kind, date and whole units; same-day repeats are counted."""
    def key(kind, day, units):
        return kind, day, math.floor(float(units) + 1e-6)

    saved = Counter(key(r["kind"], r["date"], r["units"]) for r in saved_rows)
    fresh = []
    for e in entries:
        k = key(e["kind"], e["date"], e["units"])
        if saved[k] > 0:
            saved[k] -= 1
        else:
            fresh.append(e)
    return fresh, len(entries) - len(fresh)


def read_file(text, symbol, saved_rows_of, history_of=open_funds.nav_history):
    """What a file would add. symbol: the fund chosen on the page, needed for a statement.

    saved_rows_of: function giving the rows already saved for a symbol.
    """
    source, rows = read_rows(text)
    if source == "statement":
        symbol = open_funds.canonical(symbol)
        if not symbol:
            raise FileError("no_fund")
        entries, problems = read_statement(rows)
        if not entries and not problems:
            raise FileError("no_entries")
        found = {symbol: {"entries": entries, "problems": problems, "balance": None,
                          "fits": statement_fits(entries, history_of(symbol))}}
    else:
        found = read_meroshare(rows, history_of)
        if not found:
            raise FileError("no_entries")
    today = date.today().isoformat()
    funds = []
    for s, f in found.items():
        late = [e for e in f["entries"] if e["date"] > today]
        fresh, already = drop_saved([e for e in f["entries"] if e["date"] <= today], saved_rows_of(s))
        problems = f["problems"] + [{"date": e["date"], "units": e["units"], "reason": "figures"} for e in late]
        # Purchases that could not be worked out but were entered earlier are not a problem
        pending, _ = drop_saved([{"kind": "instalment", **p} for p in problems if p["reason"] in ("nav", "no_history")],
                                _left_over(f["entries"], saved_rows_of(s)))
        problems = [p for p in problems if p["reason"] not in ("nav", "no_history")] + [
            {k: v for k, v in p.items() if k != "kind"} for p in pending]
        funds.append({"symbol": s, "name": open_funds.OPEN_ENDED_FUNDS[s], "entries": fresh, "already": already,
                      "problems": sorted(problems, key=lambda p: p["date"]), "balance": f["balance"],
                      "fits": f.get("fits")})
    return {"source": source, "funds": funds}


def _left_over(entries, saved_rows):
    """Saved rows not matched by any of these entries."""
    return drop_saved([{"kind": r["kind"], "date": r["date"], "units": r["units"]} for r in saved_rows], entries)[0]

