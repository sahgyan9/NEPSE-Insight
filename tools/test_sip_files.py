"""SIP files and open-ended fund NAVs: reading, working out, matching. Synthetic data, no network."""

import copy
import json
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import open_funds as of  # noqa: E402
import sip_entry as se  # noqa: E402
import sip_files as sf  # noqa: E402
import sip_summary as ss  # noqa: E402

STATEMENT = '''"#","NAV Date","NAV","Unit","Total with NAV","Charges","Total Amount"
"1","2024-02-11","10.10","197.52","1994.95","5.00","1999.95"
"2","2024-03-18","9.95","200.50","1994.97","5.00","1999.97"
"3","2024-03-18","9.95","200.50","1994.97","5.00","1999.97"
'''
HEAD = '"S.N","Scrip","Transaction Date","Credit Quantity","Debit Quantity","Balance After Transaction","History Description"\n'
PUR = '"1","NIBLSF","{}","{}","-","0","CA-Rearrangement          00009000   PUR {} CREDIT  "\n'
MEROSHARE = (HEAD
             + '"1","NIBLSF","2024-06-20","17","-","614.0","CA-Rearrangement   00009000     DREP 2081-82 CREDIT  "\n'
             + PUR.format("2024-04-04", "200", "18-03-2024") + PUR.format("2024-04-04", "200", "18-03-2024")
             + PUR.format("2024-02-13", "197", "11-02-2024")
             + '"5","NABIL","2024-02-13","10","-","10","ON-CR TD:1 TX:2 3 SET:4"\n'
             + '"6","CSBY","2025-10-30","100","-","100.0","INITIAL PUBLIC OFFERING   00000100 IPO-CSY-MF-82_83 CREDIT  "\n')
# The purchase uses the NAV published before the purchase date, not that day's
HISTORY = {"2024-02-10": 10.10, "2024-02-11": 10.04, "2024-03-17": 9.95, "2024-03-18": 9.97}


def none_saved(_):
    return []


def read(text, symbol="NIBLSF", saved=none_saved, history=HISTORY):
    return sf.read_file(text, symbol, saved, lambda s: history)


def test_statement_is_read_exactly():
    out = read(STATEMENT)
    assert out["source"] == "statement"
    fund = out["funds"][0]
    assert [(e["date"], e["nav"], e["units"], e["charge"]) for e in fund["entries"]] == [
        ("2024-02-11", 10.10, 197.52, 5.0), ("2024-03-18", 9.95, 200.5, 5.0), ("2024-03-18", 9.95, 200.5, 5.0)]
    assert fund["problems"] == [] and fund["fits"] is True


def test_statement_of_another_fund_is_noticed():
    other = {d: n + 1 for d, n in HISTORY.items()}
    assert read(STATEMENT, history=other)["funds"][0]["fits"] is False
    assert read(STATEMENT, history={})["funds"][0]["fits"] is None


def test_statement_line_that_does_not_add_up_is_a_problem():
    out = read(STATEMENT.replace('"197.52"', '"179.52"'))["funds"][0]
    assert len(out["entries"]) == 2
    assert out["problems"] == [{"date": "2024-02-11", "units": 179.52, "reason": "figures"}]


def test_meroshare_gives_the_same_instalments_as_the_statement():
    out = read(MEROSHARE, symbol=None)
    assert out["source"] == "meroshare"
    assert [f["symbol"] for f in out["funds"]] == ["NIBLSF"]  # not the share, not the fund IPO
    fund = out["funds"][0]
    keys = ("date", "nav", "units", "charge")
    worked = [tuple(e[k] for k in keys) for e in fund["entries"] if e["kind"] == "instalment"]
    assert worked == [tuple(e[k] for k in keys) for e in read(STATEMENT)["funds"][0]["entries"]]
    assert fund["balance"] == 614
    dividend = [e for e in fund["entries"] if e["kind"] == "dividend_units"]
    assert dividend == [{"kind": "dividend_units", "date": "2024-06-20", "units": 17.0,
                         "fiscalYear": "2081/82", "origin": "meroshare"}]


def test_gap_in_published_navs_uses_a_nearby_one_only_for_a_known_amount():
    gap = {**HISTORY, "2025-09-07": 10.46, "2025-09-15": 10.33}
    text = MEROSHARE + PUR.format("2025-10-30", "193", "14-09-2025")
    entries = read(text, None, history=gap)["funds"][0]["entries"]
    assert (entries[-1]["nav"], entries[-1]["units"]) == (10.33, 193.12)
    # On its own there is no known amount to check against, so it is not guessed
    alone = read(HEAD + PUR.format("2025-10-30", "193", "14-09-2025"), None, history=gap)["funds"][0]
    assert alone["entries"] == []
    assert alone["problems"] == [{"date": "2025-09-14", "units": 193.0, "reason": "nav"}]


def test_without_published_navs_nothing_is_made_up():
    fund = read(MEROSHARE, None, history={})["funds"][0]
    assert [e["kind"] for e in fund["entries"]] == ["dividend_units"]
    assert {p["reason"] for p in fund["problems"]} == {"no_history"}


