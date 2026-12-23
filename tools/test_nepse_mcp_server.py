"""
Tests for tools/nepse_mcp_server.py (MCP stdio JSON-RPC 2.0 protocol and tools).
"""

import json
import os
import subprocess
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import nepse_mcp_server as srv  # noqa: E402


def test_initialize_and_tools_list():
    init = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
    assert init["result"]["protocolVersion"] == "2025-03-26"
    assert init["result"]["serverInfo"]["name"] == "nepse-insight"

    assert srv.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    listing = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {t["name"] for t in listing["result"]["tools"]}
    expected = {
        "get_portfolio_summary",
        "get_portfolio_health",
        "get_portfolio_risk",
        "get_portfolio_optimization",
        "get_realized_gains",
        "get_sip_summary",
        "get_sector_leaders",
        "get_company_profile",
        "get_dividends",
        "get_recent_news",
        "simulate_deployment",
    }
    assert expected == names


def _call_tool(name: str, arguments: dict, req_id: int = 10) -> dict:
    resp = srv.handle_request({
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })
    assert resp["result"]["isError"] is False, f"{name} failed: {resp}"
    return json.loads(resp["result"]["content"][0]["text"])


def test_freshest_price_picks_most_recent_source(monkeypatch):
    price, pdate, src = srv._freshest_price("NABIL")
    assert price is not None and price > 0
    assert pdate is not None and pdate >= "2026-11-25"
    assert src in ("price_history", "fundamentals.ltp", "fundamentals.last_traded_price", "fundamentals.nav", "fundamentals_archive")

    # Fundamentals (2026-11-25) beats stale price_history (2026-11-06)
    monkeypatch.setattr(srv.pc, "latest_close", lambda sym: (549.0, "2026-11-06") if sym == "SYNTH_STALE" else (None, None))
    p1, d1, s1 = srv._freshest_price(
        "SYNTH_STALE",
        fundamentals={"SYNTH_STALE": {"ltp": 556.3, "capturedAt": "2026-11-25"}},
        archive={"snapshots": []},
    )
    assert (p1, d1, s1) == (556.3, "2026-11-25", "fundamentals.ltp")

    # Tie on identical date prefers price_history > fundamentals > archive
    p_tie, d_tie, s_tie = srv._freshest_price(
        "SYNTH_STALE",
        fundamentals={"SYNTH_STALE": {"ltp": 556.3, "capturedAt": "2026-11-06"}},
        archive={"snapshots": [{"ltp_at_capture": 550.0, "captured_at": "2026-11-06"}]},
    )
    assert (p_tie, d_tie, s_tie) == (549.0, "2026-11-06", "price_history")

    # Synthetic archive fresher than fundamentals
    p2, d2, s2 = srv._freshest_price(
        "SYNTH_TEST",
        fundamentals={"SYNTH_TEST": {"nav": 11.2, "lastTradeDate": "24/11/2026"}},
        archive={"snapshots": [{"ltp_at_capture": 11.8, "captured_at": "2026-11-26"}]},
    )
    assert (p2, d2, s2) == (11.8, "2026-11-26", "fundamentals_archive")

    # Synthetic fundamentals DD/MM/YYYY fresher than archive
    p3, d3, s3 = srv._freshest_price(
        "SYNTH_TEST",
        fundamentals={"SYNTH_TEST": {"last_traded_price": 10.5, "lastTradeDate": "27/11/2026"}},
        archive={"snapshots": [{"ltp_at_capture": 10.1, "captured_at": "2026-11-25"}]},
    )
    assert (p3, d3, s3) == (10.5, "2026-11-27", "fundamentals.last_traded_price")


def test_tool_calls_return_valid_json_without_errors():
    calls = [
        ("get_portfolio_summary", {}),
        ("get_portfolio_health", {"refresh": False}),
        ("get_portfolio_risk", {}),
        ("get_portfolio_optimization", {}),
        ("get_realized_gains", {}),
        ("get_sip_summary", {}),
        ("get_sector_leaders", {"top_n": 2, "sector": "Commercial Bank"}),
        ("get_company_profile", {"symbol": "NABIL"}),
        ("get_dividends", {"symbol": "NABIL"}),
        ("get_recent_news", {"days": 90, "limit": 5}),
        ("simulate_deployment", {"budget": 100000, "candidates": ["SCB", "SAHAS"]}),
    ]
    for idx, (name, arguments) in enumerate(calls, start=10):
        payload = _call_tool(name, arguments, req_id=idx)
        assert isinstance(payload, dict)

    summary = _call_tool("get_portfolio_summary", {})
    nabil_row = next(h for h in summary["holdings"] if h["symbol"] == "NABIL")
    assert nabil_row["priceDate"] >= "2026-11-25"
    assert nabil_row["priceSource"] in ("price_history", "fundamentals.ltp", "fundamentals.last_traded_price", "fundamentals.nav", "fundamentals_archive")

    div_payload = _call_tool("get_dividends", {"symbol": "NABIL"}, req_id=99)
    assert div_payload["fiscalYear"] == "082-083"


