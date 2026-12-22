"""
tools/enrich_sharesansar_quarterly.py
====================================
Enriches existing db/quarterly/<SYM>.json records with granular NFRS line items
from ShareSansar's quarterly report table (Depreciation, Finance Cost,
Operating Expenses, Trade Receivables, Inventories, Cash & Cash Equivalents,
and Profit Before Tax) using curl_cffi TLS impersonation.

Usage:
    python tools/enrich_sharesansar_quarterly.py --symbols SAHAS MSHL SHIVM
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import re
import sys
from typing import Any

from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(TOOLS_DIR)
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import quarterly_db  # noqa: E402
import compute_derived_metrics  # noqa: E402

REQUEST_TIMEOUT = 12

_QUARTER_COL_RE = re.compile(
    r"(\d+)(?:st|nd|rd|th)\s+quarter\s+(\d{4})/(\d{2,4})",
    re.IGNORECASE,
)

# Canonical target key -> accepted normalized row labels on ShareSansar
_LABEL_MAP = {
    "depreciation": "Depreciation",
    "depreciation & amortization": "Depreciation",
    "depreciation & amortisation": "Depreciation",
    "depreciation and amortization": "Depreciation",
    "finance cost": "Finance Cost",
    "finance costs": "Finance Cost",
    "financial expenses": "Finance Cost",
    "financial charges": "Finance Cost",
    "finance expenses": "Finance Cost",
    "operating expenses": "Operating Expenses",
    "total operating expenses": "Operating Expenses",
    "trade receivables": "Trade Receivables",
    "trade recievables": "Trade Receivables",
    "account receivables": "Trade Receivables",
    "accounts receivable": "Trade Receivables",
    "inventories": "Inventories",
    "inventory": "Inventories",
    "cash & cash equivalents": "Cash & Cash Equivalents",
    "cash and cash equivalents": "Cash & Cash Equivalents",
    "cash and cash equivalent": "Cash & Cash Equivalents",
    "cash & bank balance": "Cash & Cash Equivalents",
    "profit before tax": "Profit Before Tax",
    "net profit/(loss) before tax": "Profit Before Tax",
    "profit before income tax": "Profit Before Tax",
}


def parse_sharesansar_quarter_header(header_text: str) -> tuple[str, int] | None:
    """Map ShareSansar column header like '1st Quarter 2083/2084' -> ('2083-84', 1)."""
    if not header_text:
        return None
    m = _QUARTER_COL_RE.search(header_text)
    if not m:
        return None
    q_num = int(m.group(1))
    if q_num not in (1, 2, 3, 4):
        return None
    fy_start = m.group(2)
    fy_end = m.group(3)[-2:]
    return f"{fy_start}-{fy_end}", q_num


def _parse_numeric_cell(text: str) -> float | None:
    """Parse ShareSansar numeric string (handling commas and parenthesized negatives)."""
    if text is None:
        return None
    cleaned = str(text).strip().replace(",", "").replace("%", "")
    if not cleaned or cleaned in ("-", "--", "N/A", "NA", "null"):
        return None
    neg = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        neg = True
        cleaned = cleaned[1:-1].strip()
    try:
        val = float(cleaned)
        return -val if neg else val
    except ValueError:
        return None


def _norm_label(label: str) -> str:
    return re.sub(r"\s+", " ", (label or "").strip().lower())


def parse_sharesansar_quarterly_html(html: str) -> dict[tuple[str, int], dict[str, float]]:
    """Parse ShareSansar /company-quarterly-report HTML fragment.

    Returns {(fy, quarter): {canonical_raw_key: scaled_npr_value}}.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    extracted: dict[tuple[str, int], dict[str, float]] = {}

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue

        header_cells = [c.get_text(" ", strip=True) for c in rows[0].find_all(["th", "td"])]
        if len(header_cells) < 2:
            continue

        col_map: dict[int, tuple[str, int]] = {}
        for idx, h_text in enumerate(header_cells[1:], start=1):
            parsed = parse_sharesansar_quarter_header(h_text)
            if parsed:
                col_map[idx] = parsed
        if not col_map:
            continue

        first_hdr = (header_cells[0] or "").lower()
        is_thousands = ("'000" in first_hdr) or ("in 000" in first_hdr) or ("000)" in first_hdr)
        if not is_thousands:
            # Tables 2 & 3 on ShareSansar are ratios/per-share tables, not balance sheet / P&L
            continue

        for tr in rows[1:]:
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            if len(cells) < 2:
                continue
            canonical = _LABEL_MAP.get(_norm_label(cells[0]))
            if not canonical:
                continue

            for col_idx, q_key in col_map.items():
                if col_idx >= len(cells):
                    continue
                val = _parse_numeric_cell(cells[col_idx])
                if val is None:
                    continue
                scaled = round(val * 1000.0, 2)
                bucket = extracted.setdefault(q_key, {})
                # Prefer first exact match if duplicate label appears
                if canonical not in bucket:
                    bucket[canonical] = scaled

    return extracted


