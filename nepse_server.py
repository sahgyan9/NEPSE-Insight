"""
NEPSE Data Server
=================
Flask server that provides NEPSE index data, market status, and stock fundamentals.

Run: python nepse_server.py
Endpoints:
    GET /health - Health check
    GET /api/index - Get NEPSE index data
    GET /api/indices - Get all indices (main + sub)
    GET /api/market-status - Get market open/close status
    GET /api/market-summary - Get full market summary
    GET /api/stock/<symbol> - Get stock fundamentals from Merolagani
    GET /api/stocks?symbols=X,Y,Z - Get multiple stock fundamentals
"""

from flask import Flask, jsonify, request
from local_origin import is_foreign_origin
from nepse import AsyncNepse
import asyncio
import httpx
import os
import sys
import json
import glob
import math
import statistics
from bs4 import BeautifulSoup
import re
from datetime import datetime, timedelta
from functools import wraps
import threading
import time
import tempfile
import traceback
import subprocess
import uuid

# Add tools directory to sys.path
tools_dir = os.path.join(os.path.dirname(__file__), "tools")
if tools_dir not in sys.path:
    sys.path.insert(0, tools_dir)

from scrape_right_shares import extract_tab_issues, parse_right_ratio, strip_html

# Quarterly PDF modules
try:
    from pdf_parser import parse_pdf
    from quarterly_db import (
        save_quarter, get_all_quarters, get_quarter,
        delete_quarter, list_symbols, get_summary,
        DuplicateQuarterError, load_symbol_data, save_symbol_data
    )
    from compute_derived_metrics import calculate_derived_metrics
    from quarterly_benchmarks import build_quarterly_benchmarks
    QUARTERLY_ENABLED = True
except ImportError as e:
    print(f"[WARNING] Quarterly PDF module not available: {e}")
    QUARTERLY_ENABLED = False

app = Flask(__name__)

# CORS: only pages served from this computer (see local_origin.py)
@app.before_request
def refuse_other_websites():
    if is_foreign_origin(request.headers.get('Origin')):
        return jsonify({'error': 'Requests from other websites are not allowed'}), 403


@app.after_request
def add_cors_headers(response):
    origin = request.headers.get('Origin')
    if origin and not is_foreign_origin(origin):
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers.add('Vary', 'Origin')
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Accept'
    return response


# ============================================================================
# NEPSE Index API
# ============================================================================

class HamroShareMarketFetcher:
    """Fetches high-speed live market data and NEPSE index from HamroShare Next.js RSC streams."""

    def __init__(self):
        self._cache = {}
        self._cache_ttl = 30  # 30 second cache for live market data
        self._headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "RSC": "1"
        }

    def _is_cache_valid(self, key: str) -> bool:
        if key not in self._cache:
            return False
        cached_time = self._cache[key].get('timestamp', 0)
        return (time.time() - cached_time) < self._cache_ttl

    async def get_market_data(self):
        """Fetch both live market stocks and indices, returning normalized payload."""
        if self._is_cache_valid('hamro_market_data'):
            return self._cache['hamro_market_data']['data']

        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
                lm_task = client.get("https://hamroshare.com.np/nepse/live-market", headers=self._headers)
                home_task = client.get("https://hamroshare.com.np/", headers=self._headers)
                r_lm, r_home = await asyncio.gather(lm_task, home_task)

            stocks_by_symbol = {}
            if r_lm.status_code == 200:
                lm_text = r_lm.text
                pos = lm_text.find('"securityId"')
                if pos != -1:
                    start = lm_text.rfind('[', 0, pos)
                    bracket_count = 0
                    end = -1
                    for i in range(start, len(lm_text)):
                        if lm_text[i] == '[':
                            bracket_count += 1
                        elif lm_text[i] == ']':
                            bracket_count -= 1
                            if bracket_count == 0:
                                end = i
                                break
                    if end != -1:
                        stock_list = json.loads(lm_text[start:end+1])
                        for s in stock_list:
                            sym = (s.get("symbol") or "").upper().strip()
                            if sym:
                                ltp = float(s.get("lastTradedPrice") or 0)
                                prev = float(s.get("previousClose") or 0)
                                stocks_by_symbol[sym] = {
                                    "symbol": sym,
                                    "name": s.get("securityName") or sym,
                                    "ltp": ltp,
                                    "change": round(ltp - prev, 2) if (ltp and prev) else 0.0,
                                    "change_pct": float(s.get("percentageChange") or 0),
                                    "high": float(s.get("highPrice") or 0),
                                    "low": float(s.get("lowPrice") or 0),
                                    "open": float(s.get("openPrice") or 0),
                                    "previous_close": prev,
                                    "volume": int(s.get("totalTradeQuantity") or 0),
                                    "turnover": float(s.get("totalTradeValue") or 0),
                                    "updated_at": s.get("lastUpdatedDateTime") or "",
                                    "source": "hamroshare"
                                }

            nepse_index = None
            sub_indices = []
            if r_home.status_code == 200:
                home_text = r_home.text
                match_nepse = re.search(r'\{"id":58,[^}]*"index":"NEPSE Index"[^}]*\}', home_text)
                if match_nepse:
                    data = json.loads(match_nepse.group(0))
                    nepse_index = {
                        "name": "NEPSE Index",
                        "value": float(data.get("currentValue") or 0),
                        "change": float(data.get("change") or 0),
                        "change_pct": float(data.get("perChange") or 0),
                        "high": float(data.get("high") or 0),
                        "low": float(data.get("low") or 0),
                        "previous_close": float(data.get("previousClose") or 0),
                        "source": "live",
                        "timestamp": data.get("generatedTime") or datetime.now().isoformat()
                    }

                matches_sub = re.findall(
                    r'\{"id":\d+,"index":"([^"]+)","change":([-0-9.]+),"perChange":([-0-9.]+),"currentValue":([-0-9.]+)\}',
                    home_text
                )
                for name, chg, pchg, val in matches_sub:
                    if name != "NEPSE Index":
                        sub_indices.append({
                            "name": name,
                            "value": float(val),
                            "change": float(chg),
                            "change_pct": float(pchg),
                        })

            # Derive top gainers and losers
            all_traded = [s for s in stocks_by_symbol.values() if s["ltp"] > 0]
            all_traded.sort(key=lambda s: s["change_pct"], reverse=True)
            top_gainers = all_traded[:5]
            top_losers = sorted([s for s in all_traded if s["change_pct"] < 0], key=lambda s: s["change_pct"])[:5]

            result = {
                "nepse_index": nepse_index,
                "sub_indices": sub_indices,
                "stocks": stocks_by_symbol,
                "top_gainers": top_gainers,
                "top_losers": top_losers,
                "timestamp": datetime.now().isoformat(),
                "source": "hamroshare"
            }
            if nepse_index or stocks_by_symbol:
                self._cache['hamro_market_data'] = {'data': result, 'timestamp': time.time()}
                return result
        except Exception as e:
            print(f"[nepse_server] HamroShare live fetch warning: {e}")

        return None

    async def get_all_securities(self):
        """Fetch all 951 NEPSE listed securities from HamroShare /nepse/stocks."""
        cache_key = 'hamro_all_securities'
        if cache_key in self._cache and (time.time() - self._cache[cache_key]['timestamp']) < 300:
            return self._cache[cache_key]['data']

        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                resp = await client.get("https://hamroshare.com.np/nepse/stocks", headers=self._headers)
            if resp.status_code != 200:
                return []

            text = resp.text
            pos = text.find('"fiftyTwoHi"')
            if pos != -1:
                start = text.rfind('[', 0, pos)
                bracket_count = 0
                end = -1
                for i in range(start, len(text)):
                    if text[i] == '[':
                        bracket_count += 1
                    elif text[i] == ']':
                        bracket_count -= 1
                        if bracket_count == 0:
                            end = i
                            break
                if end != -1:
                    items = json.loads(text[start:end+1])
                    self._cache[cache_key] = {'data': items, 'timestamp': time.time()}
                    return items
        except Exception as e:
            print(f"[nepse_server] HamroShare all securities fetch failed: {e}")
        return []

    @staticmethod
    def _label_issue_tranche(iss):
        """HamroShare reports every IPO tranche as 'Others'. Recover the
        tranche (local, foreign employee, general public) from the
        announcement link slug so separate tranches are not conflated."""
        base = iss.get("displayable_share_type") or "IPO"
        if base.strip().lower() != "others":
            return base
        slug = (iss.get("announcement_link") or "").lower()
        if "foreign" in slug and "employ" in slug:
            return "IPO - Foreign Employees"
        if "local" in slug or "project-affected" in slug:
            return "IPO - Local"
        if "general-public" in slug:
            return "IPO - General Public"
        return base

    async def get_ipos(self):
        """Fetch upcoming and active corporate issues (IPOs, Right Shares, Mutual Funds)."""
        cache_key = 'hamro_ipos'
        if cache_key in self._cache and (time.time() - self._cache[cache_key]['timestamp']) < 1800:
            return self._cache[cache_key]['data']

        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                resp = await client.get("https://hamroshare.com.np/investment/upcoming-ipos", headers=self._headers)
            if resp.status_code != 200:
                return []

            text = resp.text
            tabs = extract_tab_issues(text)
            all_issues = []
            seen_keys = set()
            for tab_label, arr in tabs:
                for iss in arr:
                    try:
                        comp = iss.get("company", {})
                        cname = comp.get("companyname") if isinstance(comp, dict) else str(comp or "")
                        sym = comp.get("symbol") if isinstance(comp, dict) else ""
                        cname_clean = strip_html(cname)
                        sym_clean = strip_html(sym).upper()

                        if tab_label == "Right Share":
                            share_type = "Right Share"
                        else:
                            share_type = self._label_issue_tranche(iss)
                            if not share_type or share_type == "Others":
                                share_type = tab_label

                        ratio_value = (iss.get("ratio_value") or "").strip()
                        final_date = iss.get("final_date")

                        unique_id = (
                            f"{sym_clean}_{iss.get('opening_date')}_{final_date}"
                            f"_{share_type}_{ratio_value}_{iss.get('total_units')}"
                        )
                        if unique_id in seen_keys:
                            continue
                        seen_keys.add(unique_id)

                        all_issues.append({
                            "symbol": sym_clean or None,
                            "company_name": cname_clean or sym_clean,
                            "share_type": share_type,
                            "ratio_value": ratio_value,
                            "issue_price": float(iss.get("issue_price") or 100),
                            "total_units": float(iss.get("total_units") or 0),
                            "opening_date": iss.get("opening_date"),
                            "closing_date": iss.get("closing_date"),
                            "final_date": final_date,
                            "book_closure_date": final_date if share_type == "Right Share" else None,
                            "status": "Upcoming",
                        })
                    except Exception:
                        pass

            if all_issues:
                self._cache[cache_key] = {'data': all_issues, 'timestamp': time.time()}
                return all_issues
        except Exception as e:
            print(f"[nepse_server] HamroShare IPOs fetch failed: {e}")
        return []

    async def get_high_low_scanner(self):
        """Fetch 52-week High/Low scanner records."""
        cache_key = 'hamro_hl_scanner'
        if cache_key in self._cache and (time.time() - self._cache[cache_key]['timestamp']) < 60:
            return self._cache[cache_key]['data']

        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                resp = await client.get("https://hamroshare.com.np/market-tools/high-low-scanner", headers=self._headers)
            if resp.status_code != 200:
                return []

            text = resp.text
            pos_rows = text.find('"rows"')
            if pos_rows != -1:
                start = text.find('[', pos_rows)
                bracket = 0
                end = -1
                for i in range(start, len(text)):
                    if text[i] == '[':
                        bracket += 1
                    elif text[i] == ']':
                        bracket -= 1
                        if bracket == 0:
                            end = i
                            break
                if end != -1:
                    hl_rows = json.loads(text[start:end+1])
                    parsed_rows = []
                    for r in hl_rows:
                        parsed_rows.append({
                            "symbol": (r.get("symbol") or "").upper().strip(),
                            "company_name": r.get("companyName"),
                            "sector": r.get("sector"),
                            "ltp": float(r.get("ltp") or 0),
                            "change_pct": float(r.get("changePct") or 0),
                            "high_52": float(r.get("periodHigh") or 0),
                            "low_52": float(r.get("periodLow") or 0),
                            "pct_from_high": round(float(r.get("pctFromHigh") or 0), 2),
                            "pct_from_low": round(float(r.get("pctFromLow") or 0), 2)
                        })
                    self._cache[cache_key] = {'data': parsed_rows, 'timestamp': time.time()}
                    return parsed_rows
        except Exception as e:
            print(f"[nepse_server] HamroShare HL scanner fetch failed: {e}")
        return []


# ============================================================================
# Open-Ended Mutual Fund NAV Fetcher
# ============================================================================

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))
import open_funds  # noqa: E402

OPEN_ENDED_MUTUAL_FUNDS = set(open_funds.OPEN_ENDED_FUNDS)


class OpenEndedFundFetcher:
    """Fetches and caches daily NAV for open-ended mutual funds.

    NIBLSF comes from its fund manager; the others, and NIBLSF when that fails, from the table
    in tools/open_funds.py, which returns every fund in one request.
    """

    def __init__(self):
        self._cache = {}
        self._cache_ttl = 900  # 15 minutes cache for daily NAV
        self._db_path = os.path.join(os.path.dirname(__file__), "db", "fundamentals.json")

    def _get_db_fallback(self, symbol: str) -> dict:
        symbol = symbol.upper().strip()
        try:
            if os.path.exists(self._db_path):
                with open(self._db_path, "r", encoding="utf-8-sig") as f:
                    db = json.load(f)
                    entry = db.get(symbol, {})
                    if entry.get("nav"):
                        nav_val = float(entry["nav"])
                        chg = float(entry.get("navChange") or 0.0)
                        return {
                            "symbol": symbol,
                            "name": open_funds.OPEN_ENDED_FUNDS.get(symbol, symbol),
                            "sector": "Mutual Fund",
                            "nav": nav_val,
                            "date": entry.get("navDate") or entry.get("lastTradeDate") or "",
                            "change": chg,
                            "change_pct": float(entry.get("navChangePct") or 0.0),
                            "previous_close": round(nav_val - chg, 4),
                            "source": "fundamentals_db",
                            "captured_at": entry.get("capturedAt")
                        }
        except Exception as e:
            print(f"[nepse_server] Error reading NAV DB fallback for {symbol}: {e}")

        # No NAV on record: say so, never a made-up figure
        return None

    async def _from_table(self, sym: str) -> dict:
        """NAV of one fund from the all-funds table, with the change kept in the NAV records."""
        loop = asyncio.get_running_loop()
        try:
            table = await asyncio.wait_for(loop.run_in_executor(None, open_funds.latest_navs), timeout=4.0)
        except asyncio.TimeoutError:
            return None  # the request goes on in its thread and fills the cache for next time
        latest = table.get(sym)
        if not latest:
            return None
        stored = self._get_db_fallback(sym)
        if stored and stored["nav"] == latest["nav"]:
            return {**stored, "date": latest["date"], "source": "sharesansar"}
        return {
            "symbol": sym, "name": open_funds.OPEN_ENDED_FUNDS[sym], "sector": "Mutual Fund",
            "nav": latest["nav"], "date": latest["date"], "change": 0.0, "change_pct": 0.0,
            "previous_close": latest["nav"], "source": "sharesansar",
            "captured_at": datetime.now().isoformat(),
        }

    async def get_nav_data(self, symbol: str = "NIBLSF") -> dict:
        sym = symbol.upper().strip()
        if sym not in OPEN_ENDED_MUTUAL_FUNDS:
            return None

        now = time.time()
        if sym in self._cache and (now - self._cache[sym].get("timestamp", 0)) < self._cache_ttl:
            return self._cache[sym]["data"]

        loop = asyncio.get_running_loop()
        if sym == "NIBLSF":
            try:
                from fetch_mutual_fund_nav import fetch_niblsf_nav, update_fundamentals_db
                data = await asyncio.wait_for(loop.run_in_executor(None, fetch_niblsf_nav), timeout=3.0)
                if data and data.get("nav") is not None:
                    self._cache[sym] = {"data": data, "timestamp": now}
                    try:
                        update_fundamentals_db(data)
                    except Exception as e:
                        print(f"[nepse_server] Failed to update fundamentals db for {sym}: {e}")
                    return data
            except Exception as e:
                print(f"[nepse_server] Open-ended NAV live fetch warning for {sym}: {e}")

        data = await self._from_table(sym)
        if data:
            self._cache[sym] = {"data": data, "timestamp": now}
            return data

        # Not cached as fresh, so the next request tries the sites again
        if sym in self._cache:
            return self._cache[sym]["data"]
        return self._get_db_fallback(sym)

    async def get_live_stock_entry(self, symbol: str = "NIBLSF") -> dict:
        nav_info = await self.get_nav_data(symbol)
        if not nav_info or nav_info.get("nav") is None:
            return None
        nav_val = float(nav_info["nav"])
        chg = float(nav_info.get("change") or 0.0)
        prev = float(nav_info.get("previous_close") or (nav_val - chg))
        return {
            "symbol": symbol,
            "name": nav_info.get("name") or symbol,
            "ltp": nav_val,
            "change": chg,
            "change_pct": float(nav_info.get("change_pct") or 0.0),
            "high": nav_val,
            "low": nav_val,
            "open": prev,
            "previous_close": prev,
            "volume": 0,
            "turnover": 0.0,
            "updated_at": nav_info.get("date") or "",
            "source": nav_info.get("source") or "nimbacecapital"
        }