def test_get_company_profile_batch_and_compact():
    full = _call_tool("get_company_profile", {"symbol": "NABIL"})
    assert full["symbol"] == "NABIL"
    assert full["effectivePrice"] > 0
    assert full["peRatio"] is not None and full["pbRatio"] is not None
    assert "fundamentals" in full
    assert len(full["recentQuarters"]) <= 8

    batch = _call_tool("get_company_profile", {"symbols": ["NABIL", "SCB", "SAHAS"]})
    assert batch["compact"] is True
    assert batch["count"] == 3
    assert [p["symbol"] for p in batch["profiles"]] == ["NABIL", "SCB", "SAHAS"]
    for prof in batch["profiles"]:
        assert prof["effectivePrice"] > 0
        assert prof["effectivePriceDate"] is not None
        assert len(prof["recentQuarters"]) <= 2
        assert "fundamentals" not in prof
        assert "sectorMedians" in prof
        assert "latestDividend" in prof
        assert "recentNews" in prof

    too_many = _call_tool("get_company_profile", {"symbols": [f"SYM{i}" for i in range(21)]})
    assert "error" in too_many


def _notice_for_scb(monkeypatch, closes_in: int):
    """One notice naming two companies and filed under SONA only, dated around today, so the
    tests do not expire. SCB's own dividend row has no book closure date."""
    day = lambda n: (date.today() + timedelta(days=n)).isoformat()
    event = {"symbol": "SONA", "event_type": "book_closure", "date": day(closes_in - 1), "action_date": day(closes_in - 1),
             "action_kind": "last_buy_day", "link": "https://example.test/notice",
             "headline": "Reminder! Last Day to Grab Dividend Proposed by Sonapur Minerals and Oil Limited And Standard Chartered Bank",
             "fields": {"book_close_date": day(closes_in), "purpose": "dividend", "fiscal_year": "2082/83"}}
    row = lambda **k: {"fiscalYear": "082-083", "bonusPercent": 0.0, "cashPercent": 16.0, "totalPercent": 16.0,
                       "bookClosureDateAD": "", "bookClosureDateBS": "", "status": "-1", **k}
    companies = {"SCB": ("Standard Chartered Bank Nepal Limited", row()),
                 "NABIL": ("Nabil Bank Limited", row(status="Closed", bookClosureDateAD=day(-60))),
                 "API": ("API Power Company Limited", row(status="0", bookClosureDateAD=day(-20))),
                 "HDL": ("Himalayan Distillery Limited", row(status="0", bookClosureDateAD=day(20)))}
    fake = {"news_events.json": {"events": [event]},
            "dividend_data.json": {s: {"symbol": s, "companyName": n, "dividends": [r]} for s, (n, r) in companies.items()}}
    real = srv._read_json
    monkeypatch.setattr(srv, "_read_json", lambda path, default=None: fake.get(os.path.basename(path)) or real(path, default))


def test_passed_book_closure_is_not_open_whatever_the_status_says(monkeypatch):
    _notice_for_scb(monkeypatch, closes_in=-3)
    symbols = lambda status: {c["symbol"] for c in _call_tool("get_dividends", {"status": status, "limit": 100})["companies"]}
    assert symbols("open") == {"HDL"}
    assert symbols("closed") == {"SCB", "NABIL", "API"}      # SCB's date comes from the news notice
    scb = _call_tool("get_dividends", {"symbol": "SCB", "status": "closed"})["companies"][0]["dividends"][0]
    assert scb["bookClosureDateAD"] and scb["bookClosureSource"] == "news"


def test_no_real_dividend_is_open_after_its_book_closed():
    for c in _call_tool("get_dividends", {"status": "open", "limit": 100})["companies"]:
        for d in c["dividends"]:
            assert not d["bookClosureDateAD"] or d["bookClosureDateAD"] >= date.today().isoformat(), c["symbol"]


