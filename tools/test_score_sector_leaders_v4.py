"""Unit tests for tools/score_sector_leaders_v4.py."""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import score_sector_leaders_v4 as V4  # noqa: E402


def test_enrich_record_bfi_and_capital_heavy_and_insurance():
    bfi = {}
    V4.enrich_record_from_quarter(bfi, {
        "raw": {
            "Total Operating Income": 1000.0,
            "Operating Profit": 600.0,
            "Distributable Profit": 300.0,
            "Net Profit": 400.0,
            "Cost of funds": 4.2,
        },
        "computed": {"efficiency_ratio": 40.0},
    })
    assert bfi["efficiency_ratio"] == 40.0
    assert bfi["cost_of_funds"] == 4.2
    assert bfi["distributable_capacity"] == pytest.approx(0.75)

    hydro = {}
    V4.enrich_record_from_quarter(hydro, {
        "raw": {
            "Current Assets": 300.0,
            "Current Liabilities": 150.0,
            "Total Assets": 1300.0,
            "Total Equity": 650.0,
            "Revenue": 250.0,
            "Operating Profit": 175.0,
        },
        "computed": {},
    })
    assert hydro["current_ratio"] == pytest.approx(2.0)
    assert hydro["equity_multiplier"] == pytest.approx(2.0)
    assert hydro["fixed_asset_turnover"] == pytest.approx(0.25)
    assert hydro["operating_profit_margin"] == pytest.approx(70.0)

    ins = {}
    V4.enrich_record_from_quarter(ins, {
        "raw": {"Net Claim Payment": 60.0, "Net Premium": 100.0, "Management Expenses": 25.0},
        "computed": {"combined_ratio": 85.0, "investment_yield": 6.5},
    })
    assert ins["combined_ratio"] == 85.0
    assert ins["investment_yield"] == 6.5


def test_build_metric_table_v4_signs_and_clips():
    recs = {
        "BANK": {
            "sector": "Commercial Bank", "pe": 15.0, "pb": 2.0,
            "efficiency_ratio": 42.0, "cost_of_funds": 3.5, "distributable_capacity": 0.8,
        },
        "HYDRO": {
            "sector": "Hydropower", "pe": 25.0, "pb": 3.0,
            "operating_profit_margin": 75.0, "current_ratio": 12.0,
            "fixed_asset_turnover": 0.2, "equity_multiplier": 2.5,
        },
        "INS": {
            "sector": "Non-Life Insurance", "pe": 20.0, "pb": 2.5,
            "combined_ratio": 90.0, "investment_yield": 7.0,
        },
    }
    t = V4.build_metric_table_v4(recs)
    assert t["BANK"]["eff_s"] == -42.0
    assert t["BANK"]["cof_s"] == -3.5
    assert t["BANK"]["dist_cap"] == 0.8
    assert t["HYDRO"]["op_margin"] == 75.0
    assert t["HYDRO"]["current_ratio"] == 5.0
    assert t["HYDRO"]["fat"] == 0.2
    assert t["HYDRO"]["em_s"] == -2.5
    assert t["INS"]["comb_s"] == -90.0
    assert t["INS"]["inv_yield"] == 7.0


def test_compute_20d_median_turnovers_fallback(tmp_path):
    # Price file with empty raw.rows falls back to adjusted.rows; empty file is omitted
    rows = [[f"2026-11-{d:02d}", 100.0, 100.0, 100.0, 100.0, 2000.0] for d in range(1, 21)]
    (tmp_path / "AAA.json").write_text(json.dumps({
        "symbol": "AAA", "raw": {"rows": []}, "adjusted": {"rows": rows},
    }), encoding="utf-8")
    (tmp_path / "EMPTY.json").write_text(json.dumps({
        "symbol": "EMPTY", "raw": {"rows": []}, "adjusted": {"rows": []},
    }), encoding="utf-8")

    med = V4.compute_20d_median_turnovers(prices_dir=str(tmp_path), sessions=20)
    assert med["AAA"] == pytest.approx(200_000.0)
    assert "EMPTY" not in med


def test_score_universe_v4_ranks_cleaner_company_higher():
    base = {
        "eps_ttm": 20.0, "bvps": 150.0, "roe": 15.0, "roa": 5.0, "net_margin": 30.0,
        "pe": 20.0, "pb": 2.5, "graham_discount": 0.2,
        "eps_growth": 10.0, "rev_growth": 10.0, "profit_growth": 10.0,
        "consistency": 0.8, "eps_cv": 0.15, "de": 1.0,
        "payout_ratio": 0.4, "div_yield": 0.03, "cash_avg5": 5.0, "stock_avg5": 10.0,
        "bonus_years_frac": 0.8, "turnover": 5_000_000.0, "price_is_stale": False,
        "history_depth": 12, "sector": "Hydropower", "period": "2083-84-Q1",
    }
    good = dict(base, symbol="GOOD", operating_profit_margin=80.0, current_ratio=2.5, fixed_asset_turnover=0.25, equity_multiplier=1.5)
    weak = dict(base, symbol="WEAK", operating_profit_margin=35.0, current_ratio=0.5, fixed_asset_turnover=0.05, equity_multiplier=4.5)
    results, leaders, excluded = V4.score_universe_v4({"GOOD": good, "WEAK": weak}, top_n=2)
    assert not excluded
    assert [x["symbol"] for x in leaders["Hydropower"]] == ["GOOD", "WEAK"]
    assert results["GOOD"]["score"] > results["WEAK"]["score"]
