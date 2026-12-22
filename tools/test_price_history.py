"""Offline tests for tools/fetch_price_history.py (no network)."""
import os
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.fetch_price_history import compare_closes, parse_tv, validate

# 2024-01-01 05:45 UTC == 11:30 NPT (NEPSE opens 11:00 NPT)
D1 = 1704087900
DAY = 86400


def test_parse_tv_converts_and_sorts():
    payload = {"s": "ok", "t": [D1 + DAY, D1], "o": [11, 10], "h": [12, 11],
               "l": [10, 9], "c": [11.5, 10.5], "v": [200, 100]}
    rows = parse_tv(payload)
    assert rows == [
        ["2024-01-01", 10.0, 11.0, 9.0, 10.5, 100.0],
        ["2024-01-02", 11.0, 12.0, 10.0, 11.5, 200.0],
    ]


def test_parse_tv_post_2018_stamp_keeps_trading_date():
    # Provider stamps post-2018 bars at 20:45 UTC (02:30 NPT next day).
    # Sunday 2023-12-31 20:45 UTC must stay Sunday 2023-12-31, not become Monday.
    ts = 1704055500
    rows = parse_tv({"t": [ts], "o": [1], "h": [1], "l": [1], "c": [1], "v": [1]})
    assert rows[0][0] == "2023-12-31"


def test_parse_tv_no_data_and_empty():
    assert parse_tv({"s": "no_data"}) == []
    assert parse_tv({"s": "ok", "t": []}) == []
    assert parse_tv(None) == []


def test_parse_tv_duplicate_date_keeps_last():
    payload = {"t": [D1, D1 + 60], "o": [1, 2], "h": [1, 2], "l": [1, 2], "c": [1, 2], "v": [1, 2]}
    rows = parse_tv(payload)
    assert len(rows) == 1 and rows[0][4] == 2.0


def test_parse_tv_rejects_ragged_columns():
    with pytest.raises(ValueError):
        parse_tv({"t": [D1, D1 + DAY], "o": [1], "h": [1, 1], "l": [1, 1], "c": [1, 1]})


def test_validate_clean_series():
    rows = [["2024-01-01", 10, 11, 9, 10.5, 100], ["2024-01-02", 10, 12, 10, 11, 50]]
    assert validate(rows) == []


def test_validate_flags_bad_bars():
    rows = [
        ["2024-01-02", 10, 11, 9, 10, 1],
        ["2024-01-01", 10, 11, 9, 10, 1],   # out of order
        ["2024-01-03", 10, 9, 11, 10, 1],   # high < low
        ["2024-01-04", 10, 11, 9, 12, 1],   # close above high
        ["2024-01-05", 10, 11, 9, 0, 1],    # zero close
    ]
    issues = validate(rows)
    assert len(issues) == 4
    assert any("not strictly after" in i for i in issues)
    assert any("high 9 < low 11" in i for i in issues)
    assert any("outside" in i for i in issues)
    assert any("non-positive" in i for i in issues)


def test_compare_closes():
    a = [["2024-01-01", 0, 0, 0, 100, 0], ["2024-01-02", 0, 0, 0, 102, 0], ["2024-01-03", 0, 0, 0, 50, 0]]
    b = [["2024-01-01", 0, 0, 0, 100, 0], ["2024-01-02", 0, 0, 0, 100, 0]]
    r = compare_closes(a, b)
    assert r["common_days"] == 2
    assert r["only_in_primary"] == 1
    assert r["only_in_secondary"] == 0
    assert r["median_abs_diff_pct"] == 1.0
    assert r["days_over_1pct"] == 1


def test_compare_closes_no_overlap():
    assert compare_closes([], [["2024-01-01", 0, 0, 0, 1, 0]]) == {"common_days": 0}


