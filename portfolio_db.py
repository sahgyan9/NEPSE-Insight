"""
Portfolio Database Server
A simple local database to store and manage portfolio data.

Features:
- Add, update, sell stocks
- Track portfolio value history over time with granular timestamps
- REST API for frontend integration
- Automatic value recording at configurable intervals
- Daily, weekly, monthly aggregation for charts

Run: python portfolio_db.py
API runs on: http://localhost:5001
"""

from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import json
from tools.reconciliation_bonus import matching_listed_bonus
from local_origin import is_foreign_origin
import os
import sys
import subprocess
import csv
import io
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse, parse_qs
import random
import threading
import time
import math
import hashlib

# Database file path
DB_PATH = os.path.join(os.path.dirname(__file__), "db", "portfolio.json")

# Store the last recorded value for auto-recording
last_known_value = 0
auto_record_interval = 3600  # Record every hour (in seconds)

# ── All-company fundamentals archive (quarterly) ──────────────────────────────
ARCHIVE_META_PATH = os.path.join(os.path.dirname(__file__), "db",
                                 "fundamentals_archive", "_meta.json")
ARCHIVE_SCRIPT = os.path.join(os.path.dirname(__file__), "tools",
                              "archive_fundamentals.py")
ARCHIVE_MIN_DAYS = 85           # ~one quarter; re-collect when older than this
_archive_running = threading.Lock()  # prevent overlapping collector runs
# Requests are served on parallel threads (one slow analysis endpoint must not
# stall /api/holdings). Every load-modify-save of the JSON file holds this lock
# so two writers cannot overwrite each other.
_db_write_lock = threading.RLock()


def _archive_last_run():
    """Return datetime of the last archive collection, or None."""
    try:
        with open(ARCHIVE_META_PATH, "r", encoding="utf-8") as f:
            ts = json.load(f).get("last_run")
        return datetime.fromisoformat(ts) if ts else None
    except (FileNotFoundError, json.JSONDecodeError, ValueError, TypeError):
        return None


def _run_archive_collector():
    """Run the full-market fundamentals collector as a subprocess (blocking).

    Guarded by a lock so a scheduled run and a manual trigger can't overlap.
    Returns (ok: bool, message: str).
    """
    if not _archive_running.acquire(blocking=False):
        return False, "An archive collection is already in progress."
    try:
        print("[archive] Starting full-market fundamentals collection...")
        res = subprocess.run(
            [sys.executable, ARCHIVE_SCRIPT],
            capture_output=True, text=True, timeout=3600,
            cwd=os.path.dirname(__file__),
        )
        tail = (res.stdout or "").strip().splitlines()[-1:] or [""]
        print(f"[archive] Done (rc={res.returncode}): {tail[0]}")
        return res.returncode in (0, 2), tail[0]
    except subprocess.TimeoutExpired:
        return False, "Archive collection timed out."
    except Exception as e:
        return False, str(e)
    finally:
        _archive_running.release()


# ── Stop the whole app from the dashboard ─────────────────────────────────────
STOP_SCRIPT = os.path.join(os.path.dirname(__file__), "stop.ps1")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _is_local_origin(origin):
    """True when a browser Origin header points at this machine."""
    try:
        return urlparse(origin).hostname in LOCAL_HOSTS
    except ValueError:
        return False


def _sip_modules():
    """tools/sip_entry.py, tools/sip_summary.py and tools/sip_files.py, imported on first use."""
    tools_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import sip_entry
    import sip_files
    import sip_summary
    return sip_entry, sip_summary, sip_files


