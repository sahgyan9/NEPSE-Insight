"""
Phase 2 input sensitivity: signal-day price basis and EPS definition
====================================================================
EXPLORATORY. NOT PRE-REGISTERED. Written 2026-12-23, after the Phase 2 results and the first
forward record existed. It changes no pre-registered result and writes only under .tmp/.

What it asks
  1. build_record() takes the signal-day price (P/E, P/B, Graham discount, dividend yield) from
     the bonus/rights ADJUSTED series, which is restated for issues made after the signal date.
     How much do the Phase 2 figures depend on that?
  2. computed.eps_ttm changed definition on 26 November (commit c26e142). How much do the figures
     depend on which definition is used?

Inputs (read from git, so a later data refresh does not change the output)
  data 05c8ffe   db/quarterly, db/prices, db/dividend_data.json  (Phase 2 inputs)
  data 4a0aa2d   the same three                                  (inputs of the first forward record)
  code 61e705e   frozen v2, the pre-registered Phase 2 result
  code 05c8ffe   frozen v3, the forward-test rules

Method
  The frozen loop (run -> score_at -> build_record -> score_universe -> evaluate_period) is used
  unchanged. This script only changes what build_record() is given: the price it sees, or the
  quarterly rows it reads. Returns stay on adjusted closes in every variant. The "as published"
  variant is checked against docs/research/PHASE2_RESULTS.md on every run.

Price variants
  adjusted      as run: the adjusted close on the signal date
  quoted        the close actually quoted that day (raw series)
  report_basis  the quoted close, put back on the share basis of the report it is divided by
                (it differs from "quoted" only for a bonus/rights between quarter end and signal)

Usage
  .venv/Scripts/python.exe tools/sensitivity_phase2_inputs.py

Outputs (.tmp/sens_phase2/)
  report.md     the tables
  results.json  per code version, variant and lag: summary, per-period figures, holdings
"""

import argparse
import bisect
import copy
import glob
import io
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tarfile
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, ".tmp", "sens_phase2")
DATA = {"phase2": "05c8ffe", "current": "4a0aa2d"}
CODE = {"v2": "61e705e", "v3": "05c8ffe"}
DATA_PATHS = ["db/quarterly", "db/prices", "db/dividend_data.json"]
CODE_PATHS = ["quarterly_db.py", "tools/score_sector_leaders.py",
              "tools/backtest_sector_leaders.py", "tools/report_availability.py"]
LAGS = (45, 60, 90)
EPS_KEYS = ("EPS Reported", "EPS(Rs.)", "EPS")          # precedence of the harvester
BVPS_KEYS = ("Book Value Reported", "Book Value(Rs.)")

# key, label, data set, price mode, reported EPS, reported book value, variant it is compared with
VARIANTS = [
    ("as_run", "As published (adjusted price, stored EPS)", "phase2", "adjusted", False, False, None),
    ("quoted", "Price as quoted that day", "phase2", "quoted", False, False, "as_run"),
    ("report_basis", "Price on the report's share basis", "phase2", "report_basis", False, False, "as_run"),
    ("eps_reported", "Reported EPS", "phase2", "adjusted", True, False, "as_run"),
    ("both", "Report-basis price + reported EPS", "phase2", "report_basis", True, False, "as_run"),
    ("now_as_run", "Today's data, nothing else changed", "current", "adjusted", False, False, "as_run"),
    ("now_eps", "Today's data, reported EPS", "current", "adjusted", True, False, "now_as_run"),
    ("now_published", "Today's data, report-basis price, reported EPS and book value", "current",
     "report_basis", True, True, "now_as_run"),
]