def test_current_price_prefers_strictly_newer_fundamentals(monkeypatch):
    from tools import portfolio_common as pc

    monkeypatch.setattr(pc, "latest_close", lambda s: (205.1, "2026-11-06"))

    # Strictly newer lastTradeDate overrides older db/prices close
    assert pc.current_price(
        "NABIL", 100.0, {"NABIL": {"ltp": 556.3, "lastTradeDate": "2026-11-25"}}
    ) == (556.3, "fundamentals_ltp")

    # Falls back to capturedAt when lastTradeDate is absent
    assert pc.current_price(
        "NABIL", 100.0, {"NABIL": {"ltp": 556.3, "capturedAt": "2026-11-25T10:00:00"}}
    ) == (556.3, "fundamentals_ltp")

    # Handles DD/MM/YYYY date format and nav / last_traded_price keys
    assert pc.current_price(
        "NIBLSF", 10.0, {"NIBLSF": {"nav": 10.85, "lastTradeDate": "24/11/2026"}}
    ) == (10.85, "fundamentals_nav")
    assert pc.current_price(
        "XYZ", 10.0, {"XYZ": {"last_traded_price": 220.0, "lastTradeDate": "2026-11-07"}}
    ) == (220.0, "fundamentals_last_traded_price")

    # Equal or older fundamentals date keeps price_history
    assert pc.current_price(
        "NABIL", 100.0, {"NABIL": {"ltp": 999.0, "lastTradeDate": "2026-11-06"}}
    ) == (205.1, "price_history")
    assert pc.current_price(
        "NABIL", 100.0, {"NABIL": {"ltp": 999.0, "lastTradeDate": "2026-11-01", "capturedAt": "2026-11-25"}}
    ) == (205.1, "price_history")


def test_current_price_fallback_without_price_history(monkeypatch):
    from tools import portfolio_common as pc

    monkeypatch.setattr(pc, "latest_close", lambda s: (None, None))
    assert pc.current_price("NABIL", 100.0, {"NABIL": {"ltp": 556.3}}) == (556.3, "ltp")
    assert pc.current_price("NABIL", 100.0, {}) == (100.0, "cost")


def test_recompute_ratios_uses_newer_source(monkeypatch):
    from tools import portfolio_common as pc

    monkeypatch.setattr(pc, "latest_close", lambda s: (205.1, "2026-11-06"))

    newer_rec = {"eps": 10.0, "bookValue": 100.0, "ltp": 250.0, "lastTradeDate": "2026-11-25"}
    pc.recompute_ratios("NABIL", newer_rec)
    assert newer_rec["ratioPrice"] == 250.0
    assert newer_rec["ratioPriceDate"] == "2026-11-25"
    assert newer_rec["peRatio"] == 25.0
    assert newer_rec["pbRatio"] == 2.5

    same_day_rec = {"eps": 10.0, "bookValue": 100.0, "ltp": 250.0, "lastTradeDate": "2026-11-06"}
    pc.recompute_ratios("NABIL", same_day_rec)
    assert same_day_rec["ratioPrice"] == 205.1
    assert same_day_rec["ratioPriceDate"] == "2026-11-06"
    assert same_day_rec["peRatio"] == 20.51


def test_scrape_fundamentals_direct_extracts_ltp_and_merges():
    from tools.scrape_fundamentals_direct import extract_fundamentals

    fields = extract_fundamentals({
        "masterData": {"eps": 20.0, "book_value": 150.0},
        "latestPrice": {
            "close": 556.3,
            "today_price": 555.0,
            "created_at": "2026-11-25T09:14:59.000000Z",
            "actual_volume": 49354,
            "turn_over": 27439240.9,
        },
    })
    assert fields["ltp"] == 556.3
    assert fields["lastTradeDate"] == "2026-11-25"

    # Missing/zero latestPrice omits ltp so existing merged ltp is preserved
    empty_fields = extract_fundamentals({"masterData": {"eps": 20.0}, "latestPrice": {"close": 0}})
    assert "ltp" not in empty_fields
    existing = {"ltp": 500.0}
    existing.update(empty_fields)
    assert existing["ltp"] == 500.0
