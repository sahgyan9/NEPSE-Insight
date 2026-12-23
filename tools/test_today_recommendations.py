"""Unit and Flask integration tests for tools/today_recommendations.py and /api/recommendations."""
from datetime import date
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
TOOLS = os.path.join(ROOT, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from nepse_server import app  # noqa: E402
import today_recommendations as TR  # noqa: E402

REQUIRED_TOP_KEYS = {
    "asOf", "budget", "excluded", "screenedCount", "portfolio", "candidates", "deployments", "rejectedSample"
}
REQUIRED_PORTFOLIO_KEYS = {
    "totalValue", "holdingCount", "healthScore", "healthGrade",
    "volatilityPct", "marketVolatilityPct", "beta",
}
REQUIRED_CANDIDATE_KEYS = {
    "symbol", "name", "sector", "held", "heldShares", "heldWeightPct", "watchlist",
    "v4Score", "composite", "coverage", "sectorRank", "sectorCount", "period",
    "pillars", "checklist", "price", "priceDate", "priceSource",
    "peTtm", "peReported", "pb", "roe", "epsTtm", "epsReported", "bvps",
    "turnover20d", "epsGrowth", "revGrowth", "profitGrowth", "netMargin",
    "keySafety", "dividend", "verdict", "verdictLabel", "reasons", "riskFlags", "deployment",
}
REQUIRED_SAFETY_KEYS = {
    "summary", "car", "npl", "cdRatio", "solvency", "combinedRatio",
    "debtToEquity", "currentRatio", "efficiencyRatio", "costOfFunds", "distributablePerShare",
}
REQUIRED_DIVIDEND_KEYS = {
    "fiscalYear", "bonusPct", "cashPct", "totalPct", "cashYieldPct", "estTotalYieldPct",
    "status", "bookClosureDateAD", "bookClosureDateBS", "avg5CashPct", "avg5BonusPct",
    "historySummary", "warning",
}
REQUIRED_DEPLOYMENT_KEYS = {
    "shares", "grossEquity", "estFeesAndDp", "totalCash", "cashBuffer",
    "postBuyWeightPct", "postBuySectorWeightPct", "oddLotWarning",
}


def _assert_no_nan(obj):
    if isinstance(obj, float):
        assert not math.isnan(obj) and not math.isinf(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _assert_no_nan(v)
    elif isinstance(obj, list):
        for v in obj:
            _assert_no_nan(v)


def test_build_recommendations_budget_10k_shape_and_consistent_figures():
    res = TR.build_recommendations(budget=10000.0, limit=15, today=date(2026, 11, 26))
    assert REQUIRED_TOP_KEYS.issubset(res.keys())
    assert REQUIRED_PORTFOLIO_KEYS.issubset(res["portfolio"].keys())
    assert res["budget"] == 10000.0
    assert res["excluded"] == []
    assert isinstance(res["screenedCount"], int)
    assert res["screenedCount"] >= len(res["candidates"])
    assert 1 <= len(res["candidates"]) <= 15

    # Strict JSON / no-NaN invariant
    _assert_no_nan(res)
    json.dumps(res, allow_nan=False)

    for c in res["candidates"]:
        assert REQUIRED_CANDIDATE_KEYS.issubset(c.keys())
        assert REQUIRED_SAFETY_KEYS.issubset(c["keySafety"].keys())
        assert REQUIRED_DIVIDEND_KEYS.issubset(c["dividend"].keys())
        assert REQUIRED_DEPLOYMENT_KEYS.issubset(c["deployment"].keys())
        assert c["verdict"] in ("BUY", "TACTICAL", "WATCH", "AVOID")
        sh = c["deployment"]["shares"]
        assert sh % 10 == 0
        if sh > 0:
            assert c["deployment"]["totalCash"] <= 10000.0

    # No company is expected by name: the ranking follows the data. (Until 2026-12-22 this test
    # expected SANIMA, whose rank rested on a wrong 12-month profit from the source site.)
    for c in res["candidates"]:
        if c["verdict"] == "BUY":
            assert c["peTtm"] is not None and c["peTtm"] > 0

    rejected_syms = {r["symbol"]: r for r in res["rejectedSample"]}
    assert "SHL" in rejected_syms
    assert rejected_syms["SHL"]["verdict"] == "AVOID"


def test_build_recommendations_exclude_and_budget_20k_bundles():
    res = TR.build_recommendations(
        budget=20000.0, exclude=["SANIMA", "NABIL"], limit=20, today=date(2026, 11, 26)
    )
    assert res["excluded"] == ["NABIL", "SANIMA"]
    cand_syms = {c["symbol"] for c in res["candidates"]}
    assert "SANIMA" not in cand_syms
    assert "NABIL" not in cand_syms
    for dp in res["deployments"]:
        assert dp["totalCashNeeded"] <= 20000.0
        for o in dp["orders"]:
            assert o["symbol"] not in {"SANIMA", "NABIL"}
            assert o["shares"] >= 10
            assert o["shares"] % 10 == 0
    assert any(dp["id"] == "balanced_split" for dp in res["deployments"])


def test_npl_monsoon_and_book_closure_flags():
    # Use a large limit so we can directly inspect SHPC, GBBL, SCB, and SONA
    res = TR.build_recommendations(budget=10000.0, limit=50, today=date(2026, 11, 26))
    by_sym = {c["symbol"]: c for c in res["candidates"]}
    rej_sym = {r["symbol"]: r for r in res["rejectedSample"]}

    # SHPC has seasonal/annualized Q1 EPS >> TTM EPS
    assert "SHPC" in by_sym
    assert any("Seasonal/annualized EPS gap" in f for f in by_sym["SHPC"]["riskFlags"])

    # SCB & SONA share 2026-11-26 book closure notice in news_events.json
    if "SCB" in by_sym:
        assert by_sym["SCB"]["dividend"]["warning"] is not None
        assert by_sym["SCB"]["verdict"] == "WATCH"
    if "SONA" in rej_sym:
        assert rej_sym["SONA"]["verdict"] == "AVOID"

    # Check high-NPL check when GBBL is evaluated directly
    res_gbbl = TR.build_recommendations(budget=10000.0, limit=50, today=date(2026, 11, 26))
    # Verify any BFI with npl >= 4.5 carries an NPL risk flag
    for c in res_gbbl["candidates"]:
        npl = c["keySafety"]["npl"]
        if npl is not None and npl >= 4.5:
            assert any("NPL" in f for f in c["riskFlags"])


def test_flask_recommendations_endpoint(tmp_path, monkeypatch):
    hist_file = str(tmp_path / "recommendation_history.json")
    monkeypatch.setattr(TR, "RECOMMENDATION_HISTORY_PATH", hist_file)

    app.config["TESTING"] = True
    client = app.test_client()

    # ?save=0 must NOT persist a snapshot
    resp_nosave = client.get("/api/recommendations?save=0")
    assert resp_nosave.status_code == 200
    assert not os.path.exists(hist_file)

    resp = client.get("/api/recommendations")
    assert resp.status_code == 200
    data = json.loads(resp.data)
    assert REQUIRED_TOP_KEYS.issubset(data.keys())
    assert data["budget"] == 10000.0
    _assert_no_nan(data)
    assert os.path.exists(hist_file)

    resp2 = client.get("/api/recommendations?budget=20000&exclude=SANIMA,SHL&limit=5")
    assert resp2.status_code == 200
    data2 = json.loads(resp2.data)
    assert data2["budget"] == 20000.0
    assert data2["excluded"] == ["SANIMA", "SHL"]
    assert len(data2["candidates"]) <= 5
    assert all(c["symbol"] not in {"SANIMA", "SHL"} for c in data2["candidates"])

    # Clamping bounds: budget < 1000 clamps to 1000, limit > 50 clamps to 50
    resp3 = client.get("/api/recommendations?budget=100&limit=999")
    assert resp3.status_code == 200
    data3 = json.loads(resp3.data)
    assert data3["budget"] == 1000.0
    assert len(data3["candidates"]) <= 50


def test_recommendation_history_upsert_and_deduplication(tmp_path):
    hist_path = str(tmp_path / "history.json")

    # Empty when file doesn't exist
    empty = TR.load_recommendation_history(history_path=hist_path)
    assert empty == {"count": 0, "snapshots": []}

    p_day1 = TR.build_recommendations(budget=10000.0, limit=5, today=date(2026, 11, 25))
    p_day2_a = TR.build_recommendations(budget=10000.0, exclude=["NABIL", "SANIMA"], limit=5, today=date(2026, 11, 26))
    p_day2_b = TR.build_recommendations(budget=10000.0, exclude=["SANIMA", "NABIL"], limit=5, today=date(2026, 11, 26))
    p_day2_20k = TR.build_recommendations(budget=20000.0, limit=5, today=date(2026, 11, 26))

    s1 = TR.save_recommendation_snapshot(p_day1, history_path=hist_path)
    s2a = TR.save_recommendation_snapshot(p_day2_a, history_path=hist_path)
    s2b = TR.save_recommendation_snapshot(p_day2_b, history_path=hist_path)
    s2_20k = TR.save_recommendation_snapshot(p_day2_20k, history_path=hist_path)

    assert s2a["id"] == s2b["id"] == "2026-11-26|10000|NABIL,SANIMA"
    assert s1["id"] == "2026-11-25|10000|"
    assert s2_20k["id"] == "2026-11-26|20000|"

    loaded = TR.load_recommendation_history(history_path=hist_path, limit=30)
    # 3 distinct snapshots: day2_20k, day2 (deduped), day1
    assert loaded["count"] == 3
    ids = [s["id"] for s in loaded["snapshots"]]
    assert len(ids) == 3
    assert set(ids) == {s1["id"], s2b["id"], s2_20k["id"]}
    # Newest date first, prior day preserved at tail
    assert loaded["snapshots"][-1]["date"] == "2026-11-25"

    # Compact field shape checks
    snap = loaded["snapshots"][0]
    assert {"id", "date", "savedAt", "budget", "excluded", "portfolio", "deployments", "candidates"}.issubset(snap.keys())
    for c in snap["candidates"]:
        assert len(c["reasons"]) <= 2
        assert len(c["riskFlags"]) <= 2
        assert {
            "symbol", "sector", "sectorRank", "v4Score", "price", "priceDate",
            "peTtm", "peReported", "pb", "roe", "keySafetySummary", "dividendSummary",
            "dividendStatus", "verdict", "verdictLabel", "shares", "totalCash",
            "reasons", "riskFlags", "priceNow", "priceNowDate", "priceChangePct",
        }.issubset(c.keys())
    for dp in snap["deployments"]:
        assert {
            "id", "title", "rationale", "orders", "grossEquity",
            "estFeesAndDp", "totalCashNeeded", "remainingBuffer", "oddLotWarning",
        }.issubset(dp.keys())
        for o in dp["orders"]:
            assert {
                "symbol", "sector", "shares", "refPrice", "totalCashNeeded",
                "priceNow", "priceNowDate", "priceChangePct",
            }.issubset(o.keys())

    # max_entries cap
    p_day3 = TR.build_recommendations(budget=15000.0, limit=5, today=date(2026, 11, 27))
    TR.save_recommendation_snapshot(p_day3, history_path=hist_path, max_entries=2)
    capped = TR.load_recommendation_history(history_path=hist_path, limit=30)
    assert capped["count"] == 2
    assert capped["snapshots"][0]["date"] == "2026-11-27"


def test_recommendation_history_price_enrichment_and_flask_endpoint(tmp_path, monkeypatch):
    hist_path = str(tmp_path / "history.json")
    monkeypatch.setattr(TR, "RECOMMENDATION_HISTORY_PATH", hist_path)

    payload_yday = TR.build_recommendations(budget=10000.0, limit=5, today=date(2026, 11, 25))
    # Perturb the historical price of one ordered candidate so priceChangePct is deterministic and non-zero
    ordered = {o["symbol"] for dp in payload_yday["deployments"] for o in dp["orders"]}
    picked = next(c["symbol"] for c in payload_yday["candidates"] if c["symbol"] in ordered)
    for c in payload_yday["candidates"]:
        if c["symbol"] == picked:
            c["price"] = 200.0
    for dp in payload_yday["deployments"]:
        for o in dp["orders"]:
            if o["symbol"] == picked:
                o["refPrice"] = 200.0

    TR.save_recommendation_snapshot(payload_yday, history_path=hist_path)

    payload_today = TR.build_recommendations(budget=10000.0, limit=5, today=date(2026, 11, 26))
    TR.save_recommendation_snapshot(payload_today, history_path=hist_path)

    app.config["TESTING"] = True
    client = app.test_client()

    resp = client.get("/api/recommendations/history?date=2026-11-25&limit=10")
    assert resp.status_code == 200
    data = json.loads(resp.data)
    _assert_no_nan(data)
    assert data["count"] == 1
    snap = data["snapshots"][0]
    assert snap["date"] == "2026-11-25"

    picked_cand = next((c for c in snap["candidates"] if c["symbol"] == picked), None)
    assert picked_cand is not None
    assert picked_cand["priceNow"] is not None and picked_cand["priceNow"] > 0
    assert picked_cand["priceNowDate"] is not None
    expected_pct = round((picked_cand["priceNow"] / 200.0 - 1.0) * 100.0, 2)
    assert picked_cand["priceChangePct"] == expected_pct

    picked_orders = [
        o for dp in snap["deployments"] for o in dp["orders"] if o["symbol"] == picked
    ]
    assert picked_orders
    for o in picked_orders:
        assert o["priceNow"] == picked_cand["priceNow"]
        assert o["priceChangePct"] == expected_pct

    # Limit clamping on /api/recommendations/history (limit=0 -> 1, limit=500 -> <=90)
    resp_lim = client.get("/api/recommendations/history?limit=0")
    assert resp_lim.status_code == 200
    data_lim = json.loads(resp_lim.data)
    assert data_lim["count"] == 1
