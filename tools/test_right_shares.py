"""Unit and API tests for Right Shares scraper, server computations, and portfolio exercise endpoint."""

import json
import os
import sys
import threading
from http.server import HTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import nepse_server
import portfolio_db
from tools.scrape_right_shares import (
    extract_tab_issues,
    merge_symbol_right_shares,
    normalize_hamroshare_right_issue,
    parse_right_ratio,
)


# ── Ratio & Scraper Parsing Tests ────────────────────────────────────────────

@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1:0.50", 0.5),
        ("100:10", 0.1),
        ("10:4", 0.4),
        ("1: 1", 1.0),
        ("2: 1", 0.5),
        ("50%", 0.5),
        ("25.5%", 0.255),
        ("0.5", 0.5),
        ("1.25", 1.25),
        ("", 0.0),
        (None, 0.0),
        ("invalid", 0.0),
        ("0:5", 0.0),
        ("-1:2", 0.0),
        ("1:-2", 0.0),
        ("1:2:3", 0.0),
        ("nan", 0.0),
        ("inf", 0.0),
    ],
)
def test_parse_right_ratio(raw, expected):
    assert parse_right_ratio(raw) == pytest.approx(expected)


def test_extract_tab_issues_handles_nested_brackets():
    payload = (
        '1:{"label":"IPO","issues":[{"company":{"symbol":"X"},"view":"[test]"}]}'
        '2:{"label":"Right Share","issues":[{"companyid":446,"ratio_value":"1:0.50",'
        '"total_units":"74587835.00","issue_price":"100.00","opening_date":"",'
        '"closing_date":"","final_date":"2026-11-27","right_eligibility_link":null,'
        '"announcement_link":null,"issue_manager":"NIMB Ace Capital Limited",'
        '"listing_date":"","displayable_share_type":"Others",'
        '"company":{"id":446,"symbol":"<a href=\'x\'>NICA</a>",'
        '"companyname":"<a href=\'x\'>NIC Asia Bank Limited</a>"},'
        '"view":"<i class=\\"fa fa-times\\">[nested]</i>"}]}'
    )
    tabs = extract_tab_issues(payload, target_label="Right Share")
    assert len(tabs) == 1
    label, issues = tabs[0]
    assert label == "Right Share"
    assert len(issues) == 1

    parsed = normalize_hamroshare_right_issue(issues[0])
    assert parsed["symbol"] == "NICA"
    assert parsed["companyName"] == "NIC Asia Bank Limited"
    assert parsed["ratioRaw"] == "1:0.50"
    assert parsed["ratio"] == 0.5
    assert parsed["issuePrice"] == 100.0
    assert parsed["totalUnits"] == 74587835.0
    assert parsed["bookClosureDateAD"] == "2026-11-27"
    assert parsed["issueId"] == "NICA_2026-11-27_1:0.50"
    assert parsed["source"] == "hamroshare"


def test_merge_symbol_right_shares_non_destructive_and_sorted():
    db = {
        "NICA": {
            "symbol": "NICA",
            "companyName": "NIC Asia Bank Limited",
            "issues": [
                {
                    "issueId": "NICA_2026-11-27_1:0.50",
                    "symbol": "NICA",
                    "companyName": "NIC Asia Bank Limited",
                    "ratioRaw": "1:0.50",
                    "ratio": 0.5,
                    "issuePrice": 100.0,
                    "totalUnits": 74587835.0,
                    "bookClosureDateAD": "2026-11-27",
                    "openingDateAD": "",
                    "closingDateAD": "",
                    "listingDateAD": "",
                    "issueManager": "NIMB Ace Capital Limited",
                    "announcementLink": "https://example.com/old-ann",
                    "rightEligibilityLink": "",
                    "source": "hamroshare",
                    "notes": "Keep my note",
                }
            ],
        }
    }
    new_issues = [
        {
            "issueId": "NICA_2026-11-27_1:0.50",
            "symbol": "NICA",
            "companyName": "NIC Asia Bank Limited",
            "ratioRaw": "1:0.50",
            "ratio": 0.5,
            "issuePrice": 100.0,
            "totalUnits": 0.0,
            "bookClosureDateAD": "2026-11-27",
            "openingDateAD": "2026-12-15",
            "closingDateAD": "2027-01-05",
            "listingDateAD": "",
            "issueManager": "NIMB Ace Capital Limited",
            "announcementLink": "",
            "rightEligibilityLink": "",
            "source": "hamroshare",
        },
        {
            "issueId": "NICA_2022-01-10_1:0.25",
            "symbol": "NICA",
            "companyName": "NIC Asia Bank Limited",
            "ratioRaw": "1:0.25",
            "ratio": 0.25,
            "issuePrice": 100.0,
            "totalUnits": 1000.0,
            "bookClosureDateAD": "2022-01-10",
            "openingDateAD": "2022-02-01",
            "closingDateAD": "2022-02-20",
            "listingDateAD": "2022-04-01",
            "issueManager": "Test Capital",
            "announcementLink": "",
            "rightEligibilityLink": "",
            "source": "hamroshare",
        },
    ]

    changed = merge_symbol_right_shares(db, "NICA", "NIC Asia Bank Limited", new_issues)
    assert changed == 2
    issues = db["NICA"]["issues"]
    assert len(issues) == 2
    # Newest first
    assert issues[0]["bookClosureDateAD"] == "2026-11-27"
    assert issues[1]["bookClosureDateAD"] == "2022-01-10"
    # Preserved notes & non-empty fields when scrape had empty/0
    assert issues[0]["notes"] == "Keep my note"
    assert issues[0]["announcementLink"] == "https://example.com/old-ann"
    assert issues[0]["totalUnits"] == 74587835.0
    assert issues[0]["openingDateAD"] == "2026-12-15"