class NepseDataFetcher:
    """Fetches live NEPSE data with dual-source fallback (HamroShare -> AsyncNepse)."""
    
    def __init__(self):
        self._hamro = HamroShareMarketFetcher()
        self._open_ended = OpenEndedFundFetcher()
        self._nepse = AsyncNepse()
        self._nepse.setTLSVerification(False)
        self._cache = {}
        self._cache_ttl = 30  # Cache for 30 seconds
    
    def _is_cache_valid(self, key: str) -> bool:
        if key not in self._cache:
            return False
        cached_time = self._cache[key].get('timestamp', 0)
        return (time.time() - cached_time) < self._cache_ttl
    
    async def get_nepse_index(self):
        """Get main NEPSE index (HamroShare primary, AsyncNepse fallback)"""
        if self._is_cache_valid('nepse_index'):
            return self._cache['nepse_index']['data']
        
        # 1. Primary: HamroShare (~300ms)
        try:
            hs_data = await self._hamro.get_market_data()
            if hs_data and hs_data.get('nepse_index'):
                result = hs_data['nepse_index']
                self._cache['nepse_index'] = {'data': result, 'timestamp': time.time()}
                return result
        except Exception as e:
            print(f"[nepse_server] HamroShare index fetch failed: {e}")

        # 2. Fallback: Official NEPSE AsyncNepse
        try:
            raw_data = await asyncio.wait_for(self._nepse.getNepseIndex(), timeout=5.0)
            for idx in raw_data:
                if 'NEPSE Index' in idx.get('index', ''):
                    result = {
                        'name': idx.get('index'),
                        'value': idx.get('currentValue', 0),
                        'change': idx.get('change', 0),
                        'change_pct': idx.get('perChange', 0),
                        'high': idx.get('high', 0),
                        'low': idx.get('low', 0),
                        'previous_close': idx.get('previousClose', 0),
                        'source': 'live',
                        'timestamp': datetime.now().isoformat()
                    }
                    self._cache['nepse_index'] = {'data': result, 'timestamp': time.time()}
                    return result
            
            # Return first index if NEPSE Index not found
            if raw_data:
                idx = raw_data[0]
                result = {
                    'name': idx.get('index'),
                    'value': idx.get('currentValue', 0),
                    'change': idx.get('change', 0),
                    'change_pct': idx.get('perChange', 0),
                    'high': idx.get('high', 0),
                    'low': idx.get('low', 0),
                    'previous_close': idx.get('previousClose', 0),
                    'source': 'live',
                    'timestamp': datetime.now().isoformat()
                }
                self._cache['nepse_index'] = {'data': result, 'timestamp': time.time()}
                return result
        except Exception as e:
            print(f"[nepse_server] Official NEPSE index fallback error: {e}")
        
        return None
    
    async def get_all_indices(self):
        """Get all main and sub indices (HamroShare primary, AsyncNepse fallback)"""
        if self._is_cache_valid('all_indices'):
            return self._cache['all_indices']['data']
        
        # 1. Primary: HamroShare
        try:
            hs_data = await self._hamro.get_market_data()
            if hs_data and hs_data.get('sub_indices'):
                main_indices = [hs_data['nepse_index']] if hs_data.get('nepse_index') else []
                result = {
                    'main_indices': main_indices,
                    'sub_indices': hs_data['sub_indices'],
                    'source': 'live',
                    'timestamp': datetime.now().isoformat()
                }
                self._cache['all_indices'] = {'data': result, 'timestamp': time.time()}
                return result
        except Exception as e:
            print(f"[nepse_server] HamroShare indices fetch failed: {e}")

        # 2. Fallback: Official NEPSE AsyncNepse
        try:
            main_raw = await asyncio.wait_for(self._nepse.getNepseIndex(), timeout=3.0)
            sub_raw = await asyncio.wait_for(self._nepse.getNepseSubIndices(), timeout=3.0)
            
            main_indices = []
            for idx in main_raw:
                main_indices.append({
                    'name': idx.get('index', 'Unknown'),
                    'value': idx.get('currentValue', 0),
                    'change': idx.get('change', 0),
                    'change_pct': idx.get('perChange', 0),
                    'high': idx.get('high', 0),
                    'low': idx.get('low', 0),
                    'previous_close': idx.get('previousClose', 0)
                })
            
            sub_indices = []
            for idx in sub_raw:
                sub_indices.append({
                    'name': idx.get('index', 'Unknown'),
                    'value': idx.get('currentValue', 0),
                    'change': idx.get('change', 0),
                    'change_pct': idx.get('perChange', 0),
                    'high': idx.get('high', 0),
                    'low': idx.get('low', 0),
                    'previous_close': idx.get('previousClose', 0)
                })
            
            result = {
                'main_indices': main_indices,
                'sub_indices': sub_indices,
                'source': 'live',
                'timestamp': datetime.now().isoformat()
            }
            self._cache['all_indices'] = {'data': result, 'timestamp': time.time()}
            return result
        except Exception as e:
            print(f"[nepse_server] Official NEPSE subindices error: {e}")
        
        return {'main_indices': [], 'sub_indices': [], 'source': 'error'}
    
    async def get_market_status(self):
        """Get market open/close status"""
        if self._is_cache_valid('market_status'):
            return self._cache['market_status']['data']
        
        try:
            status = await asyncio.wait_for(self._nepse.isNepseOpen(), timeout=3.0)
            result = {
                'is_open': status.get('isOpen', '').upper() == 'OPEN',
                'status': status.get('isOpen', 'UNKNOWN'),
                'as_of': status.get('asOf', ''),
                'source': 'live',
                'timestamp': datetime.now().isoformat()
            }
            self._cache['market_status'] = {'data': result, 'timestamp': time.time()}
            return result
        except Exception as e:
            print(f"[nepse_server] Error fetching market status: {e}")
        
        return {'is_open': False, 'status': 'UNKNOWN', 'source': 'error'}
    
    async def get_market_summary(self):
        """Get full market summary including top gainers/losers (HamroShare primary)"""
        if self._is_cache_valid('market_summary'):
            return self._cache['market_summary']['data']
        
        # 1. Primary: HamroShare
        try:
            hs_data = await self._hamro.get_market_data()
            if hs_data and hs_data.get('nepse_index'):
                market_status = await self.get_market_status()
                main_indices = [hs_data['nepse_index']] if hs_data.get('nepse_index') else []
                result = {
                    'nepse_index': hs_data['nepse_index'],
                    'main_indices': main_indices,
                    'sub_indices': hs_data.get('sub_indices', []),
                    'market_status': market_status,
                    'top_gainers': hs_data.get('top_gainers', []),
                    'top_losers': hs_data.get('top_losers', []),
                    'source': 'live',
                    'timestamp': datetime.now().isoformat()
                }
                self._cache['market_summary'] = {'data': result, 'timestamp': time.time()}
                return result
        except Exception as e:
            print(f"[nepse_server] HamroShare market summary failed: {e}")

        # 2. Fallback: Official NEPSE AsyncNepse
        try:
            # Get index data
            nepse_idx = await self.get_nepse_index()
            all_indices = await self.get_all_indices()
            market_status = await self.get_market_status()
            
            # Get top gainers/losers from NEPSE API
            top_gainers = await asyncio.wait_for(self._nepse.getTopGainers(), timeout=3.0)
            top_losers = await asyncio.wait_for(self._nepse.getTopLosers(), timeout=3.0)
            
            gainers = []
            for stock in (top_gainers or [])[:5]:
                gainers.append({
                    'symbol': stock.get('symbol', ''),
                    'ltp': stock.get('ltp', stock.get('lastTradedPrice', 0)),
                    'change': stock.get('pointChange', 0),
                    'change_pct': stock.get('percentageChange', 0)
                })

            losers = []
            for stock in (top_losers or [])[:5]:
                losers.append({
                    'symbol': stock.get('symbol', ''),
                    'ltp': stock.get('ltp', stock.get('lastTradedPrice', 0)),
                    'change': stock.get('pointChange', 0),
                    'change_pct': stock.get('percentageChange', 0)
                })
            
            result = {
                'nepse_index': nepse_idx,
                'main_indices': all_indices.get('main_indices', []),
                'sub_indices': all_indices.get('sub_indices', []),
                'market_status': market_status,
                'top_gainers': gainers,
                'top_losers': losers,
                'source': 'live',
                'timestamp': datetime.now().isoformat()
            }
            self._cache['market_summary'] = {'data': result, 'timestamp': time.time()}
            return result
        except Exception as e:
            err_msg = str(e)
            print(f"[nepse_server] Error fetching market summary fallback: {err_msg}")
            return {'source': 'error', 'error': err_msg}

    async def get_live_market(self):
        """Get live market stock list (all 345 stocks) from HamroShare + open-ended mutual funds"""
        stocks = {}
        fund_list = list(OPEN_ENDED_MUTUAL_FUNDS)
        results = await asyncio.gather(
            self._hamro.get_market_data(),
            *(self._open_ended.get_live_stock_entry(sym) for sym in fund_list),
            return_exceptions=True,
        )

        hs_data = results[0]
        if isinstance(hs_data, Exception):
            print(f"[nepse_server] HamroShare live market error: {hs_data}")
        elif hs_data:
            stocks = dict(hs_data.get('stocks', {}) or {})

        for fund_sym, fund_res in zip(fund_list, results[1:]):
            if isinstance(fund_res, Exception):
                print(f"[nepse_server] Failed to enrich {fund_sym} into live market: {fund_res}")
            elif fund_res:
                stocks[fund_sym] = fund_res

        return stocks

    async def get_all_securities(self):
        """Get all listed securities (950+) from HamroShare"""
        return await self._hamro.get_all_securities()

    async def get_ipos(self):
        """Get upcoming and active corporate issues (IPOs, Right Shares, Mutual Funds)"""
        return await self._hamro.get_ipos()

    async def get_high_low_scanner(self):
        """Get 52-week High/Low breakout scanner rows"""
        return await self._hamro.get_high_low_scanner()



# ============================================================================
# Merolagani Stock Fundamentals
# ============================================================================

class MerolaganiFetcher:
    """Fetches stock fundamentals from Merolagani"""
    
    def __init__(self):
        self._cache = {}
        self._cache_ttl = 300  # Cache for 5 minutes
    
    def _is_cache_valid(self, key: str) -> bool:
        if key not in self._cache:
            return False
        cached_time = self._cache[key].get('timestamp', 0)
        return (time.time() - cached_time) < self._cache_ttl
    
    async def get_stock_fundamentals(self, symbol: str):
        """Get stock fundamentals from Merolagani"""
        cache_key = f'stock_{symbol.upper()}'
        if self._is_cache_valid(cache_key):
            return self._cache[cache_key]['data']
        
        url = f"https://merolagani.com/CompanyDetail.aspx?symbol={symbol.upper()}"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        
        try:
            async with httpx.AsyncClient(verify=False, timeout=30) as client:
                response = await client.get(url, headers=headers)
                
                if response.status_code != 200:
                    return {'symbol': symbol, 'error': 'Failed to fetch', 'source': 'error'}
                
                soup = BeautifulSoup(response.text, 'lxml')
                
                def extract_value(label_text):
                    """Extract value from Merolagani table format"""
                    try:
                        label = soup.find('th', string=re.compile(label_text, re.I))
                        if label:
                            value_cell = label.find_next('td')
                            if value_cell:
                                text = value_cell.get_text(strip=True)
                                text = text.replace(',', '').replace('%', '')
                                text = re.sub(r'^(Rs\.|NPR|Nrs\.)\s*', '', text, flags=re.I).strip()
                                match = re.match(r'^\s*([-+]?\d*\.?\d+)', text)
                                if match:
                                    return float(match.group(1))
                    except:
                        pass
                    return None
                
                # 52 Week High and Low parsing
                high_52 = None
                low_52 = None
                label_52 = soup.find('th', string=re.compile(r'52 Weeks High\s*-\s*Low|52 Week.*High.*Low', re.I))
                if label_52:
                    val_cell = label_52.find_next('td')
                    if val_cell:
                        text_52 = val_cell.get_text(strip=True)
                        parts = text_52.split('-')
                        if len(parts) == 2:
                            try:
                                high_52 = float(parts[0].replace(',', '').strip())
                                low_52 = float(parts[1].replace(',', '').strip())
                            except:
                                pass

                result = {
                    'symbol': symbol.upper(),
                    'book_value': extract_value('Book Value'),
                    'eps': extract_value('EPS'),
                    'pe_ratio': extract_value('P/E Ratio'),
                    'pb_ratio': extract_value('PBV'),
                    'last_traded_price': extract_value('Market Price'),
                    'roe': extract_value('ROE|Return on Equity'),
                    'market_cap': extract_value('Market Capitalization'),
                    'shares_outstanding': extract_value('Shares Outstanding|Listed Shares|Total Listed Shares'),
                    '52_week_high': high_52,
                    '52_week_low': low_52,
                    'source': 'live',
                    'timestamp': datetime.now().isoformat()
                }
                
                self._cache[cache_key] = {'data': result, 'timestamp': time.time()}
                return result
                
        except Exception as e:
            print(f"Error fetching {symbol}: {e}")
            return {'symbol': symbol, 'error': str(e), 'source': 'error'}