def _stop_all_services():
    """Run stop.ps1 in its own hidden process.

    stop.ps1 kills this server, the NEPSE API and the Vite dashboard, so it must
    not be a child that dies with us. The short sleep lets the HTTP reply reach
    the browser before anything is killed.
    """
    time.sleep(0.5)
    log_dir = os.path.join(os.path.dirname(__file__), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log = open(os.path.join(log_dir, "portfolio_nepse.log"), "a", encoding="utf-8")
    log.write(f"[{datetime.now():%H:%M:%S}] Stop requested from the dashboard.\n")
    log.flush()
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-WindowStyle", "Hidden", "-File", STOP_SCRIPT]
    base_flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    # Leave any job object we were started in, so the stopper outlives us.
    # Some job objects forbid that; fall back to a plain detached launch.
    for flags in (base_flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, base_flags):
        try:
            subprocess.Popen(cmd, cwd=os.path.dirname(__file__), creationflags=flags,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             close_fds=True)
            return
        except OSError as e:
            log.write(f"Stop launch failed with flags {flags}: {e}\n")
            log.flush()


def _archive_scheduler_loop():
    """Background thread: run the collector once per quarter (when the app is on)."""
    # small startup delay so the server is up first
    time.sleep(30)
    while True:
        try:
            last = _archive_last_run()
            due = last is None or (datetime.now() - last).days >= ARCHIVE_MIN_DAYS
            if due:
                print("[archive] Quarterly collection is due — running now.")
                _run_archive_collector()
            else:
                days = (datetime.now() - last).days
                print(f"[archive] Last run {days}d ago; next in ~{ARCHIVE_MIN_DAYS - days}d.")
        except Exception as e:
            print(f"[archive] scheduler error: {e}")
        # check once a day
        time.sleep(24 * 3600)


def load_db():
    """Load the database from JSON file."""
    try:
        with open(DB_PATH, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        # Create default structure if not exists
        default_db = {"holdings": [], "transactions": [], "valueHistory": []}
        save_db(default_db)
        return default_db


def save_db(data):
    """Save data to the JSON database.

    Written to a temporary file and swapped in with os.replace, so a request
    reading the file on another thread never sees a half-written file.
    """
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    tmp_path = DB_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    # On Windows the swap fails while another thread has the file open for
    # reading; those reads are brief, so retry for a moment.
    for attempt in range(20):
        try:
            os.replace(tmp_path, DB_PATH)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def parse_holdings_csv(text):
    """
    Parse a Meroshare portfolio CSV (WACC Report or My Purchase Source export)
    into holdings.

    Tolerant to column-name differences across Meroshare report exports: it
    matches headers by keyword rather than requiring exact names, so both the
    "WACC Report" and "My Purchase Source" CSV layouts work.

    Returns (holdings, skipped) where holdings is a list of holding dicts and
    skipped is a list of symbols that were ignored (zero/blank quantity).
    """
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return [], []

    def find_col(candidates):
        """Return the actual header whose lowercased name contains a candidate."""
        for header in reader.fieldnames:
            key = (header or "").strip().lower()
            for c in candidates:
                if c in key:
                    return header
        return None

    sym_col = find_col(["scrip name", "scrip", "symbol", "stock"])
    qty_col = find_col([
        "wacc calculated quantity", "current balance", "balance",
        "quantity", "qty", "units",
    ])
    rate_col = find_col([
        "wacc rate", "purchase rate", "average cost", "avg cost", "rate",
    ])
    date_col = find_col(["last modification date", "last transaction date", "date"])

    if not sym_col or not qty_col:
        raise ValueError(
            "Could not find scrip/quantity columns. Export the WACC Report or "
            "My Purchase Source report from Meroshare as CSV."
        )

    def to_number(raw):
        try:
            value = float(str(raw).replace(",", "").strip() or "0")
            return value if math.isfinite(value) else None
        except (ValueError, AttributeError):
            return None

    holdings = []
    seen_symbols = set()
    skipped = []
    for row in reader:
        symbol = (row.get(sym_col) or "").strip().upper()
        if not symbol:
            continue
        if symbol in seen_symbols:
            raise ValueError(f"Duplicate scrip symbol {symbol}. Use a report with one row per holding.")
        seen_symbols.add(symbol)

        qty_raw = row.get(qty_col)
        qty = to_number(qty_raw)
        if qty is None and str(qty_raw or "").strip():
            raise ValueError(f"Invalid quantity for {symbol}.")
        if qty is None or qty <= 0:
            skipped.append(symbol)
            continue
        if qty.is_integer():
            qty = int(qty)

        rate_raw = row.get(rate_col) if rate_col else ""
        rate = to_number(rate_raw) if rate_col else 0.0
        if rate is None and str(rate_raw or "").strip():
            raise ValueError(f"Invalid average cost for {symbol}.")
        if rate is None:
            rate = 0.0
        if rate < 0:
            raise ValueError(f"Invalid average cost for {symbol}.")

        # Parse dates like "5/13/2025 14:46" -> "2025-05-13"
        date_added = ""
        raw_date = (row.get(date_col) or "").strip() if date_col else ""
        m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw_date)
        if m:
            mm, dd, yyyy = m.groups()
            date_added = f"{yyyy}-{int(mm):02d}-{int(dd):02d}"
        if not date_added:
            date_added = datetime.now().strftime("%Y-%m-%d")

        holdings.append({
            "symbol": symbol,
            "company": symbol,  # resolved to full name by the frontend registry/API
            "quantity": qty,
            "avgCost": round(rate, 2),
            "dateAdded": date_added,
        })

    return holdings, skipped


RECONCILIATION_TYPES = {"BUY", "SELL", "RIGHT", "BONUS"}


def _number_or_zero(value):
    try:
        number = float(value or 0)
        return number if math.isfinite(number) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _build_reconciliation_rows(db, parsed_holdings, mode="replace", dividends=None):
    """Build a pure quantity and import-impact preview from already parsed data."""
    parsed = {str(h["symbol"]).upper(): h for h in parsed_holdings if h.get("symbol")}
    current = {str(h["symbol"]).upper(): h for h in db.get("holdings", []) if h.get("symbol")}
    tx_by_symbol = {}
    for tx in db.get("transactions", []):
        symbol = str(tx.get("symbol") or "").upper()
        kind = str(tx.get("type") or "").upper()
        source = str(tx.get("source") or "").lower()
        qty = _number_or_zero(tx.get("quantity"))
        if (not symbol or kind not in RECONCILIATION_TYPES or qty <= 0
                or source.startswith(("bulk-import:", "holdings-import:"))):
            continue
        tx_by_symbol.setdefault(symbol, []).append(tx)

    rows = []
    for symbol in sorted(set(parsed) | set(current) | set(tx_by_symbol)):
        txs = tx_by_symbol.get(symbol, [])
        net = sum(_number_or_zero(tx.get("quantity")) * (-1 if str(tx.get("type", "")).upper() == "SELL" else 1) for tx in txs)
        evidence = []
        for kind in ("BUY", "SELL", "RIGHT", "BONUS"):
            matched = [tx for tx in txs if str(tx.get("type", "")).upper() == kind]
            if matched:
                evidence.append({"type": kind, "quantity": sum(_number_or_zero(tx.get("quantity")) for tx in matched),
                                 "count": len(matched), "sources": sorted(set(
                                     str(tx.get("source") or (f"broker bill {tx.get('billNo')}" if tx.get("billNo") else "recorded transaction"))
                                     for tx in matched
                                 ))})
        has_snapshot = symbol in parsed
        csv_qty = _number_or_zero(parsed.get(symbol, {}).get("quantity")) if has_snapshot else None
        current_qty = _number_or_zero(current.get(symbol, {}).get("quantity"))
        current_cost = _number_or_zero(current.get(symbol, {}).get("avgCost"))
        csv_cost = _number_or_zero(parsed.get(symbol, {}).get("avgCost")) if has_snapshot else None
        target_qty = csv_qty if has_snapshot else 0.0
        target_cost = csv_cost if has_snapshot else current_cost
        will_add = has_snapshot and symbol not in current
        will_remove = mode == "replace" and symbol in current and not has_snapshot
        will_update = symbol in current and has_snapshot and (abs(current_qty - target_qty) > 1e-6 or abs(current_cost - target_cost) > 1e-6)
        # Old completed history absent from both the current book and snapshot is not an active discrepancy.
        if not has_snapshot and symbol not in current and abs(net) <= 1e-6:
            continue
        if mode == "merge" and not has_snapshot:
            continue
        net = round(net, 8)
        difference = round(target_qty - net, 8)
        fingerprint_rows = {"snapshotQuantity": target_qty, "transactions": txs}
        fingerprint = hashlib.sha256(json.dumps(fingerprint_rows, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        notes = db.get("reconciliationExplanations", {})
        note_record = notes.get(symbol, {}) if isinstance(notes, dict) else {}
        explanation = note_record.get("text") if note_record.get("evidenceFingerprint") == fingerprint else ""
        company = dividends.get(symbol) if isinstance(dividends, dict) else None
        announcements = company.get("dividends") if isinstance(company, dict) else None
        hint = matching_listed_bonus(txs, difference, announcements) if has_snapshot else None
        rows.append({"symbol": symbol, "quantity": target_qty, "csvQuantity": csv_qty, "avgCost": target_cost,
                     "currentQuantity": current_qty, "currentAvgCost": current_cost, "recorded": net,
                     "difference": difference, "hasSnapshot": has_snapshot, "willRemove": will_remove,
                     "willAdd": will_add, "willUpdate": will_update, "evidence": evidence,
                     "bonusHint": hint, "evidenceFingerprint": fingerprint, "explanation": explanation})
    return rows


def preview_holdings_csv(csv_text, mode="replace"):
    """Parse and reconcile a CSV against the database selected by DB_PATH."""
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("No CSV content provided.")
    parsed, skipped = parse_holdings_csv(csv_text)
    if not parsed:
        raise ValueError("No valid holdings found in the CSV.")
    if mode not in ("replace", "merge"):
        mode = "replace"
    db = load_db()
    try:
        with open(os.path.join(os.path.dirname(DB_PATH), "dividend_data.json"), encoding="utf-8-sig") as file:
            dividends = json.load(file)
    except (OSError, ValueError):
        dividends = {}
    rows = _build_reconciliation_rows(db, parsed, mode, dividends)
    return {"rows": rows, "revision": _holdings_revision(db), "skipped": len(skipped), "skippedSymbols": skipped,
            "parsedCount": len(parsed), "currentCount": len(db.get("holdings", []))}


def _holdings_revision(db):
    records = [db.get("holdings", []), db.get("transactions", [])]
    return hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()


def save_reconciliation_explanation(db, symbol, quantity, evidence_fingerprint, text):
    """Save an optional note only if it still matches the current recorded evidence."""
    symbol = str(symbol or "").strip().upper()
    text = str(text or "").strip()
    if not symbol or not text or len(text) > 1000:
        raise ValueError("Enter an explanation of up to 1000 characters.")
    try:
        quantity = float(quantity)
    except (TypeError, ValueError):
        raise ValueError("A valid snapshot quantity is required.")
    if not math.isfinite(quantity) or quantity < 0:
        raise ValueError("A valid snapshot quantity is required.")
    snapshot = [{"symbol": symbol, "quantity": quantity, "avgCost": 0}]
    evidence_row = next(iter(_build_reconciliation_rows(db, snapshot, "merge")), None)
    if not evidence_row or evidence_row["evidenceFingerprint"] != evidence_fingerprint:
        raise ValueError("Recorded evidence changed. Check the holdings again before saving this explanation.")
    if evidence_row["difference"] is None or abs(evidence_row["difference"]) <= 1e-6:
        raise ValueError("Explanations are available only for a quantity difference.")
    db.setdefault("reconciliationExplanations", {})[symbol] = {
        "quantity": quantity, "evidenceFingerprint": evidence_fingerprint, "text": text,
        "savedAt": datetime.now().isoformat(timespec="seconds"),
    }
    return db["reconciliationExplanations"][symbol]


def calculate_total_invested(holdings):
    """Calculate total invested amount."""
    return sum(h["quantity"] * h["avgCost"] for h in holdings)


def get_value_history_by_period(db, period="all"):
    """
    Get value history filtered and aggregated by period.
    
    Periods:
    - 'day' or '1d': Last 24 hours (hourly data points)
    - 'week' or '1w': Last 7 days (daily data points)
    - 'month' or '1m': Last 30 days (daily data points)
    - '3m': Last 3 months (weekly aggregates)
    - '6m': Last 6 months (weekly aggregates)
    - '1y': Last 1 year (monthly aggregates)
    - 'all': All historical data
    """
    history = db.get("valueHistory", [])
    if not history:
        return []
    
    now = datetime.now()
    
    # Parse dates and filter based on period
    parsed_history = []
    for h in history:
        try:
            if "T" in h.get("date", ""):
                # ISO format with time
                dt = datetime.fromisoformat(h["date"].replace("Z", ""))
            else:
                # Date only format
                dt = datetime.strptime(h["date"], "%Y-%m-%d")
            
            if h.get("value", 0) > 0:  # Skip zero values
                parsed_history.append({
                    "datetime": dt,
                    "date": h["date"],
                    "invested": h.get("invested", 0),
                    "value": h.get("value", 0)
                })
        except (ValueError, TypeError):
            continue
    
    # Sort by datetime
    parsed_history.sort(key=lambda x: x["datetime"])
    
    # Filter based on period
    if period in ["day", "1d"]:
        cutoff = now - timedelta(hours=24)
        filtered = [h for h in parsed_history if h["datetime"] >= cutoff]
        # Return hourly data points
        return aggregate_by_hour(filtered) if filtered else get_last_n_points(parsed_history, 24)
    
    elif period in ["week", "1w"]:
        cutoff = now - timedelta(days=7)
        filtered = [h for h in parsed_history if h["datetime"] >= cutoff]
        return aggregate_by_day(filtered) if filtered else get_last_n_points(parsed_history, 7)
    
    elif period in ["month", "1m"]:
        cutoff = now - timedelta(days=30)
        filtered = [h for h in parsed_history if h["datetime"] >= cutoff]
        return aggregate_by_day(filtered) if filtered else get_last_n_points(parsed_history, 30)
    
    elif period == "3m":
        cutoff = now - timedelta(days=90)
        filtered = [h for h in parsed_history if h["datetime"] >= cutoff]
        return aggregate_by_week(filtered) if filtered else get_last_n_points(parsed_history, 12)
    
    elif period == "6m":
        cutoff = now - timedelta(days=180)
        filtered = [h for h in parsed_history if h["datetime"] >= cutoff]
        return aggregate_by_week(filtered) if filtered else get_last_n_points(parsed_history, 24)
    
    elif period == "1y":
        cutoff = now - timedelta(days=365)
        filtered = [h for h in parsed_history if h["datetime"] >= cutoff]
        return aggregate_by_month(filtered) if filtered else get_last_n_points(parsed_history, 12)
    
    else:  # 'all'
        return [{
            "date": h["date"],
            "invested": h["invested"],
            "value": h["value"]
        } for h in parsed_history]


def get_last_n_points(history, n):
    """Get last n data points."""
    result = history[-n:] if len(history) >= n else history
    return [{
        "date": h["date"],
        "invested": h["invested"],
        "value": h["value"]
    } for h in result]


def aggregate_by_hour(history):
    """Aggregate data points by hour."""
    if not history:
        return []
    
    hourly = {}
    for h in history:
        hour_key = h["datetime"].strftime("%Y-%m-%dT%H:00:00")
        hourly[hour_key] = {
            "date": hour_key,
            "invested": h["invested"],
            "value": h["value"]
        }
    
    return list(hourly.values())


def aggregate_by_day(history):
    """Aggregate data points by day (keep last value of each day)."""
    if not history:
        return []
    
    daily = {}
    for h in history:
        day_key = h["datetime"].strftime("%Y-%m-%d")
        daily[day_key] = {
            "date": day_key,
            "invested": h["invested"],
            "value": h["value"]
        }
    
    return list(daily.values())


def aggregate_by_week(history):
    """Aggregate data points by week."""
    if not history:
        return []
    
    weekly = {}
    for h in history:
        # Get the Monday of the week
        week_start = h["datetime"] - timedelta(days=h["datetime"].weekday())
        week_key = week_start.strftime("%Y-%m-%d")
        weekly[week_key] = {
            "date": week_key,
            "invested": h["invested"],
            "value": h["value"]
        }
    
    return list(weekly.values())


def aggregate_by_month(history):
    """Aggregate data points by month."""
    if not history:
        return []
    
    monthly = {}
    for h in history:
        month_key = h["datetime"].strftime("%Y-%m-01")
        monthly[month_key] = {
            "date": month_key,
            "invested": h["invested"],
            "value": h["value"]
        }
    
    return list(monthly.values())


def get_transactions_by_period(db, period="all"):
    """Get transactions filtered by period."""
    transactions = db.get("transactions", [])
    if not transactions:
        return []
    
    now = datetime.now()
    
    # Define cutoff based on period
    if period in ["day", "1d"]:
        cutoff = now - timedelta(hours=24)
    elif period in ["week", "1w"]:
        cutoff = now - timedelta(days=7)
    elif period in ["month", "1m"]:
        cutoff = now - timedelta(days=30)
    elif period == "3m":
        cutoff = now - timedelta(days=90)
    elif period == "6m":
        cutoff = now - timedelta(days=180)
    elif period == "1y":
        cutoff = now - timedelta(days=365)
    else:
        return transactions  # Return all
    
    filtered = []
    for tx in transactions:
        raw_date = (tx.get("date") or "").strip()
        if not raw_date:
            continue
        tx_date = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                tx_date = datetime.strptime(raw_date[:19] if fmt.endswith("%S") else raw_date[:10], fmt)
                break
            except ValueError:
                continue
        if tx_date is not None and tx_date >= cutoff:
            filtered.append(tx)
    
    return filtered


def cleanup_value_history(db):
    """
    Clean up value history by:
    1. Removing entries with value = 0
    2. Keeping only the last entry per day (deduplicating multiple entries on the same day)
    3. Ensuring all are in ISO format
    """
    history = db.get("valueHistory", [])
    if not history:
        return []
    
    # Sort history by date first so that the last one per day is indeed the latest
    history_sorted = sorted(history, key=lambda x: x.get("date", ""))
    
    cleaned = {}
    for h in history_sorted:
        val = h.get("value", 0)
        if val <= 0:
            continue
        
        date_str = h.get("date", "")
        if not date_str:
            continue
            
        day_key = date_str.split("T")[0]
        
        if "T" in date_str:
            iso_date = date_str
        else:
            iso_date = f"{date_str}T00:00:00"
            
        # Overwrite previous entry on the same day (keeping the last/latest one)
        cleaned[day_key] = {
            "date": iso_date,
            "invested": h.get("invested", 0),
            "value": h.get("value", 0)
        }
        
    # Sort by date and return as list
    sorted_history = sorted(cleaned.values(), key=lambda x: x["date"])
    return sorted_history


class PortfolioHandler(BaseHTTPRequestHandler):
    """HTTP Request Handler for Portfolio API."""
    
    def parse_request(self):
        """Refuse every method from other websites (see local_origin.py)."""
        if not super().parse_request():
            return False
        if is_foreign_origin(self.headers.get("Origin")):
            self.send_error(403, "Requests from other websites are not allowed")
            return False
        return True

    def _set_headers(self, status=200, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        origin = self.headers.get("Origin")
        if origin:  # already checked in parse_request
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Portfolio-Action")
        self.end_headers()
    
    def _send_json(self, data, status=200):
        self._set_headers(status)
        self.wfile.write(json.dumps(data).encode("utf-8"))
    
    def do_OPTIONS(self):
        self._set_headers()
    
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        
        if path == "/api/holdings":
            db = load_db()
            self._send_json({"holdings": db["holdings"]})
            
        elif path == "/api/watchlist":
            db = load_db()
            self._send_json({"watchlist": db.get("watchlist", [])})
        
        elif path == "/api/fundamentals":
            try:
                db_path = os.path.join(os.path.dirname(__file__), "db", "fundamentals.json")
                with open(db_path, "r", encoding="utf-8") as f:
                    fundamentals = json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                fundamentals = {}
                
            # Augment/Override with Quarterly Data if available (saves tokens!)
            quarterly_dir = os.path.join(os.path.dirname(__file__), "db", "quarterly")
            if os.path.exists(quarterly_dir):
                for fname in os.listdir(quarterly_dir):
                    if fname.endswith(".json"):
                        sym = fname[:-5].upper()
                        try:
                            with open(os.path.join(quarterly_dir, fname), "r", encoding="utf-8") as f:
                                q_data = json.load(f)
                                if q_data and "quarters" in q_data and len(q_data["quarters"]) > 0:
                                    # Get the latest quarter
                                    latest_q = q_data["quarters"][-1]
                                    computed = latest_q.get("computed", {})
                                    
                                    if sym not in fundamentals:
                                        fundamentals[sym] = {}

                                    entry = fundamentals[sym]
                                    q_date = (latest_q.get("parsed_at") or "")[:10]
                                    cap_date = (entry.get("capturedAt") or "")[:10]
                                    q_is_newer = bool(q_date) and q_date > cap_date

                                    if computed.get("eps_ttm") is not None and (entry.get("eps") is None or q_is_newer):
                                        entry["eps"] = computed["eps_ttm"]
                                    if computed.get("bvps") is not None and (entry.get("bookValue") is None or q_is_newer):
                                        entry["bookValue"] = computed["bvps"]

                                    # Re-derive P/E and P/B from ratioPrice when available so they stay
                                    # consistent with updated EPS / book value; only backfill from the
                                    # quarterly snapshot when missing, and tag backfilled ratios clearly.
                                    price = entry.get("ratioPrice")
                                    if isinstance(price, (int, float)) and price > 0:
                                        eps = entry.get("eps")
                                        if isinstance(eps, (int, float)):
                                            entry["peRatio"] = round(price / eps, 2) if eps != 0 else None
                                        bv = entry.get("bookValue")
                                        if isinstance(bv, (int, float)) and bv > 0:
                                            entry["pbRatio"] = round(price / bv, 2)

                                    if computed.get("pe_ratio") is not None and entry.get("peRatio") is None:
                                        entry["peRatio"] = computed["pe_ratio"]
                                        entry["peRatioIsBackfilled"] = True
                                        entry["peRatioBackfillSource"] = latest_q.get("quarter_label") or q_date or "quarterly"
                                    if computed.get("pb_ratio") is not None and entry.get("pbRatio") is None:
                                        entry["pbRatio"] = computed["pb_ratio"]
                                        entry["pbRatioIsBackfilled"] = True
                                        entry["pbRatioBackfillSource"] = latest_q.get("quarter_label") or q_date or "quarterly"
                                    if latest_q.get("quarter_label"):
                                        entry["quarterlyLabel"] = latest_q.get("quarter_label")
                                        
                                    # Add derived metrics
                                    for key in ["graham_number", "earnings_yield", "peg_ratio", "debt_to_equity", "net_interest_margin", "dupont_net_margin", "dupont_asset_turnover", "dupont_equity_multiplier", "dupont_roe", "operating_profit_margin", "revenue_per_share", "qoq_profit_momentum", "loan_to_asset", "efficiency_ratio", "interest_coverage", "fixed_asset_turnover", "investment_yield", "combined_ratio"]:
                                        if key in computed and computed[key] is not None:
                                            entry[key] = computed[key]

                                    eps_val = entry.get("eps")
                                    bv_val = entry.get("bookValue")
                                    if isinstance(eps_val, (int, float)) and isinstance(bv_val, (int, float)) and eps_val > 0 and bv_val > 0:
                                        entry["graham_number"] = round((22.5 * eps_val * bv_val) ** 0.5, 2)
                        except Exception as e:
                            print(f"Error reading quarterly data for {sym}: {e}")
                            
            self._send_json({"fundamentals": fundamentals})
            
        elif path == "/api/macro-research":
            try:
                # If 'force=true' is passed, run the script, else just serve the JSON
                force_refresh = query.get("force", ["false"])[0] == "true"
                db_path = os.path.join(os.path.dirname(__file__), "db", "macro_research.json")
                
                if force_refresh or not os.path.exists(db_path):
                    script_path = os.path.join(os.path.dirname(__file__), "tools", "fetch_relevant_research.py")
                    subprocess.run([sys.executable, script_path], check=True)
                    
                with open(db_path, "r", encoding="utf-8") as f:
                    research_data = json.load(f)
            except Exception as e:
                research_data = {"error": str(e)}
            self._send_json({"research": research_data})
            
        elif path == "/api/portfolio-optimization":
            try:
                script_path = os.path.join(os.path.dirname(__file__), "tools", "optimize_portfolio.py")
                # Always run it to get the freshest data
                subprocess.run([sys.executable, script_path], check=True)
                
                db_path = os.path.join(os.path.dirname(__file__), "db", "portfolio_optimization.json")
                with open(db_path, "r", encoding="utf-8") as f:
                    opt_data = json.load(f)
            except Exception as e:
                opt_data = {"error": str(e)}
            self._send_json({"optimization": opt_data})
        
        elif path == "/api/portfolio-health":
            try:
                script_path = os.path.join(os.path.dirname(__file__), "tools", "portfolio_health.py")
                # Run the script to generate fresh health data
                subprocess.run([sys.executable, script_path], check=True)
                
                db_path = os.path.join(os.path.dirname(__file__), "db", "portfolio_health.json")
                with open(db_path, "r", encoding="utf-8") as f:
                    health_data = json.load(f)
            except Exception as e:
                health_data = {"error": str(e)}
            self._send_json({"health": health_data})

        elif path == "/api/eps-insights":
            try:
                script_path = os.path.join(os.path.dirname(__file__), "tools", "eps_insights.py")
                subprocess.run([sys.executable, script_path], check=True)

                db_path = os.path.join(os.path.dirname(__file__), "db", "eps_insights.json")
                with open(db_path, "r", encoding="utf-8") as f:
                    eps_data = json.load(f)
            except Exception as e:
                eps_data = {"error": str(e)}
            self._send_json({"insights": eps_data})

        elif path == "/api/sip":
            # Computed on request from portfolio.json and the cached NAV; nothing is written.
            try:
                tools_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools")
                if tools_dir not in sys.path:
                    sys.path.insert(0, tools_dir)
                import sip_summary
                sip_data = sip_summary.load_summary(DB_PATH)
            except Exception as e:
                sip_data = {"error": str(e)}
            self._send_json({"sip": sip_data})

        elif path == "/api/realized":
            # Profit or loss on shares already sold. Computed on request; nothing is written.
            try:
                tools_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools")
                if tools_dir not in sys.path:
                    sys.path.insert(0, tools_dir)
                import realized_gains
                realized_data = realized_gains.load_summary(DB_PATH)
            except Exception as e:
                realized_data = {"error": str(e)}
            self._send_json({"realized": realized_data})

        elif path == "/api/transactions":
            db = load_db()
            period = query.get("period", ["all"])[0]
            transactions = get_transactions_by_period(db, period)
            self._send_json({"transactions": transactions})
        
        elif path == "/api/value-history":
            db = load_db()
            period = query.get("period", ["all"])[0]
            history = get_value_history_by_period(db, period)
            self._send_json({"history": history, "period": period})
        
        elif path == "/api/value-history/stats":
            # Get statistics for a period (min, max, avg, change)
            db = load_db()
            period = query.get("period", ["all"])[0]
            history = get_value_history_by_period(db, period)
            
            if history:
                values = [h["value"] for h in history if h.get("value", 0) > 0]
                if values:
                    first_value = values[0]
                    last_value = values[-1]
                    change = last_value - first_value
                    change_percent = (change / first_value * 100) if first_value > 0 else 0
                    
                    self._send_json({
                        "min": min(values),
                        "max": max(values),
                        "avg": sum(values) / len(values),
                        "first": first_value,
                        "last": last_value,
                        "change": change,
                        "changePercent": round(change_percent, 2),
                        "dataPoints": len(values)
                    })
                else:
                    self._send_json({"error": "No data available"}, 404)
            else:
                self._send_json({"error": "No data available"}, 404)
        
        elif path == "/api/value-history/cleanup":
            # Clean up value history (remove zeros, duplicates)
            with _db_write_lock:
                db = load_db()
                original_count = len(db.get("valueHistory", []))
                cleaned = cleanup_value_history(db)
                db["valueHistory"] = cleaned
                save_db(db)
            self._send_json({
                "success": True,
                "originalCount": original_count,
                "cleanedCount": len(cleaned),
                "removed": original_count - len(cleaned)
            })
        
        elif path == "/api/summary":
            db = load_db()
            total_invested = calculate_total_invested(db["holdings"])
            history = db.get("valueHistory", [])
            current_value = history[-1]["value"] if history else total_invested
            
            self._send_json({
                "totalInvested": round(total_invested, 2),
                "currentValue": round(current_value, 2),
                "totalHoldings": len(db["holdings"]),
                "gainLoss": round(current_value - total_invested, 2),
                "gainLossPercent": round((current_value - total_invested) / total_invested * 100, 2) if total_invested > 0 else 0
            })

        elif path == "/api/fundamentals/archive/status":
            # Report archive freshness so the UI can show "last collected" and
            # whether a collection is currently running.
            last = _archive_last_run()
            meta = {}
            try:
                with open(ARCHIVE_META_PATH, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            self._send_json({
                "last_run": last.isoformat() if last else None,
                "days_since": (datetime.now() - last).days if last else None,
                "running": _archive_running.locked(),
                "last_stats": meta.get("last_stats"),
            })

        elif path == "/api/visit-checkpoint":
            db = load_db()
            self._send_json({"checkpoint": db.get("visitCheckpoint")})

        elif path == "/api/theses":
            db = load_db()
            theses = db.get("theses", {})
            sym = (query.get("symbol", [""])[0] or "").strip().upper()
            if sym:
                self._send_json({"thesis": theses.get(sym)})
            else:
                self._send_json({"theses": theses})

        else:
            self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        if urlparse(self.path).path == "/api/sip/read-file":
            # Saves nothing and may wait on the NAV site, so it must not hold the write lock.
            self._read_sip_file()
            return
        with _db_write_lock:
            self._handle_post()

    def _read_sip_file(self):
        """What a SIP statement or a Meroshare history would add to the SIP records."""
        origin = self.headers.get("Origin")
        if origin and not _is_local_origin(origin):
            self._send_json({"error": "Not allowed"}, 403)
            return
        _, sip_summary, sip_files = _sip_modules()
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
            transactions = load_db().get("transactions", [])
            self._send_json(sip_files.read_file(
                data.get("text"), data.get("symbol"), lambda s: sip_summary._rows_for(s, transactions)))
        except sip_files.FileError as e:
            self._send_json({"error": "This file could not be used.", "code": e.code}, 400)
        except (ValueError, AttributeError):
            self._send_json({"error": "This file could not be used.", "code": "unknown"}, 400)

    def _handle_post(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8")
        
        try:
            data = json.loads(body) if body else {}
        except json.JSONDecodeError:
            self._send_json({"error": "Invalid JSON"}, 400)
            return
        
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/app/shutdown":
            # Stop every Portfolio Nepse service. Only the dashboard on this
            # machine may ask: other websites the user visits could otherwise
            # POST here. Browsers always send Origin on cross-site POSTs, and
            # the custom header forces a CORS preflight.
            origin = self.headers.get("Origin")
            if (origin and not _is_local_origin(origin)) or \
                    self.headers.get("X-Portfolio-Action") != "shutdown":
                self._send_json({"success": False, "error": "Not allowed"}, 403)
                return
            if os.name != "nt" or not os.path.exists(STOP_SCRIPT):
                self._send_json({"success": False,
                                 "error": "Stopping from the dashboard is only set up on Windows."}, 501)
                return
            self._send_json({"success": True})
            self.wfile.flush()
            threading.Thread(target=_stop_all_services, daemon=False).start()
            return

        if path == "/api/fundamentals/archive":
            # Manually trigger a full-market fundamentals archive collection.
            # Runs in the background so the request returns immediately; the
            # collection takes several minutes for ~250 companies.
            if _archive_running.locked():
                self._send_json({"success": False,
                                 "status": "running",
                                 "message": "A collection is already in progress."}, 202)
                return
            threading.Thread(target=_run_archive_collector, daemon=True).start()
            self._send_json({"success": True, "status": "started",
                             "message": "Full-market fundamentals collection started in the background."})
            return

        if path == "/api/fundamentals/refresh":
            # Re-scrape fundamentals for the given symbols (or holdings +
            # watchlist when none given) via the direct NepseAlpha scraper
            # (tools/scrape_fundamentals_direct.py — no API key needed).
            symbols = [s.upper() for s in (data.get("symbols") or []) if s]
            script = os.path.join(os.path.dirname(__file__), "tools",
                                  "scrape_fundamentals_direct.py")
            cmd = [sys.executable, script] + symbols
            try:
                res = subprocess.run(cmd, capture_output=True, text=True,
                                     timeout=300,
                                     cwd=os.path.dirname(__file__))
                stdout = res.stdout or ""
                # The scraper prints "Failed symbols: A, B" when some fail
                # (returncode 2). Partial success should still refresh the UI.
                failed = []
                m = re.search(r"Failed symbols:\s*(.+)", stdout)
                if m:
                    failed = [s.strip() for s in m.group(1).split(",") if s.strip()]
                ok = res.returncode == 0
                partial = res.returncode == 2 and (not symbols or len(failed) < len(symbols))
                self._send_json({
                    "success": ok,
                    "partial": partial,
                    "failed_symbols": failed,
                    "returncode": res.returncode,
                    "output": stdout[-2000:],
                    "error": (res.stderr or "")[-500:] if not (ok or partial) else "",
                }, 200 if (ok or partial) else 502)
            except subprocess.TimeoutExpired:
                self._send_json({"success": False,
                                 "error": "Refresh timed out after 300s"}, 504)
            except Exception as e:
                self._send_json({"success": False, "error": str(e)}, 500)
            return

        if path == "/api/holdings/add":
            # Add new stock or update existing
            db = load_db()
            symbol = data.get("symbol", "").upper()
            company = data.get("company", "")
            quantity = data.get("quantity", 0)
            avg_cost = data.get("avgCost", 0)
            
            if not symbol or quantity <= 0 or avg_cost <= 0:
                self._send_json({"error": "Invalid data. Required: symbol, quantity > 0, avgCost > 0"}, 400)
                return
            
            # Check if stock already exists
            existing = next((h for h in db["holdings"] if h["symbol"] == symbol), None)
            
            if existing:
                # Update existing holding (weighted average cost)
                old_total = existing["quantity"] * existing["avgCost"]
                new_total = quantity * avg_cost
                new_quantity = existing["quantity"] + quantity
                new_avg_cost = (old_total + new_total) / new_quantity
                
                existing["quantity"] = new_quantity
                existing["avgCost"] = round(new_avg_cost, 2)
                if company:
                    existing["company"] = company
                
                action = "updated"
            else:
                # Add new holding
                db["holdings"].append({
                    "symbol": symbol,
                    "company": company or symbol,
                    "quantity": quantity,
                    "avgCost": round(avg_cost, 2),
                    "dateAdded": datetime.now().strftime("%Y-%m-%d")
                })
                action = "added"
            
            # Log transaction
            db.setdefault("transactions", []).append({
                "type": "BUY",
                "symbol": symbol,
                "quantity": quantity,
                "price": avg_cost,
                "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            })
            
            save_db(db)
            self._send_json({"success": True, "action": action, "holdings": db["holdings"]})

        elif path == "/api/holdings/import-csv":
            # Bulk-import holdings from a Meroshare CSV export.
            # mode: "replace" (default) treats the CSV as the full portfolio
            # snapshot; "merge" keeps existing holdings the CSV doesn't mention.
            csv_text = data.get("csv", "")
            mode = (data.get("mode") or "replace").lower()

            if not csv_text.strip():
                self._send_json({"error": "No CSV content provided."}, 400)
                return

            try:
                parsed_holdings, skipped = parse_holdings_csv(csv_text)
            except ValueError as e:
                self._send_json({"error": str(e)}, 400)
                return
            except Exception as e:
                self._send_json({"error": f"Failed to parse CSV: {e}"}, 400)
                return

            if not parsed_holdings:
                self._send_json({
                    "error": "No valid holdings found in the CSV. Make sure you "
                             "uploaded the WACC Report or My Purchase Source export."
                }, 400)
                return

            db = load_db()
            if data.get("revision") and data["revision"] != _holdings_revision(db):
                self._send_json({"error": "Portfolio changed since preview."}, 409)
                return
            prev_holdings = list(db.get("holdings", []))
            prev_by_sym = {h["symbol"]: h for h in prev_holdings if h.get("symbol")}

            if mode == "merge":
                by_symbol = dict(prev_by_sym)
                for h in parsed_holdings:
                    by_symbol[h["symbol"]] = h  # imported snapshot wins
                db["holdings"] = list(by_symbol.values())
            else:  # replace
                db["holdings"] = parsed_holdings

            new_by_sym = {h["symbol"]: h for h in db["holdings"] if h.get("symbol")}
            added = []
            removed = []
            updated = []
            unchanged_count = 0

            for sym, nh in new_by_sym.items():
                ph = prev_by_sym.get(sym)
                if not ph:
                    added.append({
                        "symbol": sym,
                        "quantity": nh.get("quantity", 0),
                        "avgCost": nh.get("avgCost", 0),
                    })
                else:
                    qty_delta = nh.get("quantity", 0) - ph.get("quantity", 0)
                    old_cost = round(float(ph.get("avgCost", 0) or 0), 2)
                    new_cost = round(float(nh.get("avgCost", 0) or 0), 2)
                    if qty_delta != 0 or old_cost != new_cost:
                        updated.append({
                            "symbol": sym,
                            "qtyDelta": qty_delta,
                            "newQty": nh.get("quantity", 0),
                            "oldAvgCost": old_cost,
                            "newAvgCost": new_cost,
                        })
                    else:
                        unchanged_count += 1

            for sym, ph in prev_by_sym.items():
                if sym not in new_by_sym:
                    removed.append({
                        "symbol": sym,
                        "quantity": ph.get("quantity", 0),
                    })

            save_db(db)
            self._send_json({
                "success": True,
                "imported": len(parsed_holdings),
                "skipped": len(skipped),
                "skippedSymbols": skipped,
                "mode": mode,
                "holdings": db["holdings"],
                "diff": {
                    "hadPrevious": len(prev_by_sym) > 0,
                    "added": added,
                    "removed": removed,
                    "updated": updated,
                    "unchangedCount": unchanged_count,
                },
            })

        elif path == "/api/sip/entries":
            # Instalments and dividend units of an open-ended fund, typed in on the SIP page.
            origin = self.headers.get("Origin")
            if origin and not _is_local_origin(origin):
                self._send_json({"error": "Not allowed"}, 403)
                return
            sip_entry, sip_summary, _ = _sip_modules()
            symbol = str(data.get("symbol") or "").upper()
            if symbol not in sip_summary.OPEN_ENDED_FUNDS:
                self._send_json({"error": "This fund is not supported yet."}, 400)
                return
            db = load_db()
            try:
                ids = sip_entry.add_entries(
                    db, symbol, sip_summary.OPEN_ENDED_FUNDS[symbol], data.get("entries"),
                    data.get("countUnits"), data.get("shownUnits"), whole=data.get("whole") is True,
                )
            except sip_entry.HoldingChanged as e:
                self._send_json({"error": str(e)}, 409)
                return
            except sip_entry.EntryError as e:
                self._send_json({"error": str(e)}, 400)
                return
            save_db(db)
            self._send_json({"success": True, "ids": ids})

        elif path == "/api/holdings/reconcile-csv":
            # Read-only preview using the same parser as import. This endpoint never saves.
            csv_text = data.get("csv", "")
            try:
                mode = str(data.get("mode") or "replace").lower()
                result = preview_holdings_csv(csv_text, mode)
            except ValueError as e:
                self._send_json({"error": str(e)}, 400)
                return
            self._send_json(result)

        elif path == "/api/holdings/reconciliation-explanation":
            db = load_db()
            try:
                explanation = save_reconciliation_explanation(
                    db, data.get("symbol"), data.get("quantity"),
                    data.get("evidenceFingerprint"), data.get("text"),
                )
            except ValueError as e:
                self._send_json({"error": str(e)}, 400)
                return
            save_db(db)
            self._send_json({"success": True, "explanation": explanation})

        elif path == "/api/watchlist/add":
            db = load_db()
            symbol = data.get("symbol", "").upper()
            company = data.get("company", symbol)
            
            if not symbol:
                self._send_json({"error": "Symbol is required"}, 400)
                return
                
            watchlist = db.setdefault("watchlist", [])
            existing = next((h for h in watchlist if h["symbol"] == symbol), None)
            
            if existing:
                self._send_json({"success": True, "action": "exists", "watchlist": watchlist})
                return
                
            watchlist.append({
                "symbol": symbol,
                "company": company,
                "dateAdded": datetime.now().strftime("%Y-%m-%d")
            })
            
            save_db(db)
            self._send_json({"success": True, "action": "added", "watchlist": watchlist})
        
        elif path == "/api/holdings/sell":
            # Sell stock (reduce quantity or remove)
            db = load_db()
            symbol = data.get("symbol", "").upper()
            quantity = data.get("quantity", 0)
            sell_price = data.get("sellPrice", 0)
            net_received = data.get("netReceived")

            if not symbol or quantity <= 0:
                self._send_json({"error": "Invalid data. Required: symbol, quantity > 0"}, 400)
                return
            
            existing = next((h for h in db["holdings"] if h["symbol"] == symbol), None)
            
            if not existing:
                self._send_json({"error": f"Stock {symbol} not found in portfolio"}, 404)
                return
            
            if quantity > existing["quantity"]:
                self._send_json({"error": f"Cannot sell {quantity} units. You only have {existing['quantity']}"}, 400)
                return
            
            # Average cost before the sale; stored on the SELL row so the profit can be
            # worked out after the holding is gone (tools/realized_gains.py).
            cost_per_share = existing.get("avgCost")

            # Update or remove holding
            existing["quantity"] -= quantity
            
            if existing["quantity"] <= 1e-9:
                db["holdings"] = [h for h in db["holdings"] if h["symbol"] != symbol]
                action = "removed"
            else:
                action = "reduced"
            
            # Log transaction
            sell_row = {
                "type": "SELL",
                "symbol": symbol,
                "quantity": quantity,
                "price": sell_price or 0,
                "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }
            if cost_per_share is not None:
                sell_row["costPerShare"] = cost_per_share
            if net_received and float(net_received) > 0:
                sell_row["netReceived"] = round(float(net_received), 2)
            db.setdefault("transactions", []).append(sell_row)
            
            save_db(db)
            self._send_json({"success": True, "action": action, "holdings": db["holdings"]})

        elif path == "/api/holdings/exercise-right":
            # Exercise/allot right shares: updates holding WACC and logs a RIGHT transaction.
            db = load_db()
            symbol = (data.get("symbol") or "").strip().upper()
            company = (data.get("company") or "").strip()
            issue_id = (data.get("issueId") or "").strip()
            tx_date = (data.get("date") or "").strip()[:10] or datetime.now().strftime("%Y-%m-%d")

            try:
                quantity = float(data.get("quantity") or 0)
                raw_price = data.get("issuePrice")
                issue_price = 100.0 if raw_price in (None, "") else float(raw_price)
            except (TypeError, ValueError):
                self._send_json({"error": "Invalid numeric values for quantity or issuePrice"}, 400)
                return

            if not symbol or quantity <= 0 or issue_price <= 0:
                self._send_json(
                    {"error": "Invalid data. Required: symbol, quantity > 0, issuePrice > 0"},
                    400,
                )
                return

            transactions = db.setdefault("transactions", [])
            if issue_id and any(
                (t.get("type") or "").upper() == "RIGHT" and t.get("issueId") == issue_id
                for t in transactions
            ):
                self._send_json({"error": "Right share issue already logged"}, 409)
                return

            existing = next((h for h in db.get("holdings", []) if h.get("symbol", "").upper() == symbol), None)
            if existing:
                old_qty = float(existing.get("quantity", 0))
                old_avg = float(existing.get("avgCost", 0))
                new_qty = old_qty + quantity
                new_avg = round((old_qty * old_avg + quantity * issue_price) / new_qty, 2)
                existing["quantity"] = int(new_qty) if new_qty.is_integer() else round(new_qty, 4)
                existing["avgCost"] = new_avg
                if company:
                    existing["company"] = company
            else:
                new_qty = quantity
                new_avg = round(issue_price, 2)
                existing = {
                    "symbol": symbol,
                    "company": company or symbol,
                    "quantity": int(new_qty) if new_qty.is_integer() else round(new_qty, 4),
                    "avgCost": new_avg,
                    "dateAdded": tx_date,
                }
                db.setdefault("holdings", []).append(existing)

            txn_qty = int(quantity) if quantity.is_integer() else round(quantity, 4)
            txn = {
                "type": "RIGHT",
                "symbol": symbol,
                "quantity": txn_qty,
                "price": round(issue_price, 2),
                "date": tx_date,
                "issueId": issue_id,
            }
            transactions.append(txn)

            save_db(db)
            self._send_json({
                "success": True,
                "action": "exercised",
                "holding": existing,
                "holdings": db["holdings"],
                "transaction": txn,
            })

        elif path == "/api/value-history/record":
            # Record current portfolio value (for tracking over time)
            global last_known_value
            db = load_db()
            total_invested = calculate_total_invested(db["holdings"])
            current_value = data.get("currentValue", total_invested)
            
            # Store with full ISO timestamp for granular tracking
            timestamp = datetime.now().isoformat()
            
            # Only record if value is different from last recorded (avoid duplicates)
            history = db.get("valueHistory", [])
            should_record = True
            
            if history:
                last_entry = history[-1]
                # Skip if same value recorded in last 5 minutes
                try:
                    if "T" in last_entry.get("date", ""):
                        last_time = datetime.fromisoformat(last_entry["date"].replace("Z", ""))
                        time_diff = (datetime.now() - last_time).total_seconds()
                        if time_diff < 300 and abs(last_entry.get("value", 0) - current_value) < 1:
                            should_record = False
                except:
                    pass
            
            if should_record and current_value > 0:
                history = db.setdefault("valueHistory", [])
                today_str = datetime.now().strftime("%Y-%m-%d")
                
                updated = False
                if history:
                    last_entry = history[-1]
                    if last_entry.get("date", "").startswith(today_str):
                        last_entry["invested"] = round(total_invested, 2)
                        last_entry["value"] = round(current_value, 2)
                        last_entry["date"] = timestamp
                        updated = True
                        
                if not updated:
                    history.append({
                        "date": timestamp,
                        "invested": round(total_invested, 2),
                        "value": round(current_value, 2)
                    })
                
                # Keep only last 365 days of history (but allow many entries per day)
                cutoff = datetime.now() - timedelta(days=365)
                filtered_history = []
                for h in db["valueHistory"]:
                    try:
                        if "T" in h.get("date", ""):
                            dt = datetime.fromisoformat(h["date"].replace("Z", ""))
                        else:
                            dt = datetime.strptime(h["date"], "%Y-%m-%d")
                        if dt >= cutoff:
                            filtered_history.append(h)
                    except:
                        filtered_history.append(h)
                
                db["valueHistory"] = filtered_history
                last_known_value = current_value
                save_db(db)
            
            self._send_json({"success": True, "recorded": should_record, "history": db.get("valueHistory", [])[-10:]})
        
        elif path == "/api/visit-checkpoint":
            if not isinstance(data, dict):
                self._send_json({"error": "Invalid checkpoint payload"}, 400)
                return
            db = load_db()
            checkpoint = {
                "timestamp": data.get("timestamp") or datetime.now().isoformat(),
                "totalValue": float(data.get("totalValue") or 0),
                "totalInvested": float(data.get("totalInvested") or 0),
                "holdingsCount": int(data.get("holdingsCount") or 0),
                "holdings": data.get("holdings") if isinstance(data.get("holdings"), dict) else {},
                "seenEventIds": data.get("seenEventIds") if isinstance(data.get("seenEventIds"), list) else [],
            }
            db["visitCheckpoint"] = checkpoint
            save_db(db)
            self._send_json({"success": True, "checkpoint": checkpoint})

        elif path == "/api/theses":
            if not isinstance(data, dict):
                self._send_json({"error": "Invalid thesis payload"}, 400)
                return
            symbol = (data.get("symbol") or "").strip().upper()
            if not symbol:
                self._send_json({"error": "Symbol is required"}, 400)
                return
            db = load_db()
            theses = db.setdefault("theses", {})
            existing = theses.get(symbol) or {}
            metric = data.get("filingMetric", existing.get("filingMetric", "netProfit"))
            baseline = data.get("filingBaseline", existing.get("filingBaseline"))
            question = data.get("measurableQuestion", existing.get("measurableQuestion", ""))
            if not isinstance(question, str) or metric not in ("netProfit", "eps", "revenue"):
                self._send_json({"error": "Invalid thesis question or metric."}, 400)
                return
            if baseline is not None and not isinstance(baseline, dict):
                self._send_json({"error": "Invalid filing baseline."}, 400)
                return
            snap_in = data.get("snapshot") if isinstance(data.get("snapshot"), dict) else None
            snapshot = snap_in if snap_in is not None else (existing.get("snapshot") if isinstance(existing, dict) else None)
            entry = {
                "symbol": symbol,
                "whyBought": (data.get("whyBought") or "").strip(),
                "keyRisks": (data.get("keyRisks") or "").strip(),
                "exitRule": (data.get("exitRule") or "").strip(),
                "measurableQuestion": question.strip(),
                "filingBaseline": baseline,
                "filingMetric": metric,
                "reviewDate": (data.get("reviewDate") or "").strip(),
                "savedAt": data.get("savedAt") or datetime.now().isoformat(),
                "snapshot": snapshot,
            }
            theses[symbol] = entry
            save_db(db)
            self._send_json({"success": True, "thesis": entry})

        else:
            self._send_json({"error": "Not found"}, 404)
    
    def do_DELETE(self):
        with _db_write_lock:
            self._handle_delete()

    def _handle_delete(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        
        if path == "/api/holdings":
            symbol = query.get("symbol", [""])[0].upper()
            
            if not symbol:
                self._send_json({"error": "Symbol required"}, 400)
                return
            
            db = load_db()
            original_count = len(db["holdings"])
            db["holdings"] = [h for h in db["holdings"] if h["symbol"] != symbol]
            
            if len(db["holdings"]) == original_count:
                self._send_json({"error": f"Stock {symbol} not found"}, 404)
                return
            
            save_db(db)
            self._send_json({"success": True, "holdings": db["holdings"]})
        
        elif path == "/api/sip/entries":
            origin = self.headers.get("Origin")
            if origin and not _is_local_origin(origin):
                self._send_json({"error": "Not allowed"}, 403)
                return
            sip_entry = _sip_modules()[0]
            db = load_db()
            try:
                sip_entry.remove_entries(db, query.get("id", [""])[0].split(","))
            except sip_entry.EntryError as e:
                self._send_json({"error": str(e)}, 404)
                return
            save_db(db)
            self._send_json({"success": True})

        elif path == "/api/watchlist":
            symbol = query.get("symbol", [""])[0].upper()
            
            if not symbol:
                self._send_json({"error": "Symbol required"}, 400)
                return
            
            db = load_db()
            original_count = len(db.get("watchlist", []))
            db["watchlist"] = [h for h in db.get("watchlist", []) if h["symbol"] != symbol]
            
            if len(db["watchlist"]) == original_count:
                self._send_json({"error": f"Stock {symbol} not found in watchlist"}, 404)
                return
            
            save_db(db)
            self._send_json({"success": True, "watchlist": db["watchlist"]})

        elif path == "/api/theses":
            symbol = (query.get("symbol", [""])[0] or "").strip().upper()
            if not symbol:
                self._send_json({"error": "Symbol required"}, 400)
                return
            db = load_db()
            theses = db.get("theses", {})
            if symbol not in theses:
                self._send_json({"error": f"Thesis for {symbol} not found"}, 404)
                return
            del theses[symbol]
            save_db(db)
            self._send_json({"success": True})

        else:
            self._send_json({"error": "Not found"}, 404)
    
    def log_message(self, format, *args):
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {args[0]}")


def run_server(port=5001):
    """Start the HTTP server."""
    # Clean up value history on startup
    print("Cleaning up value history...")
    db = load_db()
    original_count = len(db.get("valueHistory", []))
    cleaned = cleanup_value_history(db)
    db["valueHistory"] = cleaned
    save_db(db)
    print(f"Cleaned up {original_count - len(cleaned)} invalid entries. {len(cleaned)} entries remaining.")

    # Start the quarterly fundamentals-archive scheduler in the background.
    # It self-throttles via db/fundamentals_archive/_meta.json, so it only
    # actually collects when a quarter (~85 days) has passed.
    threading.Thread(target=_archive_scheduler_loop, daemon=True).start()
    print("Quarterly fundamentals-archive scheduler started.")

    # Threaded: the dashboard fires several requests at once on first load and
    # some analysis endpoints take seconds when cold; one at a time, /api/holdings
    # queued behind them and the page timed out.
    server = ThreadingHTTPServer(("localhost", port), PortfolioHandler)
    server.daemon_threads = True
    print(f"""
+------------------------------------------------------------+
|           Portfolio Database Server Started                |
+------------------------------------------------------------+
|  Server running at: http://localhost:{port}                 |
+------------------------------------------------------------+
|  API Endpoints:                                            |
|  --------------------------------------------------------- |
|  GET  /api/holdings          - Get all holdings            |
|  GET  /api/transactions      - Get transaction history     |
|  GET  /api/realized         - Profit on shares sold       |
|       ?period=1d|1w|1m|3m|6m|1y|all                        |
|  GET  /api/value-history     - Get portfolio value over    |
|       time ?period=1d|1w|1m|3m|6m|1y|all                   |
|  GET  /api/value-history/stats - Get period statistics      |
|       ?period=1d|1w|1m|3m|6m|1y|all                        |
|  GET  /api/summary           - Get portfolio summary       |
|  --------------------------------------------------------- |
|  POST /api/holdings/add      - Add/update stock            |
|       Body: {{"symbol", "company", "quantity", "avgCost"}}   |
|  --------------------------------------------------------- |
|  POST /api/holdings/import-csv - Bulk import from Meroshare |
|       Body: {{"csv", "mode": "replace"|"merge"}}             |
|  --------------------------------------------------------- |
|  POST /api/sip/entries       - Add SIP entries             |
|  DELETE /api/sip/entries?id=A,B - Remove SIP entries        |
|  --------------------------------------------------------- |
|  POST /api/holdings/sell     - Sell stock                  |
|       Body: {{"symbol", "quantity", "sellPrice",           |
|              "netReceived" (optional, from the bill)}}     |
|  --------------------------------------------------------- |
|  POST /api/holdings/exercise-right - Log right allotment   |
|       Body: {{"symbol", "quantity", "issuePrice", "issueId"}}|
|  --------------------------------------------------------- |
|  POST /api/value-history/record - Record current value     |
|       Body: {{"currentValue"}}                               |
|  --------------------------------------------------------- |
|  DELETE /api/holdings?symbol=XXX - Remove stock completely |
+------------------------------------------------------------+
    
Press Ctrl+C to stop the server.
""")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
        server.shutdown()


if __name__ == "__main__":
    run_server()