# ── _shares_held_at Tests ────────────────────────────────────────────────────

def test_shares_held_at_right_bonus_and_exclusive():
    txns = [
        {"type": "BUY", "symbol": "NICA", "quantity": 100, "date": "2026-11-01"},
        {"type": "BONUS", "symbol": "NICA", "quantity": 10, "date": "2026-11-10"},
        {"type": "RIGHT", "symbol": "NICA", "quantity": 20, "date": "2026-11-15"},
        {"type": "SELL", "symbol": "NICA", "quantity": 30, "date": "2026-11-20"},
        {"type": "BUY", "symbol": "NICA", "quantity": 50, "date": "2026-11-27"},
    ]
    # Exclusive (< 2026-11-27): excludes the purchase on book closure day itself
    assert nepse_server._shares_held_at(txns, "NICA", "2026-11-27", 150, exclusive=True) == 100.0
    # Inclusive (<= 2026-11-27): includes 2026-11-27 purchase (default for dividends)
    assert nepse_server._shares_held_at(txns, "NICA", "2026-11-27", 150) == 150.0
    # No history for symbol falls back to fallback_qty
    assert nepse_server._shares_held_at(txns, "UPCL", "2026-11-27", 75, exclusive=True) == 75
    # All txns after closure date -> 0, not fallback
    assert nepse_server._shares_held_at(txns, "NICA", "2026-10-01", 150, exclusive=True) == 0.0


# ── compute_portfolio_right_shares & API Tests ───────────────────────────────