class HamroShareCompanyFetcher:
    """Fetches high-speed company fundamentals directly from HamroShare Next.js RSC streams."""

    def __init__(self):
        self._cache = {}
        self._cache_ttl = 900  # Cache for 15 minutes
        self._headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "RSC": "1"
        }

    def _is_cache_valid(self, key: str) -> bool:
        if key not in self._cache:
            return False
        cached_time = self._cache[key].get('timestamp', 0)
        return (time.time() - cached_time) < self._cache_ttl

    async def get_company_fundamentals(self, symbol: str):
        symbol = symbol.strip().upper()
        cache_key = f'hamro_stock_{symbol}'
        if self._is_cache_valid(cache_key):
            return self._cache[cache_key]['data']

        url = f"https://hamroshare.com.np/company/{symbol}"
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
                resp = await client.get(url, headers=self._headers)

            if resp.status_code != 200:
                return None

            text = resp.text
            if '"isTradeable"' not in text and '"stockListedShares"' not in text:
                return None

            def _search_num(pattern, default=None):
                m = re.search(pattern, text)
                if m:
                    try:
                        return float(m.group(1))
                    except (ValueError, TypeError):
                        pass
                return default

            def _search_str(pattern, default=None):
                m = re.search(pattern, text)
                return m.group(1) if m else default

            report_match = re.search(r'"report":\s*(\{[^}]*"eps":\{[^}]*\}[^}]*\})', text)
            report_data = {}
            if report_match:
                try:
                    report_data = json.loads(report_match.group(1))
                except Exception:
                    pass

            eps_val = None
            eps_qtr = None
            if "eps" in report_data and isinstance(report_data["eps"], dict):
                eps_val = report_data["eps"].get("value")
                eps_qtr = report_data["eps"].get("quarter")
            else:
                eps_val = _search_num(r'"eps":\{"value":([-0-9.]+)')
                eps_qtr = _search_str(r'"eps":\{"value":[-0-9.]+,"quarter":"([^"]+)"\}')

            book_value = report_data.get("bookValue") if report_data.get("bookValue") is not None else _search_num(r'"bookValue":([-0-9.]+)')
            pe_ratio = report_data.get("peRatio") if report_data.get("peRatio") is not None else _search_num(r'"peRatio":([-0-9.]+)')
            pb_ratio = report_data.get("pvb") if report_data.get("pvb") is not None else _search_num(r'"pvb":([-0-9.]+)')
            one_year_yield = report_data.get("oneYearYield") if report_data.get("oneYearYield") is not None else _search_num(r'"oneYearYield":([-0-9.]+)')

            dividend_info = report_data.get("dividend") or {}
            bonus_info = report_data.get("bonus") or {}
            dividend_val = dividend_info.get("value") if isinstance(dividend_info, dict) else None
            bonus_val = bonus_info.get("value") if isinstance(bonus_info, dict) else None

            high_52 = _search_num(r'"fiftyTwoWeekHigh":([-0-9.]+)')
            low_52 = _search_num(r'"fiftyTwoWeekLow":([-0-9.]+)')
            market_cap = _search_num(r'"marketCapitalization":([-0-9.]+)') or _search_num(r'"marketCap":([-0-9.]+)')
            shares_out = _search_num(r'"stockListedShares":([-0-9.]+)') or _search_num(r'"shares":([-0-9.]+)')
            paid_up = _search_num(r'"paidUpCapital":([-0-9.]+)')
            promoter_pct = _search_num(r'"promoterPercentage":([-0-9.]+)')
            public_pct = _search_num(r'"publicPercentage":([-0-9.]+)')
            last_price = _search_num(r'"lastPrice":([-0-9.]+)') or _search_num(r'"ltp":([-0-9.]+)')
            sector_desc = _search_str(r'"sectorDescription":"([^"]+)"') or _search_str(r'"sector":"([^"]+)"')
            company_name = _search_str(r'"name":"([^"]+)"')

            res = {
                'symbol': symbol,
                'name': company_name or symbol,
                'book_value': float(book_value) if book_value is not None else None,
                'eps': float(eps_val) if eps_val is not None else None,
                'eps_info': eps_qtr,
                'pe_ratio': float(pe_ratio) if pe_ratio is not None else None,
                'pb_ratio': float(pb_ratio) if pb_ratio is not None else None,
                'last_traded_price': float(last_price) if last_price is not None else None,
                'market_cap': float(market_cap) if market_cap is not None else None,
                'shares_outstanding': int(shares_out) if shares_out is not None else None,
                'paid_up_capital': float(paid_up) if paid_up is not None else None,
                'promoter_holding': float(promoter_pct) if promoter_pct is not None else None,
                'public_holding': float(public_pct) if public_pct is not None else None,
                '52_week_high': float(high_52) if high_52 is not None else None,
                '52_week_low': float(low_52) if low_52 is not None else None,
                'roe': None,
                'dividend_yield': float(dividend_val) if dividend_val is not None else None,
                'bonus_yield': float(bonus_val) if bonus_val is not None else None,
                'one_year_yield': float(one_year_yield) if one_year_yield is not None else None,
                'sector': sector_desc,
                'source': 'hamroshare',
                'timestamp': datetime.now().isoformat()
            }

            if res['book_value'] is not None or res['last_traded_price'] is not None:
                self._cache[cache_key] = {'data': res, 'timestamp': time.time()}
                return res

            return None
        except Exception as e:
            print(f"[nepse_server] HamroShare company fetch error for {symbol}: {e}")
            return None


class UnifiedFundamentalsFetcher:
    """Fetches stock fundamentals with dual-source fallback (HamroShare -> Merolagani)."""

    def __init__(self):
        self._hamro = HamroShareCompanyFetcher()
        self._merolagani = MerolaganiFetcher()
        self._open_ended = OpenEndedFundFetcher()

    async def get_stock_fundamentals(self, symbol: str):
        symbol = symbol.strip().upper()

        # 0. Check open-ended mutual funds (e.g. NIBLSF)
        if symbol in OPEN_ENDED_MUTUAL_FUNDS:
            try:
                nav_data = await self._open_ended.get_nav_data(symbol)
                if nav_data and nav_data.get('nav') is not None:
                    nav = float(nav_data['nav'])
                    chg = float(nav_data.get('change') or 0.0)
                    return {
                        'symbol': symbol,
                        'company_name': nav_data.get('name') or symbol,
                        'sector': 'Mutual Fund',
                        'last_traded_price': nav,
                        'book_value': nav,
                        'point_change': chg,
                        'percentage_change': float(nav_data.get('change_pct') or 0.0),
                        'nav': nav,
                        'nav_date': nav_data.get('date'),
                        'source': nav_data.get('source', 'nimbacecapital'),
                        'timestamp': datetime.now().isoformat(),
                        'eps': 0.0,
                        'pe_ratio': 0.0,
                        'pb_ratio': 1.0,
                    }
            except Exception as e:
                print(f"[nepse_server] Open-ended fundamentals fetch warning for {symbol}: {e}")

        # 1. Primary: HamroShare (~250ms)
        try:
            hamro_data = await self._hamro.get_company_fundamentals(symbol)
            if hamro_data and (hamro_data.get('book_value') is not None or hamro_data.get('last_traded_price') is not None):
                return hamro_data
        except Exception as e:
            print(f"[nepse_server] HamroShare primary fetch failed for {symbol}: {e}")

        # 2. Secondary: Merolagani fallback
        return await self._merolagani.get_stock_fundamentals(symbol)


# Global instances
open_ended_fetcher = OpenEndedFundFetcher()
nepse_fetcher = NepseDataFetcher()
merolagani_fetcher = UnifiedFundamentalsFetcher()


# Create a thread-safe background asyncio loop
_async_loop = asyncio.new_event_loop()

def _start_async_loop(loop):
    asyncio.set_event_loop(loop)
    try:
        loop.run_forever()
    except Exception as e:
        print(f"Async loop exception: {e}")

_loop_thread = threading.Thread(target=_start_async_loop, args=(_async_loop,), daemon=True)
_loop_thread.start()

def run_async(coro):
    """Run async function in background thread's event loop"""
    future = asyncio.run_coroutine_threadsafe(coro, _async_loop)
    return future.result()


# ============================================================================
# API Routes
# ============================================================================

@app.route('/health')
def health():
    return jsonify({'status': 'ok', 'service': 'nepse-server'})


@app.route('/api/index')
def get_index():
    """Get NEPSE index data"""
    data = run_async(nepse_fetcher.get_nepse_index())
    if data:
        return jsonify(data)
    return jsonify({'error': 'Failed to fetch index'}), 500


@app.route('/api/indices')
def get_indices():
    """Get all indices (main + sub)"""
    data = run_async(nepse_fetcher.get_all_indices())
    return jsonify(data)


@app.route('/api/market-status')
def get_market_status():
    """Get market open/close status"""
    data = run_async(nepse_fetcher.get_market_status())
    return jsonify(data)


@app.route('/api/market-summary')
def get_market_summary():
    """Get full market summary"""
    data = run_async(nepse_fetcher.get_market_summary())
    if not data or data.get('source') == 'error':
        return jsonify(data or {'error': 'Failed to fetch market summary', 'source': 'error'}), 503
    return jsonify(data)


def _enrich_with_live_price(fund: dict | None, symbol: str, live_stocks: dict) -> dict | None:
    """Overlay live market price fields and recompute P/B and P/E ratios from LTP."""
    if not fund or not isinstance(fund, dict):
        return fund

    enriched = dict(fund)
    sym = symbol.strip().upper()
    ls = live_stocks.get(sym) if isinstance(live_stocks, dict) else None
    if isinstance(ls, dict):
        ls_ltp = ls.get('ltp')
        if isinstance(ls_ltp, (int, float)) and ls_ltp > 0:
            enriched['last_traded_price'] = ls_ltp
        enriched['point_change'] = ls.get('change', 0)
        enriched['percentage_change'] = ls.get('change_pct', 0)
        enriched['volume'] = ls.get('volume', 0)
        enriched['52_week_high'] = enriched.get('52_week_high') or ls.get('high')
        enriched['52_week_low'] = enriched.get('52_week_low') or ls.get('low')

    ltp = enriched.get('last_traded_price')
    bv = enriched.get('book_value')
    eps = enriched.get('eps')
    if isinstance(ltp, (int, float)) and ltp > 0:
        if isinstance(bv, (int, float)) and bv > 0:
            enriched['pb_ratio'] = round(ltp / bv, 2)
        if isinstance(eps, (int, float)) and eps > 0:
            enriched['pe_ratio'] = round(ltp / eps, 2)

    return enriched


@app.route('/api/stock/<symbol>')
def get_stock(symbol: str):
    """Get stock fundamentals from Merolagani / HamroShare / OpenEnded"""
    sym = symbol.strip().upper()
    data = run_async(merolagani_fetcher.get_stock_fundamentals(sym))
    try:
        live_stocks = run_async(nepse_fetcher.get_live_market()) or {}
    except Exception as e:
        print(f"[nepse_server] Live market lookup failed for {sym}: {e}")
        live_stocks = {}
    return jsonify(_enrich_with_live_price(data, sym, live_stocks))


@app.route('/api/nav/<symbol>')
def get_fund_nav(symbol: str):
    """Get live NAV and fund metadata for open-ended mutual funds"""
    data = run_async(open_ended_fetcher.get_nav_data(symbol.upper().strip()))
    if data:
        return jsonify(data)
    return jsonify({'error': f'NAV data unavailable for {symbol}'}), 404


@app.route('/api/live-market')
def get_live_market():
    """Get real-time prices for all 345 NEPSE-listed stocks in one call"""
    stocks = run_async(nepse_fetcher.get_live_market())
    return jsonify({'count': len(stocks), 'stocks': stocks, 'source': 'hamroshare'})


@app.route('/api/nepse/all-stocks')
def get_all_stocks():
    """Get all listed securities (950+) from HamroShare"""
    stocks = run_async(nepse_fetcher.get_all_securities())
    return jsonify({'count': len(stocks), 'stocks': stocks, 'source': 'hamroshare'})


@app.route('/api/investment/ipos')
def get_investment_ipos():
    """Get upcoming and active corporate issues (IPOs, Right Shares, Mutual Funds)"""
    ipos = run_async(nepse_fetcher.get_ipos())
    return jsonify({'count': len(ipos), 'issues': ipos, 'source': 'hamroshare'})


@app.route('/api/market/high-low-scanner')
def get_hl_scanner():
    """Get 52-week High/Low breakout scanner rows"""
    rows = run_async(nepse_fetcher.get_high_low_scanner())
    return jsonify({'count': len(rows), 'rows': rows, 'source': 'hamroshare'})



@app.route('/api/stocks')
def get_stocks():
    """Get multiple stock fundamentals and live prices"""
    symbols = request.args.get('symbols', '').split(',')
    symbols = [s.strip().upper() for s in symbols if s.strip()]
    
    if not symbols:
        return jsonify({'error': 'No symbols provided'}), 400
    
    try:
        live_stocks = run_async(nepse_fetcher.get_live_market()) or {}
    except Exception as e:
        print(f"[nepse_server] Live market lookup failed for /api/stocks: {e}")
        live_stocks = {}

    async def fetch_one(s):
        try:
            fund = await merolagani_fetcher.get_stock_fundamentals(s)
        except Exception as e:
            print(f"[nepse_server] Error fetching fundamentals for {s}: {e}")
            return {'symbol': s, 'error': str(e), 'source': 'error'}
        return _enrich_with_live_price(fund, s, live_stocks)
    
    async def fetch_all():
        tasks = [fetch_one(s) for s in symbols]
        return await asyncio.gather(*tasks)
    
    results = run_async(fetch_all())
    return jsonify({'stocks': results})


# ============================================================================
# Manual Dividends API
# ============================================================================

DIVIDENDS_DB_PATH = os.path.join(os.path.dirname(__file__), "db", "manual_dividends.json")

def load_dividends_db():
    try:
        with open(DIVIDENDS_DB_PATH, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        default_db = {"entries": []}
        save_dividends_db(default_db)
        return default_db
    except Exception as e:
        print(f"Error loading dividends DB: {e}")
        return {"entries": []}

def _atomic_write_json(file_path: str, data: dict, indent: int = 2, ensure_ascii: bool = True):
    """Write data to a temporary file in the same directory and atomically replace destination."""
    dir_name = os.path.dirname(file_path)
    os.makedirs(dir_name, exist_ok=True)
    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=dir_name, delete=False, encoding="utf-8") as tf:
            json.dump(data, tf, indent=indent, ensure_ascii=ensure_ascii)
            tf.flush()
            os.fsync(tf.fileno())
            tmp_name = tf.name
        os.replace(tmp_name, file_path)
        tmp_name = None
    finally:
        if tmp_name and os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass

def save_dividends_db(data):
    _atomic_write_json(DIVIDENDS_DB_PATH, data, indent=2, ensure_ascii=False)

@app.route('/api/manual-dividends', methods=['GET', 'POST', 'OPTIONS'])
def handle_manual_dividends():
    if request.method == 'OPTIONS':
        return '', 200
        
    if request.method == 'GET':
        db = load_dividends_db()
        return jsonify(db)
        
    if request.method == 'POST':
        data = request.get_json() or {}
        if 'entries' not in data:
            return jsonify({'error': 'Invalid data. Required: entries list'}), 400
        
        save_dividends_db(data)
        return jsonify(data)

@app.route('/api/manual-dividends/add', methods=['POST'])
def add_manual_dividend():
    data = request.get_json() or {}
    symbol = data.get("symbol")
    if not symbol:
        return jsonify({'error': 'Symbol is required'}), 400
        
    db = load_dividends_db()
    db["entries"].insert(0, data)
    save_dividends_db(db)
    return jsonify(db)

@app.route('/api/manual-dividends/<id>', methods=['PUT', 'DELETE'])
def update_or_delete_manual_dividend(id):
    db = load_dividends_db()
    
    if request.method == 'PUT':
        updated_data = request.get_json() or {}
        found = False
        for i, entry in enumerate(db["entries"]):
            if entry.get("id") == id:
                db["entries"][i].update(updated_data)
                found = True
                break
        
        if not found:
            return jsonify({'error': f'Entry {id} not found'}), 404
            
        save_dividends_db(db)
        return jsonify(db)
        
    if request.method == 'DELETE':
        original_len = len(db["entries"])
        db["entries"] = [e for e in db["entries"] if e.get("id") != id]
        
        if len(db["entries"]) == original_len:
            return jsonify({'error': f'Entry {id} not found'}), 404
            
        save_dividends_db(db)
        return jsonify(db)


# ============================================================================
# Auto Dividends API (NepaliPaisa scraper + portfolio impact)
# ============================================================================

DIVIDEND_DATA_PATH = os.path.join(os.path.dirname(__file__), "db", "dividend_data.json")
PORTFOLIO_PATH = os.path.join(os.path.dirname(__file__), "db", "portfolio.json")

DIVIDEND_TAX_RATE = 0.05  # Nepal: 5% final withholding on dividends (cash + bonus face value)
MUTUAL_FUND_SYMBOLS = {"CSY", "CSBY", "KDBY", "MMF1", "NBF3", "NIBLSF", "NMBSBFE"}