# PHASE2_RESULTS.md headline rows: gross %/yr, mean excess %/period, its t, mean IC, its t
PUBLISHED = {
    "v2": {45: (17.2, 0.50, 0.70, 0.088, 1.95), 60: (13.4, -0.15, -0.21, 0.074, 1.56),
           90: (11.8, -0.01, -0.02, 0.078, 1.64)},
    "v3": {45: (17.2, 0.50, 0.72, 0.088, 1.95), 60: (14.0, 0.00, 0.00, 0.077, 1.62),
           90: (12.3, 0.11, 0.18, 0.080, 1.67)},
}


def extract(commit, paths, dest):
    """Fresh copy of `paths` as they were in `commit`."""
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    blob = subprocess.run(["git", "-C", ROOT, "archive", "--format=tar", commit, *paths],
                          capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        tar.extractall(dest, filter="data")


def number(v):
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(v)
    return float(v) if ok else None


def first_number(d, keys):
    return next((number(d.get(k)) for k in keys if number(d.get(k)) is not None), None)


# ---------------------------------------------------------------- price basis

class RawCloses:
    """Raw closes and the raw/adjusted factor of every symbol. The factor is 1 today and steps
    up, going back in time, at each bonus or rights issue."""

    def __init__(self, prices_dir, prices):
        self.raw, self.factors = {}, {}
        for path in glob.glob(os.path.join(prices_dir, "*.json")):
            if os.path.basename(path).startswith("_"):
                continue
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            sym = doc["symbol"]
            if sym not in prices.series:
                continue
            raw = {r[0]: r[4] for r in doc["raw"]["rows"] if r[4] and r[4] > 0}
            s = prices.series[sym]
            common = [(d, raw[d] / a) for d, a in zip(s["dates"], s["adj"]) if d in raw]
            self.raw[sym] = (sorted(raw), raw)
            self.factors[sym] = ([d for d, _ in common], [x for _, x in common])

    def quoted(self, sym, d):
        dates, raw = self.raw.get(sym, ([], {}))
        i = bisect.bisect_right(dates, d) - 1
        return raw[dates[i]] if i >= 0 else None

    def factor(self, sym, d):
        dates, factors = self.factors.get(sym, ([], []))
        if not dates:
            return 1.0
        return factors[max(bisect.bisect_right(dates, d) - 1, 0)]


def signal_view(BT, prices, closes, mode):
    """A Prices object for build_record() only: same dates and turnover, another signal price."""

    class View(BT.Prices):
        report_end = {}

        def last_on_or_before(self, sym, d):
            last, adj = super().last_on_or_before(sym, d)
            if adj is None or mode == "adjusted":
                return last, adj
            if mode == "quoted":
                return last, closes.quoted(sym, last) or adj
            return last, adj * closes.factor(sym, self.report_end[sym])

    return View(prices.series, prices.calendar)


# ---------------------------------------------------------------- per-share definition

def as_reported(docs, book):
    """Copy of the quarterly rows with the company's reported EPS (and, if `book`, book value per
    share) in the fields build_record() reads. Graham number and EPS growth follow."""
    out = copy.deepcopy(docs)
    for doc in out.values():
        original = {(q["fy"], q["quarter"]): number((q.get("computed") or {}).get("eps_ttm"))
                    for q in doc["quarters"]}
        reported = {(q["fy"], q["quarter"]): first_number(q.get("raw") or {}, EPS_KEYS)
                    for q in doc["quarters"]}

        def differs(k):
            a, b = reported.get(k), original.get(k)
            return a is not None and (b is None or abs(a - b) >= 0.005)

        for q in doc["quarters"]:
            key = (q["fy"], q["quarter"])
            start = int(q["fy"][:4]) - 1
            prior = (f"{start}-{(start + 1) % 100:02d}", q["quarter"])
            c = q.get("computed") or {}
            q["computed"] = c
            changed = False
            if differs(key):
                c["eps_ttm"], changed = reported[key], True
            if book:
                bv = first_number(q.get("raw") or {}, BVPS_KEYS)
                if bv is not None and number(c.get("bvps")) != bv:
                    c["bvps"], changed = bv, True
            if changed:
                eps, bv = number(c.get("eps_ttm")), number(c.get("bvps"))
                c.pop("graham_number", None)
                if eps and bv and eps > 0 and bv > 0:
                    c["graham_number"] = round(math.sqrt(22.5 * eps * bv), 2)
            if differs(key) or differs(prior):
                y = q.get("yoy") or {}
                q["yoy"] = y
                now, before = reported.get(key), reported.get(prior)
                if now is not None and before:
                    y["eps_ttm"] = round((now - before) / abs(before) * 100.0, 2)
                else:
                    y.pop("eps_ttm", None)
    return out


# ---------------------------------------------------------------- audits

def restatement_audit(BT, docs, closes):
    """Are stored per-share figures already restated for bonus/rights issued after the quarter?
    Looks only at quarters followed by an issue (factor > 1.04 at quarter end)."""
    out = {"quarters_followed_by_an_issue": 0, "book_value_uses_shares_at_the_time": 0,
           "book_value_restated_for_later_issue": 0, "book_value_neither": 0,
           "eps_checked_after_an_issue": 0, "eps_uses_shares_at_the_time": 0,
           "eps_restated_for_later_issue": 0, "eps_neither": 0,
           "quarters_with_reported_eps": 0, "stored_eps_equals_reported": 0}
    for sym, doc in docs.items():
        for q in doc["quarters"]:
            if q["fy"] < "2078-79" or sym not in closes.factors:
                continue
            c, r = q.get("computed") or {}, q.get("raw") or {}
            stored, rep = number(c.get("eps_ttm")), first_number(r, EPS_KEYS)
            if stored is not None and rep is not None:
                out["quarters_with_reported_eps"] += 1
                out["stored_eps_equals_reported"] += abs(stored - rep) <= 0.01 * max(abs(rep), 1)
            f = closes.factor(sym, q["_qe"].isoformat())
            equity, shares, bv = number(r.get("Total Equity")), number(r.get("Number of Shares")), number(c.get("bvps"))
            if f <= 1.04:
                continue
            profit = number(r.get("Net Profit"))
            if stored and profit and shares:          # annualised year-to-date profit per share then
                x = stored / (profit * 4.0 / q["quarter"] / shares)
                out["eps_checked_after_an_issue"] += 1
                if abs(x - 1) < 0.02:
                    out["eps_uses_shares_at_the_time"] += 1
                elif abs(x * f - 1) < 0.04:
                    out["eps_restated_for_later_issue"] += 1
                else:
                    out["eps_neither"] += 1
            if not (equity and shares and bv) or equity <= 0:
                continue
            x = bv / (equity / shares)
            out["quarters_followed_by_an_issue"] += 1
            if abs(x - 1) < 0.02:
                out["book_value_uses_shares_at_the_time"] += 1
            elif abs(x * f - 1) < 0.04:
                out["book_value_restated_for_later_issue"] += 1
            else:
                out["book_value_neither"] += 1
    return out


def price_audit(BT, docs, prices, closes, dividends, lag, holdings_by_period):
    """How often the price build_record() used differs from the one quoted that day."""
    records = differ = slots = slots_differ = between = 0
    ratios = []
    for period in holdings_by_period:
        signal = date.fromisoformat(period["signal"])
        for sym, doc in docs.items():
            known = BT.known_quarters(doc["quarters"], signal, lag)
            last, adj = prices.last_on_or_before(sym, signal.isoformat())
            if not known or adj is None:
                continue
            quoted = closes.quoted(sym, last) or adj
            basis = adj * closes.factor(sym, known[-1]["_qe"].isoformat())
            off = abs(quoted / adj - 1) > 0.01
            records += 1
            differ += off
            between += abs(basis / quoted - 1) > 0.01
            if off:
                ratios.append(quoted / adj)
            if sym in period["holdings"]:
                slots += 1
                slots_differ += off
    return {"company_dates": records, "price_differs_from_quoted": differ,
            "median_quoted_over_used_when_different": round(statistics.median(ratios), 3) if ratios else None,
            "issue_between_quarter_end_and_signal": between,
            "picks": slots, "picks_priced_differently": slots_differ}


# ---------------------------------------------------------------- one code version

def worker(version):
    code_dir = os.path.join(OUT, f"code_{version}")
    sys.path.insert(0, code_dir)
    from tools import backtest_sector_leaders as BT
    assert os.path.abspath(BT.__file__).startswith(code_dir), BT.__file__
    BT.check_frozen()
    original = BT.build_record

    data = {}
    for name in DATA:
        base = os.path.join(OUT, f"data_{name}", "db")
        docs = BT.load_quarterly(os.path.join(base, "quarterly"))
        prices = BT.Prices.load(set(docs), prices_dir=os.path.join(base, "prices"))
        data[name] = {"docs": docs, "prices": prices,
                      "closes": RawCloses(os.path.join(base, "prices"), prices),
                      "dividends": BT.load_dividends(os.path.join(base, "dividend_data.json"))}

    out = {"variants": {}, "restatement": {}, "price_audit": {}}
    for key, _, name, mode, eps, book, _ in VARIANTS:
        d = data[name]
        docs = as_reported(d["docs"], book) if eps else d["docs"]
        out["variants"][key] = {}
        for lag in LAGS:
            view = signal_view(BT, d["prices"], d["closes"], mode)

            def patched(sym, doc, signal, lag_, prices, dividends, view=view):
                known = BT.known_quarters(doc["quarters"], signal, lag_)
                if known:
                    view.report_end[sym] = known[-1]["_qe"].isoformat()
                return original(sym, doc, signal, lag_, view, dividends)

            BT.build_record = patched
            periods = BT.run(lag, d["prices"], docs, d["dividends"])
            BT.build_record = original
            out["variants"][key][lag] = {"summary": BT.summarize(periods), "periods": periods}
    for name, d in data.items():
        out["restatement"][name] = restatement_audit(BT, d["docs"], d["closes"])
    d = data["phase2"]
    for lag in LAGS:
        out["price_audit"][lag] = price_audit(BT, d["docs"], d["prices"], d["closes"], d["dividends"],
                                              lag, out["variants"]["as_run"][lag]["periods"])
    with open(os.path.join(OUT, f"worker_{version}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f)


# ---------------------------------------------------------------- report

def paired(a, b, key):
    """Mean and t-statistic of the period-by-period difference a - b."""
    diff = [x[key] - y[key] for x, y in zip(a, b) if x[key] is not None and y[key] is not None]
    sd = statistics.stdev(diff)
    mean = statistics.fmean(diff)
    return round(mean, 4), round(mean / (sd / math.sqrt(len(diff))), 2) if sd else None


def compare(variants):
    for key, *_, ref in VARIANTS:
        for lag, res in variants[key].items():
            if ref is None:
                continue
            base = variants[ref][lag]["periods"]
            mine = res["periods"]
            assert [p["rebalance"] for p in base] == [p["rebalance"] for p in mine]
            res["compared_with"] = ref
            res["picks_dropped"] = sum(len(set(b["holdings"]) - set(m["holdings"])) for b, m in zip(base, mine))
            res["picks_total"] = sum(len(b["holdings"]) for b in base)
            res["excess_difference"] = paired(mine, base, "excess_vs_matched")
            res["ic_difference"] = paired(mine, base, "ic")


def check_published(version, variants):
    bad = []
    for lag, want in PUBLISHED[version].items():
        s = variants["as_run"][str(lag)]["summary"]
        got = (s["port_gross"]["annualised"] * 100, s["excess_vs_matched"]["mean_per_period"] * 100,
               s["excess_vs_matched"]["t_stat"], s["ic"]["mean"], s["ic"]["t_stat"])
        tol = (0.051, 0.0051, 0.0051, 0.00051, 0.0051)
        if any(abs(g - w) > t for g, w, t in zip(got, want, tol)):
            bad.append(f"{version} lag {lag}: got {[round(g, 4) for g in got]}, published {list(want)}")
    return bad


def table(variants, lag):
    rows = ["| Variant | Picks changed | Mean excess / period (t) | Mean IC (t) | IC first 8 / last 7 | Gross / yr |",
            "|---|---|---|---|---|---|"]
    for key, label, *_ in VARIANTS:
        res = variants[key][str(lag)]
        s, ics = res["summary"], [p["ic"] for p in res["periods"]]
        changed = f"{res['picks_dropped']} of {res['picks_total']}" if "picks_dropped" in res else "-"
        ex, ic = s["excess_vs_matched"], s["ic"]
        rows.append(f"| {label} | {changed} | {ex['mean_per_period'] * 100:+.2f}% ({ex['t_stat']:.2f}) | "
                    f"{ic['mean']:.3f} ({ic['t_stat']:.2f}) | {statistics.fmean(ics[:8]):.3f} / "
                    f"{statistics.fmean(ics[8:]):.3f} | {s['port_gross']['annualised'] * 100:.1f}% |")
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--worker", choices=list(CODE), help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.worker:
        return worker(args.worker)

    os.makedirs(OUT, exist_ok=True)
    for name, commit in DATA.items():
        extract(commit, DATA_PATHS, os.path.join(OUT, f"data_{name}"))
    results, mismatches = {}, []
    for version, commit in CODE.items():
        extract(commit, CODE_PATHS, os.path.join(OUT, f"code_{version}"))
        subprocess.run([sys.executable, os.path.abspath(__file__), "--worker", version], check=True)
        with open(os.path.join(OUT, f"worker_{version}.json"), encoding="utf-8") as f:
            results[version] = json.load(f)
        os.remove(os.path.join(OUT, f"worker_{version}.json"))
        compare(results[version]["variants"])
        mismatches += check_published(version, results[version]["variants"])

    lines = ["# Phase 2 input sensitivity (EXPLORATORY, not pre-registered)", "",
             "Reproduction of PHASE2_RESULTS.md by the 'As published' variant: "
             + ("exact to the printed digits." if not mismatches else "MISMATCH: " + "; ".join(mismatches)), ""]
    for version in CODE:
        for lag in (60, 45, 90):
            lines += [f"## {version}, lag {lag}", ""] + table(results[version]["variants"], lag) + [""]
        lines += [f"## {version}: paired differences per period (variant minus its comparison)", "",
                  "| Variant | Lag | Excess difference (t) | IC difference (t) |", "|---|---|---|---|"]
        for key, label, *_, ref in VARIANTS:
            if ref is None:
                continue
            for lag in LAGS:
                res = results[version]["variants"][key][str(lag)]
                (ex, ex_t), (ic, ic_t) = res["excess_difference"], res["ic_difference"]
                lines.append(f"| {label} | {lag} | {ex * 100:+.2f}% ({ex_t}) | {ic:+.4f} ({ic_t}) |")
        lines.append("")
    lines += ["## Stored per-share figures (quarters followed by a bonus/rights issue)", "",
              "```json", json.dumps(results["v2"]["restatement"], indent=1), "```", "",
              "## Signal-day price used against the price quoted that day (Phase 2 data, v2 picks)", "",
              "```json", json.dumps(results["v2"]["price_audit"], indent=1), "```", ""]

    with open(os.path.join(OUT, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump({"exploratory": True, "data_commits": DATA, "code_commits": CODE, **results}, f, indent=1)
    print("\n".join(lines))
    if mismatches:
        raise SystemExit("The 'as published' variant does not reproduce PHASE2_RESULTS.md")


if __name__ == "__main__":
    main()