def _write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def test_compute_portfolio_right_shares_and_endpoints(mock_portfolio):
    db_dir = os.path.join(PROJECT_ROOT, "db")
    right_path = os.path.join(db_dir, "right_shares.json")
    manual_path = os.path.join(db_dir, "manual_right_shares.json")

    mock_portfolio(
        holdings=[
            {"symbol": "NICA", "company": "NIC Asia Bank", "quantity": 150, "avgCost": 400, "dateAdded": "2026-11-01"},
            {"symbol": "HPPL", "company": "Himalayan Power", "quantity": 100, "avgCost": 300, "dateAdded": "2026-01-01"},
            {"symbol": "API", "company": "Api Power", "quantity": 40, "avgCost": 250, "dateAdded": "2025-01-01"},
            {"symbol": "UPCL", "company": "Universal Power", "quantity": 25, "avgCost": 200, "dateAdded": "2026-05-01"},
            {"symbol": "OLDCO", "company": "Old Co", "quantity": 50, "avgCost": 100, "dateAdded": "2026-06-01"},
        ],
        transactions=[
            {"type": "BUY", "symbol": "NICA", "quantity": 101, "price": 400, "date": "2026-11-20"},
            # Bought on closure date -> should NOT qualify for 2026-11-27 NICA right share
            {"type": "BUY", "symbol": "NICA", "quantity": 49, "price": 390, "date": "2026-11-27"},
            # HPPL: 100 bought before closure, 50 right allotted
            {"type": "BUY", "symbol": "HPPL", "quantity": 100, "price": 300, "date": "2026-01-15"},
            {"type": "RIGHT", "symbol": "HPPL", "quantity": 50, "price": 100, "date": "2026-06-01", "issueId": "HPPL_2026-03-24_1:0.5"},
        ],
    )

    _write_json(right_path, {
        "NICA": {
            "symbol": "NICA",
            "companyName": "NIC Asia Bank Limited",
            "issues": [{
                "issueId": "NICA_2026-11-27_1:0.50",
                "symbol": "NICA",
                "companyName": "NIC Asia Bank Limited",
                "ratioRaw": "1:0.50",
                "ratio": 0.5,
                "issuePrice": 100.0,
                "totalUnits": 74587835.0,
                "bookClosureDateAD": "2026-11-27",
                "openingDateAD": "",
                "closingDateAD": "",
                "listingDateAD": "",
                "source": "hamroshare",
            }],
        },
        "HPPL": {
            "symbol": "HPPL",
            "companyName": "Himalayan Power Partner Limited",
            "issues": [{
                "issueId": "HPPL_2026-03-24_1:0.5",
                "symbol": "HPPL",
                "companyName": "Himalayan Power Partner Limited",
                "ratioRaw": "1:0.5",
                "ratio": 0.5,
                "issuePrice": 100.0,
                "totalUnits": 5327085.0,
                "bookClosureDateAD": "2026-03-24",
                "openingDateAD": "2026-04-30",
                "closingDateAD": "2026-05-20",
                "listingDateAD": "2026-07-10",
                "source": "hamroshare",
            }],
        },
        "API": {
            "symbol": "API",
            "companyName": "Api Power Company Limited",
            "issues": [{
                "issueId": "API_2026-10-01_1:0.5",
                "symbol": "API",
                "companyName": "Api Power Company Limited",
                "ratioRaw": "1:0.5",
                "ratio": 0.5,
                "issuePrice": 100.0,
                "totalUnits": 1000000.0,
                "bookClosureDateAD": "2026-10-01",
                "openingDateAD": "2026-11-20",
                "closingDateAD": "2026-12-10",
                "listingDateAD": "",
                "source": "hamroshare",
            }],
        },
        "UPCL": {
            "symbol": "UPCL",
            "companyName": "Universal Power Company Limited",
            "issues": [{
                "issueId": "UPCL_tba_1:1",
                "symbol": "UPCL",
                "companyName": "Universal Power Company Limited",
                "ratioRaw": "1:1",
                "ratio": 1.0,
                "issuePrice": 100.0,
                "totalUnits": 24851236.0,
                "bookClosureDateAD": "",
                "openingDateAD": "",
                "closingDateAD": "",
                "listingDateAD": "",
                "source": "hamroshare",
            }],
        },
        "OLDCO": {
            "symbol": "OLDCO",
            "companyName": "Old Co",
            "issues": [{
                "issueId": "OLDCO_2026-01-01_1:1",
                "symbol": "OLDCO",
                "companyName": "Old Co",
                "ratioRaw": "1:1",
                "ratio": 1.0,
                "issuePrice": 100.0,
                "totalUnits": 10000.0,
                "bookClosureDateAD": "2026-01-01",
                "openingDateAD": "2026-02-01",
                "closingDateAD": "2026-02-20",
                "listingDateAD": "",
                "source": "hamroshare",
            }],
        },
    })

    # Manual entries: override API with eligibleQtyOverride=41; add a closed-pending-allotment for NICA; disabled entry ignored
    _write_json(manual_path, {
        "entries": [
            {
                "id": "API-ov",
                "symbol": "API",
                "issueId": "API_2026-10-01_1:0.5",
                "eligibleQtyOverride": 41,
            },
            {
                "id": "NICA-pend",
                "symbol": "NICA",
                "companyName": "NIC Asia Bank Limited",
                "ratioRaw": "10:1",
                "ratio": 0.1,
                "issuePrice": 100.0,
                "bookClosureDateAD": "2026-08-01",
                "openingDateAD": "2026-09-01",
                "closingDateAD": "2026-09-20",
                "eligibleQtyOverride": 80,
            },
            {
                "id": "UPCL-disabled",
                "symbol": "UPCL",
                "ratioRaw": "1:2",
                "ratio": 2.0,
                "disabled": True,
            },
        ]
    })

    result = nepse_server.compute_portfolio_right_shares(today="2026-11-27")
    issues_by_id = {i["issueId"]: i for i in result["issues"]}

    # OLDCO had dateAdded 2026-06-01 >= bookClosure 2026-01-01 and no txn history -> skipped
    assert "OLDCO_2026-01-01_1:1" not in issues_by_id

    # NICA auto: 101 eligible (2026-11-27 BUY excluded), 101 * 0.5 = 50.5 -> 50 shares + 0.5 remainder
    nica = issues_by_id["NICA_2026-11-27_1:0.50"]
    assert nica["eligibleQty"] == 101
    assert nica["entitledShares"] == 50
    assert nica["fractionalRemainder"] == pytest.approx(0.5)
    assert nica["costToApply"] == 5000.0
    assert nica["status"] == "book-closed-pending-open"
    assert nica["allotted"] is False

    # API overridden with eligibleQtyOverride=41 -> 20 shares, open-now
    api_iss = issues_by_id["API_2026-10-01_1:0.5"]
    assert api_iss["source"] == "manual-override"
    assert api_iss["eligibleQty"] == 41
    assert api_iss["entitledShares"] == 20
    assert api_iss["status"] == "open-now"

    # NICA manual closed-pending-allotment: 80 * 0.1 = 8 shares
    nica_pend = issues_by_id["NICA_2026-08-01_10:1"]
    assert nica_pend["status"] == "closed-pending-allotment"
    assert nica_pend["entitledShares"] == 8
    assert nica_pend["costToApply"] == 800.0

    # HPPL already allotted via RIGHT transaction
    hppl = issues_by_id["HPPL_2026-03-24_1:0.5"]
    assert hppl["allotted"] is True
    assert hppl["allottedQty"] == 50
    assert hppl["allottedDate"] == "2026-06-01"
    assert hppl["status"] == "allotted"

    # UPCL announced (disabled manual entry ignored)
    upcl = issues_by_id["UPCL_tba_1:1"]
    assert upcl["status"] == "announced"
    assert upcl["entitledShares"] == 25

    # Sorting: open-now first, allotted last
    statuses = [i["status"] for i in result["issues"]]
    assert statuses[0] == "open-now"
    assert statuses[-1] == "allotted"

    # Totals exclude allotted HPPL: activeIssues = 4 (API, NICA, NICA-pend, UPCL)
    totals = result["totals"]
    assert totals["activeIssues"] == 4
    assert totals["entitledShares"] == 50 + 20 + 8 + 25
    assert totals["totalCostToApply"] == pytest.approx(10300.0)
    assert totals["pendingAllotmentShares"] == 8
    assert totals["pendingCostToApply"] == pytest.approx(800.0)

    # Check Flask endpoints
    nepse_server.app.config["TESTING"] = True
    client = nepse_server.app.test_client()
    r_port = client.get("/api/right-shares/portfolio")
    assert r_port.status_code == 200
    assert "totals" in r_port.get_json()

    r_data = client.get("/api/right-shares/data")
    assert r_data.status_code == 200
    assert "NICA" in r_data.get_json()