def _load_json_file(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception as e:
        print(f"[nepse_server] Error reading {path}: {e}")
        return default


def _paid_up_value(symbol):
    return 10 if symbol.upper() in MUTUAL_FUND_SYMBOLS else 100


def _is_free_share_txn(txn):
    """Rows recording shares received without paying cash (bonus shares, fund units paid
    as a dividend). tools/import_meroshare_history.py writes these with such a source."""
    source = str(txn.get("source") or "").lower()
    return "bonus" in source or "dividend-reinvestment" in source or "dividend-units" in source


def _shares_held_at(transactions, symbol, as_of_date, fallback_qty, exclusive=False):
    """Replay BUY/RIGHT/BONUS/SELL transactions to estimate shares held on a past date,
    since buying more since then shouldn't inflate a historical dividend/right share.
    Falls back to today's total only when there's no transaction history at
    all for this symbol (e.g. IPO/mutual-fund lots never logged as
    transactions), where today's total already reflects what was always
    held. If the symbol DOES have logged transactions but all of them are
    after as_of_date (bought post-closure), the correct answer is 0 shares
    held then - NOT a fallback to today's total, which would wrongly credit
    a dividend/right share for shares bought after the book closure.

    When `exclusive=True`, only transactions strictly before `as_of_date`
    (`date < as_of_date`) are included (used for right-share book closure
    eligibility, since shares must be held before book closure day)."""
    symbol_upper = (symbol or "").upper()
    all_for_symbol = [t for t in transactions if (t.get("symbol") or "").upper() == symbol_upper]
    if not all_for_symbol:
        return fallback_qty
    as_of = (as_of_date or "")[:10]
    if exclusive:
        relevant = [t for t in all_for_symbol if (t.get("date", "") or "")[:10] < as_of]
    else:
        relevant = [t for t in all_for_symbol if (t.get("date", "") or "")[:10] <= as_of]
    qty = 0.0
    for t in relevant:
        t_type = (t.get("type") or "").upper()
        if t_type in ("BUY", "RIGHT", "BONUS"):
            sign = 1
        elif t_type == "SELL":
            sign = -1
        else:
            continue
        qty += sign * float(t.get("quantity", 0))
    return qty


def _all_fy_bonus_events(symbol, dividend_db, manual_db):
    """Merge auto-scraped and manual dividend records across EVERY fiscal year
    on record for this symbol - manual override takes precedence over auto for
    a given FY, same precedence compute_portfolio_dividends uses for the
    currently selected FY, just applied to all of them at once. Without this,
    the bonus timeline would silently ignore any year the user corrected or
    added by hand (e.g. CHCL 081-082's manual 8% override), since NepaliPaisa's
    scrape doesn't know about those. Disabled manual entries (superseded by the
    automatic calc - see disabledReason) are skipped, matching the main loop."""
    manual_by_fy = {}
    for e in manual_db.get("entries", []):
        if e.get("disabled") or (e.get("symbol", "") or "").upper() != symbol:
            continue
        manual_by_fy[(e.get("fiscalYear") or "").strip()] = e

    auto_by_fy = {d.get("fiscalYear"): d for d in dividend_db.get(symbol, {}).get("dividends", [])}

    events = []
    for fy in set(auto_by_fy) | set(manual_by_fy):
        auto = auto_by_fy.get(fy)
        manual = manual_by_fy.get(fy)
        # No real book closure on record (manual-only entry, or an unmatched
        # auto stub) - approximate with the end of this FY's receiving window,
        # the same fallback compute_portfolio_dividends uses for eligibility.
        date = (auto or {}).get("bookClosureDateAD") or _fy_receive_window(fy)[1]
        override = manual.get("bonusSharesReceived") if manual else None
        bonus_pct = float(manual.get("bonusPercent", 0)) if manual else float((auto or {}).get("bonusPercent", 0) or 0)
        if override is not None:
            events.append((date, None, float(override), fy))
        elif bonus_pct > 0:
            events.append((date, bonus_pct, None, fy))
    events.sort(key=lambda e: e[0])
    return events


def _bonus_share_growth_timeline(symbol, transactions, dividend_db, manual_db, current_qty, date_added, today):
    """Track CUMULATIVE bonus shares received via dividends only - isolated
    from ordinary buy/sell activity. Total share count (purchases + bonuses)
    is a portfolio-holdings concern (see HoldingsTable on the home page,
    which already owns that story from transaction history); the Dividends
    page's Share Growth column should answer one narrower question: how many
    shares has this stock actually handed me for free over the years?

    Each event's bonus is computed against the real total held right before
    that book closure (transaction-based shares plus bonus shares already
    credited by then), floored to whole shares - the same math used for the
    per-FY dividend calc above. Bonus events from before the holder actually
    owned the stock are excluded (using the first real transaction date, or
    dateAdded when there's no transaction history at all) - otherwise a
    decades-old serial bonus-payer like NABIL or CHCL would drag the timeline
    back over a decade of flat, pre-ownership zeros. Symbols with no bonus
    dividends on record (cash-only payers, mutual funds) return an empty
    timeline, rendered as "-" by ShareSparkline rather than a misleading
    flat line."""
    events = [e for e in _all_fy_bonus_events(symbol, dividend_db, manual_db) if e[0] <= today]
    if not events:
        return []

    sym_txns = [t for t in transactions
                if t.get("symbol", "").upper() == symbol and (t.get("date", "") or "")[:10]]
    if sym_txns:
        ownership_start = min(t["date"][:10] for t in sym_txns)
    else:
        ownership_start = date_added or events[0][0]
    events = [e for e in events if e[0] >= ownership_start]
    if not events:
        return []

    cumulative_bonus = 0
    timeline = [{"date": events[0][0], "shares": 0}]
    for date, bpct, override, fy in events:
        if override is not None:
            granted = int(override)
        else:
            # Bonus shares that are logged as transaction rows (imported from MeroShare
            # history) are left out here: this timeline adds its own running bonus total,
            # so counting those rows too would double them.
            held_from_txns = _shares_held_at(
                [t for t in transactions if not _is_free_share_txn(t)], symbol, date, current_qty)
            base = held_from_txns + cumulative_bonus
            granted = int(base * bpct / 100.0)
        cumulative_bonus += granted
        # fiscalYear/gain let the UI show "FY 080-081: +3 shares" on hover,
        # instead of just a bare cumulative total the user has to do the
        # subtraction on themselves to sanity-check against what they recall
        # actually receiving each year.
        timeline.append({"date": date, "shares": cumulative_bonus, "fiscalYear": fy, "gain": granted})

    if timeline[-1]["date"] < today:
        timeline.append({"date": today, "shares": cumulative_bonus})
    return timeline


def _fy_receive_window(fy):
    """Profit-year FY '081-082' dividends are distributed in FY 082-083.
    Return the approximate AD window (start, end) of that receiving year.
    BS year Y starts ~July 17 of AD year Y-57 (e.g., 2082-04-01 BS = 2025-07-17 AD)."""
    try:
        second = int(fy.split("-")[1])          # 082
        ad_start_year = 2000 + second - 57      # 2082 BS -> 2025 AD
        return f"{ad_start_year}-07-17", f"{ad_start_year + 1}-07-16"
    except Exception:
        return "1900-01-01", "2999-12-31"


def _historical_dividend_trend(symbol, transactions, dividend_db, manual_db, current_qty, current_fy):
    """Builds a chronological multi-year dividend payout trend for the symbol.
    Includes declared percentages (bonus/cash/total) and computed earnings based
    on holding quantity at each point in time. Used to power the inline area sparkline chart."""
    auto_by_fy = {d.get("fiscalYear"): d for d in dividend_db.get(symbol, {}).get("dividends", []) if d.get("fiscalYear")}
    manual_by_fy = {e.get("fiscalYear"): e for e in manual_db.get("entries", [])
                    if e.get("symbol", "").upper() == symbol and not e.get("disabled") and e.get("fiscalYear")}

    all_fys = set(auto_by_fy.keys()) | set(manual_by_fy.keys())
    if not all_fys:
        return []

    def fy_sort_key(fy_str):
        try:
            return int(fy_str.split("-")[0].strip())
        except Exception:
            return 0

    sorted_fys = sorted(list(all_fys), key=fy_sort_key)
    recent_fys = sorted_fys[-8:] if len(sorted_fys) > 8 else sorted_fys

    paid_up = _paid_up_value(symbol)
    points = []
    for f in recent_fys:
        m = manual_by_fy.get(f)
        a = auto_by_fy.get(f)
        bp = float(m.get("bonusPercent", 0) if m else (a.get("bonusPercent", 0) if a else 0))
        cp = float(m.get("cashPercent", 0) if m else (a.get("cashPercent", 0) if a else 0))
        tp = round(bp + cp, 4)
        bc_ad = (a or {}).get("bookClosureDateAD", "")
        bc_bs = (a or {}).get("bookClosureDateBS", "")

        date_for_held = bc_ad or _fy_receive_window(f)[1]
        held_qty = _shares_held_at(transactions, symbol, date_for_held, current_qty) if transactions else current_qty

        earned_bonus = int(held_qty * bp / 100.0) if held_qty > 0 else 0
        earned_cash = round(held_qty * paid_up * cp / 100.0 * (1 - DIVIDEND_TAX_RATE), 2) if held_qty > 0 else 0.0

        points.append({
            "fiscalYear": f,
            "bonusPercent": bp,
            "cashPercent": cp,
            "totalPercent": tp,
            "heldQty": held_qty,
            "receivedBonus": earned_bonus,
            "receivedCash": earned_cash,
            "bookClosureDateAD": bc_ad,
            "bookClosureDateBS": bc_bs,
            "isCurrentFy": (f == current_fy),
        })
    return points


def _normalize_fy(fy_str):
    try:
        parts = str(fy_str).split('-')
        if len(parts) == 2:
            p1 = int(parts[0])
            if p1 < 100:
                p1 += 2000
            return p1
    except Exception:
        pass
    return 0


DEFAULT_DIVIDEND_FY = "082-083"


def compute_portfolio_dividends(fy=DEFAULT_DIVIDEND_FY):
    """For each holding: merge auto-scraped + manual dividend data for the given
    profit fiscal year (or 'latest' for the newest declared dividend across all years),
    compute received bonus shares & cash (gross/net), and a share-count timeline for
    the receiving year (compounding sparkline).

    Special fy values:
      'all' / 'cumulative' / 'lifetime' — returns accumulated totals across every
      fiscal year that has dividend data (no per-company breakdown in companies[]).
    """
    if not fy or str(fy).lower() in ("recent", "current"):
        fy = DEFAULT_DIVIDEND_FY

    if str(fy).lower() in ("all", "cumulative", "lifetime"):
        # Accumulate cash dividends across every fiscal year in the database.
        # Used by the Home page summary card to show all-time accumulated income.
        dividend_db = _load_json_file(DIVIDEND_DATA_PATH, {})
        manual_db = load_dividends_db()

        all_fys: set = set()
        for _sym, data in dividend_db.items():
            for d in data.get("dividends", []):
                if d.get("fiscalYear"):
                    all_fys.add(d["fiscalYear"])
        for e in manual_db.get("entries", []):
            if not e.get("disabled") and e.get("fiscalYear"):
                all_fys.add(e["fiscalYear"])

        agg = {
            "cashGross": 0.0,
            "cashNet": 0.0,
            "bonusShares": 0,
            "bonusTaxDue": 0.0,
            "companiesPaying": 0,
            "fyCount": 0,
        }
        for single_fy in all_fys:
            res = compute_portfolio_dividends(single_fy)
            t = res["totals"]
            if t["companiesPaying"] > 0:
                agg["cashGross"] += t["cashGross"]
                agg["cashNet"] += t["cashNet"]
                agg["bonusShares"] += t["bonusShares"]
                agg["bonusTaxDue"] += t["bonusTaxDue"]
                # companiesPaying is not strictly additive across FYs (same
                # company pays in multiple years), so track FY count instead.
                agg["fyCount"] += 1

        for k in ("cashGross", "cashNet", "bonusTaxDue"):
            agg[k] = round(agg[k], 2)

        return {
            "fiscalYear": "all",
            "receiveWindow": {"start": "", "end": ""},
            "taxRate": DIVIDEND_TAX_RATE,
            "totals": agg,
            "companies": [],  # per-company breakdown not returned for 'all' mode
        }

    # Assumption (documented in UI): portfolio.json quantity is the pre-bonus
    # quantity; announced bonus shares are shown as additions on top of it.
    # Manual entries (same symbol + fiscalYear) override auto data.
    portfolio = _load_json_file(PORTFOLIO_PATH, {"holdings": []})
    dividend_db = _load_json_file(DIVIDEND_DATA_PATH, {})
    manual_db = load_dividends_db()
    today = datetime.now().strftime("%Y-%m-%d")
    is_latest_mode = (fy or "").strip().lower() in ("latest", "all", "")

    active_manual_by_symbol = {}
    for e in manual_db.get("entries", []):
        if e.get("disabled"):
            # Parked, not deleted (see "disabledReason" on the entry) - excluded
            # from the auto+manual merge so the automatic calc takes over.
            continue
        sym = e.get("symbol", "").upper()
        if is_latest_mode:
            cur = active_manual_by_symbol.get(sym)
            if not cur or _normalize_fy(e.get("fiscalYear", "")) > _normalize_fy(cur.get("fiscalYear", "")):
                active_manual_by_symbol[sym] = e
        elif (e.get("fiscalYear") or "").strip() == fy:
            active_manual_by_symbol[sym] = e

    companies = []
    totals = {"cashGross": 0.0, "cashNet": 0.0, "bonusShares": 0, "bonusTaxDue": 0.0, "companiesPaying": 0}

    for h in portfolio.get("holdings", []):
        symbol = h["symbol"].upper()
        qty = float(h.get("quantity", 0))
        paid_up = _paid_up_value(symbol)

        auto_list = dividend_db.get(symbol, {}).get("dividends", [])
        manual_entry = active_manual_by_symbol.get(symbol)

        if is_latest_mode:
            sorted_auto = sorted(
                auto_list,
                key=lambda d: (_normalize_fy(d.get("fiscalYear", "")), d.get("announcementDateAD", "") or d.get("bookClosureDateAD", "")),
                reverse=True
            )
            latest_auto = sorted_auto[0] if sorted_auto else None

            if manual_entry and latest_auto:
                man_fy = _normalize_fy(manual_entry.get("fiscalYear", ""))
                auto_fy = _normalize_fy(latest_auto.get("fiscalYear", ""))
                if auto_fy > man_fy:
                    auto = latest_auto
                    manual = None
                    company_fy = latest_auto.get("fiscalYear", "")
                else:
                    manual = manual_entry
                    auto = latest_auto if latest_auto.get("fiscalYear") == manual_entry.get("fiscalYear") else None
                    company_fy = manual_entry.get("fiscalYear", "")
            elif manual_entry:
                manual = manual_entry
                auto = None
                company_fy = manual_entry.get("fiscalYear", "")
            elif latest_auto:
                auto = latest_auto
                manual = None
                company_fy = latest_auto.get("fiscalYear", "")
            else:
                continue
        else:
            company_fy = fy
            auto = next((d for d in auto_list if d.get("fiscalYear") == fy), None)
            manual = manual_entry

            if not auto and not manual:
                continue

        win_start, win_end = _fy_receive_window(company_fy)
        date_added = h.get("dateAdded", "")
        book_closure = (auto or {}).get("bookClosureDateAD", "")
        transactions = portfolio.get("transactions", [])
        has_txn_history = any(t.get("symbol", "").upper() == symbol for t in transactions)

        if is_latest_mode:
            calc_qty = qty
        else:
            eligibility_date = book_closure or win_end
            calc_qty = _shares_held_at(transactions, symbol, eligibility_date, qty) if (book_closure or has_txn_history) else qty

            # SMART FILTER: skip if not actually holding shares by the book closure
            # date (or, absent one, by the end of the FY's receiving window).
            if not manual:
                if has_txn_history:
                    if calc_qty <= 0:
                        continue
                elif date_added and eligibility_date < date_added:
                    continue

        bonus_pct = float(manual.get("bonusPercent", 0)) if manual else float(auto.get("bonusPercent", 0))
        cash_pct = float(manual.get("cashPercent", 0)) if manual else float(auto.get("cashPercent", 0))

        manual_bonus_override = manual.get("bonusSharesReceived") if manual else None
        if manual_bonus_override is not None:
            bonus_shares_exact = float(manual_bonus_override)
            bonus_shares = int(bonus_shares_exact)
            fraction_cash = 0.0
        else:
            bonus_shares_exact = calc_qty * bonus_pct / 100.0
            bonus_shares = int(bonus_shares_exact)
            fraction_cash = (bonus_shares_exact - bonus_shares) * paid_up

        manual_cash_income = float(manual.get("cashIncome", 0)) if (manual and manual.get("cashIncome") is not None) else None
        if manual_cash_income is not None and manual_cash_income > 0:
            cash_gross = manual_cash_income
        else:
            cash_gross = calc_qty * paid_up * cash_pct / 100.0 + fraction_cash

        cash_net = cash_gross * (1 - DIVIDEND_TAX_RATE)
        bonus_tax_due = bonus_shares_exact * paid_up * DIVIDEND_TAX_RATE

        if not book_closure:
            status = "book-closed" if (manual and not auto) else "announced"
        elif book_closure <= today:
            status = "book-closed"
        else:
            status = "book-closure-upcoming"

        timeline = _bonus_share_growth_timeline(symbol, transactions, dividend_db, manual_db, qty, date_added, today)
        trend = _historical_dividend_trend(symbol, transactions, dividend_db, manual_db, qty, company_fy)

        companies.append({
            "symbol": symbol,
            "companyName": h.get("company") or dividend_db.get(symbol, {}).get("companyName", ""),
            "quantity": qty,
            "paidUpValue": paid_up,
            "fiscalYear": company_fy,
            "bonusPercent": bonus_pct,
            "cashPercent": cash_pct,
            "totalPercent": bonus_pct + cash_pct,
            "bookClosureDateAD": book_closure,
            "bookClosureDateBS": (auto or {}).get("bookClosureDateBS", ""),
            "status": status,
            "source": "manual-override" if (manual and auto) else ("manual" if manual else "auto"),
            "received": {
                "bonusShares": bonus_shares,
                "bonusSharesExact": round(bonus_shares_exact, 4),
                "cashGross": round(cash_gross, 2),
                "cashNet": round(cash_net, 2),
                "bonusTaxDue": round(bonus_tax_due, 2),
                "manualCashIncome": manual_cash_income,
            },
            "shareTimeline": timeline,
            "dividendTrend": trend,
        })

        totals["cashGross"] += cash_gross
        totals["cashNet"] += cash_net
        totals["bonusShares"] += bonus_shares
        totals["bonusTaxDue"] += bonus_tax_due
        totals["companiesPaying"] += 1

    for k in ("cashGross", "cashNet", "bonusTaxDue"):
        totals[k] = round(totals[k], 2)
    companies.sort(key=lambda c: c["totalPercent"], reverse=True)
    win_start_res, win_end_res = ("", "") if is_latest_mode else _fy_receive_window(fy)
    return {"fiscalYear": fy, "receiveWindow": {"start": win_start_res, "end": win_end_res},
            "taxRate": DIVIDEND_TAX_RATE, "totals": totals, "companies": companies}


@app.route('/api/dividends/portfolio', methods=['GET'])
def get_portfolio_dividends():
    """Merged auto+manual dividend view with computed portfolio impact."""
    fy = request.args.get('fy') or DEFAULT_DIVIDEND_FY
    if str(fy).lower() in ('recent', 'current'):
        fy = DEFAULT_DIVIDEND_FY
    try:
        return jsonify(compute_portfolio_dividends(fy))
    except Exception:
        print(f"[nepse_server] portfolio dividends error: {traceback.format_exc()}")
        return jsonify({'error': 'Failed to compute portfolio dividends'}), 500


@app.route('/api/dividends/data', methods=['GET'])
def get_dividend_data():
    """Raw scraped dividend announcements (db/dividend_data.json)."""
    return jsonify(_load_json_file(DIVIDEND_DATA_PATH, {}))


@app.route('/api/dividends/history/<symbol>', methods=['GET'])
def get_dividend_history(symbol: str):
    """Automated dividend history for a specific symbol."""
    symbol = symbol.upper()
    dividend_db = _load_json_file(DIVIDEND_DATA_PATH, {})
    
    auto_data = dividend_db.get(symbol, {}).get("dividends", [])
    history = []
    
    for d in auto_data:
        fy = d.get("fiscalYear")
        if fy:
            history.append({
                "fiscalYear": fy,
                "bonusPercent": float(d.get("bonusPercent", 0)),
                "cashPercent": float(d.get("cashPercent", 0)),
                "totalPercent": float(d.get("totalPercent", 0)),
                "bookClosureDateAD": d.get("bookClosureDateAD", ""),
                "bookClosureDateBS": d.get("bookClosureDateBS", ""),
                "status": d.get("status", ""),
                "source": d.get("source", "auto")
            })
            
    def normalize_fy(fy_str):
        try:
            parts = fy_str.split('-')
            if len(parts) == 2:
                p1 = int(parts[0])
                if p1 < 100: p1 += 2000
                return p1
        except:
            pass
        return 0
        
    history.sort(key=lambda x: normalize_fy(x["fiscalYear"]), reverse=True)
    
    return jsonify({
        "symbol": symbol,
        "companyName": dividend_db.get(symbol, {}).get("companyName", ""),
        "history": history
    })


@app.route('/api/dividends/refresh', methods=['POST', 'OPTIONS'])
def refresh_dividends():
    """Run tools/scrape_dividends.py to fetch latest announcements for all holdings."""
    if request.method == 'OPTIONS':
        return '', 204
    try:
        python = sys.executable
        project_root = os.path.dirname(os.path.abspath(__file__))
        print("[nepse_server] Refreshing dividend announcements...")
        res = subprocess.run(
            [python, "tools/scrape_dividends.py"],
            capture_output=True, text=True, cwd=project_root, timeout=180
        )
        if res.returncode not in (0, 2):  # 2 = partial (some symbols failed)
            detail = res.stderr or res.stdout or "No output"
            print(f"[nepse_server] Dividend refresh failed: {detail}")
            return jsonify({'error': 'Dividend refresh failed', 'details': detail}), 500
        return jsonify({
            'message': 'Dividend announcements refreshed',
            'partial': res.returncode == 2,
            'log': (res.stdout or "")[-2000:],
        })
    except subprocess.TimeoutExpired:
        return jsonify({'error': 'Dividend refresh timed out'}), 504
    except Exception as e:
        print(f"[nepse_server] Dividend refresh error: {traceback.format_exc()}")
        return jsonify({'error': 'Dividend refresh failed', 'details': str(e)}), 500


# ============================================================================
# Right Shares API (Manual overrides + HamroShare scraper + portfolio impact)
# ============================================================================

RIGHT_SHARES_DATA_PATH = os.path.join(os.path.dirname(__file__), "db", "right_shares.json")
MANUAL_RIGHT_SHARES_DB_PATH = os.path.join(os.path.dirname(__file__), "db", "manual_right_shares.json")

_RIGHT_SHARE_STATUS_PRIORITY = {
    "open-now": 0,
    "book-closed-pending-open": 1,
    "book-closure-upcoming": 2,
    "closed-pending-allotment": 3,
    "announced": 4,
    "allotted": 5,
}


def load_manual_right_shares_db():
    """Load manual right share overrides from db/manual_right_shares.json."""
    try:
        with open(MANUAL_RIGHT_SHARES_DB_PATH, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        default_db = {"entries": []}
        save_manual_right_shares_db(default_db)
        return default_db
    except Exception as e:
        print(f"Error loading manual right shares DB: {e}")
        return {"entries": []}


def save_manual_right_shares_db(data):
    """Persist manual right share overrides to db/manual_right_shares.json."""
    os.makedirs(os.path.dirname(MANUAL_RIGHT_SHARES_DB_PATH), exist_ok=True)
    with open(MANUAL_RIGHT_SHARES_DB_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


@app.route('/api/manual-right-shares', methods=['GET', 'POST', 'OPTIONS'])
def handle_manual_right_shares():
    if request.method == 'OPTIONS':
        return '', 200
    if request.method == 'GET':
        return jsonify(load_manual_right_shares_db())
    data = request.get_json() or {}
    if 'entries' not in data:
        return jsonify({'error': 'Invalid data. Required: entries list'}), 400
    save_manual_right_shares_db(data)
    return jsonify(data)


@app.route('/api/manual-right-shares/add', methods=['POST', 'OPTIONS'])
def add_manual_right_share():
    if request.method == 'OPTIONS':
        return '', 200
    data = request.get_json() or {}
    symbol = (data.get("symbol") or "").strip().upper()
    if not symbol:
        return jsonify({'error': 'Symbol is required'}), 400

    entry = dict(data)
    entry["symbol"] = symbol
    if not entry.get("id"):
        entry["id"] = f"{symbol}-{uuid.uuid4().hex[:10]}"
    if entry.get("ratioRaw") and not entry.get("ratio"):
        entry["ratio"] = parse_right_ratio(entry["ratioRaw"])
    if not entry.get("issueId"):
        ratio_id = (entry.get("ratioRaw") or "").strip().replace(" ", "") or "na"
        date_id = (
            (entry.get("bookClosureDateAD") or "").strip()
            or (entry.get("openingDateAD") or "").strip()
            or "tba"
        )
        entry["issueId"] = f"{symbol}_{date_id}_{ratio_id}"

    db = load_manual_right_shares_db()
    db.setdefault("entries", []).insert(0, entry)
    save_manual_right_shares_db(db)
    return jsonify(db)


@app.route('/api/manual-right-shares/<id>', methods=['PUT', 'DELETE', 'OPTIONS'])
def update_or_delete_manual_right_share(id):
    if request.method == 'OPTIONS':
        return '', 200
    db = load_manual_right_shares_db()
    entries = db.setdefault("entries", [])

    if request.method == 'PUT':
        updated_data = request.get_json() or {}
        found = False
        for i, entry in enumerate(entries):
            if entry.get("id") == id:
                patch = dict(updated_data)
                if "symbol" in patch and patch["symbol"]:
                    patch["symbol"] = str(patch["symbol"]).strip().upper()
                if patch.get("ratioRaw") and "ratio" not in patch:
                    patch["ratio"] = parse_right_ratio(patch["ratioRaw"])
                entries[i].update(patch)
                found = True
                break
        if not found:
            return jsonify({'error': f'Entry {id} not found'}), 404
        save_manual_right_shares_db(db)
        return jsonify(db)

    original_len = len(entries)
    db["entries"] = [e for e in entries if e.get("id") != id]
    if len(db["entries"]) == original_len:
        return jsonify({'error': f'Entry {id} not found'}), 404
    save_manual_right_shares_db(db)
    return jsonify(db)


def _merge_symbol_right_issues(auto_list: list[dict], manual_list: list[dict]) -> list[tuple[dict, bool]]:
    """Merge auto-scraped and active manual right-share issues for one symbol.

    Manual entries override auto entries when `issueId` or
    `(bookClosureDateAD, ratioRaw)` matches. Returns `(issue_dict, is_manual)` pairs.
    """
    merged: list[tuple[dict, bool]] = []
    matched_manual_indices: set[int] = set()

    for auto_issue in auto_list:
        auto_id = auto_issue.get("issueId") or ""
        auto_bc = (auto_issue.get("bookClosureDateAD") or "").strip()
        auto_ratio_raw = (auto_issue.get("ratioRaw") or "").strip()

        override_idx = None
        for idx, m in enumerate(manual_list):
            if idx in matched_manual_indices:
                continue
            m_id = m.get("issueId") or ""
            m_bc = (m.get("bookClosureDateAD") or "").strip()
            m_ratio_raw = (m.get("ratioRaw") or "").strip()
            if (auto_id and m_id and m_id == auto_id) or (
                auto_bc and m_bc == auto_bc and m_ratio_raw.replace(" ", "") == auto_ratio_raw.replace(" ", "")
            ):
                override_idx = idx
                break

        if override_idx is not None:
            matched_manual_indices.add(override_idx)
            m = manual_list[override_idx]
            combined = dict(auto_issue)
            for k, v in m.items():
                if v not in (None, ""):
                    combined[k] = v
            combined["source"] = "manual-override"
            merged.append((combined, True))
        else:
            copy_auto = dict(auto_issue)
            copy_auto.setdefault("source", "hamroshare")
            merged.append((copy_auto, False))

    for idx, m in enumerate(manual_list):
        if idx not in matched_manual_indices:
            copy_m = dict(m)
            copy_m["source"] = "manual"
            merged.append((copy_m, True))

    return merged


def _match_right_transactions(
    transactions: list[dict],
    symbol: str,
    issue_id: str,
    book_closure: str,
    listing_date: str,
) -> tuple[bool, float, str]:
    """Find logged RIGHT transactions corresponding to a right-share issue."""
    right_txns = [
        t for t in transactions
        if (t.get("type") or "").upper() == "RIGHT"
        and (t.get("symbol") or "").upper() == symbol
    ]
    if not right_txns:
        return False, 0.0, ""

    matched = [t for t in right_txns if issue_id and t.get("issueId") == issue_id]
    if not matched and book_closure:
        for t in right_txns:
            if t.get("issueId") and issue_id and t.get("issueId") != issue_id:
                continue
            tx_date = (t.get("date") or "")[:10]
            if tx_date >= book_closure and (not listing_date or tx_date <= listing_date):
                matched.append(t)

    if not matched:
        return False, 0.0, ""

    total_qty = sum(float(t.get("quantity", 0)) for t in matched)
    allotted_qty = int(total_qty) if total_qty.is_integer() else round(total_qty, 4)
    allotted_date = max(((t.get("date") or "")[:10] for t in matched), default="")
    return True, allotted_qty, allotted_date


def _determine_right_share_status(
    allotted: bool,
    book_closure: str,
    opening_date: str,
    closing_date: str,
    today: str,
) -> str:
    """Determine lifecycle status for a right-share issue as of `today` (YYYY-MM-DD)."""
    if allotted:
        return "allotted"
    if opening_date and (
        (closing_date and opening_date <= today <= closing_date)
        or (not closing_date and opening_date <= today)
    ):
        return "open-now"
    if closing_date and closing_date < today:
        return "closed-pending-allotment"
    if book_closure and book_closure <= today:
        return "book-closed-pending-open"
    if book_closure and book_closure > today:
        return "book-closure-upcoming"
    return "announced"


def compute_portfolio_right_shares(today: str | None = None):
    """Compute eligible right-share entitlements and application costs for all holdings."""
    portfolio = _load_json_file(PORTFOLIO_PATH, {"holdings": [], "transactions": []})
    right_db = _load_json_file(RIGHT_SHARES_DATA_PATH, {})
    manual_db = load_manual_right_shares_db()
    today_str = (today or datetime.now().strftime("%Y-%m-%d"))[:10]

    manual_by_symbol: dict[str, list[dict]] = {}
    for entry in manual_db.get("entries", []):
        if entry.get("disabled"):
            continue
        sym = (entry.get("symbol") or "").strip().upper()
        if sym:
            manual_by_symbol.setdefault(sym, []).append(entry)

    transactions = portfolio.get("transactions", [])
    issues_out = []
    totals = {
        "activeIssues": 0,
        "entitledShares": 0,
        "totalCostToApply": 0.0,
        "pendingAllotmentShares": 0,
        "pendingCostToApply": 0.0,
    }

    for h in portfolio.get("holdings", []):
        symbol = (h.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        qty = float(h.get("quantity", 0))
        date_added = (h.get("dateAdded") or "")[:10]
        has_txn_history = any((t.get("symbol") or "").upper() == symbol for t in transactions)

        auto_list = right_db.get(symbol, {}).get("issues", [])
        manual_list = manual_by_symbol.get(symbol, [])
        if not auto_list and not manual_list:
            continue

        merged_issues = _merge_symbol_right_issues(auto_list, manual_list)
        company_name = h.get("company") or right_db.get(symbol, {}).get("companyName", "") or symbol

        for issue, is_manual in merged_issues:
            book_closure = (issue.get("bookClosureDateAD") or "").strip()
            opening_date = (issue.get("openingDateAD") or "").strip()
            closing_date = (issue.get("closingDateAD") or "").strip()
            listing_date = (issue.get("listingDateAD") or "").strip()

            ratio_raw = (issue.get("ratioRaw") or "").strip()
            ratio = float(issue.get("ratio") or 0)
            if ratio <= 0 and ratio_raw:
                ratio = parse_right_ratio(ratio_raw)

            raw_price = issue.get("issuePrice")
            issue_price = float(raw_price) if raw_price is not None else 100.0

            ratio_id = ratio_raw.replace(" ", "") or "na"
            date_id = book_closure or opening_date or "tba"
            issue_id = (issue.get("issueId") or "").strip() or f"{symbol}_{date_id}_{ratio_id}"

            allotted, allotted_qty, allotted_date = _match_right_transactions(
                transactions, symbol, issue_id, book_closure, listing_date
            )

            override_qty = issue.get("eligibleQtyOverride")
            if override_qty is not None:
                eligible_qty = float(override_qty)
            elif book_closure and book_closure <= today_str:
                if has_txn_history:
                    eligible_qty = _shares_held_at(transactions, symbol, book_closure, qty, exclusive=True)
                    if eligible_qty <= 0 and not is_manual and not allotted:
                        continue
                    if eligible_qty < 0:
                        eligible_qty = 0.0
                else:
                    if date_added and date_added >= book_closure and not is_manual and not allotted:
                        continue
                    eligible_qty = qty
            else:
                eligible_qty = qty

            entitled_exact = eligible_qty * ratio
            entitled_shares = int(entitled_exact)
            fractional_remainder = round(entitled_exact - entitled_shares, 4)
            cost_to_apply = round(entitled_shares * issue_price, 2)

            status = _determine_right_share_status(
                allotted, book_closure, opening_date, closing_date, today_str
            )

            issues_out.append({
                "issueId": issue_id,
                "symbol": symbol,
                "companyName": issue.get("companyName") or company_name,
                "ratioRaw": ratio_raw,
                "ratio": ratio,
                "issuePrice": issue_price,
                "totalUnits": float(issue.get("totalUnits") or 0),
                "bookClosureDateAD": book_closure,
                "openingDateAD": opening_date,
                "closingDateAD": closing_date,
                "listingDateAD": listing_date,
                "issueManager": (issue.get("issueManager") or "").strip(),
                "announcementLink": (issue.get("announcementLink") or "").strip(),
                "rightEligibilityLink": (issue.get("rightEligibilityLink") or "").strip(),
                "source": issue.get("source") or "hamroshare",
                "holdingQty": int(qty) if qty.is_integer() else round(qty, 4),
                "eligibleQty": int(eligible_qty) if float(eligible_qty).is_integer() else round(eligible_qty, 4),
                "entitledShares": entitled_shares,
                "entitledSharesExact": round(entitled_exact, 4),
                "fractionalRemainder": fractional_remainder,
                "costToApply": cost_to_apply,
                "allotted": allotted,
                "allottedQty": allotted_qty,
                "allottedDate": allotted_date,
                "status": status,
                "notes": issue.get("notes", ""),
            })

            if status != "allotted":
                totals["activeIssues"] += 1
                totals["entitledShares"] += entitled_shares
                totals["totalCostToApply"] += cost_to_apply
            if status == "closed-pending-allotment":
                totals["pendingAllotmentShares"] += entitled_shares
                totals["pendingCostToApply"] += cost_to_apply

    totals["totalCostToApply"] = round(totals["totalCostToApply"], 2)
    totals["pendingCostToApply"] = round(totals["pendingCostToApply"], 2)

    issues_out.sort(
        key=lambda x: (x.get("bookClosureDateAD") or "", x.get("openingDateAD") or "", x.get("symbol") or ""),
        reverse=True,
    )
    issues_out.sort(key=lambda x: _RIGHT_SHARE_STATUS_PRIORITY.get(x.get("status"), 9))

    return {"totals": totals, "issues": issues_out}


@app.route('/api/right-shares/portfolio', methods=['GET'])
def get_portfolio_right_shares():
    """Merged auto+manual right-share view with computed portfolio eligibility and cost."""
    try:
        return jsonify(compute_portfolio_right_shares())
    except Exception:
        print(f"[nepse_server] portfolio right shares error: {traceback.format_exc()}")
        return jsonify({'error': 'Failed to compute portfolio right shares'}), 500


@app.route('/api/right-shares/data', methods=['GET'])
def get_right_shares_data():
    """Raw scraped right-share announcements (db/right_shares.json)."""
    return jsonify(_load_json_file(RIGHT_SHARES_DATA_PATH, {}))


@app.route('/api/right-shares/refresh', methods=['POST', 'OPTIONS'])
def refresh_right_shares():
    """Run tools/scrape_right_shares.py to fetch latest right-share announcements."""
    if request.method == 'OPTIONS':
        return '', 204
    try:
        python = sys.executable
        project_root = os.path.dirname(os.path.abspath(__file__))
        print("[nepse_server] Refreshing right share announcements...")
        res = subprocess.run(
            [python, "tools/scrape_right_shares.py"],
            capture_output=True, text=True, cwd=project_root, timeout=180
        )
        if res.returncode not in (0, 2):
            detail = res.stderr or res.stdout or "No output"
            print(f"[nepse_server] Right share refresh failed: {detail}")
            return jsonify({'error': 'Right share refresh failed', 'details': detail}), 500
        return jsonify({
            'message': 'Right share announcements refreshed',
            'partial': res.returncode == 2,
            'log': (res.stdout or "")[-2000:],
        })
    except subprocess.TimeoutExpired:
        return jsonify({'error': 'Right share refresh timed out'}), 504
    except Exception as e:
        print(f"[nepse_server] Right share refresh error: {traceback.format_exc()}")
        return jsonify({'error': 'Right share refresh failed', 'details': str(e)}), 500


# ============================================================================
# Quarterly PDF Reports API
# ============================================================================

@app.route('/api/quarterly/upload', methods=['POST', 'OPTIONS'])
def upload_quarterly_pdf():
    """Accept a PDF upload, parse it, and save to quarterly DB."""
    if request.method == 'OPTIONS':
        return '', 200

    if not QUARTERLY_ENABLED:
        return jsonify({'error': 'Quarterly module not installed. Run: pip install pdfplumber'}), 503

    if 'pdf' not in request.files:
        return jsonify({'error': 'No PDF file in request. Use field name "pdf"'}), 400

    pdf_file = request.files['pdf']
    if not pdf_file.filename.lower().endswith('.pdf'):
        return jsonify({'error': 'File must be a PDF'}), 400

    # Optional overrides from form data
    override_symbol = request.form.get('symbol', None)
    override_sector = request.form.get('sector', None)
    allow_overwrite = request.form.get('overwrite', 'false').lower() == 'true'

    # Save to temp file for parsing
    with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as tmp:
        pdf_file.save(tmp.name)
        tmp_path = tmp.name

    try:
        # Parse the PDF
        result = parse_pdf(tmp_path,
                           override_symbol=override_symbol,
                           override_sector=override_sector)

        symbol = result.get('symbol')

        # If company not auto-detected, return for user confirmation
        if not symbol or not result.get('company_detected', True):
            return jsonify({
                'status': 'needs_confirmation',
                'message': 'Company not recognized. Please confirm the symbol and sector.',
                'detected_company_name': result.get('company_name'),
                'detected_fy': result.get('fy'),
                'detected_quarter': result.get('quarter'),
                'quarter_label': result.get('quarter_label'),
                'partial_result': result
            }), 202

        # Save to DB
        try:
            save_quarter(symbol, result, allow_overwrite=allow_overwrite)
            _invalidate_benchmarks_cache()
        except DuplicateQuarterError as e:
            return jsonify({
                'status': 'duplicate',
                'message': str(e),
                'symbol': symbol,
                'fy': result.get('fy'),
                'quarter': result.get('quarter'),
                'quarter_label': result.get('quarter_label'),
            }), 409

        # Return success with parsed summary
        return jsonify({
            'status': 'success',
            'message': f'Parsed and saved {result["quarter_label"]} for {symbol}',
            'symbol': symbol,
            'company_name': result.get('company_name'),
            'fy': result.get('fy'),
            'quarter': result.get('quarter'),
            'quarter_label': result.get('quarter_label'),
            'period_end_text': result.get('period_end_text'),
            'parsed_at': result.get('parsed_at'),
            'raw': result.get('raw', {}),
            'computed': result.get('computed', {}),
            'yoy': result.get('yoy', {}),
        }), 200

    except ValueError as e:
        return jsonify({'error': f'Detection failed: {str(e)}'}), 422
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({'error': f'Parse error: {str(e)}'}), 500
    finally:
        # Clean up temp file
        try:
            os.unlink(tmp_path)
        except Exception:
            pass

_quarterly_sync_lock = threading.Lock()
_benchmarks_cache_lock = threading.Lock()
_benchmarks_cache = {}
_BENCHMARKS_CACHE_TTL = 300


def _invalidate_benchmarks_cache():
    with _benchmarks_cache_lock:
        _benchmarks_cache.clear()


def _trigger_quarterly_sync(symbols: list | None = None, force: bool = False):
    """Run full or targeted harvest in background thread with single-instance lock."""
    if not _quarterly_sync_lock.acquire(blocking=False):
        print("[nepse_server] Quarterly sync already running in another thread.")
        return False, "Quarterly sync is already in progress."
    try:
        python = sys.executable
        project_root = os.path.dirname(os.path.abspath(__file__))
        script = os.path.join(project_root, "tools", "harvest_all_quarterly.py")
        cmd = [python, script]
        if symbols:
            cmd.extend(["--symbols"] + [s.upper() for s in symbols])
        else:
            cmd.append("--all")
        if force:
            cmd.append("--force")
        print(f"[nepse_server] Launching quarterly harvest: {' '.join(cmd)}")
        run_timeout = 1800 if not symbols else 120
        subprocess.run(cmd, cwd=project_root, timeout=run_timeout)
        _invalidate_benchmarks_cache()
        return True, "Sync completed successfully."
    except Exception as e:
        print(f"[nepse_server] Quarterly sync error: {e}")
        return False, str(e)
    finally:
        _quarterly_sync_lock.release()


def _quarterly_sync_loop():
    """Background daemon: checks every 6 hours if quarterly sync is needed (>7 days old)."""
    time.sleep(60)  # wait for initial startup
    while True:
        try:
            status_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "db", "quarterly_sync_status.json")
            needs_sync = True
            if os.path.exists(status_file):
                try:
                    with open(status_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    last_sync = data.get("last_sync")
                    if last_sync:
                        last_dt = datetime.fromisoformat(last_sync)
                        # Fresh within 7 days and has indexed the bulk universe
                        if (datetime.now() - last_dt).days < 7 and data.get("synced", 0) >= 200:
                            needs_sync = False
                except Exception:
                    pass
            if needs_sync:
                print("[QuarterlySync] Sync is due or incomplete -- starting background harvest...")
                # 1. Prioritize active portfolio holdings first
                try:
                    portfolio = _load_json_file(PORTFOLIO_PATH, {"holdings": []})
                    port_symbols = sorted({h["symbol"].upper() for h in portfolio.get("holdings", []) if h.get("symbol")})
                    if port_symbols:
                        print(f"[QuarterlySync] Syncing {len(port_symbols)} portfolio holdings first: {', '.join(port_symbols[:8])}...")
                        _trigger_quarterly_sync(symbols=port_symbols, force=True)
                except Exception as e:
                    print(f"[QuarterlySync] Portfolio priority sync error: {e}")
                # 2. Sync general market universe in background
                _trigger_quarterly_sync(force=False)
        except Exception:
            print(f"[QuarterlySync] error: {traceback.format_exc()}")
        time.sleep(6 * 3600)  # check every 6 hours


@app.route('/api/quarterly/sync-status', methods=['GET'])
def get_quarterly_sync_status():
    """Return live sync status and progress of the quarterly harvester."""
    status_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "db", "quarterly_sync_status.json")
    if os.path.exists(status_file):
        try:
            with open(status_file, "r", encoding="utf-8") as f:
                return jsonify(json.load(f))
        except Exception as e:
            return jsonify({"status": "error", "error": str(e)}), 500
    return jsonify({"status": "idle", "last_sync": None, "total": 0, "synced": 0})


@app.route('/api/quarterly/sync-all', methods=['POST', 'OPTIONS'])
def trigger_quarterly_sync_all():
    """Trigger an asynchronous background harvest for the entire NEPSE universe."""
    if request.method == 'OPTIONS':
        return '', 204
    force = request.args.get('force', 'false').lower() == 'true'
    t = threading.Thread(target=_trigger_quarterly_sync, kwargs={"force": force}, daemon=True)
    t.start()
    return jsonify({"message": "Quarterly harvest started in background", "status": "running"}), 202


@app.route('/api/quarterly/fetch/<symbol>', methods=['POST', 'OPTIONS'])
def fetch_quarterly_data(symbol: str):
    """Harvest quarterly data and balance sheets for a specific symbol using HamroShare + fallback."""
    if request.method == 'OPTIONS':
        return '', 204
    
    if not QUARTERLY_ENABLED:
        return jsonify({'error': 'Module not available'}), 503

    symbol = symbol.upper()
    try:
        python = sys.executable
        project_root = os.path.dirname(os.path.abspath(__file__))
        script = os.path.join(project_root, "tools", "harvest_all_quarterly.py")
        print(f"[nepse_server] Fetching quarterly data for {symbol}...")
        res = subprocess.run(
            [python, script, "--symbols", symbol, "--force"],
            capture_output=True, text=True, cwd=project_root, timeout=60
        )
        if res.returncode != 0:
            detail = res.stderr or res.stdout or "Harvest process failed"
            return jsonify({'error': f'Failed to fetch data for {symbol}', 'details': detail}), 500

        # Best-effort fallback ShareSansar NFRS enrichment if not already applied by harvest
        try:
            from enrich_sharesansar_quarterly import enrich_symbol as _enrich_ss
            _enrich_ss(symbol, compute=True)
        except Exception as ss_err:
            print(f"[nepse_server] ShareSansar enrichment note for {symbol}: {ss_err}")

        _invalidate_benchmarks_cache()
        return jsonify({'message': f'Successfully fetched data for {symbol}', 'details': res.stdout}), 200

    except Exception as e:
        print(f"[nepse_server] Unexpected error for {symbol}: {traceback.format_exc()}")
        return jsonify({'error': f'Failed to fetch data for {symbol}', 'details': str(e)}), 500

@app.route('/api/quarterly/top-performers', methods=['GET'])
def get_quarterly_top_performers():
    """Get top performing stocks per sector for the latest quarter (v4)."""
    db_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "db")
    file_path = os.path.join(db_dir, "quarterly_top_performers.json")

    force_refresh = str(request.args.get('refresh', '')).strip().lower() in ('1', 'true', 'yes')
    regenerate = force_refresh
    if not os.path.exists(file_path):
        regenerate = True
    elif not regenerate:
        file_age = time.time() - os.path.getmtime(file_path)
        if file_age > 86400:  # 24 hours
            regenerate = True

    if regenerate:
        try:
            print("[nepse_server] Regenerating quarterly top performers (v4)...")
            python = sys.executable
            script_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools", "live_sector_leaders.py")
            subprocess.run([python, script_path, "--top", "5"], check=True, timeout=60)
        except Exception as e:
            print(f"[nepse_server] Failed to regenerate top performers: {e}")

    if os.path.exists(file_path):
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                return jsonify(json.load(f))
        except Exception as e:
            return jsonify({'error': 'Failed to read data', 'details': str(e)}), 500
    else:
        return jsonify({'error': 'Top performers file not found'}), 404


@app.route('/api/recommendations', methods=['GET'])
def get_recommendations():
    """Return deterministic v4 NEPSE stock recommendations & 10-kitta deployment plans."""
    try:
        try:
            budget = float(request.args.get('budget', 10000))
        except (TypeError, ValueError):
            budget = 10000.0
        budget = max(1000.0, min(budget, 10000000.0))

        raw_exclude = request.args.get('exclude', '') or ''
        exclude = [s.strip().upper() for s in raw_exclude.split(',') if s.strip()]

        try:
            limit = int(request.args.get('limit', 15))
        except (TypeError, ValueError):
            limit = 15
        limit = max(1, min(limit, 50))

        from today_recommendations import build_recommendations, save_recommendation_snapshot
        payload = build_recommendations(budget=budget, exclude=exclude or None, limit=limit)
        if request.args.get('save') != '0':
            try:
                save_recommendation_snapshot(payload)
            except Exception as save_err:
                print(f"[nepse_server] Warning: failed to save recommendation snapshot: {save_err}", file=sys.stderr)
        return jsonify(payload), 200
    except Exception as e:
        print(f"[nepse_server] Error computing recommendations: {traceback.format_exc()}")
        return jsonify({'error': 'Failed to compute recommendations', 'details': str(e)}), 500


@app.route('/api/recommendations/history', methods=['GET'])
def get_recommendations_history():
    """Return historical daily recommendation snapshots enriched with current prices."""
    try:
        date_filter = (request.args.get('date') or '').strip() or None
        try:
            limit = int(request.args.get('limit', 30))
        except (TypeError, ValueError):
            limit = 30
        limit = max(1, min(limit, 90))

        from today_recommendations import load_recommendation_history
        result = load_recommendation_history(date_filter=date_filter, limit=limit)
        return jsonify(result), 200
    except Exception as e:
        print(f"[nepse_server] Error loading recommendation history: {traceback.format_exc()}")
        return jsonify({'error': 'Failed to load recommendation history', 'details': str(e)}), 500


@app.route('/api/quarterly/list', methods=['GET'])
def list_quarterly_stocks():
    """Return list of all symbols that have quarterly data."""
    if not QUARTERLY_ENABLED:
        return jsonify({'symbols': [], 'error': 'Module not available'}), 200
    symbols = list_symbols()
    result = []
    for sym in symbols:
        data = load_symbol_data(sym)
        result.append({
            'symbol': sym,
            'company_name': data.get('company_name'),
            'sector': data.get('sector'),
            'quarter_count': len(data.get('quarters', [])),
            'last_updated': data.get('last_updated'),
        })
    return jsonify({'symbols': result})


@app.route('/api/quarterly/benchmarks', methods=['GET'])
def get_quarterly_benchmarks():
    """Return sector-level financial ratio benchmarks (median, p25, p75, best) with 5-min cache."""
    if not QUARTERLY_ENABLED:
        return jsonify({'error': 'Module not available'}), 503

    sector = (request.args.get('sector') or '').strip() or None
    cache_key = (sector or '__all__').lower()
    now = time.time()

    with _benchmarks_cache_lock:
        entry = _benchmarks_cache.get(cache_key)
        if entry and (now - entry.get('timestamp', 0)) < _BENCHMARKS_CACHE_TTL:
            return jsonify(entry['data']), 200

    try:
        payload = build_quarterly_benchmarks(sector=sector)
        if sector and isinstance(payload, dict) and isinstance(payload.get('sectors'), dict):
            sectors_map = payload['sectors']
            matched_key = next(
                (k for k in sectors_map if k.lower() == sector.lower()),
                next(iter(sectors_map), None),
            )
            if matched_key:
                sec_block = sectors_map[matched_key] or {}
                payload = {
                    **payload,
                    'sector': matched_key,
                    'peer_count': sec_block.get('symbol_count', 0),
                    'metrics': sec_block.get('metrics', {}),
                }
        with _benchmarks_cache_lock:
            _benchmarks_cache[cache_key] = {'timestamp': time.time(), 'data': payload}
        return jsonify(payload), 200
    except Exception as e:
        print(f"[nepse_server] Error building quarterly benchmarks: {traceback.format_exc()}")
        return jsonify({'error': 'Failed to compute quarterly benchmarks', 'details': str(e)}), 500


@app.route('/api/quarterly/<symbol>/<fy>/<int:quarter>/nfrs', methods=['POST', 'OPTIONS'])
def update_quarterly_nfrs(symbol: str, fy: str, quarter: int):
    """Merge optional NFRS fields (CFO, Depreciation, Finance Cost, EBITDA, Trade Receivables) and recompute."""
    if request.method == 'OPTIONS':
        return '', 204
    if not QUARTERLY_ENABLED:
        return jsonify({'error': 'Module not available'}), 503

    sym = symbol.upper().strip()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({'error': 'Invalid or missing JSON body'}), 400

    allowed_fields = ("CFO", "Depreciation", "Finance Cost", "EBITDA", "Trade Receivables")
    updates = {}
    for field in allowed_fields:
        if field in payload and payload[field] is not None:
            raw_val = payload[field]
            if isinstance(raw_val, bool):
                return jsonify({'error': f'Invalid numeric value for {field}'}), 400
            try:
                num_val = float(raw_val)
            except (TypeError, ValueError):
                return jsonify({'error': f'Invalid numeric value for {field}'}), 400
            if math.isnan(num_val) or math.isinf(num_val):
                return jsonify({'error': f'Invalid numeric value for {field}'}), 400
            updates[field] = num_val

    if not updates:
        return jsonify({'error': f'No recognized NFRS fields provided. Allowed: {", ".join(allowed_fields)}'}), 400

    data = load_symbol_data(sym)
    quarters = data.get("quarters") or []
    target_q = next((q for q in quarters if q.get("fy") == fy and q.get("quarter") == quarter), None)
    if target_q is None:
        return jsonify({'error': f'Quarter Q{quarter} FY {fy} not found for {sym}'}), 404

    raw_dict = target_q.setdefault("raw", {})
    order = target_q.setdefault("raw_keys_order", list(raw_dict.keys()))
    for k, v in updates.items():
        raw_dict[k] = v
        if k not in order:
            order.append(k)

    save_symbol_data(sym, data)
    calculate_derived_metrics([sym])
    _invalidate_benchmarks_cache()

    updated_q = get_quarter(sym, fy, quarter)
    return jsonify({
        'status': 'success',
        'symbol': sym,
        'fy': fy,
        'quarter': quarter,
        'updated_fields': list(updates.keys()),
        'quarter_data': updated_q,
    }), 200


_VALUATION_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_FUNDAMENTALS_DB_PATH = os.path.join(_VALUATION_BASE_DIR, "db", "fundamentals.json")
_FUNDAMENTALS_ARCHIVE_DIR = os.path.join(_VALUATION_BASE_DIR, "db", "fundamentals_archive")
_COMPANY_SYMBOL_MAP_PATH = os.path.join(_VALUATION_BASE_DIR, "db", "company_symbol_map.json")
_QUARTERLY_DB_DIR = os.path.join(_VALUATION_BASE_DIR, "db", "quarterly")

_VALUATION_CACHE_TTL = 60.0
_valuation_cache_lock = threading.Lock()
_valuation_cache = {"timestamp": 0.0, "mtime": None, "data": None}


def _safe_float(value):
    """Convert value to a finite float, or return None if invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
        return parsed if math.isfinite(parsed) else None
    except (TypeError, ValueError):
        return None


def _normalize_valuation_sector(raw_sector, default="Others"):
    """Normalize raw NEPSE sector or company name into a canonical sector label."""
    if not raw_sector:
        return None
    text = str(raw_sector).strip().lower()
    if not text or text in ("unknown", "none", "null", "n/a"):
        return None
    if "development" in text:
        return "Development Bank"
    if "bank" in text:
        return "Commercial Bank"
    if "microfinance" in text or "laghubitta" in text:
        return "Microfinance"
    if ("non" in text and "insurance" in text) or "reinsurance" in text:
        return "Non-Life Insurance"
    if "insurance" in text:
        return "Life Insurance"
    if "hydro" in text:
        return "Hydropower"
    if "manufactur" in text or "distiller" in text or "cement" in text:
        return "Manufacturing"
    if "hotel" in text or "tourism" in text:
        return "Hotels & Tourism"
    if "invest" in text:
        return "Investment"
    if "trad" in text:
        return "Trading"
    if "finance" in text:
        return "Finance"
    if "fund" in text or "mutual" in text:
        return "Mutual Fund"
    if "debenture" in text or "bond" in text or "preference" in text:
        return "Debt"
    if text in ("others", "other"):
        return "Others"
    return default


def _get_valuation_mtime():
    """Return a tuple of mtimes for cached valuation source paths."""
    paths = (_FUNDAMENTALS_DB_PATH, _FUNDAMENTALS_ARCHIVE_DIR, _COMPANY_SYMBOL_MAP_PATH)
    mtimes = []
    for path in paths:
        try:
            mtimes.append(os.path.getmtime(path))
        except OSError:
            mtimes.append(None)
    return tuple(mtimes)


def _extract_archive_snapshot(arch_doc):
    """Extract normalized snapshot and sector from an archive document."""
    if not isinstance(arch_doc, dict):
        return None, None
    snapshots = arch_doc.get("snapshots")
    if not isinstance(snapshots, list) or not snapshots:
        return None, _normalize_valuation_sector(arch_doc.get("sector"))
    last = snapshots[-1] if isinstance(snapshots[-1], dict) else {}
    sector = _normalize_valuation_sector(last.get("sector") or arch_doc.get("sector"))
    eps_val = last.get("eps_ttm") if last.get("eps_ttm") is not None else last.get("eps_reported")
    snapshot = {
        "pe_ratio": _safe_float(last.get("pe_ratio")),
        "pb_ratio": _safe_float(last.get("pb_ratio")),
        "eps": _safe_float(eps_val),
        "book_value": _safe_float(last.get("book_value")),
        "ltp": _safe_float(last.get("ltp_at_capture")),
        "last_trade_date": last.get("last_trade_date"),
        "captured_at": last.get("captured_at"),
        "source": "fundamentals_archive",
    }
    return snapshot, sector


def _build_symbol_sector_map():
    """Build fallback symbol -> canonical sector map from company_symbol_map.json."""
    raw_map = _load_json_file(_COMPANY_SYMBOL_MAP_PATH, {})
    if not isinstance(raw_map, dict):
        return {}
    sector_map = {}
    for company_name, sym in (raw_map.get("auto_mapped") or {}).items():
        if not isinstance(sym, str) or not sym.strip():
            continue
        code = sym.upper().strip()
        if code in sector_map:
            continue
        inferred = _normalize_valuation_sector(company_name, default=None)
        if inferred:
            sector_map[code] = inferred
    for company_name, sym in (raw_map.get("hydro") or {}).items():
        if not isinstance(sym, str) or not sym.strip():
            continue
        code = sym.upper().strip()
        if code not in sector_map:
            inferred = _normalize_valuation_sector(company_name, default=None)
            sector_map[code] = inferred or "Hydropower"
    return sector_map


def _build_valuation_index():
    """Load fundamentals DB, archive fallback, and compute sector peer medians."""
    fundamentals_raw = _load_json_file(_FUNDAMENTALS_DB_PATH, {})
    symbol_sector_map = _build_symbol_sector_map()
    records = {}

    if isinstance(fundamentals_raw, dict):
        for raw_sym, entry in fundamentals_raw.items():
            if not isinstance(raw_sym, str) or raw_sym.startswith("_") or not isinstance(entry, dict):
                continue
            sym = raw_sym.upper().strip()
            if not sym:
                continue
            sector = _normalize_valuation_sector(entry.get("sector"))
            ltp = _safe_float(
                entry.get("last_traded_price")
                if entry.get("last_traded_price") is not None
                else entry.get("ltp")
            )
            snapshot = {
                "pe_ratio": _safe_float(entry.get("peRatio")),
                "pb_ratio": _safe_float(entry.get("pbRatio")),
                "eps": _safe_float(entry.get("eps")),
                "book_value": _safe_float(entry.get("bookValue")),
                "ltp": ltp,
                "last_trade_date": entry.get("lastTradeDate"),
                "captured_at": entry.get("capturedAt"),
                "source": "fundamentals_db",
            }
            records[sym] = {"sector": sector, "snapshot": snapshot}

    if os.path.isdir(_FUNDAMENTALS_ARCHIVE_DIR):
        for arch_path in glob.glob(os.path.join(_FUNDAMENTALS_ARCHIVE_DIR, "*.json")):
            sym = os.path.splitext(os.path.basename(arch_path))[0].upper().strip()
            if not sym or sym.startswith("_") or sym in records:
                continue
            arch_doc = _load_json_file(arch_path, None)
            snapshot, sector = _extract_archive_snapshot(arch_doc)
            if snapshot or sector:
                records[sym] = {"sector": sector, "snapshot": snapshot}

    pe_by_sector = {}
    pb_by_sector = {}
    for sym, rec in records.items():
        sector = rec.get("sector") or symbol_sector_map.get(sym)
        snap = rec.get("snapshot") or {}
        if not sector:
            continue
        pe = snap.get("pe_ratio")
        pb = snap.get("pb_ratio")
        if pe is not None and 0 < pe < 200:
            pe_by_sector.setdefault(sector, []).append(pe)
        if pb is not None and 0 < pb < 50:
            pb_by_sector.setdefault(sector, []).append(pb)

    sector_stats = {}
    for sector in set(pe_by_sector) | set(pb_by_sector):
        pe_vals = pe_by_sector.get(sector, [])
        pb_vals = pb_by_sector.get(sector, [])
        sector_stats[sector] = {
            "sector_median_pe": round(statistics.median(pe_vals), 2) if pe_vals else None,
            "sector_median_pb": round(statistics.median(pb_vals), 2) if pb_vals else None,
            "sector_peer_count": len(pe_vals),
        }

    return {
        "records": records,
        "sector_stats": sector_stats,
        "symbol_sector_map": symbol_sector_map,
    }


def _get_valuation_index():
    """Return cached valuation index, refreshing when TTL expires or source mtime changes."""
    now = time.time()
    current_mtime = _get_valuation_mtime()
    with _valuation_cache_lock:
        cached_data = _valuation_cache["data"]
        if (
            cached_data is not None
            and (now - _valuation_cache["timestamp"]) < _VALUATION_CACHE_TTL
            and _valuation_cache["mtime"] == current_mtime
        ):
            return cached_data

    data = _build_valuation_index()
    with _valuation_cache_lock:
        _valuation_cache["data"] = data
        _valuation_cache["mtime"] = current_mtime
        _valuation_cache["timestamp"] = now
    return data


def _build_quarterly_valuation_payload(symbol: str):
    """Assemble valuation context and snapshot for a symbol without external network calls."""
    sym = (symbol or "").upper().strip()
    empty_payload = {
        "symbol": sym,
        "sector": None,
        "sector_median_pe": None,
        "sector_median_pb": None,
        "sector_peer_count": 0,
        "snapshot": None,
    }
    if not sym or ".." in sym or not re.fullmatch(r"[A-Z0-9._-]+", sym):
        return empty_payload

    index = _get_valuation_index()
    rec = index["records"].get(sym)
    sector = rec.get("sector") if rec else None
    snapshot = dict(rec["snapshot"]) if (rec and rec.get("snapshot")) else None

    if snapshot is None or snapshot.get("ltp") is None or sector is None:
        arch_path = os.path.join(_FUNDAMENTALS_ARCHIVE_DIR, f"{sym}.json")
        if os.path.isfile(arch_path):
            arch_doc = _load_json_file(arch_path, None)
            arch_snap, arch_sector = _extract_archive_snapshot(arch_doc)
            if snapshot is None and arch_snap is not None:
                snapshot = arch_snap
            elif snapshot is not None and snapshot.get("ltp") is None and arch_snap is not None:
                snapshot["ltp"] = arch_snap.get("ltp")
            if sector is None and arch_sector is not None:
                sector = arch_sector

    if sector is None:
        q_path = os.path.join(_QUARTERLY_DB_DIR, f"{sym}.json")
        if os.path.isfile(q_path):
            q_doc = _load_json_file(q_path, None)
            if isinstance(q_doc, dict):
                sector = _normalize_valuation_sector(q_doc.get("sector"))

    if sector is None:
        sector = index["symbol_sector_map"].get(sym)

    stats = index["sector_stats"].get(sector, {}) if sector else {}
    return {
        "symbol": sym,
        "sector": sector,
        "sector_median_pe": stats.get("sector_median_pe"),
        "sector_median_pb": stats.get("sector_median_pb"),
        "sector_peer_count": stats.get("sector_peer_count", 0),
        "snapshot": snapshot,
    }


@app.route('/api/quarterly/valuation/<symbol>', methods=['GET'])
def get_quarterly_valuation(symbol: str):
    """Return cached fundamentals snapshot and sector median valuation multiples."""
    return jsonify(_build_quarterly_valuation_payload(symbol))


@app.route('/api/quarterly/<symbol>', methods=['GET'])
def get_quarterly_data(symbol: str):
    """Return all quarters for a symbol."""
    if not QUARTERLY_ENABLED:
        return jsonify({'error': 'Module not available'}), 503
    data = get_summary(symbol.upper())
    return jsonify(data)


@app.route('/api/quarterly/<symbol>/<fy>/<int:quarter>', methods=['DELETE', 'OPTIONS'])
def delete_quarterly_record(symbol: str, fy: str, quarter: int):
    """Delete a specific quarter record (undo a bad parse)."""
    if request.method == 'OPTIONS':
        return '', 200
    if not QUARTERLY_ENABLED:
        return jsonify({'error': 'Module not available'}), 503
    deleted = delete_quarter(symbol.upper(), fy, quarter)
    if deleted:
        _invalidate_benchmarks_cache()
        return jsonify({'status': 'deleted', 'symbol': symbol, 'fy': fy, 'quarter': quarter})
    return jsonify({'error': f'Quarter Q{quarter} FY {fy} not found for {symbol}'}), 404


# ============================================================================
# Daily Price History API
# ============================================================================

_price_fetch_lock = threading.Lock()


def _subtract_years(d, years: int):
    try:
        return d.replace(year=d.year - years)
    except ValueError:
        return d.replace(year=d.year - years, day=28)


def _compute_price_stats(rows: list) -> dict:
    """Compute ATH, 52W high/low/position, and 3Y price percentile for OHLCV rows."""
    latest = rows[-1]
    latest_date_str = latest[0]
    latest_close = float(latest[4])
    latest_dt = datetime.strptime(latest_date_str, "%Y-%m-%d").date()

    ath_val = -1.0
    ath_date = latest_date_str
    for r in rows:
        hi = float(r[2]) if (r[2] is not None and float(r[2]) > 0) else float(r[4])
        if hi >= ath_val:
            ath_val = hi
            ath_date = r[0]

    pct_from_ath = round(((latest_close - ath_val) / ath_val) * 100.0, 2) if ath_val > 0 else 0.0

    cutoff_52w = (latest_dt - timedelta(days=365)).isoformat()
    rows_52w = [r for r in rows if r[0] >= cutoff_52w] or rows
    high_52w = max(
        float(r[2]) if (r[2] is not None and float(r[2]) > 0) else float(r[4])
        for r in rows_52w
    )
    low_52w = min(
        float(r[3]) if (r[3] is not None and float(r[3]) > 0) else float(r[4])
        for r in rows_52w
    )
    if high_52w > low_52w:
        pct_in_52w = round(
            max(0.0, min(100.0, ((latest_close - low_52w) / (high_52w - low_52w)) * 100.0)),
            1,
        )
    else:
        pct_in_52w = 50.0

    cutoff_3y = _subtract_years(latest_dt, 3).isoformat()
    rows_3y = [r for r in rows if r[0] >= cutoff_3y]
    if rows_3y:
        at_or_below = sum(1 for r in rows_3y if float(r[4]) <= latest_close)
        percentile_3y = round((at_or_below / len(rows_3y)) * 100.0, 1)
    else:
        percentile_3y = None

    return {
        "latestClose": round(latest_close, 2),
        "latestDate": latest_date_str,
        "allTimeHigh": round(ath_val, 2),
        "allTimeHighDate": ath_date,
        "pctFromAth": pct_from_ath,
        "high52w": round(high_52w, 2),
        "low52w": round(low_52w, 2),
        "pctIn52wRange": pct_in_52w,
        "percentile3y": percentile_3y,
        "daysIn3y": len(rows_3y),
        "totalTradingDays": len(rows),
    }


def _filter_rows_by_range(rows: list, range_param: str) -> list:
    if range_param == "all" or not rows:
        return rows
    latest_dt = datetime.strptime(rows[-1][0], "%Y-%m-%d").date()
    if range_param == "3m":
        cutoff = (latest_dt - timedelta(days=91)).isoformat()
    elif range_param == "6m":
        cutoff = (latest_dt - timedelta(days=183)).isoformat()
    elif range_param == "1y":
        cutoff = _subtract_years(latest_dt, 1).isoformat()
    elif range_param == "3y":
        cutoff = _subtract_years(latest_dt, 3).isoformat()
    elif range_param == "5y":
        cutoff = _subtract_years(latest_dt, 5).isoformat()
    else:
        return rows
    return [r for r in rows if r[0] >= cutoff]


@app.route('/api/prices/<symbol>', methods=['GET'])
def get_price_history(symbol: str):
    """Return daily OHLCV history and position stats from db/prices/<SYMBOL>.json."""
    sym = re.sub(r'[^A-Z0-9._-]', '', symbol.strip().upper())
    if not sym:
        return jsonify({'error': 'Invalid symbol'}), 400

    series = request.args.get('series', 'adjusted').strip().lower()
    if series not in ('adjusted', 'raw'):
        return jsonify({'error': "Invalid series; expected 'adjusted' or 'raw'"}), 400

    range_param = request.args.get('range', 'all').strip().lower()
    if range_param not in ('3m', '6m', '1y', '3y', '5y', 'all'):
        return jsonify({'error': "Invalid range; expected 3m, 6m, 1y, 3y, 5y, or all"}), 400

    project_root = os.path.dirname(os.path.abspath(__file__))
    price_file = os.path.join(project_root, "db", "prices", f"{sym}.json")

    if not os.path.exists(price_file):
        script = os.path.join(project_root, "tools", "fetch_price_history.py")
        with _price_fetch_lock:
            if not os.path.exists(price_file):
                try:
                    print(f"[nepse_server] On-demand price history fetch for {sym}...")
                    subprocess.run(
                        [sys.executable, script, sym],
                        capture_output=True, text=True, cwd=project_root, timeout=45
                    )
                except Exception as e:
                    print(f"[nepse_server] On-demand price fetch error for {sym}: {e}")

    if not os.path.exists(price_file):
        return jsonify({'error': f'Price history not available for {sym}'}), 404

    try:
        with open(price_file, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except Exception as e:
        return jsonify({'error': f'Failed to read price history for {sym}', 'details': str(e)}), 500

    raw_rows = (doc.get(series) or {}).get("rows") or []
    valid_rows = [
        r for r in raw_rows
        if isinstance(r, list) and len(r) >= 5 and r[0] and r[4] is not None and float(r[4]) > 0
    ]
    if not valid_rows:
        return jsonify({'error': f'No {series} price data available for {sym}'}), 404

    stats = _compute_price_stats(valid_rows)
    filtered = _filter_rows_by_range(valid_rows, range_param)

    prices = [
        {
            "date": r[0],
            "open": r[1],
            "high": r[2],
            "low": r[3],
            "close": r[4],
            "volume": r[5] if len(r) > 5 else None,
        }
        for r in filtered
    ]

    return jsonify({
        "symbol": sym,
        "series": series,
        "range": range_param,
        "source": doc.get("source"),
        "fetchedAt": doc.get("fetched_at"),
        "stats": stats,
        "prices": prices,
    })

# ============================================================================
# News API
# ============================================================================

NEWS_DB_PATH = os.path.join(os.path.dirname(__file__), "db", "news.json")

def load_news_db():
    try:
        with open(NEWS_DB_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"Error loading news DB: {e}")
        return {}

@app.route('/api/news/<symbol>', methods=['GET'])
def get_news(symbol: str):
    """Return all cached news for a symbol."""
    db = load_news_db()
    news_items = db.get(symbol.upper(), [])
    return jsonify({'symbol': symbol.upper(), 'news': news_items})

@app.route('/api/news', methods=['GET'])
def get_all_news():
    """Return all cached news."""
    db = load_news_db()
    return jsonify(db)

@app.route('/api/news/fetch/<symbol>', methods=['POST', 'OPTIONS'])
def fetch_news(symbol: str):
    """Run scrape_sharesansar_news.py to fetch latest news for a symbol."""
    if request.method == 'OPTIONS':
        return '', 204
    
    symbol = symbol.upper()
    try:
        python = sys.executable
        project_root = os.path.dirname(os.path.abspath(__file__))
        
        print(f"[nepse_server] Fetching news for {symbol}...")
        res = subprocess.run(
            [python, "tools/scrape_sharesansar_news.py", symbol],
            capture_output=True, text=True, cwd=project_root, timeout=60
        )
        
        if res.returncode != 0:
            detail = res.stderr or res.stdout or "No output"
            print(f"[nepse_server] News fetch failed for {symbol}: {detail}")
            return jsonify({'error': f'Fetch failed for {symbol}', 'details': detail}), 500
            
        # Re-run event extraction in the background so the response is not delayed
        start_news_event_extraction()

        # Return updated news for this symbol
        db = load_news_db()
        return jsonify({'symbol': symbol, 'news': db.get(symbol, []), 'message': 'Successfully fetched news'})
        
    except Exception as e:
        print(f"[nepse_server] Unexpected error for {symbol} news: {traceback.format_exc()}")
        return jsonify({'error': f'Failed to fetch news for {symbol}', 'details': str(e)}), 500


# --- News events (tools/extract_news_events.py -> db/news_events.json) ------

NEWS_EVENTS_PATH = os.path.join(os.path.dirname(__file__), "db", "news_events.json")
_news_extract_lock = threading.Lock()
_news_extract_pending = threading.Event()


def run_news_event_extraction(timeout: int = 300) -> bool:
    """Run the rule-based news event extractor. Logs failures, never raises."""
    project_root = os.path.dirname(os.path.abspath(__file__))
    try:
        res = subprocess.run(
            [sys.executable, "tools/extract_news_events.py"],
            capture_output=True, text=True, cwd=project_root, timeout=timeout
        )
        if res.returncode != 0:
            print(f"[nepse_server] News event extraction failed: {res.stderr or res.stdout}")
            return False
        print(f"[nepse_server] News events updated: {(res.stdout or '').strip().splitlines()[-1:]}")
        return True
    except Exception as e:
        print(f"[nepse_server] News event extraction error: {e}")
        return False


def _news_extract_worker():
    # Several fetches in a row (one per symbol) collapse into one or two runs.
    try:
        while True:
            _news_extract_pending.clear()
            run_news_event_extraction()
            if not _news_extract_pending.is_set():
                break
    finally:
        _news_extract_lock.release()


def start_news_event_extraction():
    """Start the extractor in a background thread; if one is running, queue one more run."""
    _news_extract_pending.set()
    if _news_extract_lock.acquire(blocking=False):
        threading.Thread(target=_news_extract_worker, daemon=True).start()


@app.route('/api/news/events', methods=['GET'])
def get_news_events():
    """Structured news events, newest first. ?symbols=A,B limits to those symbols.
    'upcoming' lists events whose action_date is today or later, soonest first."""
    try:
        with open(NEWS_EVENTS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    except Exception as e:
        print(f"[nepse_server] Error loading news events: {e}")
        return jsonify({'error': 'Could not read news events', 'details': str(e)}), 500

    events = data.get("events", []) if isinstance(data, dict) else []
    raw = request.args.get("symbols", "")
    wanted = {s.strip().upper() for s in raw.split(",") if s.strip()}
    if wanted:
        events = [e for e in events if str(e.get("symbol", "")).upper() in wanted]
    events = sorted(events, key=lambda e: e.get("date") or "", reverse=True)

    today = datetime.now().strftime("%Y-%m-%d")
    upcoming = sorted(
        (e for e in events if e.get("action_date") and e["action_date"] >= today),
        key=lambda e: e["action_date"]
    )
    return jsonify({
        'generated_at': data.get("generated_at") if isinstance(data, dict) else None,
        'today': today,
        'events': events,
        'upcoming': upcoming,
    })


# ============================================================================
# Main
# ============================================================================

def _warmup_nepse():
    """Pre-fetch data at startup so the first browser request finds it cached.

    Live prices go first and without delay: they are what the dashboard waits
    on, take ~3-7 s cold (two HamroShare pages over the internet), and do not
    need Flask to be listening. The cache (30 s) is still fresh when the page
    asks for it. The slower NEPSE index/token work follows.
    """
    print("[Warmup] Pre-fetching live market...")
    try:
        run_async(nepse_fetcher.get_live_market())
        print("[Warmup] Live market cached OK")
    except Exception as e:
        print(f"[Warmup] Live market failed (will retry on first request): {e}")
    print("[Warmup] Pre-fetching NEPSE index...")
    try:
        run_async(nepse_fetcher.get_nepse_index())
        print("[Warmup] NEPSE index cached OK")
    except Exception as e:
        print(f"[Warmup] NEPSE index failed (will retry on first request): {e}")
    try:
        run_async(nepse_fetcher.get_market_status())
        print("[Warmup] Market status cached OK")
    except Exception as e:
        print(f"[Warmup] Market status failed: {e}")
    try:
        run_async(nepse_fetcher.get_all_indices())
        print("[Warmup] All indices cached OK")
    except Exception as e:
        print(f"[Warmup] All indices failed: {e}")


REFRESH_META_PATH = os.path.join(os.path.dirname(__file__), "db", "refresh_meta.json")


def _daily_refresh_loop():
    """Once per calendar day (first time the server is up that day), refresh
    portfolio news, dividend announcements, and daily price history in the
    background. Timestamp is persisted in db/refresh_meta.json, so restarts
    don't re-trigger it."""
    time.sleep(15)  # let Flask bind and NEPSE warmup start first
    project_root = os.path.dirname(os.path.abspath(__file__))
    while True:
        try:
            meta = _load_json_file(REFRESH_META_PATH, {})
            today = datetime.now().strftime("%Y-%m-%d")
            if meta.get("lastDailyRefresh") != today:
                print("[DailyRefresh] Running daily news + dividend + price history refresh...")
                portfolio = _load_json_file(PORTFOLIO_PATH, {"holdings": []})
                symbols = sorted({h["symbol"].upper() for h in portfolio.get("holdings", [])})
                price_symbols = sorted(
                    set(symbols)
                    | {w["symbol"].upper() for w in portfolio.get("watchlist", []) if w.get("symbol")}
                )

                ok, failed = 0, 0
                for sym in symbols:
                    try:
                        res = subprocess.run(
                            [sys.executable, "tools/scrape_sharesansar_news.py", sym],
                            capture_output=True, text=True, cwd=project_root, timeout=60
                        )
                        ok += 1 if res.returncode == 0 else 0
                        failed += 0 if res.returncode == 0 else 1
                    except Exception as e:
                        failed += 1
                        print(f"[DailyRefresh] news {sym} failed: {e}")
                    time.sleep(1)  # polite pacing between page fetches

                try:
                    subprocess.run(
                        [sys.executable, "tools/scrape_dividends.py"],
                        capture_output=True, text=True, cwd=project_root, timeout=300
                    )
                    print("[DailyRefresh] Dividend announcements refreshed")
                except Exception as e:
                    print(f"[DailyRefresh] dividends failed: {e}")

                price_history_ok = False
                if price_symbols:
                    try:
                        res = subprocess.run(
                            [sys.executable, "tools/fetch_price_history.py", *price_symbols],
                            capture_output=True, text=True, cwd=project_root, timeout=300
                        )
                        price_history_ok = res.returncode == 0
                        print(f"[DailyRefresh] Portfolio price history refreshed (rc={res.returncode})")
                    except Exception as e:
                        print(f"[DailyRefresh] portfolio price history failed: {e}")
                try:
                    res = subprocess.run(
                        [sys.executable, "tools/fetch_price_history.py"],
                        capture_output=True, text=True, cwd=project_root, timeout=1800
                    )
                    price_history_ok = res.returncode == 0 or price_history_ok
                    print(f"[DailyRefresh] Universe price history refreshed (rc={res.returncode})")
                except Exception as e:
                    print(f"[DailyRefresh] universe price history failed: {e}")

                try:
                    subprocess.run(
                        [sys.executable, "tools/scrape_right_shares.py"],
                        capture_output=True, text=True, cwd=project_root, timeout=180
                    )
                    print("[DailyRefresh] Right share announcements refreshed")
                except Exception as e:
                    print(f"[DailyRefresh] right shares failed: {e}")

                # Turn the fresh headlines into structured events (logs and continues on failure)
                meta["newsEventsOk"] = run_news_event_extraction()
                meta["priceHistoryOk"] = price_history_ok

                meta["lastDailyRefresh"] = today
                meta["lastDailyRefreshAt"] = datetime.now().isoformat(timespec="seconds")
                meta["newsSymbolsOk"] = ok
                meta["newsSymbolsFailed"] = failed
                _atomic_write_json(REFRESH_META_PATH, meta, indent=2)
                print(f"[DailyRefresh] Done — news for {ok} symbols ({failed} failed), priceHistoryOk={price_history_ok}")
        except Exception:
            print(f"[DailyRefresh] error: {traceback.format_exc()}")
        time.sleep(3600)  # re-check hourly (catches date rollover on long-running server)


if __name__ == '__main__':
    print("=" * 60)
    print("NEPSE Data Server")
    print("=" * 60)
    print("\nEndpoints:")
    print("  GET /health                   - Health check")
    print("  GET /api/index                - NEPSE index")
    print("  GET /api/indices              - All indices")
    print("  GET /api/market-status         - Market open/close")
    print("  GET /api/market-summary        - Full market summary")
    print("  GET /api/stock/<symbol>        - Stock fundamentals")
    print("  GET /api/stocks?symbols=X,Y,Z - Multiple stocks")
    print("  GET /api/prices/<symbol>      - Daily price history & stats")
    print("  GET/POST /api/manual-dividends - Get/Set manual dividends")
    print("  POST /api/manual-dividends/add - Add manual dividend entry")
    print("\n" + "=" * 60)
    print("Starting server on http://localhost:8002")
    print("=" * 60 + "\n")

    # Kick off warmup in background so first browser request finds cached data
    warmup_thread = threading.Thread(target=_warmup_nepse, daemon=True)
    warmup_thread.start()

    # Daily auto-refresh of portfolio news + dividend announcements
    daily_refresh_thread = threading.Thread(target=_daily_refresh_loop, daemon=True)
    daily_refresh_thread.start()

    # Periodic background harvest of quarterly fundamentals & balance sheets
    quarterly_sync_thread = threading.Thread(target=_quarterly_sync_loop, daemon=True)
    quarterly_sync_thread.start()

    # This computer only: the data has no password
    app.run(host='127.0.0.1', port=8002, debug=False, threaded=True)