def fetch_sharesansar_quarterly_html(symbol: str, session: Any = None, timeout: int = REQUEST_TIMEOUT) -> str:
    """Fetch ShareSansar company page CSRF/meta and POST to company-quarterly-report."""
    sym = symbol.upper().strip()
    own_session = session is None
    sess = session or cffi_requests.Session(impersonate="chrome")
    try:
        company_url = f"https://www.sharesansar.com/company/{sym}"
        r = sess.get(company_url, timeout=timeout)
        if r.status_code != 200:
            raise RuntimeError(f"ShareSansar GET {company_url} returned HTTP {r.status_code}")

        soup = BeautifulSoup(r.text, "html.parser")
        meta_tok = soup.find("meta", {"name": "_token"}) or soup.find("meta", {"name": "csrf-token"})
        tok = meta_tok.get("content") if meta_tok else None
        if not tok:
            inp = soup.find("input", {"name": "_token"})
            tok = inp.get("value") if inp else None
        cid_el = soup.find(id="companyid")
        sym_el = soup.find(id="symbol")
        sec_el = soup.find(id="sector")

        cid = cid_el.get_text(strip=True) if cid_el else None
        sym_val = sym_el.get_text(strip=True) if sym_el else sym
        sec_val = sec_el.get_text(strip=True) if sec_el else ""

        if not tok or not cid:
            raise RuntimeError(f"ShareSansar metadata missing for {sym} (token={bool(tok)}, companyid={cid})")

        r_post = sess.post(
            "https://www.sharesansar.com/company-quarterly-report",
            data={"company": cid, "symbol": sym_val, "sector": sec_val},
            headers={
                "X-CSRF-Token": tok,
                "X-Requested-With": "XMLHttpRequest",
                "Referer": company_url,
            },
            timeout=timeout,
        )
        if r_post.status_code != 200:
            raise RuntimeError(f"ShareSansar POST company-quarterly-report returned HTTP {r_post.status_code}")
        return r_post.text
    finally:
        if own_session:
            try:
                sess.close()
            except Exception:
                pass