def test_upcoming_book_closure_and_allotted_without_buy(mock_portfolio):
    db_dir = os.path.join(PROJECT_ROOT, "db")
    right_path = os.path.join(db_dir, "right_shares.json")
    manual_path = os.path.join(db_dir, "manual_right_shares.json")

    mock_portfolio(
        holdings=[
            {"symbol": "NICA", "company": "NIC Asia Bank", "quantity": 100, "avgCost": 400, "dateAdded": "2026-11-01"},
            {"symbol": "SICL", "company": "Shikhar Insurance", "quantity": 130, "avgCost": 500, "dateAdded": "2026-01-01"},
        ],
        transactions=[
            # Meroshare-imported SICL has only a RIGHT txn logged (no pre-closure BUY)
            {"type": "RIGHT", "symbol": "SICL", "quantity": 30, "price": 100, "date": "2026-04-01"},
        ],
    )
    _write_json(right_path, {
        "NICA": {
            "symbol": "NICA",
            "companyName": "NIC Asia Bank Limited",
            "issues": [{
                "issueId": "NICA_2026-12-05_1:0.50",
                "symbol": "NICA",
                "companyName": "NIC Asia Bank Limited",
                "ratioRaw": "1:0.50",
                "ratio": 0.5,
                "issuePrice": 100.0,
                "bookClosureDateAD": "2026-12-05",
                "openingDateAD": "",
                "closingDateAD": "",
                "listingDateAD": "",
            }],
        },
        "SICL": {
            "symbol": "SICL",
            "companyName": "Shikhar Insurance",
            "issues": [{
                "issueId": "SICL_2026-02-04_10:3",
                "symbol": "SICL",
                "companyName": "Shikhar Insurance",
                "ratioRaw": "10:3",
                "ratio": 0.3,
                "issuePrice": 100.0,
                "bookClosureDateAD": "2026-02-04",
                "openingDateAD": "2026-03-15",
                "closingDateAD": "2026-04-04",
                "listingDateAD": "2026-06-10",
            }],
        },
    })
    _write_json(manual_path, {"entries": []})

    res = nepse_server.compute_portfolio_right_shares(today="2026-11-27")
    by_id = {i["issueId"]: i for i in res["issues"]}
    assert by_id["NICA_2026-12-05_1:0.50"]["status"] == "book-closure-upcoming"
    assert by_id["NICA_2026-12-05_1:0.50"]["eligibleQty"] == 100
    assert by_id["SICL_2026-02-04_10:3"]["status"] == "allotted"
    assert by_id["SICL_2026-02-04_10:3"]["allotted"] is True
    assert by_id["SICL_2026-02-04_10:3"]["allottedQty"] == 30


