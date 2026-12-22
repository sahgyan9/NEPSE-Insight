"""
tools/quarterly_benchmarks.py
=============================
Computes sector-level financial ratio benchmarks (median, p25, p75, count,
direction, and outlier-filtered best performer) from the latest valid quarter
of every operating company in db/quarterly/*.json.
"""

from datetime import datetime
import glob
import json
import math
import os
import sys

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(TOOLS_DIR)
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import quarterly_db  # noqa: E402

SKIP_SECTORS = {"Mutual Fund", "Debt"}

# Metric specifications:
#   source: "computed" or "raw"
#   keys: tuple of lookup keys (first non-None wins)
#   direction: "higher_better" | "lower_better" | "band"
#   min_val / max_val: inclusive/exclusive bounds to exclude corrupt/outlier records
#   min_inclusive / max_inclusive: bound inclusivity flags
METRIC_SPECS = {
    # Valuation
    "pe_ratio": {
        "source": "computed", "keys": ("pe_ratio",),
        "direction": "lower_better", "min_val": 0.0, "min_inc": False, "max_val": 150.0, "max_inc": True,
    },
    "pb_ratio": {
        "source": "computed", "keys": ("pb_ratio",),
        "direction": "lower_better", "min_val": 0.0, "min_inc": False, "max_val": 25.0, "max_inc": True,
    },
    "ps_ratio": {
        "source": "computed", "keys": ("ps_ratio",),
        "direction": "lower_better", "min_val": 0.0, "min_inc": False, "max_val": 100.0, "max_inc": True,
    },
    "earnings_yield": {
        "source": "computed", "keys": ("earnings_yield",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 50.0, "max_inc": True,
    },
    "peg_ratio": {
        "source": "computed", "keys": ("peg_ratio",),
        "direction": "lower_better", "min_val": 0.0, "min_inc": False, "max_val": 10.0, "max_inc": True,
    },
    # Profitability & DuPont
    "roe_ttm": {
        "source": "computed", "keys": ("roe_ttm",),
        "direction": "higher_better", "min_val": -100.0, "min_inc": True, "max_val": 100.0, "max_inc": True,
    },
    "roa_ttm": {
        "source": "computed", "keys": ("roa_ttm",),
        "direction": "higher_better", "min_val": -50.0, "min_inc": True, "max_val": 50.0, "max_inc": True,
    },
    "net_margin": {
        "source": "computed", "keys": ("net_margin",),
        "direction": "higher_better", "min_val": -100.0, "min_inc": True, "max_val": 100.0, "max_inc": True,
    },
    "operating_profit_margin": {
        "source": "computed", "keys": ("operating_profit_margin",),
        "direction": "higher_better", "min_val": -100.0, "min_inc": True, "max_val": 100.0, "max_inc": True,
    },
    "operating_expense_ratio": {
        "source": "computed", "keys": ("operating_expense_ratio",),
        "direction": "lower_better", "min_val": 0.0, "min_inc": True, "max_val": 150.0, "max_inc": True,
    },
    "dupont_net_margin": {
        "source": "computed", "keys": ("dupont_net_margin",),
        "direction": "higher_better", "min_val": -100.0, "min_inc": True, "max_val": 100.0, "max_inc": True,
    },
    "dupont_asset_turnover": {
        "source": "computed", "keys": ("dupont_asset_turnover",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": True, "max_val": 10.0, "max_inc": True,
    },
    "dupont_equity_multiplier": {
        "source": "computed", "keys": ("dupont_equity_multiplier",),
        "direction": "band", "min_val": 0.0, "min_inc": False, "max_val": 30.0, "max_inc": True,
    },
    "dupont_roe": {
        "source": "computed", "keys": ("dupont_roe",),
        "direction": "higher_better", "min_val": -100.0, "min_inc": True, "max_val": 100.0, "max_inc": True,
    },
    "eps_ttm": {
        "source": "computed", "keys": ("eps_ttm",),
        "direction": "higher_better", "min_val": -200.0, "min_inc": True, "max_val": 500.0, "max_inc": True,
    },
    "bvps": {
        "source": "computed", "keys": ("bvps",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 2000.0, "max_inc": True,
    },
    # Liquidity, Leverage & Solvency
    "current_ratio": {
        "source": "computed", "keys": ("current_ratio",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 30.0, "max_inc": True,
    },
    "equity_to_assets": {
        "source": "computed", "keys": ("equity_to_assets",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 100.0, "max_inc": True,
    },
    "asset_coverage": {
        "source": "computed", "keys": ("asset_coverage",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 50.0, "max_inc": True,
    },
    "debt_to_equity": {
        "source": "computed", "keys": ("debt_to_equity",),
        "direction": "lower_better", "min_val": 0.0, "min_inc": True, "max_val": 20.0, "max_inc": True,
    },
    "interest_coverage": {
        "source": "computed", "keys": ("interest_coverage",),
        "direction": "higher_better", "min_val": -50.0, "min_inc": True, "max_val": 500.0, "max_inc": True,
    },
    "solvency_ratio": {
        "source": "computed", "keys": ("solvency_ratio",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 200.0, "max_inc": True,
    },
    # Efficiency & Cash Flow
    "asset_turnover": {
        "source": "computed", "keys": ("asset_turnover",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 500.0, "max_inc": True,
    },
    "fixed_asset_turnover": {
        "source": "computed", "keys": ("fixed_asset_turnover",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 50.0, "max_inc": True,
    },
    "working_capital_turnover": {
        "source": "computed", "keys": ("working_capital_turnover",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 100.0, "max_inc": True,
    },
    "dso": {
        "source": "computed", "keys": ("dso",),
        "direction": "lower_better", "min_val": 0.0, "min_inc": True, "max_val": 730.0, "max_inc": True,
    },
    "cash_flow_ratio": {
        "source": "computed", "keys": ("cash_flow_ratio",),
        "direction": "higher_better", "min_val": -20.0, "min_inc": True, "max_val": 30.0, "max_inc": True,
    },
    "cfo_to_ebitda": {
        "source": "computed", "keys": ("cfo_to_ebitda",),
        "direction": "higher_better", "min_val": -10.0, "min_inc": True, "max_val": 10.0, "max_inc": True,
    },
    "cfo_to_net_profit": {
        "source": "computed", "keys": ("cfo_to_net_profit",),
        "direction": "higher_better", "min_val": -10.0, "min_inc": True, "max_val": 10.0, "max_inc": True,
    },
    "cfo_to_revenue": {
        "source": "computed", "keys": ("cfo_to_revenue",),
        "direction": "higher_better", "min_val": -100.0, "min_inc": True, "max_val": 100.0, "max_inc": True,
    },
    "qoq_profit_momentum": {
        "source": "computed", "keys": ("qoq_profit_momentum",),
        "direction": "higher_better", "min_val": -200.0, "min_inc": True, "max_val": 500.0, "max_inc": True,
    },
    # BFI & Insurance Computed
    "net_interest_margin": {
        "source": "computed", "keys": ("net_interest_margin",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 20.0, "max_inc": True,
    },
    "loan_to_asset": {
        "source": "computed", "keys": ("loan_to_asset",),
        "direction": "band", "min_val": 0.0, "min_inc": False, "max_val": 100.0, "max_inc": True,
    },
    "efficiency_ratio": {
        "source": "computed", "keys": ("efficiency_ratio",),
        "direction": "lower_better", "min_val": 0.0, "min_inc": False, "max_val": 150.0, "max_inc": True,
    },
    "investment_yield": {
        "source": "computed", "keys": ("investment_yield",),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 30.0, "max_inc": True,
    },
    "combined_ratio": {
        "source": "computed", "keys": ("combined_ratio",),
        "direction": "lower_better", "min_val": 0.0, "min_inc": False, "max_val": 200.0, "max_inc": True,
    },
    # Raw BFI Regulatory Metrics
    "CAR": {
        "source": "raw", "keys": ("CAR", "car"),
        "direction": "higher_better", "min_val": 0.0, "min_inc": False, "max_val": 60.0, "max_inc": True,
    },
    "NPL": {
        "source": "raw", "keys": ("NPL", "npl"),
        "direction": "lower_better", "min_val": 0.0, "min_inc": True, "max_val": 30.0, "max_inc": True,
    },
    "Cost of funds": {
        "source": "raw", "keys": ("Cost of funds", "Cost of Funds"),
        "direction": "lower_better", "min_val": 0.0, "min_inc": False, "max_val": 25.0, "max_inc": True,
    },
    "Credit To Deposit Ratio": {
        "source": "raw", "keys": ("Credit To Deposit Ratio", "CD ratio", "CD Ratio", "cd_ratio"),
        "direction": "band", "min_val": 0.0, "min_inc": False, "max_val": 120.0, "max_inc": True,
    },
}


def _to_float(val) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return None


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return sorted_vals[0]
    k = (n - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] + (k - f) * (sorted_vals[c] - sorted_vals[f])


def _passes_bounds(val: float, spec: dict) -> bool:
    lo = spec.get("min_val")
    hi = spec.get("max_val")
    if lo is not None:
        if spec.get("min_inc", True):
            if val < lo:
                return False
        else:
            if val <= lo:
                return False
    if hi is not None:
        if spec.get("max_inc", True):
            if val > hi:
                return False
        else:
            if val >= hi:
                return False
    return True


def _pick_latest_valid_quarter(quarters: list[dict]) -> dict | None:
    if not quarters:
        return None
    sorted_q = sorted(quarters, key=quarterly_db._sort_key)
    for q in reversed(sorted_q):
        if q.get("raw") or q.get("computed"):
            return q
    return sorted_q[-1]


def build_quarterly_benchmarks(sector: str | None = None, quarterly_dir: str | None = None) -> dict:
    """Aggregate per-sector percentiles, medians, and outlier-filtered best performers."""
    q_dir = quarterly_dir or quarterly_db.QUARTERLY_DIR
    by_sector: dict[str, list[tuple[str, dict]]] = {}

    if os.path.exists(q_dir):
        for path in sorted(glob.glob(os.path.join(q_dir, "*.json"))):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    doc = json.load(f)
            except Exception:
                continue

            sym = (doc.get("symbol") or os.path.basename(path)[:-5]).upper()
            quarters = doc.get("quarters") or []
            latest = _pick_latest_valid_quarter(quarters)
            if not latest:
                continue

            sec = quarterly_db.normalize_sector(
                doc.get("sector") or latest.get("sector"),
                doc.get("company_name"),
            )
            if sec in SKIP_SECTORS:
                continue

            by_sector.setdefault(sec, []).append((sym, latest))

    target_sector = None
    if sector and str(sector).strip():
        raw_sec = str(sector).strip()
        norm = quarterly_db.normalize_sector(raw_sec)
        if norm != "Others" or raw_sec.lower() == "others":
            target_sector = norm
        else:
            # Case-insensitive fallback match against known sector keys
            for k in by_sector:
                if k.lower() == raw_sec.lower():
                    target_sector = k
                    break
            if target_sector is None:
                target_sector = raw_sec

    sectors_out = {}
    total_symbols = 0
    for sec_name in sorted(by_sector.keys()):
        if target_sector and sec_name.lower() != target_sector.lower():
            continue

        entries = by_sector[sec_name]
        total_symbols += len(entries)
        metrics_out = {}

        for metric_name, spec in METRIC_SPECS.items():
            src_key = spec["source"]
            lookup_keys = spec["keys"]
            valid_pairs: list[tuple[str, float]] = []

            for sym, q in entries:
                bucket = q.get(src_key) or {}
                raw_val = None
                for k in lookup_keys:
                    if bucket.get(k) is not None:
                        raw_val = _to_float(bucket.get(k))
                        if raw_val is not None:
                            break
                if raw_val is None:
                    continue
                if _passes_bounds(raw_val, spec):
                    valid_pairs.append((sym, raw_val))

            if not valid_pairs:
                continue

            sorted_vals = sorted(v for _, v in valid_pairs)
            p25 = _percentile(sorted_vals, 25.0)
            med = _percentile(sorted_vals, 50.0)
            p75 = _percentile(sorted_vals, 75.0)
            direction = spec["direction"]

            if direction == "higher_better":
                best_sym, best_val = max(valid_pairs, key=lambda x: (x[1], x[0]))
            elif direction == "lower_better":
                best_sym, best_val = min(valid_pairs, key=lambda x: (x[1], x[0]))
            else:  # "band" -> closest to sector median
                best_sym, best_val = min(valid_pairs, key=lambda x: (abs(x[1] - med), x[0]))

            metrics_out[metric_name] = {
                "median": round(med, 2),
                "p25": round(p25, 2),
                "p75": round(p75, 2),
                "count": len(valid_pairs),
                "direction": direction,
                "best": {
                    "symbol": best_sym,
                    "value": round(best_val, 2),
                },
            }

        sectors_out[sec_name] = {
            "symbol_count": len(entries),
            "metrics": metrics_out,
        }

    return {
        "generated_at": datetime.now().isoformat(),
        "sector_count": len(sectors_out),
        "symbol_count": total_symbols,
        "sectors": sectors_out,
    }


if __name__ == "__main__":
    result = build_quarterly_benchmarks()
    print(f"Computed benchmarks for {result['sector_count']} sectors ({result['symbol_count']} symbols).")
    for sec, info in result["sectors"].items():
        print(f"  {sec}: {info['symbol_count']} symbols, {len(info['metrics'])} metrics")
