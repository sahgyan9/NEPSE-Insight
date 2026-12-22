"""
NEPSE Portfolio Insight — Lightweight Mon-Fri Background Monitor & Notification Engine.

Reads local portfolio, dividend, right-share, news-event, health, and refresh metadata
databases strictly READ-ONLY, polls live NEPSE / HamroShare market feeds during active
trading hours (Asia/Kathmandu UTC+05:45), applies anti-spam deduplication/cooldown/daily-cap
and sleep-gap catch-up rules, and emits notifications as CLI text, newline-delimited JSON
events (--json-events for the C# Windows Tray host), or optional Telegram messages.

Inputs (strictly read-only):
    - db/portfolio.json
    - db/dividend_data.json
    - db/manual_dividends.json
    - db/right_shares.json
    - db/news_events.json
    - db/portfolio_health.json
    - db/refresh_meta.json
    - db/prices/<SYM>.json (read-only fallback for simulation)

Config & State (created/updated atomically via os.replace):
    - db/notification_config.json (auto-created with defaults if absent)
    - db/notification_state.json  (never mutated during --simulate or --dry-run)

How to run:
    .venv\\Scripts\\python.exe tools/nepse_notifier.py --once
    .venv\\Scripts\\python.exe tools/nepse_notifier.py --daemon --json-events
    .venv\\Scripts\\python.exe tools/nepse_notifier.py --simulate --dry-run
    .venv\\Scripts\\python.exe tools/nepse_notifier.py --status
"""

from __future__ import annotations

import argparse
import copy
from datetime import date, datetime, time as dt_time, timedelta, timezone
import json
import os
from pathlib import Path
import re
import signal
import sys
import tempfile
import time
from typing import Any, Callable

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_DIR = ROOT_DIR / "db"
DEFAULT_ENV_PATH = ROOT_DIR / ".env"

# Nepal Standard Time is permanently UTC+05:45 (no DST), avoiding Windows tzdata dependency.
NPT = timezone(timedelta(hours=5, minutes=45), name="NPT")

ACTIVE_DIVIDEND_FY = "082-083"
DEFAULT_MUTUAL_FUND_SYMBOLS = {
    "CSBY", "CSY", "KDBY", "MMF1", "NBF3", "NIBLSF", "NMBSBFE",
}

DEFAULT_CONFIG: dict[str, Any] = {
    "trading_days": ["Mon", "Tue", "Wed", "Thu", "Fri"],
    "market_open_npt": "11:00",
    "market_close_npt": "15:00",
    "quiet_hours": "21:00-08:30",
    "poll_interval_seconds": 120,
    "off_hours_poll_seconds": 900,
    "dividend_poll_interval_seconds": 1800,
    "index_move_pct": 1.5,
    "stock_move_pct": 5.0,
    "circuit_pct": 14.5,
    "book_closure_days": [3, 1, 0],
    "agm_reminder_days": [3, 1, 0],
    "right_share_closing_days": [3, 1, 0],
    "max_daily_toasts": 8,
    "watchlist_targets": {},
    "muted_symbols": [],
    "stale_refresh_days": 2,
    "cooldown_minutes": 1440,
    "nepse_server_url": "http://127.0.0.1:8002",
    "dashboard_url": "http://localhost:5175",
    "telegram_enabled": False,
}

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "RSC": "1",
}


# ---------------------------------------------------------------------------
# Timezone & Schedule Helpers
# ---------------------------------------------------------------------------

def now_npt() -> datetime:
    """Return current timezone-aware datetime in Asia/Kathmandu (UTC+05:45)."""
    return datetime.now(NPT)


def ensure_npt(dt: datetime) -> datetime:
    """Normalize a naive or aware datetime to UTC+05:45."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=NPT)
    return dt.astimezone(NPT)


def parse_hhmm(value: str, fallback: dt_time) -> dt_time:
    """Parse HH:MM string into a datetime.time object."""
    try:
        parts = str(value).strip().split(":")
        return dt_time(hour=int(parts[0]), minute=int(parts[1]))
    except (ValueError, IndexError, TypeError):
        return fallback


def parse_quiet_hours(raw_qh: Any) -> tuple[dt_time, dt_time]:
    """Parse quiet_hours from either 'HH:MM-HH:MM' or {'start': ..., 'end': ...}."""
    default_start = dt_time(21, 0)
    default_end = dt_time(8, 30)
    if isinstance(raw_qh, dict):
        return (
            parse_hhmm(raw_qh.get("start", "21:00"), default_start),
            parse_hhmm(raw_qh.get("end", "08:30"), default_end),
        )
    if isinstance(raw_qh, str) and "-" in raw_qh:
        start_s, end_s = raw_qh.split("-", 1)
        return (
            parse_hhmm(start_s, default_start),
            parse_hhmm(end_s, default_end),
        )
    return default_start, default_end


def is_quiet_hours(dt_val: datetime, config: dict[str, Any]) -> bool:
    """Return True when dt_val (in NPT) falls inside configured quiet_hours."""
    local = ensure_npt(dt_val).time().replace(tzinfo=None)
    start_t, end_t = parse_quiet_hours(config.get("quiet_hours", "21:00-08:30"))
    if start_t == end_t:
        return False
    if start_t > end_t:
        return local >= start_t or local < end_t
    return start_t <= local < end_t


def is_trading_day(dt_val: datetime, config: dict[str, Any]) -> bool:
    """Return True if dt_val's NPT weekday abbreviation is in config['trading_days']."""
    local = ensure_npt(dt_val)
    day_abbr = local.strftime("%a")
    allowed = {str(d).strip()[:3].title() for d in config.get("trading_days", DEFAULT_CONFIG["trading_days"])}
    return day_abbr in allowed


def is_within_market_hours(dt_val: datetime, config: dict[str, Any]) -> bool:
    """Return True if dt_val is on a trading day between market_open_npt and market_close_npt."""
    if not is_trading_day(dt_val, config):
        return False
    local_t = ensure_npt(dt_val).time().replace(tzinfo=None)
    open_t = parse_hhmm(config.get("market_open_npt", "11:00"), dt_time(11, 0))
    close_t = parse_hhmm(config.get("market_close_npt", "15:00"), dt_time(15, 0))
    return open_t <= local_t <= close_t


def is_after_market_close(dt_val: datetime, config: dict[str, Any]) -> bool:
    """Return True if dt_val is on a trading day at or after market_close_npt."""
    if not is_trading_day(dt_val, config):
        return False
    local_t = ensure_npt(dt_val).time().replace(tzinfo=None)
    close_t = parse_hhmm(config.get("market_close_npt", "15:00"), dt_time(15, 0))
    return local_t >= close_t


def parse_iso_date(value: Any) -> date | None:
    """Parse YYYY-MM-DD (or ISO datetime prefix) safely."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def parse_iso_datetime(value: Any) -> datetime | None:
    """Parse ISO datetime string safely, normalizing to NPT."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt_obj = datetime.fromisoformat(text)
        return ensure_npt(dt_obj)
    except ValueError:
        return None


def prev_trading_day(target: date, trading_days: list[str]) -> date:
    """Return the most recent configured trading day strictly before target."""
    allowed = {str(d).strip()[:3].title() for d in trading_days}
    if not allowed:
        return target - timedelta(days=1)
    cur = target - timedelta(days=1)
    for _ in range(10):
        if cur.strftime("%a") in allowed:
            return cur
        cur -= timedelta(days=1)
    return target - timedelta(days=1)


# ---------------------------------------------------------------------------
# File I/O (Read-Only DB + Atomic State/Config Writes)
# ---------------------------------------------------------------------------

def read_json_readonly(path: Path, default: Any = None) -> Any:
    """Strictly read-only JSON loader returning default on missing or corrupt files."""
    if not path.exists():
        return copy.deepcopy(default)
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return copy.deepcopy(default)


def atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically write JSON using a sibling temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
        except OSError:
            pass
        raise


def load_dotenv_vars(env_path: Path = DEFAULT_ENV_PATH) -> dict[str, str]:
    """Parse KEY=VALUE pairs from .env without requiring external dependencies."""
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                values[key] = val
    except OSError:
        pass
    return values


def load_or_init_config(db_dir: Path = DEFAULT_DB_DIR, create_if_missing: bool = True) -> dict[str, Any]:
    """Load db/notification_config.json merged over defaults; create if missing."""
    cfg_path = db_dir / "notification_config.json"
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if cfg_path.exists():
        existing = read_json_readonly(cfg_path, {})
        if isinstance(existing, dict):
            cfg.update(existing)
        return cfg
    if create_if_missing:
        atomic_write_json(cfg_path, cfg)
    return cfg


def default_state() -> dict[str, Any]:
    """Return an initialized empty notification state dictionary."""
    return {
        "sent": {},
        "daily_counts": {},
        "cooldowns": {},
        "paused_until": None,
        "last_poll_at": None,
        "last_dividend_poll_at": None,
        "last_market_date": None,
        "market_close_digest_date": None,
        "known_health_warnings": None,
        "known_dividend_keys": None,
    }


def load_state(db_dir: Path = DEFAULT_DB_DIR) -> tuple[dict[str, Any], bool]:
    """Load db/notification_state.json and return (state, existed_on_disk)."""
    state_path = db_dir / "notification_state.json"
    state = default_state()
    if not state_path.exists():
        return state, False
    raw = read_json_readonly(state_path, {})
    if isinstance(raw, dict):
        for key in state:
            if key in raw:
                state[key] = raw[key]
    return state, True


def save_state(db_dir: Path, state: dict[str, Any]) -> None:
    """Persist db/notification_state.json atomically."""
    atomic_write_json(db_dir / "notification_state.json", state)


# ---------------------------------------------------------------------------
# Financial & Domain Math Helpers
# ---------------------------------------------------------------------------

def get_paid_up_value(symbol: str, health_data: dict[str, Any] | None = None) -> float:
    """Return par value (Rs. 10 for Mutual Funds, Rs. 100 for standard equities)."""
    sym = symbol.upper().strip()
    if sym in DEFAULT_MUTUAL_FUND_SYMBOLS:
        return 10.0
    if isinstance(health_data, dict):
        for h in health_data.get("holdings", []) or []:
            if str(h.get("symbol", "")).upper().strip() == sym:
                if str(h.get("sector", "")).strip().lower() == "mutual fund":
                    return 10.0
    return 100.0


def compute_ex_dividend_price(
    prev_close: float,
    bonus_pct: float = 0.0,
    cash_pct: float = 0.0,
    par_value: float = 100.0,
) -> float | None:
    """Compute theoretical ex-dividend price: (prev_close - cash) / (1 + bonus / 100)."""
    if prev_close is None or prev_close <= 0:
        return None
    bonus = float(bonus_pct or 0.0)
    cash_amt = float(cash_pct or 0.0) * (float(par_value) / 100.0)
    denom = 1.0 + (bonus / 100.0)
    if denom <= 0:
        return None
    adjusted = (float(prev_close) - cash_amt) / denom
    return round(max(0.0, adjusted), 2)


