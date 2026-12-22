"""
Add and remove SIP entries (instalments and dividend units) of open-ended funds.

Used by portfolio_db.py for POST /api/sip/entries and DELETE /api/sip/entries. The functions
change the portfolio dict they are given and write nothing to disk; the caller saves it.

Each entry becomes one BUY row in "transactions", in the form tools/sip_summary.py reads:
  instalment      price = (units x NAV + charge) / units, with NAV and charge in "source"
  dividend units  price 0, "dividend-units" in "source"

Units held
  MeroShare's balance may already include the units being typed in (someone filling in old
  instalments) or may not (this month's instalment). Nothing in the data settles which, so the
  person chooses and the caller passes it as count_units. A row keeps the units it added to the
  holding in "heldUnits", and the holding keeps their running total in "sipUnits". A MeroShare
  import replaces the holding and so drops "sipUnits"; removing an older entry after that
  leaves the imported balance alone.
  MeroShare drops the fraction of every credit, so whole units are added to a balance that
  came from there.

Tests: python -m pytest tools/test_sip_entry.py -q
"""

import math
import re
import uuid
from datetime import date, datetime

MAX_ENTRIES = 200
EARLIEST = date(2000, 1, 1)
EPS = 1e-6
_FY_RE = re.compile(r"^2\d{3}/\d{2}$")


# Where the figures came from, as kept in the row's "source"
_ORIGINS = {None: "SIP entered by hand", "statement": "SIP statement file",
            "meroshare": "SIP from Meroshare history and published NAV"}


class EntryError(ValueError):
    """The entries cannot be saved as sent."""


class HoldingChanged(EntryError):
    """The balance is no longer the one the person was shown."""


