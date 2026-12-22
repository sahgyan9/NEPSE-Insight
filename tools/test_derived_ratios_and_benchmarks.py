import json
import os
import sys
import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
TOOLS_DIR = os.path.join(PROJECT_ROOT, "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from tools.compute_derived_metrics import calculate_derived_metrics
from tools.enrich_sharesansar_quarterly import (
    parse_sharesansar_quarter_header,
    parse_sharesansar_quarterly_html,
    enrich_symbol,
)
from tools.quarterly_benchmarks import build_quarterly_benchmarks
import pdf_parser
from nepse_server import app, _invalidate_benchmarks_cache


def _read_quarterly(symbol: str) -> dict:
    path = os.path.join(PROJECT_ROOT, "db", "quarterly", f"{symbol.upper()}.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def test_bfi_revenue_keys_efficiency_and_ttm_op_margin(mock_quarterly):
    """Verify BFI revenue priority, TTM operating profit margin, and efficiency_ratio zero-profit fix."""
    mock_quarterly("TESTBFI", [
        {
            "sector": "Commercial Bank",
            "fy": "2081-82",
            "quarter": 1,
            "raw": {
                "Total Assets": 1000.0,
                "Total Equity": 100.0,
                "Interest Income": 50.0,
                "Total Operating Income": 25.0,
                "Operating Profit": 10.0,
                "Net Profit": 6.0,
                "Net Interest Income": 20.0,
            },
            "computed": {},
            "yoy": {},
        },
        {
            "sector": "Commercial Bank",
            "fy": "2081-82",
            "quarter": 4,
            "raw": {
                "Total Assets": 1000.0,
                "Total Equity": 100.0,
                "Interest Income": 200.0,
                "Total Operating Income": 100.0,
                "Operating Profit": 40.0,
                "Net Profit": 24.0,
                "Net Interest Income": 80.0,
            },
            "computed": {},
            "yoy": {},
        },
        {
            "sector": "Commercial Bank",
            "fy": "2082-83",
            "quarter": 1,
            "raw": {
                "Total Assets": 1200.0,
                "Total Equity": 120.0,
                "Interest Income": 60.0,
                "Total Operating Income": 30.0,
                "Operating Profit": 0.0,  # Truthiness bug test: must yield 100.0 efficiency ratio
                "Net Profit": 8.0,
                "Net Interest Income": 22.0,
                "CAR": 12.5,
            },
            "computed": {},
            "yoy": {},
        },
    ])

    calculate_derived_metrics(["TESTBFI"])
    q1_8283 = _read_quarterly("TESTBFI")["quarters"][-1]["computed"]

    # TTM Operating Profit = 40 - 10 + 0 = 30
    # TTM Total Operating Income = 100 - 25 + 30 = 105 (NOT Interest Income 210!)
    assert q1_8283["operating_profit_margin"] == round((30.0 / 105.0) * 100, 2)
    # Efficiency ratio when Operating Profit == 0.0 must be 100.0, not None
    assert q1_8283["efficiency_ratio"] == 100.0
    # DuPont uses _ttm_flow when computed net_profit_ttm / revenue_ttm are missing:
    # net_profit_ttm = 24 - 6 + 8 = 26; revenue_ttm = 105
    assert q1_8283["dupont_net_margin"] == round((26.0 / 105.0) * 100, 2)
    assert q1_8283["dupont_asset_turnover"] == round(105.0 / 1200.0, 4)
    assert q1_8283["asset_turnover"] == round((105.0 / 1200.0) * 100, 2)
    assert q1_8283["solvency_ratio"] == 12.5
    assert q1_8283["current_ratio"] is None
    assert q1_8283["interest_coverage"] is None


def test_asset_turnover_preserves_existing_pct(mock_quarterly):
    """Ensure existing NepseAlpha % asset_turnover is preserved while dupont_asset_turnover stays ratio."""
    mock_quarterly("TESTAT", [
        {
            "sector": "Hydropower",
            "fy": "2082-83",
            "quarter": 4,
            "raw": {
                "Total Assets": 1000.0,
                "Total Equity": 400.0,
                "Revenue": 150.0,
                "Net Profit": 30.0,
            },
            "computed": {
                "asset_turnover": 15.55,
                "net_profit_ttm": 30.0,
                "revenue_ttm": 150.0,
            },
            "yoy": {},
        }
    ])

    calculate_derived_metrics(["TESTAT"])
    comp = _read_quarterly("TESTAT")["quarters"][0]["computed"]
    assert comp["asset_turnover"] == 15.55
    assert comp["dupont_asset_turnover"] == 0.15


def test_interest_coverage_ttm_and_fallback_and_new_ratios(mock_quarterly):
    """Test interest_coverage TTM vs cumulative fallback, plus all 13 new non-BFI ratios."""
    mock_quarterly("TESTMFG", [
        {
            "sector": "Manufacturing",
            "fy": "2081-82",
            "quarter": 1,
            "raw": {
                "Total Assets": 1000.0,
                "Total Equity": 600.0,
                "Current Assets": 400.0,
                "Current Liabilities": 200.0,
                "Revenue from Operation": 300.0,
                "Operating Profit": 60.0,
                "Net Profit": 40.0,
                # No Finance Cost in prior year Q1 -> Q1 82-83 must fall back to cumulative
            },
            "computed": {},
            "yoy": {},
        },
        {
            "sector": "Manufacturing",
            "fy": "2081-82",
            "quarter": 4,
            "raw": {
                "Total Assets": 1000.0,
                "Total Equity": 600.0,
                "Current Assets": 400.0,
                "Current Liabilities": 200.0,
                "Revenue from Operation": 1200.0,
                "Operating Profit": 240.0,
                "Net Profit": 160.0,
                "Finance Cost": 20.0,
            },
            "computed": {},
            "yoy": {},
        },
        {
            "sector": "Manufacturing",
            "fy": "2082-83",
            "quarter": 1,
            "raw": {
                "Total Assets": 1200.0,
                "Total Equity": 700.0,
                "Current Assets": 500.0,
                "Current Liabilities": 250.0,
                "Revenue from Operation": 365.0,
                "Operating Profit": 80.0,
                "Net Profit": 50.0,
                "Finance Cost": 10.0,
                "Depreciation": 25.0,
                "Trade Receivables": 146.0,
                "CFO": 75.0,
            },
            "computed": {
                "revenue_ttm": 1460.0,
                "net_profit_ttm": 170.0,
            },
            "yoy": {},
        },
        {
            "sector": "Manufacturing",
            "fy": "2082-83",
            "quarter": 2,
            "raw": {
                "Total Assets": 1200.0,
                "Total Equity": 700.0,
                "Current Assets": 150.0,
                "Current Liabilities": 250.0,  # Negative working capital -> turnover must be None
                "Revenue from Operation": 700.0,
                "Total Operating Profit": 0.0,  # Sentinel with PBT fallback
                "Profit Before Tax": 90.0,
                "Financial Charges": 10.0,
                "Net Profit": 80.0,
            },
            "computed": {
                "revenue_ttm": 1400.0,
                "net_profit_ttm": 150.0,
            },
            "yoy": {},
        },
    ])

    calculate_derived_metrics(["TESTMFG"])
    quarters = _read_quarterly("TESTMFG")["quarters"]
    q1 = quarters[2]["computed"]
    q2 = quarters[3]["computed"]

    # Q1 82-83: prior Q1 lacks Finance Cost, so interest_coverage uses cumulative 80 / 10 = 8.0
    assert q1["interest_coverage"] == 8.0
    assert q1["current_ratio"] == 2.0
    assert q1["working_capital"] == 250.0
    assert q1["working_capital_turnover"] == round(1460.0 / 250.0, 2)
    assert q1["equity_to_assets"] == round((700.0 / 1200.0) * 100, 2)
    # total_liab = 1200 - 700 = 500 -> asset_coverage = 1200 / 500 = 2.4
    assert q1["asset_coverage"] == 2.4
    # op_flow = 240 - 60 + 80 = 260; depr_ttm = 25 * 4 = 100 -> ebitda_ttm = 360.0
    assert q1["ebitda_ttm"] == 360.0
    # solvency_ratio = ((170 + 100) / 500) * 100 = 54.0%
    assert q1["solvency_ratio"] == 54.0
    # rev_flow = 1200 - 300 + 365 = 1265; op_flow = 260 -> op_exp_ratio = (1265 - 260) / 1265 * 100 = 79.45
    assert q1["operating_expense_ratio"] == round(((1265.0 - 260.0) / 1265.0) * 100, 2)
    # dso = (146 / 1460) * 365 = 36.5
    assert q1["dso"] == 36.5
    # cfo_ttm = 75 * 4 = 300
    assert q1["cash_flow_ratio"] == round(300.0 / 250.0, 2)
    assert q1["cfo_to_ebitda"] == round(300.0 / 360.0, 2)
    assert q1["cfo_to_net_profit"] == round(300.0 / 170.0, 2)
    assert q1["cfo_to_revenue"] == round((300.0 / 1460.0) * 100, 2)

    # Q2 82-83: negative working capital -> working_capital_turnover must be None; PBT+FC EBIT fallback -> (90+10)/10 = 10.0
    assert q2["working_capital"] == -100.0
    assert q2["working_capital_turnover"] is None
    assert q2["interest_coverage"] == 10.0


def test_pdf_parser_persists_finance_cost_pbt_and_optional_nfrs(monkeypatch):
    """Verify pdf_parser extracts and persists Finance Cost, Profit Before Tax, Depreciation, Receivables, CFO."""
    sample_text = "\n".join([
        "Sahas Urja Limited",
        "1st Quarter FY 2083/84",
        "Share Capital 4,573,800,000 4,573,800,000 3,780,000,000",
        "Reserve and Accumulated Profit 4,285,950,460 3,685,780,090 3,655,000,000",
        "Total Shareholder's Equity 8,859,750,460 8,259,580,090 7,435,000,000",
        "Medium & Long Term Loan 9,792,211,750 10,063,442,790 10,400,000,000",
        "Total Current Liabilities 1,341,669,080 1,338,028,870 1,600,000,000",
        "Total Current Assets 1,596,124,300 1,142,553,140 1,100,000,000",
        "Total Assets 18,793,631,380 18,461,455,380 17,980,000,000",
        "Revenue from Sale of Electricity 953,823,360 2,844,534,710 925,000,000",
        "Gross Profit 743,890,710 1,997,527,390 704,000,000",
        "Depreciation & Amortization 161,451,680 640,000,000 155,000,000",
        "Operating Profit 727,653,830 1,975,831,200 677,000,000",
        "Finance costs 116,599,710 490,000,000 125,000,000",
        "Profit Before Tax 599,147,320 1,359,156,440 495,000,000",
        "Total Comprehensive Income 599,147,320 1,359,156,440 495,000,000",
        "Trade Receivables 120,000,000 110,000,000 105,000,000",
        "Net Cash Flow from Operating Activities 680,000,000 1,800,000,000 550,000,000",
    ])
    monkeypatch.setattr(pdf_parser, "extract_full_text", lambda _path: sample_text)
    res = pdf_parser.parse_pdf("dummy.pdf", override_symbol="SAHAS", override_sector="Hydropower")
    raw = res["raw"]
    assert raw["Finance Cost"] == 116599710.0
    assert raw["Profit Before Tax"] == 599147320.0
    assert raw["Depreciation"] == 161451680.0
    assert raw["Trade Receivables"] == 120000000.0
    assert raw["CFO"] == 680000000.0


def test_sharesansar_parser_and_enrich_symbol(mock_quarterly, monkeypatch):
    """Test ShareSansar HTML parsing, *1000 scaling, and non-destructive enrichment."""
    assert parse_sharesansar_quarter_header("1st Quarter 2083/2084") == ("2083-84", 1)
    assert parse_sharesansar_quarter_header("4th Quarter 2082/83") == ("2082-83", 4)

    html = """
    <table>
      <tr><th>Particulars (Rs. in '000)</th><th>1st Quarter 2083/2084</th></tr>
      <tr><td>Cash &amp; Cash Equivalents</td><td>286,139.60</td></tr>
      <tr><td>Inventories</td><td>2,415,262.77</td></tr>
      <tr><td>Trade Recievables</td><td>817,284.97</td></tr>
    </table>
    <table>
      <tr><th>Particulars (Rs. in '000)</th><th>1st Quarter 2083/2084</th></tr>
      <tr><td>Operating Expenses</td><td>224,020.02</td></tr>
      <tr><td>Depreciation &amp; Amortization</td><td>50,000.00</td></tr>
      <tr><td>Financial Charges</td><td>289.68</td></tr>
      <tr><td>Net Profit/(Loss) Before Tax</td><td>76,351.47</td></tr>
    </table>
    <table>
      <tr><th>Particulars</th><th>1st Quarter 2083/2084</th></tr>
      <tr><td>Current Ratio</td><td>1.61</td></tr>
    </table>
    """
    parsed = parse_sharesansar_quarterly_html(html)
    assert ("2083-84", 1) in parsed
    row = parsed[("2083-84", 1)]
    assert row["Depreciation"] == 50000000.0
    assert row["Finance Cost"] == 289680.0
    assert row["Trade Receivables"] == 817284970.0
    assert row["Inventories"] == 2415262770.0
    assert row["Cash & Cash Equivalents"] == 286139600.0
    assert row["Profit Before Tax"] == 76351470.0

    mock_quarterly("TESTSS", [{
        "sector": "Manufacturing",
        "fy": "2083-84",
        "quarter": 1,
        "raw": {
            "Total Assets": 13363531940.0,
            "Total Equity": 10628946510.0,
            "Current Assets": 4063906540.0,
            "Current Liabilities": 2529228890.0,
            "Revenue from Operation": 1789262760.0,
            "Total Operating Profit": 0.0,
            "Net Profit": 70630080.0,
        },
        "computed": {
            "revenue_ttm": 7178610560.0,
            "net_profit_ttm": 645435360.0,
        },
        "yoy": {},
    }])

    import tools.enrich_sharesansar_quarterly as ss_mod
    monkeypatch.setattr(ss_mod, "fetch_sharesansar_quarterly_html", lambda sym, **kw: html)
    res = enrich_symbol("TESTSS", compute=True)
    assert res["updated"] is True
    q_after = _read_quarterly("TESTSS")["quarters"][0]
    assert q_after["raw"]["Finance Cost"] == 289680.0
    assert q_after["raw"]["Trade Receivables"] == 817284970.0
    assert q_after["computed"]["interest_coverage"] is not None
    assert q_after["computed"]["dso"] == round((817284970.0 / 7178610560.0) * 365, 1)
    assert q_after["computed"]["ebitda_ttm"] is not None
    assert q_after["computed"]["solvency_ratio"] is not None


def test_quarterly_benchmarks_filtering_and_api_routes(mock_quarterly):
    """Verify outlier-filtered sector benchmarks and /api/quarterly/benchmarks + /nfrs endpoints."""
    # Create an isolated mock sector set inside a temp dir for benchmark unit check
    mock_quarterly("TESTHYDRO1", [{
        "sector": "Hydropower",
        "fy": "2083-84",
        "quarter": 1,
        "raw": {
            "Total Assets": 10000.0,
            "Total Equity": 5000.0,
            "Current Assets": 2000.0,
            "Current Liabilities": 1000.0,
            "Revenue": 1000.0,
            "Operating Profit": 600.0,
            "Net Profit": 400.0,
            "Borrowings": 4000.0,
        },
        "computed": {
            "pe_ratio": 25.0,
            "pb_ratio": 3.0,
            "roe_ttm": 20.0,
            "net_margin": 40.0,
            "revenue_ttm": 4000.0,
            "net_profit_ttm": 1600.0,
        },
        "yoy": {},
    }])
    calculate_derived_metrics(["TESTHYDRO1"])

    # Test real benchmark aggregation + anomaly bounds via build_quarterly_benchmarks
    bench = build_quarterly_benchmarks(sector="Hydropower")
    assert "Hydropower" in bench["sectors"]
    hydro_metrics = bench["sectors"]["Hydropower"]["metrics"]
    assert hydro_metrics["equity_to_assets"]["best"]["value"] <= 100.0
    assert hydro_metrics["current_ratio"]["best"]["value"] <= 30.0
    assert 0 < hydro_metrics["pe_ratio"]["best"]["value"] <= 150.0
    assert hydro_metrics["roe_ttm"]["p25"] <= hydro_metrics["roe_ttm"]["median"] <= hydro_metrics["roe_ttm"]["p75"]

    # Test Flask endpoints
    app.config["TESTING"] = True
    client = app.test_client()
    _invalidate_benchmarks_cache()

    resp = client.get("/api/quarterly/benchmarks?sector=Hydropower")
    assert resp.status_code == 200
    b_data = json.loads(resp.data)
    assert "Hydropower" in b_data["sectors"]

    # Test POST /nfrs on TESTHYDRO1
    nfrs_resp = client.post(
        "/api/quarterly/TESTHYDRO1/2083-84/1/nfrs",
        json={
            "CFO": 500.0,
            "Depreciation": 100.0,
            "Finance Cost": 50.0,
            "Trade Receivables": 200.0,
        },
    )
    assert nfrs_resp.status_code == 200
    nfrs_data = json.loads(nfrs_resp.data)
    assert nfrs_data["status"] == "success"
    q_comp = nfrs_data["quarter_data"]["computed"]
    assert q_comp["interest_coverage"] == 12.0  # 600 / 50
    assert q_comp["cfo_to_revenue"] == 50.0     # (500*4 / 4000) * 100
    assert q_comp["cash_flow_ratio"] == 2.0     # (500*4) / 1000
    assert q_comp["ebitda_ttm"] is not None
    assert q_comp["dso"] is not None

    # Invalid inputs should return 400 / 404
    bad_resp = client.post("/api/quarterly/TESTHYDRO1/2083-84/1/nfrs", json={"CFO": "not-a-num"})
    assert bad_resp.status_code == 400
    missing_resp = client.post("/api/quarterly/TESTHYDRO1/2099-00/1/nfrs", json={"CFO": 100})
    assert missing_resp.status_code == 404


def test_quarterly_benchmarks_excludes_corrupt_outliers(tmp_path):
    """Ensure anomaly bounds exclude corrupt equity_to_assets > 100, current_ratio > 30, etc."""
    qdir = tmp_path / "quarterly"
    qdir.mkdir()
    records = [
        {
            "symbol": "CORRUPT",
            "sector": "Hydropower",
            "quarters": [{
                "fy": "2083-84",
                "quarter": 1,
                "raw": {"CAR": 99.0},
                "computed": {
                    "equity_to_assets": 635.0,
                    "current_ratio": 120.0,
                    "pe_ratio": 500.0,
                    "pb_ratio": 80.0,
                    "roe_ttm": 250.0,
                    "net_margin": 150.0,
                    "debt_to_equity": -2.0,
                },
            }],
        },
        {
            "symbol": "CLEAN1",
            "sector": "Hydropower",
            "quarters": [{
                "fy": "2083-84",
                "quarter": 1,
                "raw": {},
                "computed": {
                    "equity_to_assets": 45.0,
                    "current_ratio": 1.8,
                    "pe_ratio": 22.0,
                    "pb_ratio": 3.5,
                    "roe_ttm": 18.0,
                    "net_margin": 42.0,
                    "debt_to_equity": 1.2,
                },
            }],
        },
        {
            "symbol": "CLEAN2",
            "sector": "Hydropower",
            "quarters": [{
                "fy": "2083-84",
                "quarter": 1,
                "raw": {},
                "computed": {
                    "equity_to_assets": 60.0,
                    "current_ratio": 2.4,
                    "pe_ratio": 30.0,
                    "pb_ratio": 4.5,
                    "roe_ttm": 12.0,
                    "net_margin": 30.0,
                    "debt_to_equity": 0.8,
                },
            }],
        },
    ]
    for rec in records:
        with open(qdir / f"{rec['symbol']}.json", "w", encoding="utf-8") as f:
            json.dump(rec, f)

    bench = build_quarterly_benchmarks(quarterly_dir=str(qdir))
    hm = bench["sectors"]["Hydropower"]["metrics"]
    assert hm["equity_to_assets"]["count"] == 2
    assert hm["equity_to_assets"]["best"] == {"symbol": "CLEAN2", "value": 60.0}
    assert hm["current_ratio"]["best"] == {"symbol": "CLEAN2", "value": 2.4}
    assert hm["pe_ratio"]["best"] == {"symbol": "CLEAN1", "value": 22.0}
    assert hm["roe_ttm"]["best"] == {"symbol": "CLEAN1", "value": 18.0}
    assert hm["debt_to_equity"]["best"] == {"symbol": "CLEAN2", "value": 0.8}