def enrich_symbol(
    symbol: str,
    session: Any = None,
    compute: bool = True,
    timeout: int = REQUEST_TIMEOUT,
) -> dict:
    """Fetch ShareSansar NFRS items and merge non-destructively into db/quarterly/<SYM>.json."""
    sym = symbol.upper().strip()
    data = quarterly_db.load_symbol_data(sym)
    quarters = data.get("quarters") or []
    if not quarters:
        return {"symbol": sym, "updated": False, "reason": "no existing quarterly records"}

    html = fetch_sharesansar_quarterly_html(sym, session=session, timeout=timeout)
    parsed_by_q = parse_sharesansar_quarterly_html(html)
    if not parsed_by_q:
        return {"symbol": sym, "updated": False, "reason": "no matching NFRS rows parsed from ShareSansar"}

    # Sort descending so we prioritize latest ShareSansar columns, merging any matching quarters
    matched_quarters = []
    q_lookup = {(q.get("fy"), q.get("quarter")): q for q in quarters}
    for (fy, q_num), fields in sorted(parsed_by_q.items(), reverse=True):
        target_q = q_lookup.get((fy, q_num))
        if not target_q:
            continue
        raw = target_q.setdefault("raw", {})
        order = target_q.setdefault("raw_keys_order", list(raw.keys()))
        updated_fields = {}
        for k, v in fields.items():
            raw[k] = v
            if k not in order:
                order.append(k)
            updated_fields[k] = v
        matched_quarters.append({"fy": fy, "quarter": q_num, "fields": updated_fields})

    if not matched_quarters:
        return {
            "symbol": sym,
            "updated": False,
            "reason": f"ShareSansar quarters {list(parsed_by_q.keys())} not present in local DB",
        }

    quarterly_db.save_symbol_data(sym, data)
    if compute:
        compute_derived_metrics.calculate_derived_metrics([sym])

    labels = ", ".join(f"Q{m['quarter']} {m['fy']}" for m in matched_quarters)
    print(f"[sharesansar] {sym}: enriched {len(matched_quarters)} quarter(s) ({labels})")
    return {"symbol": sym, "updated": True, "matched": matched_quarters}


def _list_non_bfi_symbols() -> list[str]:
    """Return sorted quarterly symbols outside BFI, insurance, and mutual fund sectors."""
    out = []
    for sym in quarterly_db.list_symbols():
        data = quarterly_db.load_symbol_data(sym)
        sec = (data.get("sector") or "").lower()
        if any(k in sec for k in ("bank", "microfinance", "finance", "insurance", "mutual", "debt")):
            continue
        out.append(sym.upper())
    return sorted(out)


def main():
    parser = argparse.ArgumentParser(description="Enrich db/quarterly JSONs with ShareSansar NFRS line items.")
    parser.add_argument("--symbols", nargs="+", help="Stock symbols to enrich (e.g. SAHAS MSHL SHIVM)")
    parser.add_argument("--all-non-bfi", action="store_true", help="Enrich all non-BFI/non-insurance quarterly symbols")
    parser.add_argument("--workers", type=int, default=6, help="Concurrent worker count for batch mode")
    parser.add_argument("--no-compute", action="store_true", help="Skip recomputing derived metrics")
    args = parser.parse_args()

    if args.all_non_bfi:
        targets = _list_non_bfi_symbols()
    elif args.symbols:
        targets = [s.upper().strip() for s in args.symbols if s.strip()]
    else:
        parser.error("Provide --symbols ... or --all-non-bfi")
        return

    updated_syms: list[str] = []
    if args.workers > 1 and len(targets) > 1:
        def _worker(sym: str) -> tuple[str, dict | None, str | None]:
            try:
                res = enrich_symbol(sym, compute=False)
                return sym, res, None
            except Exception as exc:
                return sym, None, str(exc)

        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as pool:
            futs = [pool.submit(_worker, s) for s in targets]
            for fut in as_completed(futs):
                sym, res, err = fut.result()
                if err:
                    print(f"[sharesansar] {sym}: error - {err}")
                elif res and res.get("updated"):
                    updated_syms.append(sym)
                else:
                    reason = res.get("reason") if res else "unknown"
                    print(f"[sharesansar] {sym}: skipped ({reason})")
        if updated_syms and not args.no_compute:
            compute_derived_metrics.calculate_derived_metrics(sorted(updated_syms))
    else:
        with cffi_requests.Session(impersonate="chrome") as sess:
            for sym in targets:
                try:
                    res = enrich_symbol(sym, session=sess, compute=not args.no_compute)
                    if res.get("updated"):
                        updated_syms.append(sym)
                    else:
                        print(f"[sharesansar] {sym}: skipped ({res.get('reason')})")
                except Exception as exc:
                    print(f"[sharesansar] {sym}: error - {exc}")

    print(f"[sharesansar] Done. Updated {len(updated_syms)}/{len(targets)} symbols.")


if __name__ == "__main__":
    main()