def test_hamroshare_get_ipos_preserves_tab_labels_and_right_share_fields(monkeypatch):
    import asyncio

    sample_rsc = (
        '1:{"label":"IPO","issues":[{"company":{"symbol":"<a>ABC</a>","companyname":"<a>ABC Ltd</a>"},'
        '"displayable_share_type":"Others","issue_price":"100","total_units":"1000",'
        '"opening_date":"2026-12-01","closing_date":"2026-12-05","final_date":"","ratio_value":null}]}'
        '2:{"label":"Right Share","issues":[{"company":{"symbol":"<a>NICA</a>","companyname":"<a>NIC Asia Bank Limited</a>"},'
        '"displayable_share_type":"Others","issue_price":"100.00","total_units":"74587835.00",'
        '"opening_date":"","closing_date":"","final_date":"2026-11-27","ratio_value":"1:0.50"}]}'
        '3:{"label":"Mutual Fund","issues":[{"company":{"symbol":"<a>NIBLSF</a>","companyname":"<a>NIBL SF</a>"},'
        '"displayable_share_type":"Others","issue_price":"10","total_units":"5000000",'
        '"opening_date":"2026-12-02","closing_date":"2026-12-09","final_date":"","ratio_value":null}]}'
    )

    class _FakeResp:
        status_code = 200
        text = sample_rsc

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def get(self, *args, **kwargs):
            return _FakeResp()

    monkeypatch.setattr(nepse_server.httpx, "AsyncClient", _FakeClient)
    fetcher = nepse_server.HamroShareMarketFetcher()
    issues = asyncio.run(fetcher.get_ipos())
    by_sym = {i["symbol"]: i for i in issues}

    assert by_sym["ABC"]["share_type"] == "IPO"
    assert by_sym["NIBLSF"]["share_type"] == "Mutual Fund"
    assert by_sym["NICA"]["share_type"] == "Right Share"
    assert by_sym["NICA"]["ratio_value"] == "1:0.50"
    assert by_sym["NICA"]["book_closure_date"] == "2026-11-27"
    assert by_sym["NICA"]["final_date"] == "2026-11-27"


def test_manual_right_shares_crud_api():
    db_dir = os.path.join(PROJECT_ROOT, "db")
    manual_path = os.path.join(db_dir, "manual_right_shares.json")
    _write_json(manual_path, {"entries": []})

    nepse_server.app.config["TESTING"] = True
    client = nepse_server.app.test_client()

    # Validation error when symbol missing
    r_bad = client.post("/api/manual-right-shares/add", json={"ratioRaw": "1:0.5"})
    assert r_bad.status_code == 400

    # Add
    r_add = client.post(
        "/api/manual-right-shares/add",
        json={"symbol": "nica", "ratioRaw": "1:0.50", "bookClosureDateAD": "2026-11-27"},
    )
    assert r_add.status_code == 200
    entries = r_add.get_json()["entries"]
    assert len(entries) == 1
    entry_id = entries[0]["id"]
    assert entries[0]["symbol"] == "NICA"
    assert entries[0]["ratio"] == 0.5

    # Get
    r_get = client.get("/api/manual-right-shares")
    assert r_get.status_code == 200
    assert len(r_get.get_json()["entries"]) == 1

    # Put
    r_put = client.put(f"/api/manual-right-shares/{entry_id}", json={"issuePrice": 120.0})
    assert r_put.status_code == 200
    assert r_put.get_json()["entries"][0]["issuePrice"] == 120.0

    # Put 404
    assert client.put("/api/manual-right-shares/missing-id", json={"issuePrice": 100}).status_code == 404

    # Delete
    r_del = client.delete(f"/api/manual-right-shares/{entry_id}")
    assert r_del.status_code == 200
    assert r_del.get_json()["entries"] == []

    # Delete 404
    assert client.delete(f"/api/manual-right-shares/{entry_id}").status_code == 404


