"""Tests for tools/live_sector_leaders.py: report-age filter and valuation refresh before the frozen scorer."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from live_sector_leaders import period_index, refresh_valuation, split_stale  # noqa: E402


def test_period_index_orders_quarters():
    assert period_index("2083-84-Q1") - period_index("2082-83-Q4") == 1
    assert period_index("2083-84-Q1") - period_index("2079-80-Q3") == 14
    assert period_index(None) is None
    assert period_index("bad") is None


def test_split_stale_drops_old_reports_only():
    recs = {
        "NEW": {"period": "2083-84-Q1"},
        "Q4": {"period": "2082-83-Q4"},
        "Q3": {"period": "2082-83-Q3"},      # 2 behind: kept
        "Q2": {"period": "2082-83-Q2"},      # 3 behind: dropped
        "AIL": {"period": "2079-80-Q3"},
        "ODD": {"period": None},             # unreadable: kept
    }
    kept, stale = split_stale(recs)
    assert set(kept) == {"NEW", "Q4", "Q3", "ODD"}
    assert stale == {"Q2": "2082-83-Q2", "AIL": "2079-80-Q3"}


def test_export_uses_v4_and_writes_extra_metrics(tmp_path):
    from live_sector_leaders import export  # noqa: E402

    out_file = tmp_path / "quarterly_top_performers.json"
    payload, stale = export(output_path=str(out_file), top_n=5)
    assert out_file.exists()
    assert payload["latestPeriod"] == "Active (Multi-Factor Leaders v4)"
    assert "v4" in payload["algorithm"]
    assert payload["staleReportCount"] == len(stale)
    assert payload["maxQuartersBehind"] == 2

    period_sectors = payload["periods"][payload["latestPeriod"]]
    assert len(period_sectors) > 0
    for sec, items in period_sectors.items():
        assert 1 <= len(items) <= 5
        for item in items:
            for key in (
                "efficiencyRatio",
                "costOfFunds",
                "combinedRatio",
                "operatingProfitMargin",
                "currentRatio",
                "equityMultiplier",
                "distributableCapacity",
            ):
                assert key in item


def _quarter(fy, n, profit, **computed):
    return {"fy": fy, "quarter": n, "computed": {"revenue_ttm": 4000.0, **computed},
            "raw": {"Net Profit": profit, "Number of Shares": 10.0, "Paid Up Capital": 1000.0,
                    "Total Equity": 1000.0, "Total Assets": 8000.0}}


def _refresh(tmp_path, quarters, rec, price=300.0):
    (tmp_path / "AAA.json").write_text(json.dumps({"quarters": quarters}), encoding="utf-8")
    recs = {"AAA": rec}
    refresh_valuation(recs, quarterly_dir=str(tmp_path), fundamentals={}, price_fn=lambda s, f: price)
    return recs["AAA"]


HISTORY = [_quarter("2081-82", 1, 40.0), _quarter("2081-82", 4, 200.0), _quarter("2082-83", 1, 50.0), _quarter("2082-83", 4, 160.0)]


def test_refresh_replaces_an_old_pe_and_a_wrong_twelve_month_profit(tmp_path):
    """The SANIMA case: site profit and P/E do not fit the company's own reports."""
    rec = {"eps_ttm": 29.3, "bvps": 100.0, "pe": 8.15, "pb": 2.0, "roe": 16.3, "roa": 1.4, "net_margin": 24.7,
           "eps_growth": 51.6, "profit_growth": 51.6}
    out = _refresh(tmp_path, HISTORY + [_quarter("2083-84", 1, 90.0, net_profit_ttm=400.0)], rec)
    assert out["eps_ttm"] == 20.0                       # (160 - 50 + 90) / 10 shares
    assert out["pe"] == 15.0 and out["pb"] == 3.0       # both from the price of 300
    assert out["roe"] == 20.0 and out["roa"] == 2.5 and out["net_margin"] == 5.0
    assert out["profit_growth"] == round((200 - 210) / 210 * 100, 2)
    assert abs(out["graham_discount"] - ((22.5 * 20 * 100) ** 0.5 / 300 - 1)) < 1e-9


def test_refresh_keeps_site_ratios_that_agree_with_the_reports(tmp_path):
    rec = {"eps_ttm": 20.0, "bvps": 100.0, "pe": 11.0, "roe": 19.0, "profit_growth": -4.0}
    out = _refresh(tmp_path, HISTORY + [_quarter("2083-84", 1, 90.0, net_profit_ttm=201.0)], rec)
    assert out["pe"] == 15.0 and out["roe"] == 19.0 and out["profit_growth"] == -4.0


def test_refresh_without_enough_reports_uses_the_stored_eps(tmp_path):
    out = _refresh(tmp_path, [_quarter("2083-84", 1, 90.0, net_profit_ttm=400.0)], {"eps_ttm": 25.0, "bvps": 100.0, "pe": -139.0})
    assert out["eps_ttm"] == 25.0 and out["pe"] == 12.0


def test_refresh_of_a_loss_gives_a_negative_pe_and_no_graham_value(tmp_path):
    out = _refresh(tmp_path, HISTORY + [_quarter("2083-84", 1, -210.0, net_profit_ttm=-100.0)], {"eps_ttm": 5.0, "bvps": 100.0, "pe": 60.0})
    assert out["eps_ttm"] == -10.0 and out["pe"] == -30.0 and out["graham_discount"] is None


def test_live_records_have_one_price_behind_eps_pe_and_pb():
    from tools import score_sector_leaders_v4 as V4  # noqa: E402

    kept, _ = V4.load_universe_v4()
    wrong = [s for s, r in kept.items() if r.get("ltp") and r.get("pe") and r.get("eps_ttm") and abs(r["eps_ttm"]) >= 0.5
             and abs(r["pe"] * r["eps_ttm"] / r["ltp"] - 1) > 0.02]
    assert wrong == []