def get_held_quantities(portfolio: dict[str, Any]) -> dict[str, float]:
    """Return {SYMBOL: quantity} for active portfolio holdings (quantity > 0)."""
    out: dict[str, float] = {}
    for h in portfolio.get("holdings", []) or []:
        sym = str(h.get("symbol", "")).upper().strip()
        try:
            qty = float(h.get("quantity") or 0)
        except (TypeError, ValueError):
            qty = 0.0
        if sym and qty > 0:
            out[sym] = qty
    return out


def get_watchlist_targets(portfolio: dict[str, Any], config: dict[str, Any]) -> dict[str, dict[str, float | None]]:
    """Merge watchlist symbols and optional buy_below/sell_above targets from config + portfolio."""
    targets: dict[str, dict[str, float | None]] = {}
    for item in portfolio.get("watchlist", []) or []:
        sym = str(item.get("symbol", "")).upper().strip()
        if not sym:
            continue
        buy_b = item.get("targetBuyPrice", item.get("buy_below"))
        sell_a = item.get("targetSellPrice", item.get("sell_above"))
        targets[sym] = {
            "buy_below": float(buy_b) if isinstance(buy_b, (int, float)) else None,
            "sell_above": float(sell_a) if isinstance(sell_a, (int, float)) else None,
        }

    cfg_targets = config.get("watchlist_targets") or {}
    if isinstance(cfg_targets, dict):
        for raw_sym, entry in cfg_targets.items():
            sym = str(raw_sym).upper().strip()
            if not sym or not isinstance(entry, dict):
                continue
            cur = targets.setdefault(sym, {"buy_below": None, "sell_above": None})
            if isinstance(entry.get("buy_below"), (int, float)):
                cur["buy_below"] = float(entry["buy_below"])
            if isinstance(entry.get("sell_above"), (int, float)):
                cur["sell_above"] = float(entry["sell_above"])
    return targets


# ---------------------------------------------------------------------------
# Live Market & Holiday Fetchers (Strict 5-8s Timeouts, Silent Offline Backoff)
# ---------------------------------------------------------------------------

def _extract_bracket_json(text: str, anchor: str) -> list[dict[str, Any]]:
    """Extract a JSON array containing `anchor` from a Next.js RSC stream."""
    pos = text.find(anchor)
    if pos == -1:
        return []
    start = text.rfind("[", 0, pos)
    if start == -1:
        return []
    depth = 0
    for idx in range(start, len(text)):
        ch = text[idx]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(text[start : idx + 1])
                    return parsed if isinstance(parsed, list) else []
                except ValueError:
                    return []
    return []


def parse_hamroshare_payload(lm_text: str, home_text: str) -> dict[str, Any]:
    """Parse HamroShare /nepse/live-market and / RSC payloads into normalized market snapshot."""
    stocks: dict[str, dict[str, Any]] = {}
    for item in _extract_bracket_json(lm_text, '"securityId"'):
        sym = str(item.get("symbol") or "").upper().strip()
        if not sym:
            continue
        ltp = float(item.get("lastTradedPrice") or 0)
        prev = float(item.get("previousClose") or 0)
        stocks[sym] = {
            "symbol": sym,
            "name": item.get("securityName") or sym,
            "ltp": ltp,
            "change": round(ltp - prev, 2) if (ltp and prev) else 0.0,
            "change_pct": float(item.get("percentageChange") or 0),
            "high": float(item.get("highPrice") or 0),
            "low": float(item.get("lowPrice") or 0),
            "open": float(item.get("openPrice") or 0),
            "previous_close": prev,
            "volume": int(item.get("totalTradeQuantity") or 0),
            "updated_at": str(item.get("lastUpdatedDateTime") or ""),
            "source": "hamroshare",
        }

    nepse_index = None
    match_nepse = re.search(r'\{"id":58,[^}]*"index":"NEPSE Index"[^}]*\}', home_text)
    if match_nepse:
        try:
            data = json.loads(match_nepse.group(0))
            nepse_index = {
                "name": "NEPSE Index",
                "value": float(data.get("currentValue") or 0),
                "change": float(data.get("change") or 0),
                "change_pct": float(data.get("perChange") or 0),
                "high": float(data.get("high") or 0),
                "low": float(data.get("low") or 0),
                "previous_close": float(data.get("previousClose") or 0),
                "timestamp": str(data.get("generatedTime") or ""),
                "source": "hamroshare",
            }
        except ValueError:
            nepse_index = None

    return {
        "nepse_index": nepse_index,
        "stocks": stocks,
        "source": "hamroshare",
    }


def fetch_nepse_server_status(base_url: str, timeout: float = 5.0) -> dict[str, Any] | None:
    """Query local nepse_server (:8002) /api/market-status with strict timeout."""
    url = f"{base_url.rstrip('/')}/api/market-status"
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict) and "is_open" in data and data.get("source") != "error":
                return data
    except (httpx.HTTPError, ValueError, OSError):
        pass
    return None


def fetch_nepse_server_live(base_url: str, timeout: float = 6.0) -> dict[str, Any] | None:
    """Query local nepse_server (:8002) /api/index and /api/live-market."""
    root = base_url.rstrip("/")
    try:
        with httpx.Client(timeout=timeout) as client:
            idx_resp = client.get(f"{root}/api/index")
            mkt_resp = client.get(f"{root}/api/live-market")
        nepse_index = idx_resp.json() if idx_resp.status_code == 200 else None
        raw_stocks = mkt_resp.json() if mkt_resp.status_code == 200 else None
        if isinstance(nepse_index, dict) and nepse_index.get("source") == "error":
            nepse_index = None
        stocks: dict[str, dict[str, Any]] = {}
        if isinstance(raw_stocks, dict):
            # Support either {symbol: {...}} or {"stocks": {symbol: {...}}}
            candidate = raw_stocks.get("stocks") if isinstance(raw_stocks.get("stocks"), dict) else raw_stocks
            for sym, row in candidate.items():
                if isinstance(row, dict):
                    s_upper = str(row.get("symbol") or sym).upper().strip()
                    stocks[s_upper] = row
        elif isinstance(raw_stocks, list):
            for row in raw_stocks:
                if isinstance(row, dict) and row.get("symbol"):
                    s_upper = str(row["symbol"]).upper().strip()
                    stocks[s_upper] = row
        if nepse_index or stocks:
            return {"nepse_index": nepse_index, "stocks": stocks, "source": "nepse_server"}
    except (httpx.HTTPError, ValueError, OSError):
        pass
    return None


def fetch_hamroshare_live(timeout: float = 7.0) -> dict[str, Any] | None:
    """Fetch live stocks and NEPSE index directly from HamroShare RSC endpoints."""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            r_lm = client.get("https://hamroshare.com.np/nepse/live-market", headers=HTTP_HEADERS)
            r_home = client.get("https://hamroshare.com.np/", headers=HTTP_HEADERS)
        lm_text = r_lm.text if r_lm.status_code == 200 else ""
        home_text = r_home.text if r_home.status_code == 200 else ""
        if not lm_text and not home_text:
            return None
        parsed = parse_hamroshare_payload(lm_text, home_text)
        if parsed["nepse_index"] or parsed["stocks"]:
            return parsed
    except (httpx.HTTPError, ValueError, OSError):
        pass
    return None