# ── portfolio_db exercise-right API Tests ────────────────────────────────────

def _http_post_json(url: str, payload: dict) -> tuple[int, dict]:
    body = json.dumps(payload).encode("utf-8")
    req = Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_exercise_right_wacc_and_idempotency(tmp_path, monkeypatch):
    temp_db = tmp_path / "portfolio.json"
    temp_db.write_text(
        json.dumps({
            "holdings": [
                {"symbol": "NICA", "company": "NIC Asia Bank", "quantity": 100, "avgCost": 400.0, "dateAdded": "2026-01-01"}
            ],
            "transactions": [],
            "valueHistory": [],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(portfolio_db, "DB_PATH", str(temp_db))

    server = HTTPServer(("127.0.0.1", 0), portfolio_db.PortfolioHandler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        base_url = f"http://127.0.0.1:{port}/api/holdings/exercise-right"

        # Invalid payload -> 400
        code, _ = _http_post_json(base_url, {"symbol": "NICA", "quantity": 0})
        assert code == 400

        # Exercise 50 right shares @ 100 -> new qty 150, WACC = (40000 + 5000)/150 = 300.0
        code, resp = _http_post_json(
            base_url,
            {
                "symbol": "nica",
                "quantity": 50,
                "issuePrice": 100,
                "date": "2026-12-20",
                "issueId": "NICA_2026-11-27_1:0.50",
            },
        )
        assert code == 200
        assert resp["success"] is True
        assert resp["action"] == "exercised"
        assert resp["holding"]["quantity"] == 150
        assert resp["holding"]["avgCost"] == 300.0
        assert resp["transaction"]["type"] == "RIGHT"
        assert resp["transaction"]["issueId"] == "NICA_2026-11-27_1:0.50"

        # Duplicate issueId -> 409
        code_dup, resp_dup = _http_post_json(
            base_url,
            {
                "symbol": "NICA",
                "quantity": 50,
                "issuePrice": 100,
                "issueId": "NICA_2026-11-27_1:0.50",
            },
        )
        assert code_dup == 409
        assert "already logged" in resp_dup["error"].lower()

        # New symbol (not previously in holdings) -> inserts holding at issuePrice
        code_new, resp_new = _http_post_json(
            base_url,
            {
                "symbol": "HPPL",
                "company": "Himalayan Power",
                "quantity": 20,
                "date": "2026-12-21",
                "issueId": "HPPL_2026-03-24_1:0.5",
            },
        )
        assert code_new == 200
        assert resp_new["holding"]["symbol"] == "HPPL"
        assert resp_new["holding"]["quantity"] == 20
        assert resp_new["holding"]["avgCost"] == 100.0
    finally:
        server.shutdown()
        server.server_close()


def test_get_transactions_by_period_accepts_date_only_right_transactions():
    from datetime import datetime, timedelta
    recent_day = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d")
    old_day = (datetime.now() - timedelta(days=400)).strftime("%Y-%m-%d")
    mock_db = {
        "transactions": [
            {"type": "RIGHT", "symbol": "NICA", "quantity": 10, "price": 100.0, "date": recent_day},
            {"type": "BUY", "symbol": "NICA", "quantity": 20, "price": 400.0, "date": f"{old_day} 10:00:00"},
        ]
    }
    res_1m = portfolio_db.get_transactions_by_period(mock_db, "1m")
    assert len(res_1m) == 1
    assert res_1m[0]["type"] == "RIGHT"
    res_all = portfolio_db.get_transactions_by_period(mock_db, "all")
    assert len(res_all) == 2
