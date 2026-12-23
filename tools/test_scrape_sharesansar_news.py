import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import scrape_sharesansar_news as scraper


def test_extract_company_context_parses_id_and_token():
    html = """
    <html>
      <head><meta name="_token" content="csrf_abc123"></head>
      <body><div id="companyid" style="display: none;">115</div></body>
    </html>
    """
    cid, token = scraper.extract_company_context(html)
    assert cid == "115"
    assert token == "csrf_abc123"


def test_extract_company_context_returns_none_when_missing():
    assert scraper.extract_company_context("<html><body>Not found</body></html>") == (None, None)


def test_parse_company_news_rows_extracts_headline_link_and_date():
    rows = [
        {
            "title": "<a href='https://www.sharesansar.com/newsdetail/hdl-q1-2026-11-16?foo=1'>HDL Q1 Profit Jumps</a>",
            "slug": "hdl-q1-2026-11-16",
            "published_date": "2026-11-16",
        },
        {
            "title": "Plain text fallback headline",
            "slug": "plain-slug-2026-11-10",
            "published_date": "",
        },
        # Duplicate link should be deduplicated
        {
            "title": "<a href='https://www.sharesansar.com/newsdetail/hdl-q1-2026-11-16'>HDL Q1 Profit Jumps</a>",
            "slug": "hdl-q1-2026-11-16",
            "published_date": "2026-11-16",
        },
    ]
    items = scraper.parse_company_news_rows(rows)
    assert items == [
        {
            "headline": "HDL Q1 Profit Jumps",
            "date": "2026-11-16",
            "link": "https://www.sharesansar.com/newsdetail/hdl-q1-2026-11-16",
        },
        {
            "headline": "Plain text fallback headline",
            "date": "2026-11-10",
            "link": "https://www.sharesansar.com/newsdetail/plain-slug-2026-11-10",
        },
    ]


def test_fetch_company_news_uses_numeric_companyid_and_handles_404():
    page_resp = MagicMock(
        status_code=200,
        text='<html><head><meta name="_token" content="tok123"></head><body><div id="companyid">115</div></body></html>',
    )
    news_resp = MagicMock(status_code=200)
    news_resp.json.return_value = {
        "data": [
            {
                "title": "<a href='https://www.sharesansar.com/newsdetail/hdl-news-2026-11-16'>Himalayan Distillery Q1</a>",
                "slug": "hdl-news-2026-11-16",
                "published_date": "2026-11-16",
            }
        ]
    }
    not_found_resp = MagicMock(status_code=404)

    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.get.side_effect = [page_resp, not_found_resp]
    mock_client.post.return_value = news_resp

    with patch.object(scraper.httpx, "Client", return_value=mock_client):
        items = scraper.fetch_company_news("HDL", pages=2)
        missing = scraper.fetch_company_news("NMBSBFE")

    assert len(items) == 1
    assert items[0]["headline"] == "Himalayan Distillery Q1"
    mock_client.post.assert_called_once()
    _, kwargs = mock_client.post.call_args
    assert kwargs["data"]["company"] == "115"
    assert kwargs["data"]["length"] == "20"
    assert kwargs["headers"]["X-CSRF-Token"] == "tok123"
    assert missing == []


def test_articles_of_a_longer_ticker_are_dropped_and_shared_ones_kept():
    aliases = {"HDL": ["himalayan distillery limited"], "NHDL": ["nepal hydro developer"],
               "SAHAS": ["sahas urja limited"], "SHL": ["soaltee hotel limited"], "MSHL": ["mid solu hydropower limited"]}
    items = lambda *h: [{"headline": x} for x in h]
    own, shared, roundup = "Himalayan Distillery Announces 25% Dividend", "Sahas Urja Tops Margin Lending Investment", "Government Announces Top Taxpayers"
    kept = scraper.drop_misfiled("HDL", items(own, shared, "Nepal Hydro Developer Limited Proposes 10% Bonus Share", roundup), aliases)
    assert [i["headline"] for i in kept] == [own, shared, roundup]
    assert scraper.drop_misfiled("SHL", items("Mid Solu Hydropower Basic Shareholder Plans to Sell 100,000 Shares"), aliases) == []
    assert len(scraper.drop_misfiled("NHDL", items("Nepal Hydro Developer Limited Proposes 10% Bonus Share"), aliases)) == 1


def test_news_db_has_no_substring_cross_contamination():
    db_path = scraper.DB_PATH
    if not os.path.exists(db_path):
        pytest.skip("db/news.json not found")
    with open(db_path, "r", encoding="utf-8") as f:
        db = json.load(f)

    hdl_headlines = [item.get("headline", "").lower() for item in db.get("HDL", [])]
    assert not any("nepal hydro" in h or "nhdl" in h for h in hdl_headlines)

    shl_headlines = [item.get("headline", "").lower() for item in db.get("SHL", [])]
    assert not any("shiva shree" in h or "mid solu" in h or "upper syange" in h or "three star" in h for h in shl_headlines)