def test_get_dividends_open_yield_sort_and_book_closure_warning(monkeypatch):
    _notice_for_scb(monkeypatch, closes_in=1)
    open_divs = _call_tool("get_dividends", {"status": "open", "sort_by": "total_yield", "limit": 100})
    assert open_divs["status"] == "open"
    assert open_divs["sortBy"] == "total_yield"
    assert open_divs["returnedCount"] <= 100
    open_syms = {c["symbol"] for c in open_divs["companies"]}
    assert "NABIL" not in open_syms
    assert "SCB" in open_syms

    # Verify descending total_yield ordering
    yields = [
        max(d["estTotalYieldPct"] for d in c["dividends"] if d.get("estTotalYieldPct") is not None)
        for c in open_divs["companies"]
        if any(d.get("estTotalYieldPct") is not None for d in c["dividends"])
    ]
    assert yields == sorted(yields, reverse=True)

    closed_divs = _call_tool("get_dividends", {"status": "closed", "symbol": "NABIL"})
    assert closed_divs["count"] == 1

    # Verify SCB inherits multi-company book_closure warning tagged under SONA + exact yield formula
    scb_res = _call_tool("get_dividends", {"symbol": "SCB", "status": "open"})
    assert scb_res["count"] == 1
    scb_co = scb_res["companies"][0]
    assert any("Standard Chartered Bank" in w["headline"] for w in scb_co["bookClosureWarnings"])
    d0 = scb_co["dividends"][0]
    p = d0["refPrice"]
    expected_cash_y = round((d0["cashPercent"] / p) * 100.0, 2)
    expected_net_y = round(expected_cash_y * 0.95, 2)
    expected_tot_y = round(((d0["cashPercent"] + (d0["bonusPercent"] / 100.0) * p) / p) * 100.0, 2)
    assert d0["cashYieldPct"] == expected_cash_y
    assert d0["netCashYieldPct"] == expected_net_y
    assert d0["estTotalYieldPct"] == expected_tot_y

    bc_sorted = _call_tool("get_dividends", {"status": "open", "sort_by": "book_closure", "limit": 10})
    assert bc_sorted["returnedCount"] <= 10
    assert bc_sorted["companies"][0]["dividends"][0]["bookClosureDateAD"] != "" or bc_sorted["companies"][0]["bookClosureWarnings"]


def test_simulate_deployment(monkeypatch):
    _notice_for_scb(monkeypatch, closes_in=1)
    sim = _call_tool("simulate_deployment", {
        "budget": 100000,
        "candidates": ["SCB", "SAHAS"],
    })
    assert sim["budget"] == 100000.0
    assert sim["totalCashNeeded"] <= 100000.0
    assert sim["remainingBuffer"] >= 0.0
    assert sim["overBudget"] is False
    assert len(sim["orders"]) == 2
    for order in sim["orders"]:
        assert order["shares"] > 0 and order["shares"] % 10 == 0
        assert order["refPrice"] > 0
        assert order["estFeesAndDp"] == round(order["grossEquity"] * 0.004 + 25.0, 2)
        assert order["postBuyWeightPct"] > 0
        assert order["postBuySectorWeightPct"] > 0
    scb_order = next(o for o in sim["orders"] if o["symbol"] == "SCB")
    assert scb_order["fy082_083_dividend"] is not None
    assert scb_order["bookClosureWarning"] is not None

    odd = _call_tool("simulate_deployment", {
        "budget": 50000,
        "candidates": [{"symbol": "SCB", "shares": 15}],
    })
    assert odd["orders"][0]["oddLotWarning"] is not None

    bad = _call_tool("simulate_deployment", {"budget": 0, "candidates": ["SCB"]})
    assert "error" in bad


def test_stdio_subprocess_roundtrip():
    script = os.path.join(TOOLS_DIR, "nepse_mcp_server.py")
    requests = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_portfolio_summary", "arguments": {}}}),
        json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_company_profile", "arguments": {"symbols": ["NABIL", "SCB"]}}}),
        json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_dividends", "arguments": {"status": "open", "sort_by": "total_yield", "limit": 5}}}),
        json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "simulate_deployment", "arguments": {"budget": 100000, "candidates": ["SCB", "SAHAS"]}}}),
    ]) + "\n"
    proc = subprocess.run(
        [sys.executable, script],
        input=requests,
        text=True,
        capture_output=True,
        cwd=ROOT,
        timeout=30,
        check=True,
    )
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert [l["id"] for l in lines] == [1, 2, 3, 4, 5, 6]
    assert len(lines[1]["result"]["tools"]) == 11
    for resp in lines[2:]:
        assert resp["result"]["isError"] is False