def test_units_leaving_the_account_are_reported():
    sold = '"0","NIBLSF","2024-07-01","-","100","514","CA-Rearrangement  00009000  RED CREDIT"\n'
    fund = read(MEROSHARE + sold, None)["funds"][0]
    assert {"date": "2024-07-01", "units": 100.0, "reason": "units_out"} in fund["problems"]


def test_either_file_after_the_other_adds_nothing_twice():
    db = {"holdings": [], "transactions": []}

    def saved(symbol):
        return ss._rows_for(symbol, db["transactions"])

    first = read(MEROSHARE, None, saved)["funds"][0]["entries"]
    se.add_entries(db, "NIBLSF", "Fund", first, None, None, date(2026, 12, 16), whole=True)
    assert db["holdings"][0]["quantity"] == 197 + 200 + 200 + 17  # the Meroshare balance
    for text in (STATEMENT, MEROSHARE):
        again = read(text, "NIBLSF", saved)["funds"][0]
        assert again["entries"] == [] and again["problems"] == []
        assert again["already"] in (3, 4)
    # A third purchase on a day that already has two is new
    more = read(STATEMENT + '"4","2024-03-18","9.95","200.50","1994.97","5.00","1999.97"\n', saved=saved)
    assert len(more["funds"][0]["entries"]) == 1


def test_purchase_typed_in_by_hand_is_no_longer_a_problem():
    row = {"kind": "instalment", "date": "2025-09-14", "units": 193.12}
    fund = sf.read_file(HEAD + PUR.format("2025-10-30", "193", "14-09-2025"), None, lambda s: [row], lambda s: {})
    assert fund["funds"][0]["problems"] == []


@pytest.mark.parametrize("text,code", [
    ("", "empty"), (None, "empty"), ("a,b\n1,2\n", "unknown"), ("x" * 2_000_001, "too_big"),
    ('Scrip Name,WACC Calculated Quantity,WACC Rate\nAAA,1,2\n', "unknown"),
    (HEAD + '"5","NABIL","2024-02-13","10","-","10","ON-CR TD:1"\n', "no_entries"),
], ids=["empty", "none", "other columns", "too big", "holdings report", "no fund"])
def test_files_that_cannot_be_used(text, code):
    with pytest.raises(sf.FileError) as e:
        read(text)
    assert e.value.code == code


def test_statement_needs_a_fund():
    with pytest.raises(sf.FileError) as e:
        read(STATEMENT, symbol="NABIL")
    assert e.value.code == "no_fund"


def test_fund_ipo_alone_is_not_a_sip():
    tx = [{"type": "BUY", "symbol": "CSBY", "quantity": 100, "price": 10.0, "date": "2025-10-30", "source": "meroshare: IPO"}]
    out = ss.build_summary({"holdings": [{"symbol": "CSBY", "quantity": 100, "avgCost": 10}], "transactions": tx}, {})
    assert out["funds"] == []
    assert next(s for s in out["supported"] if s["symbol"] == "CSBY")["recordedUnits"] == 100


# NAV table

def test_nav_table_uses_meroshare_symbols():
    rows = {"data": [
        {"symbol": "NMBSBF", "daily_nav_price": "10.26", "daily_date": "2026-12-10"},
        {"symbol": "CSBY", "daily_nav_price": "9.9", "daily_date": "2026-12-10"},
        {"symbol": "SSIS", "daily_nav_price": None, "daily_date": None},
        {"symbol": "KDBY", "daily_nav_price": "10", "daily_date": "2026-12-10"},
    ]}
    assert of.parse_table(rows) == {"NMBSBFE": {"nav": 10.26, "date": "2026-12-10"}, "CSBY": {"nav": 9.9, "date": "2026-12-10"}}


def test_newer_nav_replaces_older_and_change_is_only_from_a_recent_one(tmp_path):
    db = {"CSBY": {"nav": 9.8, "navDate": "2026-12-09", "eps": 1}, "SSIS": {"nav": 10, "navDate": "01/12/2026"},
          "NIBLSF": {"nav": 10.2, "navDate": "15/12/2026"}}
    path = tmp_path / "f.json"
    path.write_text(json.dumps(db))
    navs = {"CSBY": {"nav": 9.9, "date": "2026-12-10"}, "SSIS": {"nav": 11, "date": "2026-12-14"},
            "NIBLSF": {"nav": 10.14, "date": "2026-12-15"}, "MSIP": {"nav": 11.55, "date": "2026-12-14"}}
    assert of.save_navs(navs, str(path)) is True
    out = json.loads(path.read_text())
    assert (out["CSBY"]["nav"], out["CSBY"]["navChange"], out["CSBY"]["eps"]) == (9.9, 0.1, 1)
    assert (out["SSIS"]["nav"], out["SSIS"]["navChange"]) == (11, None)
    assert out["NIBLSF"] == db["NIBLSF"]  # same day, the fund manager's own figure stays
    assert out["MSIP"]["navChange"] is None
    before = copy.deepcopy(out)
    assert of.save_navs(navs, str(path)) is False
    assert json.loads(path.read_text()) == before
