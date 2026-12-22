"""Unit tests for tools/nepse_notifier.py."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
import re
import sys

import pytest

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import nepse_notifier as nn  # noqa: E402


EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "]"
)


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _make_minimal_db(db_dir: Path) -> None:
    _write_json(
        db_dir / "portfolio.json",
        {
            "holdings": [
                {"symbol": "NABIL", "company": "Nabil Bank", "quantity": 50, "avgCost": 500.0},
                {"symbol": "BHL", "company": "Balephi Hydro", "quantity": 20, "avgCost": 100.0},
                {"symbol": "NIBLSF", "company": "NIBL Sahabhagita", "quantity": 100, "avgCost": 10.0},
            ],
            "watchlist": [
                {"symbol": "SHIVM", "company": "Shivam Cements", "dateAdded": "2026-07-07"},
            ],
        },
    )
    _write_json(db_dir / "dividend_data.json", {})
    _write_json(db_dir / "manual_dividends.json", {"entries": []})
    _write_json(db_dir / "right_shares.json", {})
    _write_json(db_dir / "news_events.json", {"events": []})
    _write_json(
        db_dir / "portfolio_health.json",
        {
            "holdings": [
                {"symbol": "NABIL", "sector": "Commercial Bank", "currentValue": 27500.0},
                {"symbol": "BHL", "sector": "Hydropower", "currentValue": 4000.0},
                {"symbol": "NIBLSF", "sector": "Mutual Fund", "currentValue": 1050.0},
            ],
            "warningItems": [
                {"code": "w_npl_high", "params": {"symbol": "NICA"}, "text": "Existing warning"},
            ],
        },
    )
    _write_json(
        db_dir / "refresh_meta.json",
        {
            "lastDailyRefresh": "2026-12-07",
            "newsSymbolsFailed": 0,
            "newsEventsOk": True,
            "priceHistoryOk": True,
        },
    )


# ---------------------------------------------------------------------------
# 1. Schedule, Weekend, Quiet Hours & Holiday Gating
# ---------------------------------------------------------------------------

def test_trading_days_and_quiet_hours():
    cfg = dict(nn.DEFAULT_CONFIG)
    mon_midday = datetime(2026, 12, 7, 12, 0, tzinfo=nn.NPT)
    fri_midday = datetime(2026, 12, 11, 12, 0, tzinfo=nn.NPT)
    sat_midday = datetime(2026, 12, 5, 12, 0, tzinfo=nn.NPT)
    sun_midday = datetime(2026, 12, 6, 12, 0, tzinfo=nn.NPT)

    assert nn.is_trading_day(mon_midday, cfg) is True
    assert nn.is_trading_day(fri_midday, cfg) is True
    assert nn.is_trading_day(sat_midday, cfg) is False
    assert nn.is_trading_day(sun_midday, cfg) is False
    assert nn.is_within_market_hours(mon_midday, cfg) is True
    assert nn.is_within_market_hours(datetime(2026, 12, 7, 15, 1, tzinfo=nn.NPT), cfg) is False

    # Wrap-around quiet hours 21:00-08:30
    assert nn.is_quiet_hours(datetime(2026, 12, 7, 21, 0, tzinfo=nn.NPT), cfg) is True
    assert nn.is_quiet_hours(datetime(2026, 12, 7, 2, 15, tzinfo=nn.NPT), cfg) is True
    assert nn.is_quiet_hours(datetime(2026, 12, 7, 8, 29, tzinfo=nn.NPT), cfg) is True
    assert nn.is_quiet_hours(datetime(2026, 12, 7, 8, 30, tzinfo=nn.NPT), cfg) is False
    assert nn.is_quiet_hours(datetime(2026, 12, 7, 20, 59, tzinfo=nn.NPT), cfg) is False

    # Dict format quiet_hours support
    dict_cfg = {**cfg, "quiet_hours": {"start": "22:00", "end": "07:00"}}
    assert nn.is_quiet_hours(datetime(2026, 12, 7, 21, 30, tzinfo=nn.NPT), dict_cfg) is False
    assert nn.is_quiet_hours(datetime(2026, 12, 7, 22, 30, tzinfo=nn.NPT), dict_cfg) is True


def test_weekend_and_holiday_gating(tmp_path: Path):
    _make_minimal_db(tmp_path)
    cfg = nn.load_or_init_config(tmp_path)
    sat = datetime(2026, 12, 5, 12, 0, tzinfo=nn.NPT)
    res_sat = nn.evaluate_cycle(db_dir=tmp_path, now=sat, config=cfg, persist_state=False)
    assert res_sat["skipped_reason"] == "non_trading_day"
    assert res_sat["emitted"] == []

    # Holiday on Monday 11:30 NPT: nepse_server reports is_open=False and HamroShare has yesterday's date
    mon = datetime(2026, 12, 7, 11, 30, tzinfo=nn.NPT)
    res_hol = nn.evaluate_cycle(
        db_dir=tmp_path,
        now=mon,
        config=cfg,
        state={**nn.default_state(), "known_health_warnings": ["w_npl_high:NICA"], "known_dividend_keys": []},
        status_fetcher=lambda _url: {"is_open": False, "status": "CLOSE", "source": "live"},
        server_live_fetcher=lambda _url: {
            "nepse_index": {"value": 2700.0, "change_pct": 2.5, "timestamp": "2026-12-04T15:00:00"},
            "stocks": {"NABIL": {"symbol": "NABIL", "ltp": 580.0, "previous_close": 520.0, "change_pct": 11.5, "updated_at": "2026-12-04T15:00:00"}},
            "source": "nepse_server",
        },
        hamro_fetcher=lambda: None,
        persist_state=False,
    )
    assert res_hol["skipped_reason"] == "holiday"
    assert res_hol["emitted"] == []


def test_offline_silent_backoff(tmp_path: Path):
    _make_minimal_db(tmp_path)
    cfg = nn.load_or_init_config(tmp_path)
    mon = datetime(2026, 12, 7, 12, 0, tzinfo=nn.NPT)
    res = nn.evaluate_cycle(
        db_dir=tmp_path,
        now=mon,
        config=cfg,
        status_fetcher=lambda _u: None,
        server_live_fetcher=lambda _u: None,
        hamro_fetcher=lambda: None,
        persist_state=False,
    )
    assert res["market"]["offline"] is True
    assert res["emitted"] == []


# ---------------------------------------------------------------------------
# 2. Sleep-Gap Detection & Single Catch-Up Digest
# ---------------------------------------------------------------------------

def test_sleep_gap_catchup_suppresses_stale_intraday_spam(tmp_path: Path):
    _make_minimal_db(tmp_path)
    cfg = nn.load_or_init_config(tmp_path)
    now = datetime(2026, 12, 7, 13, 30, tzinfo=nn.NPT)

    # Normal 2-minute interval -> not a gap
    no_gap = nn.detect_sleep_gap((now - timedelta(seconds=120)).isoformat(), now, 120, cfg)
    assert no_gap["is_gap"] is False
    assert no_gap["intraday_catchup_needed"] is False

    # Overnight gap (yesterday 15:10 -> today 09:00) -> gap=True, intraday_catchup=False
    morning = datetime(2026, 12, 7, 9, 0, tzinfo=nn.NPT)
    overnight = nn.detect_sleep_gap(datetime(2026, 12, 4, 15, 10, tzinfo=nn.NPT).isoformat(), morning, 120, cfg)
    assert overnight["is_gap"] is True
    assert overnight["intraday_catchup_needed"] is False

    # Same-day 45-min sleep during market hours -> single catch-up digest instead of multiple intraday ticks
    state = {
        **nn.default_state(),
        "last_poll_at": (now - timedelta(minutes=45)).isoformat(),
        "known_health_warnings": ["w_npl_high:NICA"],
        "known_dividend_keys": [],
    }
    market = {
        "nepse_index": {"value": 2760.0, "change": 60.0, "change_pct": 2.22, "timestamp": "2026-12-07T13:30:00"},
        "stocks": {
            "NABIL": {"symbol": "NABIL", "ltp": 590.0, "previous_close": 550.0, "change_pct": 7.27, "updated_at": "2026-12-07T13:30:00"},
            "BHL": {"symbol": "BHL", "ltp": 230.0, "previous_close": 200.0, "change_pct": 15.0, "updated_at": "2026-12-07T13:30:00"},
        },
        "is_open": True,
        "is_holiday": False,
        "traded_today": True,
        "offline": False,
        "source": "mock",
    }
    res = nn.evaluate_cycle(db_dir=tmp_path, now=now, config=cfg, state=state, market=market, persist_state=False)
    rules = [ev["rule"] for ev in res["emitted"]]
    assert rules == ["sleep_catchup"]
    assert "45m" in res["emitted"][0]["title"]


# ---------------------------------------------------------------------------
# 3. Book-Closure T-3/T-1/T-0, Ex-Div Math, Bonus Listing, Right Shares & AGM
# ---------------------------------------------------------------------------

def test_ex_dividend_price_math():
    # (1000 - 15) / (1 + 10/100) = 985 / 1.1 = 895.45
    assert nn.compute_ex_dividend_price(1000.0, bonus_pct=10.0, cash_pct=15.0, par_value=100.0) == 895.45
    # Mutual fund Rs 10 par: 13% cash = Rs 1.30 -> 10.50 - 1.30 = 9.20
    assert nn.compute_ex_dividend_price(10.50, bonus_pct=0.0, cash_pct=13.0, par_value=10.0) == 9.20
    assert nn.compute_ex_dividend_price(0.0, bonus_pct=10.0, cash_pct=5.0) is None


def test_corporate_actions_book_closure_and_dividends(tmp_path: Path):
    _make_minimal_db(tmp_path)
    now = datetime(2026, 12, 7, 10, 0, tzinfo=nn.NPT)  # Mon 2026-12-07
    _write_json(
        tmp_path / "dividend_data.json",
        {
            "NABIL": {
                "symbol": "NABIL",
                "dividends": [
                    {
                        "fiscalYear": "082-083",
                        "bonusPercent": 10.0,
                        "cashPercent": 15.0,
                        "totalPercent": 25.0,
                        "bookClosureDateAD": "2026-12-08",  # T-1 Last Buy Day
                        "bonusListingDateAD": "",
                        "closePrice": 1000.0,
                    }
                ],
            },
            "BHL": {
                "symbol": "BHL",
                "dividends": [
                    {
                        "fiscalYear": "081-082",
                        "bonusPercent": 5.0,
                        "cashPercent": 0.0,
                        "totalPercent": 5.0,
                        "bookClosureDateAD": "2026-12-10",  # T-3
                        "bonusListingDateAD": "2026-12-07",  # Listed today
                        "closePrice": 210.0,
                    }
                ],
            },
            "NIBLSF": {
                "symbol": "NIBLSF",
                "dividends": [
                    {
                        "fiscalYear": "082-083",
                        "bonusPercent": 0.0,
                        "cashPercent": 13.0,
                        "totalPercent": 13.0,
                        "bookClosureDateAD": "2026-12-07",  # T-0 Ex-Dividend today
                        "closePrice": 10.50,
                    }
                ],
            },
        },
    )
    _write_json(
        tmp_path / "right_shares.json",
        {
            "SHIVM": {
                "symbol": "SHIVM",
                "issues": [
                    {
                        "issueId": "SHIVM_1:0.5",
                        "ratioRaw": "1:0.5",
                        "openingDateAD": "2026-12-07",
                        "closingDateAD": "2026-12-08",
                    }
                ],
            }
        },
    )
    _write_json(
        tmp_path / "news_events.json",
        {
            "events": [
                {
                    "id": "agm1",
                    "symbol": "NABIL",
                    "event_type": "agm",
                    "headline": "Nabil calls AGM",
                    "is_roundup": False,
                    "fields": {"agm_date": "2026-12-10", "agm_date_bs": "Mangsir 24"},
                }
            ]
        },
    )

    cfg = nn.load_or_init_config(tmp_path)
    cfg["max_daily_toasts"] = 20
    state = {**nn.default_state(), "known_health_warnings": ["w_npl_high:NICA"], "known_dividend_keys": []}
    res = nn.evaluate_cycle(
        db_dir=tmp_path,
        now=now,
        config=cfg,
        state=state,
        market={"nepse_index": None, "stocks": {}, "is_open": False, "is_holiday": False, "traded_today": False, "offline": False},
        persist_state=False,
    )
    by_key = {ev["key"]: ev for ev in res["emitted"]}

    assert "dividend_proposal:NABIL:082-083:10.00_15.00" in by_key
    assert "book_closure:NABIL:2026-12-08:T-1" in by_key
    assert by_key["book_closure:NABIL:2026-12-08:T-1"]["value"] == 895.45
    assert "Last Buy Day" in by_key["book_closure:NABIL:2026-12-08:T-1"]["title"]

    assert "book_closure:BHL:2026-12-10:T-3" in by_key
    assert by_key["book_closure:BHL:2026-12-10:T-3"]["value"] == 200.0
    assert "bonus_listing:BHL:2026-12-07:081-082" in by_key

    assert "book_closure:NIBLSF:2026-12-07:T-0" in by_key
    assert by_key["book_closure:NIBLSF:2026-12-07:T-0"]["value"] == 9.20

    assert "right_share_open:SHIVM:2026-12-07:SHIVM_1:0.5" in by_key
    assert "right_share_closing:SHIVM:2026-12-08:T-1" in by_key
    assert "agm_reminder:NABIL:2026-12-10:T-3" in by_key


# ---------------------------------------------------------------------------
# 4. Watchlist Targets, 2026 Circuit, Market Close Digest
# ---------------------------------------------------------------------------

def test_watchlist_targets_circuit_and_close_digest(tmp_path: Path):
    _make_minimal_db(tmp_path)
    cfg = nn.load_or_init_config(tmp_path)
    cfg["watchlist_targets"] = {"SHIVM": {"buy_below": 510.0, "sell_above": 600.0}}

    now_open = datetime(2026, 12, 7, 13, 0, tzinfo=nn.NPT)
    market_open = {
        "nepse_index": {"value": 2750.0, "change": 45.0, "change_pct": 1.66, "timestamp": "2026-12-07T13:00:00"},
        "stocks": {
            "NABIL": {"symbol": "NABIL", "ltp": 560.0, "previous_close": 550.0, "change_pct": 1.82, "updated_at": "2026-12-07T13:00:00"},
            "BHL": {"symbol": "BHL", "ltp": 229.6, "previous_close": 200.0, "change_pct": 14.8, "updated_at": "2026-12-07T13:00:00"},
            "SHIVM": {"symbol": "SHIVM", "ltp": 505.0, "previous_close": 520.0, "change_pct": -2.88, "updated_at": "2026-12-07T13:00:00"},
        },
        "is_open": True,
        "is_holiday": False,
        "traded_today": True,
        "offline": False,
    }
    state = {**nn.default_state(), "known_health_warnings": ["w_npl_high:NICA"], "known_dividend_keys": []}
    res_intra = nn.evaluate_cycle(db_dir=tmp_path, now=now_open, config=cfg, state=state, market=market_open, persist_state=False)
    rules_intra = {ev["rule"]: ev for ev in res_intra["emitted"]}
    assert "index_move" in rules_intra
    assert "stock_circuit" in rules_intra
    assert rules_intra["stock_circuit"]["severity"] == "critical"
    assert "watchlist_target" in rules_intra
    assert rules_intra["watchlist_target"]["tier"] == "buy_below"

    # Market close digest at 15:05 NPT
    now_close = datetime(2026, 12, 7, 15, 5, tzinfo=nn.NPT)
    market_close = {**market_open, "is_open": False, "traded_today": True}
    res_close = nn.evaluate_cycle(db_dir=tmp_path, now=now_close, config=cfg, state=state, market=market_close, persist_state=False)
    close_evs = [ev for ev in res_close["emitted"] if ev["rule"] == "market_close_digest"]
    assert len(close_evs) == 1
    # NABIL: 50*(560-550)=+500; BHL: 20*(229.6-200)=+592 -> +1092.00
    assert close_evs[0]["value"] == 1092.0
    assert "BHL" in close_evs[0]["message"]


# ---------------------------------------------------------------------------
# 5. Health Warning Diffing & Stale Refresh Meta
# ---------------------------------------------------------------------------

def test_health_warning_diffing_and_stale_refresh(tmp_path: Path):
    _make_minimal_db(tmp_path)
    cfg = nn.load_or_init_config(tmp_path)
    now = datetime(2026, 12, 7, 10, 0, tzinfo=nn.NPT)
    market_idle = {"nepse_index": None, "stocks": {}, "is_open": False, "is_holiday": False, "traded_today": False, "offline": False}

    # First run bootstraps known_health_warnings silently without blasting existing warnings
    res1 = nn.evaluate_cycle(db_dir=tmp_path, now=now, config=cfg, market=market_idle, persist_state=True)
    assert [ev for ev in res1["emitted"] if ev["rule"] == "health_warning"] == []

    # Add a new warning + stale refresh_meta
    health = json.loads((tmp_path / "portfolio_health.json").read_text(encoding="utf-8"))
    health["warningItems"].append({"code": "w_de_high", "params": {"symbol": "BHL"}, "text": "BHL D/E above 2.0"})
    _write_json(tmp_path / "portfolio_health.json", health)
    _write_json(tmp_path / "refresh_meta.json", {"lastDailyRefresh": "2026-12-03", "newsSymbolsFailed": 1, "newsEventsOk": True, "priceHistoryOk": True})

    res2 = nn.evaluate_cycle(db_dir=tmp_path, now=now + timedelta(minutes=5), config=cfg, market=market_idle, persist_state=True)
    rules2 = {ev["rule"]: ev for ev in res2["emitted"]}
    assert "health_warning" in rules2
    assert rules2["health_warning"]["symbol"] == "BHL"
    assert "stale_data" in rules2

    # Third run: no new warnings, same day -> deduplicated
    res3 = nn.evaluate_cycle(db_dir=tmp_path, now=now + timedelta(minutes=10), config=cfg, market=market_idle, persist_state=True)
    assert res3["emitted"] == []


# ---------------------------------------------------------------------------
# 6. Deduplication, Daily Cap, Pause & Muted Symbols
# ---------------------------------------------------------------------------

def test_deduplication_daily_cap_and_pause(tmp_path: Path):
    cfg = {**nn.DEFAULT_CONFIG, "max_daily_toasts": 2, "muted_symbols": ["MUTED"]}
    state = nn.default_state()
    now = datetime(2026, 12, 7, 12, 0, tzinfo=nn.NPT)

    candidates = [
        nn.make_event(rule="stock_move", symbol="MUTED", date_or_fy="2026-12-07", tier="5pct", title="M", message="M", url="http://localhost:5175/", now=now),
        nn.make_event(rule="stock_move", symbol="NABIL", date_or_fy="2026-12-07", tier="5pct", title="A", message="A", url="http://localhost:5175/", now=now),
        nn.make_event(rule="stock_move", symbol="NABIL", date_or_fy="2026-12-07", tier="5pct", title="A", message="A", url="http://localhost:5175/", now=now),
        nn.make_event(rule="stock_move", symbol="BHL", date_or_fy="2026-12-07", tier="5pct", title="B", message="B", url="http://localhost:5175/", now=now),
        nn.make_event(rule="stock_move", symbol="HDL", date_or_fy="2026-12-07", tier="5pct", title="C", message="C", url="http://localhost:5175/", now=now),
    ]
    emitted, suppressed = nn.apply_anti_spam(candidates, state, cfg, now)
    assert [e["symbol"] for e in emitted] == ["NABIL", "BHL"]
    assert [s["suppressed_reason"] for s in suppressed] == ["muted_symbol", "duplicate_key", "daily_cap"]

    # Pause window suppresses everything
    state["paused_until"] = (now + timedelta(hours=2)).isoformat()
    emitted_p, sup_p = nn.apply_anti_spam(
        [nn.make_event(rule="index_move", symbol="NEPSE", date_or_fy="2026-12-07", tier="3pct", title="X", message="X", url="http://localhost:5175/", now=now)],
        state,
        cfg,
        now,
    )
    assert emitted_p == []
    assert sup_p[0]["suppressed_reason"] == "paused"


# ---------------------------------------------------------------------------
# 7. --simulate Execution & Zero-Emoji Guardrail
# ---------------------------------------------------------------------------

def test_simulate_non_mutating_and_zero_emojis(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    _make_minimal_db(tmp_path)
    _write_json(
        tmp_path / "dividend_data.json",
        {
            "NABIL": {
                "symbol": "NABIL",
                "dividends": [
                    {
                        "fiscalYear": "082-083",
                        "bonusPercent": 5.0,
                        "cashPercent": 10.8,
                        "totalPercent": 15.8,
                        "bookClosureDateAD": "2026-12-08",
                        "closePrice": 549.0,
                    }
                ],
            }
        },
    )
    events = nn.run_simulation(db_dir=tmp_path, json_events=True)
    captured = capsys.readouterr().out.strip().splitlines()
    assert len(events) >= 5
    assert len(captured) == len(events)
    assert not (tmp_path / "notification_state.json").exists()

    for line in captured:
        payload = json.loads(line)
        for req_field in ("title", "message", "url", "severity"):
            assert req_field in payload and payload[req_field]
        assert not EMOJI_RE.search(payload["title"])
        assert not EMOJI_RE.search(payload["message"])

    # Also verify source code of tools/nepse_notifier.py contains zero emojis
    src = Path(nn.__file__).read_text(encoding="utf-8")
    assert not EMOJI_RE.search(src)


def test_simulate_text_mode_single_holding_and_high_cap(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    _write_json(
        tmp_path / "portfolio.json",
        {
            "holdings": [
                {"symbol": "NABIL", "company": "Nabil Bank", "quantity": 10, "avgCost": 500.0},
            ],
            "watchlist": [],
        },
    )
    _write_json(tmp_path / "dividend_data.json", {})
    _write_json(tmp_path / "manual_dividends.json", {"entries": []})
    _write_json(tmp_path / "right_shares.json", {})
    _write_json(tmp_path / "news_events.json", {"events": []})
    _write_json(tmp_path / "portfolio_health.json", {"holdings": [], "warningItems": []})
    _write_json(tmp_path / "refresh_meta.json", {"lastDailyRefresh": "2026-12-07"})
    _write_json(tmp_path / "notification_config.json", {**nn.DEFAULT_CONFIG, "max_daily_toasts": 25})

    events = nn.run_simulation(db_dir=tmp_path, json_events=False)
    output = capsys.readouterr().out
    assert len(events) >= 1
    assert "Stage 5 | 22:15 NPT" in output
    assert "daily_cap_suppressed=1 (reason=daily_cap)" in output
    assert not (tmp_path / "notification_state.json").exists()


def test_live_hamroshare_dividend_parse_and_throttled_detection(tmp_path: Path):
    _make_minimal_db(tmp_path)
    cfg = {**nn.DEFAULT_CONFIG, "dividend_poll_interval_seconds": 1800}
    now = datetime(2026, 12, 7, 13, 0, tzinfo=nn.NPT)
    market_idle = {"nepse_index": None, "stocks": {}, "is_open": False, "is_holiday": False, "traded_today": False, "offline": False}

    # Bootstrap state cleanly on first run without live dividend changes
    nn.evaluate_cycle(db_dir=tmp_path, now=now, config=cfg, market=market_idle, persist_state=True, dividend_fetcher=lambda: {})

    sample_rsc = (
        '42:["$","div",null,{"id":1,"label":"FY 2082/2083","rows":'
        '[{"symbol":"NABIL","year":"2082/2083","bonus_share":"20.0","cash_dividend":"5.0",'
        '"total_dividend":"25.0","bookclose_date":"2027-01-05 [2083-09-21]","announcement_date":"2026-12-07","close":"1315"}]}]'
    )
    parsed = nn.parse_hamroshare_dividends(sample_rsc)
    assert "NABIL" in parsed
    assert parsed["NABIL"][0]["fiscalYear"] == "082-083"
    assert parsed["NABIL"][0]["bookClosureDateAD"] == "2027-01-05"

    calls = {"n": 0}

    def fake_div_fetcher():
        calls["n"] += 1
        return parsed

    # Within throttle window (5m < 30m): skipped unless forced
    res_throttled = nn.evaluate_cycle(
        db_dir=tmp_path,
        now=now + timedelta(minutes=5),
        config=cfg,
        market=market_idle,
        persist_state=True,
        dividend_fetcher=fake_div_fetcher,
    )
    assert calls["n"] == 0
    assert res_throttled["emitted"] == []

    # Forced or after 30m interval: fetches and emits new FY 082-083 dividend popup without writing dividend_data.json
    res_due = nn.evaluate_cycle(
        db_dir=tmp_path,
        now=now + timedelta(minutes=35),
        config=cfg,
        market=market_idle,
        persist_state=True,
        dividend_fetcher=fake_div_fetcher,
    )
    assert calls["n"] == 1
    assert any(ev["rule"] == "dividend_proposal" and ev["symbol"] == "NABIL" for ev in res_due["emitted"])
    assert json.loads((tmp_path / "dividend_data.json").read_text(encoding="utf-8")) == {}