def _positive(value, label, allow_zero=False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EntryError(f"{label} must be a number.")
    if isinstance(value, bool) or not math.isfinite(number) or number < 0 or (number == 0 and not allow_zero):
        raise EntryError(f"{label} must be more than 0.")
    return number


def _clean(entry, today):
    if not isinstance(entry, dict):
        raise EntryError("Each entry must be an object.")
    try:
        day = datetime.strptime(str(entry.get("date") or ""), "%Y-%m-%d").date()
    except ValueError:
        raise EntryError("Each entry needs a date.")
    if day > today or day < EARLIEST:
        raise EntryError("An entry date is in the future or too old.")
    units = round(_positive(entry.get("units"), "Units"), 4)
    if units <= 0:
        raise EntryError("Units must be more than 0.")
    kind = entry.get("kind")
    origin = entry.get("origin")
    if origin is not None and origin not in ("statement", "meroshare"):
        raise EntryError("Unknown origin.")
    if kind == "dividend_units":
        fiscal_year = str(entry.get("fiscalYear") or "")
        if fiscal_year and not _FY_RE.match(fiscal_year):
            raise EntryError("The fiscal year must look like 2081/82.")
        source = ("dividend-units from Meroshare history" if origin else "dividend-units entered by hand") + (f" {fiscal_year.replace('/', '-')}" if fiscal_year else "")
        return {"date": day.isoformat(), "units": units, "amount": 0.0, "price": 0, "source": source}
    if kind == "instalment":
        nav = round(_positive(entry.get("nav"), "NAV"), 4)
        if nav <= 0:
            raise EntryError("NAV must be more than 0.")
        charge = round(_positive(entry.get("charge") or 0, "Charge", allow_zero=True), 2)
        amount = round(units * nav + charge, 2)
        return {"date": day.isoformat(), "units": units, "amount": amount, "price": round(amount / units, 4),
                "source": f"{_ORIGINS[origin]} (NAV {nav:.4f}, incl. Rs. {charge:.2f} charge)"}
    raise EntryError("An entry must be an instalment or dividend units.")


def whole_units_only(holding):
    """True when the balance came from MeroShare (not typed in here) and is a whole number."""
    if not holding:
        return False
    if holding.get("wholeUnits"):
        return True
    imported = float(holding.get("quantity") or 0) - float(holding.get("sipUnits") or 0)
    return imported > EPS and abs(imported - round(imported)) < EPS


def _is(row, symbol):
    return str(row.get("symbol") or "").upper() == symbol


def add_entries(db, symbol, name, entries, count_units, shown_units, today=None, whole=False):
    """Append entries for one fund and update its holding. Returns the new row ids.

    count_units: True adds the units to the holding, False leaves it alone. Ignored when there
    is no holding, because one is then created from all recorded rows.
    shown_units: the balance the person saw when choosing (None when there was no holding).
    whole: the entries are from MeroShare, so a holding created here counts whole units as it does.
    Nothing in db changes when this raises.
    """
    if not isinstance(entries, list) or not entries:
        raise EntryError("There is nothing to save.")
    if len(entries) > MAX_ENTRIES:
        raise EntryError(f"Save at most {MAX_ENTRIES} entries at a time.")
    cleaned = [_clean(e, today or date.today()) for e in entries]

    holding = next((h for h in db.get("holdings", []) if _is(h, symbol)), None)
    held = float(holding.get("quantity") or 0) if holding else None
    if (held is None) != (shown_units is None) or (
            held is not None and abs(held - _positive(shown_units, "Units held", allow_zero=True)) > EPS):
        raise HoldingChanged("The units you hold changed since this form was opened.")
    if holding and not isinstance(count_units, bool):
        raise EntryError("Say whether the units are already in your balance.")

    adds = not holding or count_units
    by_hand = float(holding.get("sipUnits") or 0) if holding else 0.0
    whole_only = whole_units_only(holding) if holding else whole

    rows = []
    for c in cleaned:
        units = math.floor(c["units"] + EPS) if whole_only else c["units"]
        rows.append({"id": uuid.uuid4().hex, "type": "BUY", "symbol": symbol, "quantity": c["units"],
                     "price": c["price"], "date": c["date"], "source": c["source"],
                     "heldUnits": units if adds else 0})

    transactions = db.setdefault("transactions", [])
    added = sum(r["heldUnits"] for r in rows)
    if not holding:
        # The page already counts earlier recorded rows when there is no holding, so keep them.
        earlier = [t for t in transactions if _is(t, symbol)]
        bought = [t for t in earlier if str(t.get("type") or "").upper() != "SELL"]
        sold = sum(float(t.get("quantity") or 0) for t in earlier if t not in bought)
        bought_units = sum(float(t.get("quantity") or 0) for t in bought) + added
        cost = sum(float(t.get("quantity") or 0) * float(t.get("price") or 0) for t in bought)
        cost += sum(c["amount"] for c in cleaned)
        quantity = round(bought_units - sold, 4)
        if quantity > EPS:
            db.setdefault("holdings", []).append({
                "symbol": symbol, "company": name, "quantity": quantity,
                "avgCost": round(cost / bought_units, 4), "dateAdded": min(c["date"] for c in cleaned),
                "sipUnits": quantity, **({"wholeUnits": True} if whole else {}),
            })
    elif added > 0:
        cost = held * float(holding.get("avgCost") or 0) + sum(c["amount"] for c in cleaned)
        holding["quantity"] = round(held + added, 4)
        holding["avgCost"] = round(cost / holding["quantity"], 4)
        holding["sipUnits"] = round(by_hand + added, 4)
    transactions.extend(rows)
    return [r["id"] for r in rows]


def remove_entries(db, ids):
    """Remove entries added by add_entries, and the units they put into the holding."""
    wanted = {i for i in ids if i}
    rows = [t for t in db.get("transactions", []) if t.get("id") in wanted and "heldUnits" in t]
    if not wanted or len(rows) != len(wanted):
        raise EntryError("That entry is no longer there.")
    for row in rows:
        holding = next((h for h in db.get("holdings", []) if _is(h, row["symbol"])), None)
        by_hand = float(holding.get("sipUnits") or 0) if holding else 0.0
        taken = min(float(row["heldUnits"] or 0), by_hand)
        if taken > 0:
            held = float(holding["quantity"])
            left = round(held - taken, 4)
            cost = held * float(holding.get("avgCost") or 0) - float(row["quantity"]) * float(row["price"] or 0)
            if left <= EPS:
                db["holdings"] = [h for h in db["holdings"] if h is not holding]
            else:
                holding["quantity"] = left
                holding["sipUnits"] = round(by_hand - taken, 4)
                if cost > 0:
                    holding["avgCost"] = round(cost / left, 4)
    gone = {r["id"] for r in rows}
    db["transactions"] = [t for t in db["transactions"] if t.get("id") not in gone]
