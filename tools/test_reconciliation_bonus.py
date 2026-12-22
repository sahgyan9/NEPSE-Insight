from datetime import date

from tools.reconciliation_bonus import matching_listed_bonus


def test_bonus_lead_uses_only_shares_held_before_book_close():
    transactions = [
        {"date": "2025-01-03", "type": "BUY", "quantity": 100},
        {"date": "2025-02-04", "type": "BUY", "quantity": 50},
    ]
    event = {"bookClosureDateAD": "2025-02-01", "bonusListingDateAD": "2025-03-01", "bonusPercent": 10}
    today = date(2025, 3, 2)
    hint = matching_listed_bonus(transactions, 10, [event], today)
    assert (hint["held"], hint["quantity"]) == (100, 10)
    assert matching_listed_bonus(transactions, 15, [event], today) is None
    assert matching_listed_bonus(transactions, 10, [event], date(2025, 2, 28)) is None
    transactions.append({"date": "2025-03-02", "type": "BUY", "quantity": 10, "source": "meroshare: bonus"})
    assert matching_listed_bonus(transactions, 10, [event], today) is None
