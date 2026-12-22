"""Identify a listed bonus that could explain a positive WACC quantity gap."""

from datetime import date
from decimal import Decimal, InvalidOperation


def matching_listed_bonus(transactions, gap, dividends, today=None):
    """Return a lead to verify, using only dated transactions and published dates."""
    if not gap or gap <= 0 or not dividends:
        return None
    today = today or date.today()
    entries = []
    for transaction in transactions:
        try:
            traded = date.fromisoformat(str(transaction["date"])[:10])
            quantity = Decimal(str(transaction["quantity"]))
        except (KeyError, ValueError, InvalidOperation):
            return None
        if not quantity.is_finite() or quantity <= 0 or traded > today:
            return None
        kind = str(transaction.get("type", "")).upper()
        if kind not in {"BUY", "SELL", "RIGHT", "BONUS"}:
            return None
        is_bonus = kind == "BONUS" or "bonus" in str(transaction.get("source", "")).lower()
        entries.append((traded, -quantity if kind == "SELL" else quantity, is_bonus))

    matches = []
    for event in dividends:
        try:
            closed = date.fromisoformat(event["bookClosureDateAD"])
            listed = date.fromisoformat(event["bonusListingDateAD"])
            percentage = Decimal(str(event["bonusPercent"]))
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
        if not percentage.is_finite() or percentage <= 0 or not closed <= listed <= today:
            continue
        # Same-day trades make eligibility ambiguous. A later matching bonus credit
        # could already account for this event, so do not suggest it a second time.
        if any(day == closed or (bonus and day >= closed and qty == gap)
               for day, qty, bonus in entries):
            continue
        held = sum(qty for day, qty, _ in entries if day < closed)
        if held > 0 and int(held * percentage / 100) == gap:
            matches.append({
                "bookClosure": closed.isoformat(), "listingDate": listed.isoformat(),
                "percent": float(percentage), "held": float(held), "quantity": gap,
            })
    # Multiple plausible announcements do not identify a specific event.
    return matches[0] if len(matches) == 1 else None
