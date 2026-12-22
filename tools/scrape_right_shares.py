"""
Right Share Announcement Scraper (HamroShare)
=============================================
Fetches NEPSE right-share issues (ratio, issue price, book closure date,
opening/closing/listing dates, issue manager, announcement and eligibility
links) from HamroShare and merges them non-destructively into
db/right_shares.json.

Inputs:
    - Live Next.js RSC stream from
      https://hamroshare.com.np/investment/upcoming-ipos (with RSC: 1 header)
    - Existing db/right_shares.json (if present, merged non-destructively)

Outputs:
    - db/right_shares.json keyed by NEPSE symbol:
      { "<SYMBOL>": { "symbol": "...", "companyName": "...", "issues": [...] } }

How to run:
    python tools/scrape_right_shares.py               # fetch & merge all right shares
    python tools/scrape_right_shares.py NICA HPPL     # fetch & merge only listed symbols
"""

import argparse
import html
import json
import math
import os
import re
import sys

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RIGHT_SHARES_DB_PATH = os.path.join(ROOT, "db", "right_shares.json")

HAMROSHARE_IPOS_URL = "https://hamroshare.com.np/investment/upcoming-ipos"
HAMROSHARE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "RSC": "1",
}


def load_json(path: str, default):
    """Load JSON from disk, returning `default` when absent or unreadable."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception as e:
        print(f"[scrape_right_shares] Error reading {path}: {e}")
        return default


def strip_html(value) -> str:
    """Strip HTML tags and unescape entities from scraped strings."""
    if value is None:
        return ""
    cleaned = re.sub(r"<[^>]+>", "", str(value))
    return html.unescape(cleaned).strip()


def _safe_float(value, default: float = 0.0) -> float:
    """Convert value to finite float, returning `default` on failure."""
    try:
        num = float(str(value).replace(",", "").strip())
        return num if math.isfinite(num) else default
    except (ValueError, TypeError):
        return default


def parse_right_ratio(raw: str) -> float:
    """Parse a right-share ratio string into shares-per-held-share float.

    Supported formats:
      - 'A:B' (e.g. '1:0.50' -> 0.5, '100:10' -> 0.1, '1: 1' -> 1.0, '2: 1' -> 0.5)
      - '50%' -> 0.5
      - '0.5' -> 0.5
    Returns 0.0 on invalid, negative, zero-denominator, or non-finite input.
    """
    if raw is None or not isinstance(raw, (str, int, float)):
        return 0.0
    text = str(raw).strip()
    if not text:
        return 0.0

    if ":" in text:
        parts = text.split(":")
        if len(parts) != 2:
            return 0.0
        try:
            held = float(parts[0].strip())
            entitled = float(parts[1].strip())
        except ValueError:
            return 0.0
        if not (math.isfinite(held) and math.isfinite(entitled)) or held <= 0 or entitled < 0:
            return 0.0
        return round(entitled / held, 8)

    if text.endswith("%"):
        try:
            pct = float(text[:-1].strip())
        except ValueError:
            return 0.0
        if not math.isfinite(pct) or pct < 0:
            return 0.0
        return round(pct / 100.0, 8)

    try:
        val = float(text)
    except ValueError:
        return 0.0
    if not math.isfinite(val) or val < 0:
        return 0.0
    return round(val, 8)


def _extract_bracket_balanced_array(text: str, array_start: int) -> str | None:
    """Extract a JSON array slice starting at `array_start` ('['), respecting strings."""
    if array_start < 0 or array_start >= len(text) or text[array_start] != "[":
        return None
    depth = 0
    in_str = False
    escaped = False
    for idx in range(array_start, len(text)):
        ch = text[idx]
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_str:
            escaped = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if not in_str:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    return text[array_start : idx + 1]
    return None


def extract_tab_issues(text: str, target_label: str | None = None) -> list[tuple[str, list[dict]]]:
    """Parse `{label, issues: [...]}` tab blocks from HamroShare RSC payload.

    If `target_label` is provided, only returns tabs matching that label.
    """
    results: list[tuple[str, list[dict]]] = []
    for m in re.finditer(r'"label"\s*:\s*"([^"]+)"', text):
        label = m.group(1)
        if target_label is not None and label != target_label:
            continue
        # Look ahead within the same tab object header for `"issues":[`
        window_end = min(len(text), m.end() + 200)
        iss_pos = text.find('"issues":[', m.end(), window_end)
        if iss_pos == -1:
            # Allow optional whitespace between key and array
            sub = re.search(r'"issues"\s*:\s*\[', text[m.end() : window_end])
            if not sub:
                continue
            arr_start = m.end() + sub.end() - 1
        else:
            arr_start = iss_pos + len('"issues":')

        arr_json = _extract_bracket_balanced_array(text, arr_start)
        if not arr_json:
            continue
        try:
            issues = json.loads(arr_json)
        except json.JSONDecodeError:
            continue
        if isinstance(issues, list):
            results.append((label, issues))
    return results


def normalize_hamroshare_right_issue(iss: dict) -> dict | None:
    """Convert a raw HamroShare Right Share tab object into standardized schema."""
    comp = iss.get("company") if isinstance(iss.get("company"), dict) else {}
    symbol = strip_html(comp.get("symbol")).upper()
    if not symbol:
        return None

    company_name = strip_html(comp.get("companyname")) or symbol
    ratio_raw = (iss.get("ratio_value") or "").strip()
    ratio = parse_right_ratio(ratio_raw)

    raw_price = iss.get("issue_price")
    issue_price = _safe_float(raw_price, 100.0) if raw_price not in (None, "") else 100.0
    if issue_price <= 0:
        issue_price = 100.0

    total_units = _safe_float(iss.get("total_units"), 0.0)
    book_closure = (iss.get("final_date") or "").strip()
    opening_date = (iss.get("opening_date") or "").strip()
    closing_date = (iss.get("closing_date") or "").strip()
    listing_date = (iss.get("listing_date") or "").strip()
    issue_manager = (iss.get("issue_manager") or "").strip()
    announcement_link = (iss.get("announcement_link") or "").strip()
    eligibility_link = (iss.get("right_eligibility_link") or "").strip()

    ratio_id = ratio_raw.replace(" ", "") or "na"
    date_id = book_closure or opening_date or "tba"
    issue_id = f"{symbol}_{date_id}_{ratio_id}"

    return {
        "issueId": issue_id,
        "symbol": symbol,
        "companyName": company_name,
        "ratioRaw": ratio_raw,
        "ratio": ratio,
        "issuePrice": issue_price,
        "totalUnits": total_units,
        "bookClosureDateAD": book_closure,
        "openingDateAD": opening_date,
        "closingDateAD": closing_date,
        "listingDateAD": listing_date,
        "issueManager": issue_manager,
        "announcementLink": announcement_link,
        "rightEligibilityLink": eligibility_link,
        "source": "hamroshare",
    }


def fetch_right_shares(client: httpx.Client) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """Fetch Right Share issues from HamroShare upcoming-ipos RSC endpoint."""
    resp = client.get(HAMROSHARE_IPOS_URL, headers=HAMROSHARE_HEADERS, timeout=20, follow_redirects=True)
    resp.raise_for_status()

    tabs = extract_tab_issues(resp.text, target_label="Right Share")
    if not tabs:
        raise RuntimeError("Right Share tab not found in HamroShare response.")

    by_symbol: dict[str, list[dict]] = {}
    company_names: dict[str, str] = {}
    for _label, raw_issues in tabs:
        for iss in raw_issues:
            parsed = normalize_hamroshare_right_issue(iss)
            if not parsed:
                continue
            sym = parsed["symbol"]
            if parsed["companyName"] and sym not in company_names:
                company_names[sym] = parsed["companyName"]
            by_symbol.setdefault(sym, []).append(parsed)

    return by_symbol, company_names


def _find_matching_issue(existing_issues: list[dict], new_issue: dict) -> dict | None:
    """Match an existing issue by (bookClosureDateAD, ratioRaw), (openingDateAD, ratioRaw), or issueId."""
    new_bc = (new_issue.get("bookClosureDateAD") or "").strip()
    new_open = (new_issue.get("openingDateAD") or "").strip()
    new_ratio = (new_issue.get("ratioRaw") or "").strip()
    new_id = new_issue.get("issueId")

    for ex in existing_issues:
        ex_bc = (ex.get("bookClosureDateAD") or "").strip()
        ex_open = (ex.get("openingDateAD") or "").strip()
        ex_ratio = (ex.get("ratioRaw") or "").strip()

        if new_bc and ex_bc == new_bc and ex_ratio == new_ratio:
            return ex
        if new_open and ex_open == new_open and ex_ratio == new_ratio:
            return ex
        if new_id and ex.get("issueId") == new_id:
            return ex
    return None


def merge_symbol_right_shares(db: dict, symbol: str, company_name: str, new_issues: list[dict]) -> int:
    """Merge scraped right-share issues into `db[symbol]` non-destructively.

    - Dedupes per symbol by (bookClosureDateAD, ratioRaw) or (openingDateAD, ratioRaw).
    - Preserves user `notes` and previously recorded non-empty fields when new values are empty.
    - Sorts issues newest first.
    Returns count of added or updated issues.
    """
    entry = db.setdefault(symbol, {"symbol": symbol, "companyName": "", "issues": []})
    if company_name and not entry.get("companyName"):
        entry["companyName"] = company_name

    changed = 0
    for raw_new in new_issues:
        new_issue = dict(raw_new)
        existing = _find_matching_issue(entry["issues"], new_issue)
        if existing:
            before = json.dumps(existing, sort_keys=True)
            notes = existing.get("notes", "")

            for str_field in (
                "companyName",
                "ratioRaw",
                "bookClosureDateAD",
                "openingDateAD",
                "closingDateAD",
                "listingDateAD",
                "issueManager",
                "announcementLink",
                "rightEligibilityLink",
                "issueId",
                "source",
            ):
                if not new_issue.get(str_field) and existing.get(str_field):
                    new_issue[str_field] = existing[str_field]

            if not new_issue.get("ratio") and existing.get("ratio"):
                new_issue["ratio"] = existing["ratio"]
            if not new_issue.get("totalUnits") and existing.get("totalUnits"):
                new_issue["totalUnits"] = existing["totalUnits"]
            if not new_issue.get("issuePrice") and existing.get("issuePrice"):
                new_issue["issuePrice"] = existing["issuePrice"]

            existing.update(new_issue)
            existing["notes"] = notes

            if json.dumps(existing, sort_keys=True) != before:
                changed += 1
        else:
            to_add = dict(new_issue)
            to_add.setdefault("notes", "")
            entry["issues"].append(to_add)
            changed += 1

    entry["issues"].sort(
        key=lambda d: (
            d.get("bookClosureDateAD") or "",
            d.get("openingDateAD") or "",
            d.get("listingDateAD") or "",
        ),
        reverse=True,
    )
    return changed


def main():
    parser = argparse.ArgumentParser(
        description="Fetch NEPSE right share announcements from HamroShare into db/right_shares.json."
    )
    parser.add_argument("symbols", nargs="*", help="Optional symbols to filter (default: all scraped symbols)")
    args = parser.parse_args()

    filter_syms = {s.upper() for s in args.symbols} if args.symbols else None
    db = load_json(RIGHT_SHARES_DB_PATH, {})

    with httpx.Client() as client:
        try:
            by_symbol, company_names = fetch_right_shares(client)
        except Exception as e:
            print(f"[scrape_right_shares] Failed to fetch from HamroShare: {e}")
            sys.exit(1)

    target_symbols = sorted(s for s in by_symbol if filter_syms is None or s in filter_syms)
    total_changed = 0
    for sym in target_symbols:
        changed = merge_symbol_right_shares(db, sym, company_names.get(sym, ""), by_symbol[sym])
        total_changed += changed

    os.makedirs(os.path.dirname(RIGHT_SHARES_DB_PATH), exist_ok=True)
    with open(RIGHT_SHARES_DB_PATH, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2, ensure_ascii=False)

    print(
        f"Saved {RIGHT_SHARES_DB_PATH}: {len(target_symbols)} symbols processed, "
        f"{total_changed} issues new/updated."
    )


if __name__ == "__main__":
    main()
