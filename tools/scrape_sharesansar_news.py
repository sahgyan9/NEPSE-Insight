"""
ShareSansar Company News Scraper (direct HTTP, no Firecrawl)
============================================================
Fetches exact per-company news from ShareSansar's company-page JSON endpoint
and merges it into db/news.json:

1. GET https://www.sharesansar.com/company/<symbol> to resolve ShareSansar's
   numeric `#companyid` and CSRF `_token` (returns empty gracefully on 404).
2. POST https://www.sharesansar.com/company-news with `company=<companyid>`
   to fetch DataTables JSON rows tagged specifically to that company ID.
   (Unlike `/category/latest?company=<SYMBOL>`, which substring-matches
   symbols like `HDL` inside `NHDL` or `SHL` inside `MSHL`/`SSHL`, the
   numeric `companyid` endpoint returns exact-company articles only.)

Usage:
    python tools/scrape_sharesansar_news.py NICA
    python tools/scrape_sharesansar_news.py NICA --pages 2
    python tools/scrape_sharesansar_news.py HDL --replace
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta

import httpx
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_news_events import load_aliases, overlapping_ticker_owner  # noqa: E402

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "db", "news.json")

COMPANY_PAGE_URL = "https://www.sharesansar.com/company/{symbol}"
COMPANY_NEWS_URL = "https://www.sharesansar.com/company-news"
NEWS_DETAIL_URL = "https://www.sharesansar.com/newsdetail/{slug}"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) PortfolioInsight/1.0",
    "Accept": "text/html,application/xhtml+xml,application/json",
}
SLUG_DATE_RE = re.compile(r"-(\d{4}-\d{2}-\d{2})/?$")
PAGE_SIZE = 10
KEEP_DAYS = 90


def normalize_date(value: str, link: str = "") -> str:
    """Always store dates as ISO YYYY-MM-DD. Older items in db/news.json were
    saved as 'Tuesday, April 28, 2026'; accept that and a few close variants.
    Falls back to the date in the article URL slug, then to the input unchanged."""
    s = (value or "").strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    for fmt in ("%A, %B %d, %Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    m = SLUG_DATE_RE.search((link or "").split("?")[0])
    return m.group(1) if m else s


def extract_company_context(html: str) -> tuple[str | None, str | None]:
    """Extract ShareSansar's numeric `#companyid` and CSRF `_token` from a company page."""
    soup = BeautifulSoup(html, "html.parser")
    cid_el = soup.find(id="companyid")
    token_el = soup.find("meta", attrs={"name": "_token"})

    company_id = cid_el.get_text(strip=True) if cid_el else ""
    csrf_token = (token_el.get("content") or "").strip() if token_el else ""

    if not company_id or not company_id.isdigit() or not csrf_token:
        return None, None
    return company_id, csrf_token


def parse_company_news_rows(rows: list[dict]) -> list[dict]:
    """Convert ShareSansar `/company-news` DataTables rows into news items."""
    items, seen = [], set()

    for row in rows:
        title_html = row.get("title") or ""
        soup = BeautifulSoup(title_html, "html.parser")
        anchor = soup.find("a", href=True)

        headline = (anchor.get_text(" ", strip=True) if anchor else soup.get_text(" ", strip=True)).strip()
        if not headline:
            continue

        href = anchor["href"].split("?")[0].strip() if anchor else ""
        slug = (row.get("slug") or "").strip()
        if not href and slug:
            href = NEWS_DETAIL_URL.format(slug=slug)
        if not href:
            continue

        date_str = normalize_date(row.get("published_date") or "", href)

        if href in seen:
            continue
        seen.add(href)
        items.append({"headline": headline, "date": date_str, "link": href})

    return items


def fetch_company_news(symbol: str, pages: int = 1) -> list[dict]:
    """Fetch up to `pages * PAGE_SIZE` exact-company articles from ShareSansar."""
    symbol_slug = symbol.strip().lower()
    page_url = COMPANY_PAGE_URL.format(symbol=symbol_slug)
    length = PAGE_SIZE * max(pages, 1)

    with httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True) as client:
        page_resp = client.get(page_url)
        if page_resp.status_code == 404:
            return []
        page_resp.raise_for_status()

        company_id, csrf_token = extract_company_context(page_resp.text)
        if not company_id or not csrf_token:
            return []

        news_resp = client.post(
            COMPANY_NEWS_URL,
            headers={
                "X-CSRF-Token": csrf_token,
                "X-Requested-With": "XMLHttpRequest",
                "Referer": page_url,
            },
            data={
                "draw": "1",
                "start": "0",
                "length": str(length),
                "company": company_id,
            },
        )
        news_resp.raise_for_status()
        payload = news_resp.json()

    return parse_company_news_rows(payload.get("data", []))


def drop_misfiled(symbol: str, items: list[dict], aliases: dict[str, list[str]] | None = None) -> list[dict]:
    """Remove articles about a company whose ticker only contains this one. Merging keeps old
    items, so without this the ones saved by the former substring search never leave."""
    aliases = load_aliases() if aliases is None else aliases
    return [i for i in items if not overlapping_ticker_owner(i.get("headline", ""), symbol, aliases)]


def scrape_news(symbol: str, pages: int = 1, replace: bool = False):
    symbol = symbol.upper()
    print(f"Fetching news for {symbol} from ShareSansar...")

    try:
        new_items = fetch_company_news(symbol, pages)
        print(f"  Parsed {len(new_items)} articles from company-news endpoint")
    except Exception as e:
        print(f"Error fetching news for {symbol}: {e}")
        sys.exit(1)

    try:
        with open(DB_PATH, "r", encoding="utf-8") as f:
            db = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        db = {}

    existing_items = [] if replace else db.get(symbol, [])
    combined = drop_misfiled(symbol, new_items if replace else (existing_items + new_items))
    for item in combined:  # one date format for every stored item
        item["date"] = normalize_date(item.get("date", ""), item.get("link", ""))

    # Deduplicate by link (fallback: headline)
    merged_dict = {}
    for item in combined:
        key = item.get("link", "") or item.get("headline", "")
        if key and key not in merged_dict:
            merged_dict[key] = item

    # Keep last 90 days, sort newest first
    cutoff_date = datetime.now() - timedelta(days=KEEP_DAYS)
    final_news = []
    for item in merged_dict.values():
        date_str = item.get("date", "")
        try:
            dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
            if dt >= cutoff_date:
                final_news.append((dt, item))
        except ValueError:
            final_news.append((datetime.now(), item))

    final_news.sort(key=lambda x: x[0], reverse=True)
    db[symbol] = [x[1] for x in final_news]

    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with open(DB_PATH, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2, ensure_ascii=False)

    print(f"Successfully saved {len(db[symbol])} news items for {symbol} to {DB_PATH}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Scrape exact-company news from ShareSansar (direct HTTP).")
    parser.add_argument("symbol", help="Stock symbol to scrape (e.g. NICA)")
    parser.add_argument("--pages", type=int, default=1, help="Pages of 10 articles to fetch (default 1)")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Replace existing cached entries for this symbol instead of merging",
    )
    args = parser.parse_args()

    scrape_news(args.symbol, args.pages, replace=args.replace)