def _to_float(value: Any) -> float | None:
    """Safely parse percentage or numeric strings to float."""
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace("%", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _normalize_fy(fy_bs: str) -> str:
    """Normalize '2082/2083' or 'FY 082/83' -> '082-083'."""
    if not fy_bs:
        return ""
    fy_clean = str(fy_bs).upper().replace("FY", "").strip()
    parts = fy_clean.replace("-", "/").split("/")
    if len(parts) != 2:
        return str(fy_bs).strip()
    try:
        a = int(parts[0])
        b = int(parts[1])
        if b < 100:
            b = (a // 100) * 100 + b
        return f"{a % 1000:03d}-{b % 1000:03d}"
    except ValueError:
        return str(fy_bs).strip()


def _clean_hs_date(raw: Any) -> str:
    """Strip trailing BS bracket annotations from HamroShare date strings."""
    return re.sub(r"\s*\[.*?\]", "", str(raw or "")).strip()


def parse_hamroshare_dividends(text: str) -> dict[str, list[dict[str, Any]]]:
    """Parse HamroShare /investment/proposed-dividend RSC text into {SYMBOL: [div_dict, ...]}."""
    if not text:
        return {}
    fy_pattern = re.compile(r'\{"id":\d+,"label":"(FY [^"]+)","rows":(\[.*?\])\}', re.DOTALL)
    by_symbol: dict[str, list[dict[str, Any]]] = {}
    for label, rows_json in fy_pattern.findall(text):
        try:
            rows = json.loads(rows_json)
        except ValueError:
            continue
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol") or "").upper().strip()
            if not sym:
                continue
            fy = _normalize_fy(str(row.get("year") or label))
            bonus = _to_float(row.get("bonus_share")) or 0.0
            cash = _to_float(row.get("cash_dividend")) or 0.0
            total = _to_float(row.get("total_dividend"))
            if total is None:
                total = bonus + cash
            by_symbol.setdefault(sym, []).append({
                "fiscalYear": fy,
                "bonusPercent": bonus,
                "cashPercent": cash,
                "totalPercent": total,
                "bookClosureDateAD": _clean_hs_date(row.get("bookclose_date")),
                "bookClosureDateBS": "",
                "distributionDateAD": _clean_hs_date(row.get("distribution_date")),
                "announcementDateAD": _clean_hs_date(row.get("announcement_date")),
                "bonusListingDateAD": _clean_hs_date(row.get("bonus_listing_date")),
                "closePrice": _to_float(row.get("close")),
                "status": str(row.get("status", "")).strip(),
                "source": "hamroshare",
            })
    return by_symbol


def fetch_hamroshare_dividends(timeout: float = 8.0) -> dict[str, list[dict[str, Any]]] | None:
    """Fetch bulk proposed/declared dividends from HamroShare RSC endpoint."""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get("https://hamroshare.com.np/investment/proposed-dividend", headers=HTTP_HEADERS)
        if resp.status_code != 200 or not resp.text:
            return None
        parsed = parse_hamroshare_dividends(resp.text)
        return parsed or None
    except (httpx.HTTPError, ValueError, OSError):
        return None


def _merge_live_dividends_readonly(
    dividend_data: dict[str, Any],
    live_by_symbol: dict[str, list[dict[str, Any]]],
    symbols: set[str],
) -> dict[str, Any]:
    """Merge live HamroShare rows into an in-memory copy of dividend_data without disk writes."""
    if not live_by_symbol or not symbols:
        return dividend_data
    merged = copy.deepcopy(dividend_data)
    for sym in symbols:
        live_rows = live_by_symbol.get(sym)
        if not live_rows:
            continue
        entry = merged.setdefault(sym, {"symbol": sym, "companyName": "", "dividends": []})
        existing_list = entry.setdefault("dividends", [])
        by_fy = {str(d.get("fiscalYear") or "").strip(): d for d in existing_list if isinstance(d, dict)}
        for row in live_rows:
            fy = str(row.get("fiscalYear") or "").strip()
            if not fy:
                continue
            cur = by_fy.get(fy)
            if cur is None:
                existing_list.append(dict(row))
                by_fy[fy] = existing_list[-1]
            else:
                for k in ("bookClosureDateAD", "announcementDateAD", "bonusListingDateAD", "distributionDateAD"):
                    if not cur.get(k) and row.get(k):
                        cur[k] = row[k]
                if cur.get("closePrice") is None and row.get("closePrice") is not None:
                    cur["closePrice"] = row["closePrice"]
                if (float(cur.get("totalPercent") or 0) == 0) and (float(row.get("totalPercent") or 0) > 0):
                    cur["bonusPercent"] = row.get("bonusPercent", 0.0)
                    cur["cashPercent"] = row.get("cashPercent", 0.0)
                    cur["totalPercent"] = row.get("totalPercent", 0.0)
    return merged


def _timestamps_match_date(snapshot: dict[str, Any], target_date_str: str) -> bool:
    """Check whether index or stock update timestamps match target_date_str (YYYY-MM-DD)."""
    idx = snapshot.get("nepse_index") or {}
    idx_ts = str(idx.get("timestamp") or "")
    if idx_ts.startswith(target_date_str):
        return True
    stocks = snapshot.get("stocks") or {}
    checked = 0
    for row in stocks.values():
        upd = str(row.get("updated_at") or "")
        if upd:
            checked += 1
            if upd.startswith(target_date_str):
                return True
            if checked >= 25:
                break
    return False


def resolve_market_snapshot(
    config: dict[str, Any],
    now: datetime,
    status_fetcher: Callable[[str], dict[str, Any] | None] = fetch_nepse_server_status,
    server_live_fetcher: Callable[[str], dict[str, Any] | None] = fetch_nepse_server_live,
    hamro_fetcher: Callable[[], dict[str, Any] | None] = fetch_hamroshare_live,
) -> dict[str, Any]:
    """
    Resolve live market status and prices with local nepse_server (:8002) first,
    HamroShare RSC fallback (5-8s timeout), and Nepal public-holiday gating.
    """
    today_str = ensure_npt(now).strftime("%Y-%m-%d")
    base_url = str(config.get("nepse_server_url", "http://127.0.0.1:8002"))
    in_hours = is_within_market_hours(now, config)
    after_close = is_after_market_close(now, config)

    status_info = status_fetcher(base_url)
    live_data = server_live_fetcher(base_url) if status_info is not None else None
    if live_data is None:
        live_data = hamro_fetcher()

    if live_data is None:
        return {
            "nepse_index": None,
            "stocks": {},
            "is_open": bool(status_info.get("is_open")) if status_info else False,
            "is_holiday": bool(in_hours and status_info is not None and not status_info.get("is_open")),
            "traded_today": bool(status_info and status_info.get("is_open")),
            "offline": True,
            "source": "offline",
        }

    has_today_ticks = _timestamps_match_date(live_data, today_str)

    if status_info is not None:
        is_open = bool(status_info.get("is_open"))
        # If nepse_server explicitly says CLOSED during trading hours (11:05-14:55), treat as holiday.
        local_t = ensure_npt(now).time().replace(tzinfo=None)
        open_t = parse_hhmm(config.get("market_open_npt", "11:00"), dt_time(11, 0))
        grace_open = (datetime.combine(now.date(), open_t) + timedelta(minutes=5)).time()
        is_holiday = bool(in_hours and local_t >= grace_open and not is_open and not has_today_ticks)
        traded_today = bool(is_open or has_today_ticks)
    else:
        # Infer from HamroShare timestamps when nepse_server (:8002) is offline.
        local_t = ensure_npt(now).time().replace(tzinfo=None)
        open_t = parse_hhmm(config.get("market_open_npt", "11:00"), dt_time(11, 0))
        grace_open = (datetime.combine(now.date(), open_t) + timedelta(minutes=10)).time()
        is_holiday = bool((in_hours and local_t >= grace_open and not has_today_ticks) or (after_close and not has_today_ticks))
        is_open = bool(in_hours and not is_holiday and (has_today_ticks or local_t < grace_open))
        traded_today = bool(has_today_ticks)

    return {
        "nepse_index": live_data.get("nepse_index"),
        "stocks": live_data.get("stocks") or {},
        "is_open": is_open,
        "is_holiday": is_holiday,
        "traded_today": traded_today,
        "offline": False,
        "source": live_data.get("source", "unknown"),
    }


# ---------------------------------------------------------------------------
# Event Builder & Anti-Spam Engine
# ---------------------------------------------------------------------------

def make_event(
    *,
    rule: str,
    symbol: str,
    date_or_fy: str,
    tier: str,
    title: str,
    message: str,
    url: str,
    severity: str = "info",
    now: datetime | None = None,
    value: Any = None,
) -> dict[str, Any]:
    """Create a normalized notification event dictionary."""
    ts = ensure_npt(now or now_npt()).isoformat(timespec="seconds")
    clean_sym = str(symbol or "MARKET").upper().strip()
    key = f"{rule}:{clean_sym}:{date_or_fy}:{tier}"
    return {
        "title": title,
        "message": message,
        "url": url,
        "severity": severity,
        "rule": rule,
        "symbol": clean_sym,
        "tier": str(tier),
        "key": key,
        "timestamp": ts,
        "value": value,
    }


def is_paused(state: dict[str, Any], now: datetime) -> bool:
    """Return True if alerts are currently paused via state['paused_until']."""
    paused_dt = parse_iso_datetime(state.get("paused_until"))
    if paused_dt is None:
        return False
    return ensure_npt(now) < paused_dt


def detect_sleep_gap(
    last_poll_iso: str | None,
    now: datetime,
    poll_interval_seconds: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    """
    Detect whether the system slept across an active intraday window.

    When dt > 2.5 * poll_interval_seconds during the same trading day's market
    session, intraday_catchup_needed is True so callers emit one catch-up digest
    instead of replaying stale intraday ticks.
    """
    last_dt = parse_iso_datetime(last_poll_iso)
    cur_dt = ensure_npt(now)
    if last_dt is None:
        return {"is_gap": False, "gap_seconds": 0.0, "intraday_catchup_needed": False}

    gap_seconds = max(0.0, (cur_dt - last_dt).total_seconds())
    threshold = 2.5 * float(poll_interval_seconds)
    is_gap = gap_seconds > threshold

    open_t = parse_hhmm(config.get("market_open_npt", "11:00"), dt_time(11, 0))
    close_t = parse_hhmm(config.get("market_close_npt", "15:00"), dt_time(15, 0))
    close_grace = (datetime.combine(cur_dt.date(), close_t) + timedelta(minutes=30)).time()

    same_trading_day = (last_dt.date() == cur_dt.date()) and is_trading_day(cur_dt, config)
    last_in_or_before_session = last_dt.time().replace(tzinfo=None) <= close_grace
    cur_after_open = cur_dt.time().replace(tzinfo=None) >= open_t
    cur_before_cutoff = cur_dt.time().replace(tzinfo=None) <= close_grace
    intraday_catchup = bool(
        is_gap and same_trading_day and last_in_or_before_session and cur_after_open and cur_before_cutoff
    )
    return {
        "is_gap": is_gap,
        "gap_seconds": round(gap_seconds, 1),
        "intraday_catchup_needed": intraday_catchup,
    }


def apply_anti_spam(
    candidates: list[dict[str, Any]],
    state: dict[str, Any],
    config: dict[str, Any],
    now: datetime,
    *,
    respect_quiet_hours: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Filter candidate events against muted symbols, pause window, quiet hours,
    deduplication keys, per-rule cooldowns, and max_daily_toasts cap.
    Mutates `state` in-place (caller decides whether to save to disk).
    Returns (emitted_events, suppressed_events).
    """
    cur_dt = ensure_npt(now)
    today_str = cur_dt.strftime("%Y-%m-%d")
    muted = {str(s).upper().strip() for s in (config.get("muted_symbols") or [])}
    max_toasts = int(config.get("max_daily_toasts", 8))
    cooldown_mins = int(config.get("cooldown_minutes", 1440))

    sent_map = state.setdefault("sent", {})
    daily_counts = state.setdefault("daily_counts", {})
    cooldowns = state.setdefault("cooldowns", {})
    today_count = int(daily_counts.get(today_str, 0))

    emitted: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []

    if is_paused(state, cur_dt):
        for ev in candidates:
            suppressed.append({**ev, "suppressed_reason": "paused"})
        return emitted, suppressed

    if respect_quiet_hours and is_quiet_hours(cur_dt, config):
        for ev in candidates:
            suppressed.append({**ev, "suppressed_reason": "quiet_hours"})
        return emitted, suppressed

    for ev in candidates:
        sym = str(ev.get("symbol", "")).upper().strip()
        key = str(ev["key"])
        rule = str(ev.get("rule", ""))
        tier = str(ev.get("tier", ""))

        if sym in muted:
            suppressed.append({**ev, "suppressed_reason": "muted_symbol"})
            continue

        if key in sent_map:
            suppressed.append({**ev, "suppressed_reason": "duplicate_key"})
            continue

        cd_key = f"{rule}:{sym}"
        cd_entry = cooldowns.get(cd_key)
        if isinstance(cd_entry, dict) and cd_entry.get("tier") == tier:
            last_cd_dt = parse_iso_datetime(cd_entry.get("last_sent_at"))
            if last_cd_dt and (cur_dt - last_cd_dt).total_seconds() < cooldown_mins * 60:
                suppressed.append({**ev, "suppressed_reason": "cooldown"})
                continue

        if today_count >= max_toasts:
            suppressed.append({**ev, "suppressed_reason": "daily_cap"})
            continue

        sent_map[key] = {
            "sent_at": cur_dt.isoformat(timespec="seconds"),
            "title": ev["title"],
            "severity": ev["severity"],
            "value": ev.get("value"),
        }
        cooldowns[cd_key] = {
            "last_sent_at": cur_dt.isoformat(timespec="seconds"),
            "tier": tier,
        }
        today_count += 1
        daily_counts[today_str] = today_count
        emitted.append(ev)

    return emitted, suppressed


# ---------------------------------------------------------------------------
# Rule Evaluators: (a) Market Close, (b) Intraday/Watchlist, (c) Corp Actions, (d) Health/Stale
# ---------------------------------------------------------------------------

def compute_portfolio_day_pnl(
    portfolio: dict[str, Any],
    stocks: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compute portfolio total value, day P&L in Rs and %, and top mover from live stocks."""
    holdings = get_held_quantities(portfolio)
    total_value = 0.0
    prev_total = 0.0
    day_pnl_rs = 0.0
    top_mover: dict[str, Any] | None = None

    for sym, qty in holdings.items():
        row = stocks.get(sym)
        if not isinstance(row, dict):
            continue
        ltp = float(row.get("ltp") or 0)
        prev = float(row.get("previous_close") or 0)
        chg_pct = float(row.get("change_pct") or 0)
        if ltp <= 0:
            continue
        total_value += qty * ltp
        if prev > 0:
            prev_total += qty * prev
            day_pnl_rs += qty * (ltp - prev)
        elif chg_pct != 0:
            est_prev = ltp / (1.0 + chg_pct / 100.0)
            prev_total += qty * est_prev
            day_pnl_rs += qty * (ltp - est_prev)

        if top_mover is None or abs(chg_pct) > abs(top_mover["change_pct"]):
            top_mover = {"symbol": sym, "ltp": ltp, "change_pct": chg_pct}

    day_pnl_pct = (day_pnl_rs / prev_total * 100.0) if prev_total > 0 else 0.0
    return {
        "total_value": round(total_value, 2),
        "day_pnl_rs": round(day_pnl_rs, 2),
        "day_pnl_pct": round(day_pnl_pct, 2),
        "top_mover": top_mover,
    }


def evaluate_market_close_digest(
    portfolio: dict[str, Any],
    market: dict[str, Any],
    now: datetime,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Rule (a): Generate end-of-day portfolio P&L, NEPSE index, and top mover digest."""
    stocks = market.get("stocks") or {}
    if not stocks:
        return []
    pnl = compute_portfolio_day_pnl(portfolio, stocks)
    idx = market.get("nepse_index") or {}
    idx_val = float(idx.get("value") or 0)
    idx_pct = float(idx.get("change_pct") or 0)

    sign_rs = "+" if pnl["day_pnl_rs"] >= 0 else ""
    sign_pct = "+" if pnl["day_pnl_pct"] >= 0 else ""
    idx_part = f"NEPSE {idx_val:,.2f} ({idx_pct:+.2f}%)" if idx_val > 0 else "NEPSE N/A"
    mover = pnl["top_mover"]
    mover_part = f"Top mover: {mover['symbol']} ({mover['change_pct']:+.2f}%)" if mover else "No active movers"

    today_str = ensure_npt(now).strftime("%Y-%m-%d")
    base_url = str(config.get("dashboard_url", "http://localhost:5175")).rstrip("/")
    return [
        make_event(
            rule="market_close_digest",
            symbol="PORTFOLIO",
            date_or_fy=today_str,
            tier="close",
            title=f"Market Close Digest: Rs. {sign_rs}{pnl['day_pnl_rs']:,.2f} ({sign_pct}{pnl['day_pnl_pct']:.2f}%)",
            message=f"Day P&L: Rs. {sign_rs}{pnl['day_pnl_rs']:,.2f} ({sign_pct}{pnl['day_pnl_pct']:.2f}%) | {idx_part} | {mover_part}",
            url=f"{base_url}/",
            severity="info",
            now=now,
            value=pnl["day_pnl_rs"],
        )
    ]


def build_catchup_digest(
    portfolio: dict[str, Any],
    market: dict[str, Any],
    now: datetime,
    config: dict[str, Any],
    gap_info: dict[str, Any],
) -> list[dict[str, Any]]:
    """Emit a single catch-up digest after a sleep gap instead of replaying stale intraday ticks."""
    stocks = market.get("stocks") or {}
    pnl = compute_portfolio_day_pnl(portfolio, stocks)
    idx = market.get("nepse_index") or {}
    idx_val = float(idx.get("value") or 0)
    idx_pct = float(idx.get("change_pct") or 0)
    mins = int(round(float(gap_info.get("gap_seconds", 0)) / 60.0))

    today_str = ensure_npt(now).strftime("%Y-%m-%d")
    slot = ensure_npt(now).strftime("%H%M")
    base_url = str(config.get("dashboard_url", "http://localhost:5175")).rstrip("/")
    mover = pnl["top_mover"]
    mover_part = f" | Top mover: {mover['symbol']} ({mover['change_pct']:+.2f}%)" if mover else ""
    idx_part = f"NEPSE {idx_val:,.2f} ({idx_pct:+.2f}%)" if idx_val > 0 else "NEPSE live"

    return [
        make_event(
            rule="sleep_catchup",
            symbol="PORTFOLIO",
            date_or_fy=today_str,
            tier=f"gap_{slot}",
            title=f"Market Catch-Up ({mins}m resume): {idx_part}",
            message=f"Resumed after {mins}m sleep gap. Day P&L: Rs. {pnl['day_pnl_rs']:+,.2f} ({pnl['day_pnl_pct']:+.2f}%){mover_part}",
            url=f"{base_url}/",
            severity="info",
            now=now,
            value=mins,
        )
    ]


def evaluate_intraday_market_rules(
    portfolio: dict[str, Any],
    market: dict[str, Any],
    now: datetime,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """
    Rule (b): Evaluate NEPSE index moves (including 2026 +/-5% and +/-8% halts),
    held-stock % moves, 2026 +/-15% single-stock circuit alerts, and watchlist price targets.
    """
    events: list[dict[str, Any]] = []
    today_str = ensure_npt(now).strftime("%Y-%m-%d")
    base_url = str(config.get("dashboard_url", "http://localhost:5175")).rstrip("/")

    idx = market.get("nepse_index")
    idx_thresh = float(config.get("index_move_pct", 1.5))
    if isinstance(idx, dict) and float(idx.get("value") or 0) > 0:
        idx_pct = float(idx.get("change_pct") or 0)
        abs_idx = abs(idx_pct)
        if abs_idx >= idx_thresh:
            if abs_idx >= 8.0:
                tier = "halt_8"
                sev = "critical"
                label = "NEPSE Day Halt Level (+/-8%)"
            elif abs_idx >= 5.0:
                tier = "halt_5"
                sev = "critical"
                label = "NEPSE Circuit Halt Level (+/-5%)"
            elif abs_idx >= 3.0:
                tier = "3pct"
                sev = "warning"
                label = "NEPSE Strong Index Move"
            else:
                tier = "1_5pct"
                sev = "info"
                label = "NEPSE Index Move"
            events.append(
                make_event(
                    rule="index_move",
                    symbol="NEPSE",
                    date_or_fy=today_str,
                    tier=tier,
                    title=f"{label}: {idx_pct:+.2f}%",
                    message=f"NEPSE Index at {float(idx['value']):,.2f} ({idx_pct:+.2f}%, {float(idx.get('change') or 0):+.2f} pts).",
                    url=f"{base_url}/market",
                    severity=sev,
                    now=now,
                    value=round(idx_pct, 2),
                )
            )

    stocks = market.get("stocks") or {}
    held = get_held_quantities(portfolio)
    stock_thresh = float(config.get("stock_move_pct", 5.0))
    circuit_thresh = float(config.get("circuit_pct", 14.5))

    for sym, qty in held.items():
        row = stocks.get(sym)
        if not isinstance(row, dict):
            continue
        ltp = float(row.get("ltp") or 0)
        chg_pct = float(row.get("change_pct") or 0)
        if ltp <= 0:
            continue
        abs_pct = abs(chg_pct)
        if abs_pct >= circuit_thresh:
            direction = "Positive" if chg_pct > 0 else "Negative"
            tier = "circuit_pos" if chg_pct > 0 else "circuit_neg"
            events.append(
                make_event(
                    rule="stock_circuit",
                    symbol=sym,
                    date_or_fy=today_str,
                    tier=tier,
                    title=f"Circuit Alert: {sym} {chg_pct:+.2f}% ({direction})",
                    message=f"{sym} hit {chg_pct:+.2f}% at Rs. {ltp:,.2f} (2026 +/-15% circuit zone; holding {qty:g} units).",
                    url=f"{base_url}/fundamentals?symbol={sym}",
                    severity="critical",
                    now=now,
                    value=round(chg_pct, 2),
                )
            )
        elif abs_pct >= stock_thresh:
            tier = "10pct" if abs_pct >= 10.0 else "5pct"
            events.append(
                make_event(
                    rule="stock_move",
                    symbol=sym,
                    date_or_fy=today_str,
                    tier=tier,
                    title=f"Holding Move: {sym} {chg_pct:+.2f}%",
                    message=f"{sym} trading at Rs. {ltp:,.2f} ({chg_pct:+.2f}% today; holding {qty:g} units).",
                    url=f"{base_url}/fundamentals?symbol={sym}",
                    severity="warning" if abs_pct >= 10.0 else "info",
                    now=now,
                    value=round(chg_pct, 2),
                )
            )

    watch_targets = get_watchlist_targets(portfolio, config)
    for sym, tgt in watch_targets.items():
        row = stocks.get(sym)
        if not isinstance(row, dict):
            continue
        ltp = float(row.get("ltp") or 0)
        if ltp <= 0:
            continue
        buy_below = tgt.get("buy_below")
        sell_above = tgt.get("sell_above")
        if buy_below is not None and ltp <= buy_below:
            events.append(
                make_event(
                    rule="watchlist_target",
                    symbol=sym,
                    date_or_fy=today_str,
                    tier="buy_below",
                    title=f"Buy Target Hit: {sym} at Rs. {ltp:,.2f}",
                    message=f"Watchlist target triggered: {sym} LTP Rs. {ltp:,.2f} <= buy target Rs. {buy_below:,.2f}.",
                    url=f"{base_url}/fundamentals?symbol={sym}",
                    severity="warning",
                    now=now,
                    value=ltp,
                )
            )
        if sell_above is not None and ltp >= sell_above:
            events.append(
                make_event(
                    rule="watchlist_target",
                    symbol=sym,
                    date_or_fy=today_str,
                    tier="sell_above",
                    title=f"Sell Target Hit: {sym} at Rs. {ltp:,.2f}",
                    message=f"Watchlist target triggered: {sym} LTP Rs. {ltp:,.2f} >= sell target Rs. {sell_above:,.2f}.",
                    url=f"{base_url}/fundamentals?symbol={sym}",
                    severity="warning",
                    now=now,
                    value=ltp,
                )
            )

    return events


def _active_dividend_records(
    dividend_data: dict[str, Any],
    manual_dividends: dict[str, Any],
    symbols: set[str],
) -> list[dict[str, Any]]:
    """Collect active dividend records for relevant symbols, merging manual entries safely."""
    records: list[dict[str, Any]] = []
    manual_by_sym_fy: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in manual_dividends.get("entries", []) or []:
        if entry.get("disabled"):
            continue
        sym = str(entry.get("symbol", "")).upper().strip()
        fy = str(entry.get("fiscalYear", "")).strip()
        if sym in symbols and fy:
            manual_by_sym_fy[(sym, fy)] = entry

    seen_sym_fy: set[tuple[str, str]] = set()
    for sym in sorted(symbols):
        sym_block = dividend_data.get(sym) or {}
        for d in sym_block.get("dividends", []) or []:
            fy = str(d.get("fiscalYear", "")).strip()
            rec = dict(d)
            rec["symbol"] = sym
            if (sym, fy) in manual_by_sym_fy:
                m = manual_by_sym_fy[(sym, fy)]
                rec["bonusPercent"] = float(m.get("bonusPercent", rec.get("bonusPercent", 0)) or 0)
                rec["cashPercent"] = float(m.get("cashPercent", rec.get("cashPercent", 0)) or 0)
            seen_sym_fy.add((sym, fy))
            records.append(rec)

    for (sym, fy), m in manual_by_sym_fy.items():
        if (sym, fy) not in seen_sym_fy:
            records.append({
                "symbol": sym,
                "fiscalYear": fy,
                "bonusPercent": float(m.get("bonusPercent") or 0),
                "cashPercent": float(m.get("cashPercent") or 0),
                "totalPercent": float(m.get("bonusPercent") or 0) + float(m.get("cashPercent") or 0),
                "bookClosureDateAD": m.get("bookClosureDateAD", ""),
                "bonusListingDateAD": m.get("bonusListingDateAD", ""),
                "announcementDateAD": m.get("announcementDateAD", ""),
            })
    return records


def _resolve_prev_close(
    symbol: str,
    market: dict[str, Any],
    record: dict[str, Any] | None = None,
) -> float | None:
    """Resolve previous close price from live market snapshot or dividend record closePrice."""
    row = (market.get("stocks") or {}).get(symbol)
    if isinstance(row, dict):
        for field in ("previous_close", "ltp", "open"):
            val = row.get(field)
            if isinstance(val, (int, float)) and val > 0:
                return float(val)
    if isinstance(record, dict):
        cp = record.get("closePrice")
        if isinstance(cp, (int, float)) and cp > 0:
            return float(cp)
    return None


def evaluate_corporate_action_rules(
    portfolio: dict[str, Any],
    dividend_data: dict[str, Any],
    manual_dividends: dict[str, Any],
    right_shares: dict[str, Any],
    news_events: dict[str, Any],
    market: dict[str, Any],
    now: datetime,
    config: dict[str, Any],
    state: dict[str, Any],
    health_data: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Rule (c): Evaluate FY 082-083 new dividend proposals, T-3/T-1/T-0 book-closure alerts
    (with theoretical ex-div price), bonus share listings, right share windows, and AGMs.
    """
    events: list[dict[str, Any]] = []
    cur_dt = ensure_npt(now)
    today = cur_dt.date()
    today_str = today.strftime("%Y-%m-%d")
    base_url = str(config.get("dashboard_url", "http://localhost:5175")).rstrip("/")

    held = set(get_held_quantities(portfolio).keys())
    watched = set(get_watchlist_targets(portfolio, config).keys())
    relevant_symbols = held | watched

    bc_days = {int(d) for d in (config.get("book_closure_days") or [3, 1, 0])}
    agm_days = {int(d) for d in (config.get("agm_reminder_days") or [3, 1, 0])}
    rs_days = {int(d) for d in (config.get("right_share_closing_days") or [3, 1, 0])}
    trading_days = list(config.get("trading_days") or DEFAULT_CONFIG["trading_days"])

    records = _active_dividend_records(dividend_data, manual_dividends, relevant_symbols)

    # 1. New FY 082-083 dividend proposal detection via state diff
    known_divs_raw = state.get("known_dividend_keys")
    current_div_keys: list[str] = []
    for rec in records:
        if rec.get("fiscalYear") != ACTIVE_DIVIDEND_FY:
            continue
        sym = rec["symbol"]
        bonus = float(rec.get("bonusPercent") or 0)
        cash = float(rec.get("cashPercent") or 0)
        div_key = f"{sym}:{ACTIVE_DIVIDEND_FY}:{bonus:.4f}:{cash:.4f}"
        current_div_keys.append(div_key)
        if known_divs_raw is not None and div_key not in known_divs_raw:
            total = float(rec.get("totalPercent") or (bonus + cash))
            events.append(
                make_event(
                    rule="dividend_proposal",
                    symbol=sym,
                    date_or_fy=ACTIVE_DIVIDEND_FY,
                    tier=f"{bonus:.2f}_{cash:.2f}",
                    title=f"New FY {ACTIVE_DIVIDEND_FY} Dividend: {sym} {total:.2f}%",
                    message=f"{sym} proposed {bonus:.2f}% bonus + {cash:.2f}% cash ({total:.2f}% total) for FY {ACTIVE_DIVIDEND_FY}.",
                    url=f"{base_url}/dividends",
                    severity="info",
                    now=now,
                    value=total,
                )
            )
    state["known_dividend_keys"] = sorted(set(current_div_keys))

    # Track (symbol, bc_date) already covered by dividend_data so news_events doesn't duplicate
    covered_bc: set[tuple[str, str]] = set()

    # 2. Book-closure T-3 / T-1 Last Buy Day / T-0 Ex-Dividend + Bonus Listing Date
    for rec in records:
        sym = rec["symbol"]
        fy = str(rec.get("fiscalYear") or "")
        bonus = float(rec.get("bonusPercent") or 0)
        cash = float(rec.get("cashPercent") or 0)
        bc_date = parse_iso_date(rec.get("bookClosureDateAD"))

        if bc_date is not None:
            delta = (bc_date - today).days
            is_last_trading = prev_trading_day(bc_date, trading_days) == today
            if delta in bc_days or (is_last_trading and 1 in bc_days and delta in (2, 3)):
                covered_bc.add((sym, bc_date.isoformat()))
                prev_close = _resolve_prev_close(sym, market, rec)
                par_val = get_paid_up_value(sym, health_data)
                ex_div = compute_ex_dividend_price(prev_close, bonus, cash, par_val) if prev_close else None
                ex_note = f" Est. ex-div price: Rs. {ex_div:,.2f}." if ex_div is not None else ""

                if delta == 0:
                    tier = "T-0"
                    title = f"Ex-Dividend Today: {sym} (Book Closure)"
                    msg = f"{sym} book closure is today ({bc_date.isoformat()}) for {bonus:.2f}% bonus + {cash:.2f}% cash.{ex_note}"
                    sev = "warning"
                elif delta == 1 or is_last_trading:
                    tier = "T-1"
                    title = f"Last Buy Day: {sym} Book Closure Tomorrow ({bc_date.isoformat()})"
                    if delta > 1:
                        title = f"Last Buy Day: {sym} Book Closure on {bc_date.isoformat()}"
                    msg = f"Last trading day to qualify for {sym} ({fy}) {bonus:.2f}% bonus + {cash:.2f}% cash.{ex_note}"
                    sev = "warning"
                else:
                    tier = f"T-{delta}"
                    title = f"Book Closure in {delta} Days: {sym}"
                    msg = f"{sym} ({fy}) book closure on {bc_date.isoformat()} ({bonus:.2f}% bonus + {cash:.2f}% cash).{ex_note}"
                    sev = "info"

                events.append(
                    make_event(
                        rule="book_closure",
                        symbol=sym,
                        date_or_fy=bc_date.isoformat(),
                        tier=tier,
                        title=title,
                        message=msg,
                        url=f"{base_url}/dividends",
                        severity=sev,
                        now=now,
                        value=ex_div,
                    )
                )

        listing_date = parse_iso_date(rec.get("bonusListingDateAD"))
        if listing_date == today:
            events.append(
                make_event(
                    rule="bonus_listing",
                    symbol=sym,
                    date_or_fy=today_str,
                    tier=fy or "listed",
                    title=f"Bonus Shares Listed: {sym}",
                    message=f"{sym} ({fy}) bonus shares ({bonus:.2f}%) listed today ({today_str}) for trading.",
                    url=f"{base_url}/dividends",
                    severity="info",
                    now=now,
                    value=bonus,
                )
            )

    # 3. Right shares (open today, closing T-3/T-1/T-0, book-closure T-3/T-1/T-0)
    for sym in sorted(relevant_symbols):
        rs_block = right_shares.get(sym) or {}
        for issue in rs_block.get("issues", []) or []:
            ratio_raw = str(issue.get("ratioRaw") or issue.get("ratio") or "")
            issue_id = str(issue.get("issueId") or f"{sym}_{ratio_raw}")
            open_dt = parse_iso_date(issue.get("openingDateAD"))
            close_dt = parse_iso_date(issue.get("closingDateAD"))
            rs_bc_dt = parse_iso_date(issue.get("bookClosureDateAD"))

            if open_dt == today:
                events.append(
                    make_event(
                        rule="right_share_open",
                        symbol=sym,
                        date_or_fy=today_str,
                        tier=issue_id,
                        title=f"Right Share Opens Today: {sym} ({ratio_raw})",
                        message=f"{sym} {ratio_raw} right share issue opens today ({today_str}), closes {issue.get('closingDateAD') or 'TBA'}.",
                        url=f"{base_url}/dividends",
                        severity="info",
                        now=now,
                    )
                )
            if close_dt is not None:
                c_delta = (close_dt - today).days
                if c_delta in rs_days:
                    events.append(
                        make_event(
                            rule="right_share_closing",
                            symbol=sym,
                            date_or_fy=close_dt.isoformat(),
                            tier=f"T-{c_delta}",
                            title=f"Right Share Closing {'Today' if c_delta == 0 else f'in {c_delta}d'}: {sym}",
                            message=f"{sym} {ratio_raw} right share issue closes on {close_dt.isoformat()}.",
                            url=f"{base_url}/dividends",
                            severity="warning" if c_delta <= 1 else "info",
                            now=now,
                        )
                    )
            if rs_bc_dt is not None:
                bc_delta = (rs_bc_dt - today).days
                if bc_delta in bc_days:
                    covered_bc.add((sym, rs_bc_dt.isoformat()))
                    events.append(
                        make_event(
                            rule="right_share_book_closure",
                            symbol=sym,
                            date_or_fy=rs_bc_dt.isoformat(),
                            tier=f"T-{bc_delta}",
                            title=f"Right Share Book Closure {'Today' if bc_delta == 0 else f'in {bc_delta}d'}: {sym}",
                            message=f"{sym} {ratio_raw} right share book closure on {rs_bc_dt.isoformat()}.",
                            url=f"{base_url}/dividends",
                            severity="warning" if bc_delta <= 1 else "info",
                            now=now,
                        )
                    )

    # 4. News events: AGM reminders and book closures not already covered above
    for ev in news_events.get("events", []) or []:
        sym = str(ev.get("symbol", "")).upper().strip()
        if sym not in relevant_symbols or ev.get("is_roundup"):
            continue
        fields = ev.get("fields") or {}

        agm_dt = parse_iso_date(fields.get("agm_date"))
        if agm_dt is not None:
            a_delta = (agm_dt - today).days
            if a_delta in agm_days:
                events.append(
                    make_event(
                        rule="agm_reminder",
                        symbol=sym,
                        date_or_fy=agm_dt.isoformat(),
                        tier=f"T-{a_delta}",
                        title=f"AGM {'Today' if a_delta == 0 else f'in {a_delta}d'}: {sym}",
                        message=f"{sym} AGM scheduled on {agm_dt.isoformat()} ({fields.get('agm_date_bs') or 'BS N/A'}).",
                        url=f"{base_url}/fundamentals?symbol={sym}",
                        severity="info",
                        now=now,
                    )
                )

        bc_str = fields.get("book_close_date") or (
            ev.get("action_date") if ev.get("action_kind") in ("book_closure", "last_buy_day") else None
        )
        bc_dt = parse_iso_date(bc_str)
        if bc_dt is not None and (sym, bc_dt.isoformat()) not in covered_bc:
            b_delta = (bc_dt - today).days
            if b_delta in bc_days:
                covered_bc.add((sym, bc_dt.isoformat()))
                bonus = float(fields.get("bonus_pct") or 0)
                cash = float(fields.get("cash_pct") or 0)
                prev_close = _resolve_prev_close(sym, market)
                ex_div = compute_ex_dividend_price(prev_close, bonus, cash, get_paid_up_value(sym, health_data)) if prev_close else None
                ex_note = f" Est. ex-div: Rs. {ex_div:,.2f}." if ex_div is not None and (bonus or cash) else ""
                events.append(
                    make_event(
                        rule="book_closure",
                        symbol=sym,
                        date_or_fy=bc_dt.isoformat(),
                        tier=f"T-{b_delta}",
                        title=f"{'Last Buy Day' if b_delta == 1 else 'Book Closure'}: {sym} ({bc_dt.isoformat()})",
                        message=f"{ev.get('headline', f'{sym} book closure on {bc_dt.isoformat()}')}{ex_note}",
                        url=f"{base_url}/dividends",
                        severity="warning" if b_delta <= 1 else "info",
                        now=now,
                        value=ex_div,
                    )
                )

    return events


def _health_warning_key(item: dict[str, Any]) -> str:
    """Build canonical key for a portfolio_health.json warning item."""
    code = str(item.get("code") or "warning")
    params = item.get("params") or {}
    sym = str(params.get("symbol") or "PORTFOLIO").upper().strip()
    return f"{code}:{sym}"


def evaluate_health_and_freshness_rules(
    health_data: dict[str, Any],
    refresh_meta: dict[str, Any],
    now: datetime,
    config: dict[str, Any],
    state: dict[str, Any],
) -> list[dict[str, Any]]:
    """Rule (d): Diff new portfolio_health.json warnings and flag stale refresh_meta.json."""
    events: list[dict[str, Any]] = []
    today = ensure_npt(now).date()
    today_str = today.strftime("%Y-%m-%d")
    base_url = str(config.get("dashboard_url", "http://localhost:5175")).rstrip("/")

    # Health warnings diffing
    warning_items = health_data.get("warningItems") or []
    known = state.get("known_health_warnings")
    current_keys: list[str] = []

    for item in warning_items:
        if not isinstance(item, dict):
            continue
        w_key = _health_warning_key(item)
        current_keys.append(w_key)
        if known is not None and w_key not in known:
            code = str(item.get("code") or "warning")
            params = item.get("params") or {}
            sym = str(params.get("symbol") or "PORTFOLIO").upper().strip()
            text = str(item.get("text") or f"New health warning {code} for {sym}")
            events.append(
                make_event(
                    rule="health_warning",
                    symbol=sym,
                    date_or_fy=today_str,
                    tier=code,
                    title=f"New Portfolio Health Warning: {sym}",
                    message=text,
                    url=f"{base_url}/risk",
                    severity="warning",
                    now=now,
                )
            )
    state["known_health_warnings"] = sorted(set(current_keys))

    # Stale refresh_meta.json check
    stale_days = int(config.get("stale_refresh_days", 2))
    last_refresh_dt = parse_iso_date(refresh_meta.get("lastDailyRefresh") or refresh_meta.get("lastDailyRefreshAt"))
    reasons: list[str] = []
    if last_refresh_dt is None:
        reasons.append("lastDailyRefresh missing")
    else:
        age_days = (today - last_refresh_dt).days
        if age_days >= stale_days:
            reasons.append(f"last refresh {last_refresh_dt.isoformat()} ({age_days}d ago)")

    if refresh_meta.get("newsEventsOk") is False:
        reasons.append("newsEventsOk=false")
    if refresh_meta.get("priceHistoryOk") is False:
        reasons.append("priceHistoryOk=false")
    failed_syms = int(refresh_meta.get("newsSymbolsFailed") or 0)
    if failed_syms > 0:
        reasons.append(f"newsSymbolsFailed={failed_syms}")

    if reasons:
        events.append(
            make_event(
                rule="stale_data",
                symbol="REFRESH",
                date_or_fy=today_str,
                tier="stale",
                title="Data Refresh Attention Needed",
                message=f"Local DB refresh status: {'; '.join(reasons)}.",
                url=f"{base_url}/misc",
                severity="warning",
                now=now,
            )
        )

    return events


# ---------------------------------------------------------------------------
# Delivery & Orchestration
# ---------------------------------------------------------------------------

def send_telegram_message(event: dict[str, Any], env_path: Path = DEFAULT_ENV_PATH) -> bool:
    """Send an event to Telegram if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are configured."""
    env_file = load_dotenv_vars(env_path)
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or env_file.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID") or env_file.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        return False

    text = f"[{event['severity'].upper()}] {event['title']}\n{event['message']}\n{event['url']}"
    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        with httpx.Client(timeout=6.0) as client:
            resp = client.post(api_url, json={"chat_id": chat_id, "text": text})
        return resp.status_code == 200
    except (httpx.HTTPError, OSError):
        return False


def emit_events(
    events: list[dict[str, Any]],
    *,
    json_events: bool = False,
    dry_run: bool = False,
    config: dict[str, Any] | None = None,
    stream: Any = None,
) -> None:
    """Emit notification events to stdout (NDJSON or human-readable) and optional Telegram."""
    out = stream or sys.stdout
    telegram_on = bool((config or {}).get("telegram_enabled", False)) and not dry_run
    for ev in events:
        if json_events:
            out.write(json.dumps(ev, ensure_ascii=False) + "\n")
        else:
            prefix = "[DRY-RUN] " if dry_run else ""
            out.write(f"{prefix}[{ev['severity'].upper()}] {ev['title']} -- {ev['message']} ({ev['url']})\n")
        out.flush()
        if telegram_on:
            send_telegram_message(ev)


def _load_all_readonly_dbs(db_dir: Path) -> dict[str, Any]:
    """Read all required read-only DB files cleanly."""
    return {
        "portfolio": read_json_readonly(db_dir / "portfolio.json", {"holdings": [], "watchlist": []}) or {},
        "dividend_data": read_json_readonly(db_dir / "dividend_data.json", {}) or {},
        "manual_dividends": read_json_readonly(db_dir / "manual_dividends.json", {"entries": []}) or {},
        "right_shares": read_json_readonly(db_dir / "right_shares.json", {}) or {},
        "news_events": read_json_readonly(db_dir / "news_events.json", {"events": []}) or {},
        "portfolio_health": read_json_readonly(db_dir / "portfolio_health.json", {}) or {},
        "refresh_meta": read_json_readonly(db_dir / "refresh_meta.json", {}) or {},
    }


def evaluate_cycle(
    *,
    db_dir: Path = DEFAULT_DB_DIR,
    now: datetime | None = None,
    config: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
    market: dict[str, Any] | None = None,
    dry_run: bool = False,
    persist_state: bool = True,
    respect_schedule: bool = True,
    respect_quiet_hours: bool = True,
    status_fetcher: Callable[[str], dict[str, Any] | None] = fetch_nepse_server_status,
    server_live_fetcher: Callable[[str], dict[str, Any] | None] = fetch_nepse_server_live,
    hamro_fetcher: Callable[[], dict[str, Any] | None] = fetch_hamroshare_live,
    dividend_fetcher: Callable[[], dict[str, list[dict[str, Any]]] | None] | None = None,
    force_dividend_refresh: bool = False,
) -> dict[str, Any]:
    """
    Run one complete evaluation cycle: schedule/holiday gate, sleep-gap catch-up,
    rule evaluation (a, b, c, d), anti-spam filtering, and optional atomic state save.
    """
    cur_dt = ensure_npt(now or now_npt())
    cfg = config if config is not None else load_or_init_config(db_dir, create_if_missing=not dry_run)
    if state is None:
        st, state_existed = load_state(db_dir)
    else:
        st, state_existed = state, True

    dbs = _load_all_readonly_dbs(db_dir)

    # First-time state bootstrap: seed known health warnings & FY 082-083 dividends quietly
    # so Day-1 setup does not blast historical items.
    if not state_existed:
        if st.get("known_health_warnings") is None:
            st["known_health_warnings"] = sorted({
                _health_warning_key(w)
                for w in (dbs["portfolio_health"].get("warningItems") or [])
                if isinstance(w, dict)
            })
        if st.get("known_dividend_keys") is None:
            rel = set(get_held_quantities(dbs["portfolio"])) | set(get_watchlist_targets(dbs["portfolio"], cfg))
            st["known_dividend_keys"] = sorted({
                f"{r['symbol']}:{ACTIVE_DIVIDEND_FY}:{float(r.get('bonusPercent') or 0):.4f}:{float(r.get('cashPercent') or 0):.4f}"
                for r in _active_dividend_records(dbs["dividend_data"], dbs["manual_dividends"], rel)
                if r.get("fiscalYear") == ACTIVE_DIVIDEND_FY
            })

    if respect_schedule and not is_trading_day(cur_dt, cfg):
        return {
            "emitted": [],
            "suppressed": [],
            "skipped_reason": "non_trading_day",
            "market": {"is_open": False, "is_holiday": False, "offline": False},
            "state": st,
        }

    if market is None:
        market = resolve_market_snapshot(
            cfg,
            cur_dt,
            status_fetcher=status_fetcher,
            server_live_fetcher=server_live_fetcher,
            hamro_fetcher=hamro_fetcher,
        )
        effective_div_fetcher = fetch_hamroshare_dividends if dividend_fetcher is None else dividend_fetcher
    else:
        effective_div_fetcher = dividend_fetcher

    # Periodically poll live HamroShare proposed dividends in-memory so same-day
    # announcements (e.g. HDL) trigger popups even before the main app runs a full refresh.
    if effective_div_fetcher is not None and (
        force_dividend_refresh or (not market.get("offline") and not market.get("is_holiday"))
    ):
        div_interval = int(cfg.get("dividend_poll_interval_seconds", 1800))
        last_div_poll = parse_iso_datetime(st.get("last_dividend_poll_at"))
        due = force_dividend_refresh or last_div_poll is None or (cur_dt - last_div_poll).total_seconds() >= div_interval
        if due:
            try:
                live_divs = effective_div_fetcher()
            except Exception:
                live_divs = None
            if live_divs is not None:
                st["last_dividend_poll_at"] = cur_dt.isoformat(timespec="seconds")
                if live_divs:
                    rel_syms = set(get_held_quantities(dbs["portfolio"])) | set(get_watchlist_targets(dbs["portfolio"], cfg))
                    dbs["dividend_data"] = _merge_live_dividends_readonly(dbs["dividend_data"], live_divs, rel_syms)

    gap_info = detect_sleep_gap(
        st.get("last_poll_at"),
        cur_dt,
        int(cfg.get("poll_interval_seconds", 120)),
        cfg,
    )

    candidates: list[dict[str, Any]] = []

    if market.get("is_holiday"):
        # On Nepal public holidays, skip intraday & close P&L rules; still evaluate
        # non-trading-day corporate actions/health only if needed, or skip market alerts cleanly.
        pass
    else:
        today_str = cur_dt.strftime("%Y-%m-%d")
        will_send_close_digest = (
            is_after_market_close(cur_dt, cfg)
            and bool(market.get("traded_today"))
            and st.get("market_close_digest_date") != today_str
        )
        if gap_info["intraday_catchup_needed"] and not will_send_close_digest:
            candidates.extend(build_catchup_digest(dbs["portfolio"], market, cur_dt, cfg, gap_info))
        elif market.get("is_open") or (not respect_schedule and market.get("stocks")):
            candidates.extend(evaluate_intraday_market_rules(dbs["portfolio"], market, cur_dt, cfg))

        if will_send_close_digest:
            close_events = evaluate_market_close_digest(dbs["portfolio"], market, cur_dt, cfg)
            candidates.extend(close_events)

    candidates.extend(
        evaluate_corporate_action_rules(
            dbs["portfolio"],
            dbs["dividend_data"],
            dbs["manual_dividends"],
            dbs["right_shares"],
            dbs["news_events"],
            market,
            cur_dt,
            cfg,
            st,
            health_data=dbs["portfolio_health"],
        )
    )
    candidates.extend(
        evaluate_health_and_freshness_rules(
            dbs["portfolio_health"],
            dbs["refresh_meta"],
            cur_dt,
            cfg,
            st,
        )
    )

    emitted, suppressed = apply_anti_spam(
        candidates,
        st,
        cfg,
        cur_dt,
        respect_quiet_hours=respect_quiet_hours,
    )

    for ev in emitted:
        if ev.get("rule") == "market_close_digest":
            st["market_close_digest_date"] = cur_dt.strftime("%Y-%m-%d")

    st["last_poll_at"] = cur_dt.isoformat(timespec="seconds")
    if market.get("traded_today"):
        st["last_market_date"] = cur_dt.strftime("%Y-%m-%d")

    if persist_state and not dry_run:
        save_state(db_dir, st)

    return {
        "emitted": emitted,
        "suppressed": suppressed,
        "skipped_reason": "holiday" if market.get("is_holiday") else None,
        "gap_info": gap_info,
        "market": market,
        "state": st,
    }


# ---------------------------------------------------------------------------
# Simulation Engine (--simulate) Using Real Read-Only DB Data
# ---------------------------------------------------------------------------

def _load_real_fallback_prices(db_dir: Path, portfolio: dict[str, Any], health_data: dict[str, Any]) -> dict[str, float]:
    """Read-only lookup of realistic baseline prices from db/prices/ or db/portfolio_health.json."""
    prices: dict[str, float] = {}
    held = get_held_quantities(portfolio)

    for sym in held:
        p_file = db_dir / "prices" / f"{sym}.json"
        p_data = read_json_readonly(p_file)
        if isinstance(p_data, dict):
            bars = p_data.get("raw") or p_data.get("adjusted") or []
            if isinstance(bars, list) and bars:
                last_close = bars[-1].get("close") or bars[-1].get("ltp")
                if isinstance(last_close, (int, float)) and last_close > 0:
                    prices[sym] = float(last_close)

    for item in health_data.get("holdings", []) or []:
        sym = str(item.get("symbol", "")).upper().strip()
        if sym in prices:
            continue
        qty = held.get(sym, 0)
        val = item.get("currentValue")
        if qty > 0 and isinstance(val, (int, float)) and val > 0:
            prices[sym] = round(float(val) / qty, 2)

    for h in portfolio.get("holdings", []) or []:
        sym = str(h.get("symbol", "")).upper().strip()
        if sym not in prices:
            avg = h.get("avgCost")
            if isinstance(avg, (int, float)) and avg > 0:
                prices[sym] = float(avg)

    return prices


def run_simulation(
    *,
    db_dir: Path = DEFAULT_DB_DIR,
    json_events: bool = False,
    stream: Any = None,
) -> list[dict[str, Any]]:
    """
    Run a realistic multi-stage virtual trading day using the user's real read-only db/
    data without mutating db/notification_state.json or any db/*.json file.
    """
    out = stream or sys.stdout
    dbs = _load_all_readonly_dbs(db_dir)
    cfg = load_or_init_config(db_dir, create_if_missing=False)
    sim_cfg = copy.deepcopy(cfg)

    sim_state = default_state()
    sim_state["known_health_warnings"] = [
        _health_warning_key(w)
        for w in (dbs["portfolio_health"].get("warningItems") or [])
        if isinstance(w, dict)
    ]
    held_syms = sorted(get_held_quantities(dbs["portfolio"]).keys())
    watch_syms = sorted(get_watchlist_targets(dbs["portfolio"], sim_cfg).keys())
    sim_state["known_dividend_keys"] = []

    base_prices = _load_real_fallback_prices(db_dir, dbs["portfolio"], dbs["portfolio_health"])
    primary_sym = next((s for s in held_syms if s not in DEFAULT_MUTUAL_FUND_SYMBOLS), held_syms[0] if held_syms else "NABIL")
    circuit_sym = next((s for s in held_syms if s != primary_sym and s not in DEFAULT_MUTUAL_FUND_SYMBOLS), primary_sym)
    watch_sym = watch_syms[0] if watch_syms else "SHIVM"

    # Anchor simulation date to a Monday with real upcoming CBBL book-closure (2026-12-08 -> T-1!)
    sim_date = date(2026, 12, 7)
    primary_prev = base_prices.get(primary_sym, 550.0)
    circuit_prev = base_prices.get(circuit_sym, 420.0)
    watch_prev = base_prices.get(watch_sym, 500.0)

    sim_cfg["watchlist_targets"] = {
        watch_sym: {"buy_below": round(watch_prev * 0.99, 2), "sell_above": None},
    }
    # Allow full 4-stage demo timeline even when user config max_daily_toasts is 8
    sim_stage_cfg = copy.deepcopy(sim_cfg)
    sim_stage_cfg["max_daily_toasts"] = max(12, int(sim_cfg.get("max_daily_toasts", 8)))

    def build_stocks(primary_pct: float, circuit_pct_val: float, watch_pct: float) -> dict[str, dict[str, Any]]:
        stocks: dict[str, dict[str, Any]] = {}
        for sym, prev in base_prices.items():
            pct = 0.45
            if sym == primary_sym:
                pct = primary_pct
            elif sym == circuit_sym:
                pct = circuit_pct_val
            ltp = round(prev * (1.0 + pct / 100.0), 2)
            stocks[sym] = {
                "symbol": sym,
                "ltp": ltp,
                "previous_close": prev,
                "change": round(ltp - prev, 2),
                "change_pct": pct,
                "updated_at": f"{sim_date.isoformat()}T14:30:00",
            }
        w_ltp = round(watch_prev * (1.0 + watch_pct / 100.0), 2)
        stocks[watch_sym] = {
            "symbol": watch_sym,
            "ltp": w_ltp,
            "previous_close": watch_prev,
            "change": round(w_ltp - watch_prev, 2),
            "change_pct": watch_pct,
            "updated_at": f"{sim_date.isoformat()}T14:30:00",
        }
        return stocks

    all_emitted: list[dict[str, Any]] = []

    if not json_events:
        out.write(
            f"=== NEPSE Notifier Simulation ({sim_date.isoformat()} Mon, NPT) ===\n"
            f"Read-only DB: {len(held_syms)} holdings, {len(watch_syms)} watchlist items; state writes disabled.\n\n"
        )

    # Stage 1: 09:15 NPT — Pre-market Corporate Actions, Health Warning Diff & Stale Data
    t1 = datetime(2026, 12, 7, 9, 15, tzinfo=NPT)
    sim_health = copy.deepcopy(dbs["portfolio_health"])
    sim_health.setdefault("warningItems", []).append({
        "code": "w_sim_concentration",
        "params": {"symbol": primary_sym},
        "text": f"Simulated warning: {primary_sym} weight crossed 25% portfolio concentration limit.",
    })
    mkt1 = {
        "nepse_index": {"name": "NEPSE Index", "value": 2685.40, "change": 0.0, "change_pct": 0.0, "timestamp": ""},
        "stocks": build_stocks(0.0, 0.0, 0.0),
        "is_open": False,
        "is_holiday": False,
        "traded_today": False,
        "offline": False,
        "source": "simulation",
    }
    s1_candidates = []
    s1_candidates.extend(
        evaluate_corporate_action_rules(
            dbs["portfolio"], dbs["dividend_data"], dbs["manual_dividends"],
            dbs["right_shares"], dbs["news_events"], mkt1, t1, sim_cfg, sim_state, health_data=sim_health,
        )
    )
    s1_candidates.extend(
        evaluate_health_and_freshness_rules(sim_health, dbs["refresh_meta"], t1, sim_cfg, sim_state)
    )
    # Keep stage 1 crisp (book closure + health + stale + up to 1 dividend proposal)
    s1_filtered = []
    div_seen = 0
    for c in s1_candidates:
        if c["rule"] == "dividend_proposal":
            div_seen += 1
            if div_seen > 1:
                continue
        s1_filtered.append(c)
    e1, _ = apply_anti_spam(s1_filtered, sim_state, sim_stage_cfg, t1)
    sim_state["last_poll_at"] = t1.isoformat(timespec="seconds")
    all_emitted.extend(e1)
    if not json_events:
        out.write(f"[Stage 1 | 09:15 NPT] Pre-Market Corporate Actions & Health ({len(e1)} events)\n")
    emit_events(e1, json_events=json_events, dry_run=True, config=sim_stage_cfg, stream=out)

    # Stage 2: 11:30 NPT — Intraday Index Move, Holding Surge, 2026 +/-15% Circuit & Watchlist Target
    t2 = datetime(2026, 12, 7, 11, 30, tzinfo=NPT)
    mkt2 = {
        "nepse_index": {"name": "NEPSE Index", "value": 2735.10, "change": 49.70, "change_pct": 1.85, "timestamp": f"{sim_date.isoformat()}T11:30:00"},
        "stocks": build_stocks(6.2, 14.8, -2.5),
        "is_open": True,
        "is_holiday": False,
        "traded_today": True,
        "offline": False,
        "source": "simulation",
    }
    s2_candidates = evaluate_intraday_market_rules(dbs["portfolio"], mkt2, t2, sim_stage_cfg)
    e2, _ = apply_anti_spam(s2_candidates, sim_state, sim_stage_cfg, t2)
    sim_state["last_poll_at"] = t2.isoformat(timespec="seconds")
    all_emitted.extend(e2)
    if not json_events:
        out.write(f"\n[Stage 2 | 11:30 NPT] Intraday Index / Circuit / Watchlist ({len(e2)} events)\n")
    emit_events(e2, json_events=json_events, dry_run=True, config=sim_stage_cfg, stream=out)

    # Stage 3: 13:45 NPT — Laptop Wake After 45m Sleep Gap -> Single Catch-Up Digest
    t3 = datetime(2026, 12, 7, 13, 45, tzinfo=NPT)
    sim_state["last_poll_at"] = (t3 - timedelta(minutes=45)).isoformat(timespec="seconds")
    gap_info = detect_sleep_gap(sim_state["last_poll_at"], t3, int(sim_cfg["poll_interval_seconds"]), sim_cfg)
    mkt3 = {
        "nepse_index": {"name": "NEPSE Index", "value": 2742.60, "change": 57.20, "change_pct": 2.13, "timestamp": f"{sim_date.isoformat()}T13:45:00"},
        "stocks": build_stocks(7.1, 14.9, -1.8),
        "is_open": True,
        "is_holiday": False,
        "traded_today": True,
        "offline": False,
        "source": "simulation",
    }
    s3_candidates = build_catchup_digest(dbs["portfolio"], mkt3, t3, sim_stage_cfg, gap_info) if gap_info["intraday_catchup_needed"] else []
    e3, _ = apply_anti_spam(s3_candidates, sim_state, sim_stage_cfg, t3)
    sim_state["last_poll_at"] = t3.isoformat(timespec="seconds")
    all_emitted.extend(e3)
    if not json_events:
        out.write(f"\n[Stage 3 | 13:45 NPT] Sleep-Gap Catch-Up Recovery (gap={gap_info['gap_seconds']}s, {len(e3)} event)\n")
    emit_events(e3, json_events=json_events, dry_run=True, config=sim_stage_cfg, stream=out)

    # Stage 4: 15:05 NPT — Market Close Portfolio Digest
    t4 = datetime(2026, 12, 7, 15, 5, tzinfo=NPT)
    s4_candidates = evaluate_market_close_digest(dbs["portfolio"], mkt3, t4, sim_stage_cfg)
    e4, _ = apply_anti_spam(s4_candidates, sim_state, sim_stage_cfg, t4)
    all_emitted.extend(e4)
    if not json_events:
        out.write(f"\n[Stage 4 | 15:05 NPT] Market Close Digest ({len(e4)} event)\n")
    emit_events(e4, json_events=json_events, dry_run=True, config=sim_stage_cfg, stream=out)

    # Stage 5: 22:15 NPT — Quiet Hours, Daily Cap & Weekend Guard
    t5 = datetime(2026, 12, 7, 22, 15, tzinfo=NPT)
    guard_cfg = {**sim_cfg, "muted_symbols": []}
    quiet_test = [make_event(
        rule="index_move", symbol="NEPSE", date_or_fy=sim_date.isoformat(), tier="late",
        title="Late Test", message="Should be suppressed during quiet hours.", url=f"{sim_cfg['dashboard_url']}/market", now=t5,
    )]
    e5, sup5 = apply_anti_spam(quiet_test, sim_state, guard_cfg, t5)
    cap_cfg = {**guard_cfg, "max_daily_toasts": min(int(guard_cfg.get("max_daily_toasts", 8)), len(all_emitted))}
    cap_test_dt = datetime(2026, 12, 7, 15, 10, tzinfo=NPT)
    cap_test = [make_event(
        rule="stock_move", symbol="NABIL", date_or_fy=sim_date.isoformat(), tier="cap_check",
        title="Cap Test", message="Should be suppressed by max_daily_toasts.", url=f"{sim_cfg['dashboard_url']}/fundamentals?symbol=NABIL", now=cap_test_dt,
    )]
    _, sup_cap = apply_anti_spam(cap_test, sim_state, cap_cfg, cap_test_dt)
    sat_check = is_trading_day(datetime(2026, 12, 5, 12, 0, tzinfo=NPT), sim_cfg)
    quiet_reason = sup5[0]["suppressed_reason"] if sup5 else "none"
    cap_reason = sup_cap[0]["suppressed_reason"] if sup_cap else "none"
    if not json_events:
        out.write(
            f"\n[Stage 5 | 22:15 NPT] Quiet Hours, Daily Cap & Weekend Guard: "
            f"quiet_emitted={len(e5)} (reason={quiet_reason}), "
            f"daily_cap_suppressed={len(sup_cap)} (reason={cap_reason}), "
            f"sat_is_trading_day={sat_check}\n"
            f"=== Simulation Complete: {len(all_emitted)} total events emitted; db/notification_state.json untouched ===\n"
        )
    return all_emitted


def build_status_report(db_dir: Path = DEFAULT_DB_DIR, now: datetime | None = None) -> dict[str, Any]:
    """Return current notifier configuration, schedule, and anti-spam state summary."""
    cur_dt = ensure_npt(now or now_npt())
    cfg = load_or_init_config(db_dir, create_if_missing=False)
    st, state_existed = load_state(db_dir)
    today_str = cur_dt.strftime("%Y-%m-%d")
    return {
        "npt_now": cur_dt.isoformat(timespec="seconds"),
        "weekday": cur_dt.strftime("%a"),
        "is_trading_day": is_trading_day(cur_dt, cfg),
        "is_within_market_hours": is_within_market_hours(cur_dt, cfg),
        "is_quiet_hours": is_quiet_hours(cur_dt, cfg),
        "paused": is_paused(st, cur_dt),
        "paused_until": st.get("paused_until"),
        "toasts_today": int((st.get("daily_counts") or {}).get(today_str, 0)),
        "max_daily_toasts": int(cfg.get("max_daily_toasts", 8)),
        "last_poll_at": st.get("last_poll_at"),
        "last_market_date": st.get("last_market_date"),
        "market_close_digest_date": st.get("market_close_digest_date"),
        "known_health_warnings_count": len(st.get("known_health_warnings") or []),
        "state_file_exists": state_existed,
        "config_file_exists": (db_dir / "notification_config.json").exists(),
        "telegram_enabled": bool(cfg.get("telegram_enabled", False)),
    }


def run_daemon(
    *,
    db_dir: Path = DEFAULT_DB_DIR,
    json_events: bool = False,
    dry_run: bool = False,
    max_iterations: int | None = None,
) -> None:
    """Continuously poll and emit notifications with offline backoff and graceful shutdown."""
    stop_requested = False

    def _handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    offline_streak = 0
    iterations = 0

    while not stop_requested:
        cur_dt = now_npt()
        cfg = load_or_init_config(db_dir, create_if_missing=not dry_run)
        try:
            res = evaluate_cycle(db_dir=db_dir, now=cur_dt, config=cfg, dry_run=dry_run)
            emitted = res["emitted"]
            if emitted:
                emit_events(emitted, json_events=json_events, dry_run=dry_run, config=cfg)

            if res["market"].get("offline"):
                offline_streak += 1
            else:
                offline_streak = 0
        except Exception as exc:
            offline_streak += 1
            sys.stderr.write(f"[nepse_notifier] cycle warning: {exc}\n")
            sys.stderr.flush()

        iterations += 1
        if max_iterations is not None and iterations >= max_iterations:
            break

        base_intraday = int(cfg.get("poll_interval_seconds", 120))
        off_hours = int(cfg.get("off_hours_poll_seconds", 900))
        if is_within_market_hours(cur_dt, cfg):
            sleep_s = base_intraday
        else:
            sleep_s = off_hours

        if offline_streak > 0:
            sleep_s = min(1800, max(sleep_s, base_intraday * (2 ** min(offline_streak, 4))))

        # Sleep in 1s chunks so SIGINT/SIGTERM exits promptly.
        for _ in range(max(1, int(sleep_s))):
            if stop_requested:
                break
            time.sleep(1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="NEPSE Portfolio Insight Mon-Fri background monitor & notifier"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Run one evaluation cycle and exit.")
    mode.add_argument("--daemon", action="store_true", help="Run continuously in background polling loop.")
    mode.add_argument("--simulate", action="store_true", help="Simulate a multi-stage trading day using real read-only DB data.")
    mode.add_argument("--status", action="store_true", help="Print current schedule, config, and anti-spam status.")
    mode.add_argument("--pause-today", action="store_true", help="Pause notifications until end of today (23:59 NPT).")
    mode.add_argument("--resume", action="store_true", help="Clear any active notification pause.")

    parser.add_argument("--json-events", action="store_true", help="Emit newline-delimited JSON event objects to stdout.")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate without mutating db/notification_state.json or sending Telegram.")
    parser.add_argument("--force", action="store_true", help="Bypass trading-day/quiet-hours gate during --once.")
    parser.add_argument("--db-dir", type=Path, default=DEFAULT_DB_DIR, help="Override db directory path.")
    args = parser.parse_args(argv)

    db_dir: Path = args.db_dir

    if args.pause_today:
        cur_dt = now_npt()
        cfg = load_or_init_config(db_dir, create_if_missing=not args.dry_run)
        st, _ = load_state(db_dir)
        end_today = datetime.combine(cur_dt.date(), dt_time(23, 59, 59), tzinfo=NPT)
        st["paused_until"] = end_today.isoformat(timespec="seconds")
        if not args.dry_run:
            save_state(db_dir, st)
        print(json.dumps({"paused_until": st["paused_until"], "dry_run": args.dry_run}))
        return 0

    if args.resume:
        st, _ = load_state(db_dir)
        st["paused_until"] = None
        if not args.dry_run:
            save_state(db_dir, st)
        print(json.dumps({"paused_until": None, "dry_run": args.dry_run}))
        return 0

    if args.status:
        print(json.dumps(build_status_report(db_dir=db_dir), indent=2))
        return 0

    if args.simulate:
        run_simulation(db_dir=db_dir, json_events=args.json_events)
        return 0

    if args.daemon:
        run_daemon(db_dir=db_dir, json_events=args.json_events, dry_run=args.dry_run)
        return 0

    # Default / --once
    cfg = load_or_init_config(db_dir, create_if_missing=not args.dry_run)
    res = evaluate_cycle(
        db_dir=db_dir,
        config=cfg,
        dry_run=args.dry_run,
        respect_schedule=not args.force,
        respect_quiet_hours=not args.force,
        force_dividend_refresh=args.force,
    )
    if res["emitted"]:
        emit_events(res["emitted"], json_events=args.json_events, dry_run=args.dry_run, config=cfg)
    elif not args.json_events:
        reason = res.get("skipped_reason") or "no_new_alerts"
        print(f"No notifications emitted ({reason}; suppressed={len(res['suppressed'])}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
