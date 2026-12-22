"""SIP entry: what gets recorded, what happens to the holding, and undoing it. Synthetic data only."""

import copy
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sip_entry as se  # noqa: E402
import sip_summary as ss  # noqa: E402

TODAY = date(2026, 12, 16)
S, NAME = "NIBLSF", "NIBL Sahabhagita Fund"


def inst(d="2026-12-01", units=197.52, nav=10.1, charge=5):
    return {"kind": "instalment", "date": d, "units": units, "nav": nav, "charge": charge}


def add(db, entries, count=None, shown=None):
    return se.add_entries(db, S, NAME, entries, count, shown, TODAY)


def holding(db):
    return next((h for h in db["holdings"] if h["symbol"] == S), None)


def with_balance(q=5125, avg=10.214):
    return {"holdings": [{"symbol": S, "company": NAME, "quantity": q, "avgCost": avg}], "transactions": []}


def test_first_entry_creates_the_holding_and_reads_back_like_the_statement():
    db = {"holdings": [], "transactions": []}
    add(db, [inst(), {"kind": "dividend_units", "date": "2026-12-02", "units": 10, "fiscalYear": "2081/82"}])
    assert holding(db)["quantity"] == pytest.approx(207.52)
    assert holding(db)["avgCost"] == pytest.approx(1999.95 / 207.52, abs=1e-4)
    fund = ss.build_summary(db, {S: {"nav": 10.14, "navDate": "2026-12-15"}}, TODAY)["funds"][0]
    assert fund["totalPaid"] == 1999.95  # 197.52 x 10.10 + 5, as on the statement
    assert fund["rows"][0]["navPaid"] == 10.1 and fund["rows"][0]["charge"] == 5.0
    assert fund["rows"][1]["kind"] == "dividend_units" and fund["rows"][1]["fiscalYear"] == "2081/82"


def test_units_already_in_meroshare_are_not_counted_twice():
    db = with_balance()
    before = copy.deepcopy(holding(db))
    add(db, [inst()], count=False, shown=5125)
    assert holding(db) == before
    assert len(db["transactions"]) == 1


def test_new_units_are_added_whole_to_a_meroshare_balance():
    db = with_balance()
    add(db, [inst()], count=True, shown=5125)
    assert holding(db)["quantity"] == 5125 + 197
    assert holding(db)["avgCost"] == pytest.approx((5125 * 10.214 + 1999.95) / 5322, abs=1e-4)


def test_fractions_are_kept_when_the_whole_balance_was_typed_in():
    db = {"holdings": [], "transactions": []}
    add(db, [inst()])
    add(db, [inst()], count=True, shown=197.52)
    assert holding(db)["quantity"] == pytest.approx(395.04)


@pytest.mark.parametrize("count", [True, False])
def test_remove_restores_what_was_there(count):
    db = with_balance()
    ids = add(db, [inst(), inst("2026-12-02")], count=count, shown=5125)
    se.remove_entries(db, ids)
    assert db["transactions"] == []
    assert holding(db)["quantity"] == 5125
    assert holding(db)["avgCost"] == pytest.approx(10.214, abs=2e-4)


def test_removing_the_only_entry_removes_the_holding():
    db = {"holdings": [], "transactions": []}
    se.remove_entries(db, add(db, [inst()]))
    assert db == {"holdings": [], "transactions": []}


def test_remove_after_a_new_meroshare_import_leaves_the_imported_balance():
    db = with_balance()
    ids = add(db, [inst()], count=True, shown=5125)
    db["holdings"] = [{"symbol": S, "company": NAME, "quantity": 5322, "avgCost": 10.1}]
    se.remove_entries(db, ids)
    assert holding(db)["quantity"] == 5322


def test_entries_not_typed_in_here_cannot_be_removed():
    db = with_balance()
    db["transactions"].append({"id": "abc", "type": "BUY", "symbol": S, "quantity": 1, "price": 10, "date": "2026-01-01"})
    for ids in (["abc"], ["missing"], [""]):
        with pytest.raises(se.EntryError):
            se.remove_entries(db, ids)
    assert len(db["transactions"]) == 1


@pytest.mark.parametrize("bad", [
    inst(units=0), inst(units=-1), inst(units="x"), inst(units=float("nan")), inst(nav=0), inst(charge=-1),
    inst(d="2026-12-17"), inst(d="1990-01-01"), inst(d=""), inst(d="16/12/2026"),
    {**inst(), "kind": "gift"}, "text",
    {"kind": "dividend_units", "date": "2026-12-01", "units": 5, "fiscalYear": "81-82"},
])
def test_bad_entries_change_nothing(bad):
    db = with_balance()
    before = copy.deepcopy(db)
    with pytest.raises(se.EntryError):
        add(db, [inst(), bad], count=True, shown=5125)
    assert db == before


def test_the_choice_and_the_shown_balance_are_required():
    db = with_balance()
    with pytest.raises(se.EntryError):
        add(db, [inst()], count=None, shown=5125)
    with pytest.raises(se.HoldingChanged):
        add(db, [inst()], count=True, shown=9000)
    with pytest.raises(se.HoldingChanged):
        add(db, [inst()], count=True, shown=None)
    assert db["transactions"] == []
