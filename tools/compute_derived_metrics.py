import os
import json
import math

_BFI_REVENUE_KEYS = (
    "Total Operating Income",
    "Revenue",
    "Interest Income",
)

_NON_BFI_REVENUE_KEYS = (
    "Revenue",
    "Revenue from Operations",
    "Revenue from Operation",
    "Revenue from Contract with Customers",
    "Net Premium",
    "Gross Premium",
    "Total Revenue",
    "Total Operating Income",
    "Interest Income",
)

REVENUE_KEYS = _NON_BFI_REVENUE_KEYS

_INTEREST_EXP_KEYS = (
    "Finance Cost",
    "Financial Expenses",
    "Financial Charges",
    "Interest Expense",
    "Finance Expenses",
)

_DEPRECIATION_KEYS = (
    "Depreciation",
    "Depreciation & Amortization",
    "Depreciation & Amortisation",
    "Depreciation and Amortization",
)

_RECEIVABLES_KEYS = (
    "Trade Receivables",
    "Trade Recievables",
    "Account Receivables",
    "Receivables",
)

_CFO_KEYS = (
    "CFO",
    "Cash Flow from Operating Activities",
    "Operating Cash Flow",
    "Net Cash Flow from Operating Activities",
)


def _first_raw_key(raw: dict, keys: tuple[str, ...]):
    """Return (key, value) for the first non-None value in raw matching keys in priority order."""
    for k in keys:
        v = raw.get(k)
        if v is not None:
            return k, v
    return None, None


def _first_raw(raw: dict, keys: tuple[str, ...]):
    """Return the first non-None numeric value from raw matching keys in priority order."""
    _, val = _first_raw_key(raw, keys)
    return val


def _prior_fy(fy):
    """Return the immediately preceding fiscal year string (e.g. '2083-84' -> '2082-83')."""
    if not isinstance(fy, str) or "-" not in fy:
        return None
    parts = fy.split("-")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    return f"{int(parts[0]) - 1}-{(int(parts[1]) - 1) % 100:02d}"


def _has_prior_ttm_pair(q_index: dict, q: dict, key: str) -> bool:
    """Return True if quarter==4 or both prior-year Q4 and prior-year same-quarter have key in raw."""
    quarter = q.get("quarter")
    if not quarter or key is None:
        return False
    if quarter == 4:
        return True
    pfy = _prior_fy(q.get("fy"))
    if not pfy:
        return False
    q4_prev = (q_index.get((pfy, 4)) or {}).get("raw", {}).get(key)
    same_prev = (q_index.get((pfy, quarter)) or {}).get("raw", {}).get(key)
    return q4_prev is not None and same_prev is not None


def _ttm_flow(q_index: dict, q: dict, key: str):
    """Build TTM flow from cumulative YTD raw values (Q4_prev - same_Q_prev + Q_curr),
    falling back to 4/quarter annualization only when prior-year quarters are missing."""
    raw = q.get("raw") or {}
    curr = raw.get(key)
    quarter = q.get("quarter")
    if curr is None or not quarter:
        return None
    if quarter == 4:
        return curr
    pfy = _prior_fy(q.get("fy"))
    if pfy:
        q4_prev = (q_index.get((pfy, 4)) or {}).get("raw", {}).get(key)
        same_prev = (q_index.get((pfy, quarter)) or {}).get("raw", {}).get(key)
        if q4_prev is not None and same_prev is not None:
            return q4_prev - same_prev + curr
    return curr * (4.0 / quarter)


def calculate_derived_metrics(symbols=None):
    """Recompute derived ratios and write them back into db/quarterly/<SYM>.json.

    symbols: optional list of symbols to process. Default (None) processes every file.
    Tests must pass the symbols they mocked, otherwise they rewrite the real dataset.
    """
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    quarterly_dir = os.path.join(project_root, "db", "quarterly")

    if not os.path.exists(quarterly_dir):
        print(f"Error: quarterly directory {quarterly_dir} does not exist.")
        return

    files = [f for f in os.listdir(quarterly_dir) if f.endswith(".json")]
    if symbols is not None:
        wanted = {f"{s.upper()}.json" for s in symbols}
        files = [f for f in files if f in wanted]
    print(f"Found {len(files)} quarterly data files to process.")

    for filename in files:
        filepath = os.path.join(quarterly_dir, filename)
        with open(filepath, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
            except Exception as e:
                print(f"Failed to load {filename}: {e}")
                continue

        quarters = data.get("quarters", [])
        if not quarters:
            continue

        print(f"Processing {data.get('symbol')}...")

        # Sort quarters chronologically to calculate QoQ momentum and TTM flows
        quarters_sorted = sorted(quarters, key=lambda x: (x.get("fy", ""), x.get("quarter", 0)))
        q_index = {(q.get("fy"), q.get("quarter")): q for q in quarters_sorted}
        single_profits = []
        for idx, q_curr in enumerate(quarters_sorted):
            raw_curr = q_curr.get("raw", {})
            q_num = q_curr.get("quarter", 0)
            net_profit_curr = raw_curr.get("Net Profit")

            single_profit = None
            if net_profit_curr is not None:
                if q_num == 1:
                    single_profit = net_profit_curr
                else:
                    prev_q = None
                    for j in range(idx - 1, -1, -1):
                        if quarters_sorted[j].get("fy") == q_curr.get("fy") and quarters_sorted[j].get("quarter") == q_num - 1:
                            prev_q = quarters_sorted[j]
                            break
                    if prev_q:
                        prev_net_profit = prev_q.get("raw", {}).get("Net Profit")
                        if prev_net_profit is not None:
                            single_profit = net_profit_curr - prev_net_profit
            single_profits.append(single_profit)

        for idx, q in enumerate(quarters_sorted):
            raw = q.get("raw", {})
            computed = q.setdefault("computed", {})
            yoy = q.get("yoy", {})

            sector_norm = (data.get("sector") or q.get("sector") or "").strip().lower()
            is_bank_or_micro = (
                "bank" in sector_norm
                or "microfinance" in sector_norm
                or "laghubitta" in sector_norm
                or sector_norm == "finance"
            )
            is_insurance = "insurance" in sector_norm
            rev_keys = _BFI_REVENUE_KEYS if is_bank_or_micro else _NON_BFI_REVENUE_KEYS

            # --- 1. EPS & Book Value ---
            eps = computed.get("eps_ttm")
            if eps is None:
                eps = raw.get("EPS Reported")
            bvps = computed.get("bvps")
            if bvps is None:
                bvps = raw.get("Book Value Reported")

            # --- 2. Graham Number ---
            graham_number = None
            if eps is not None and bvps is not None:
                if eps > 0 and bvps > 0:
                    try:
                        graham_number = round(math.sqrt(22.5 * eps * bvps), 2)
                    except ValueError:
                        pass
            computed["graham_number"] = graham_number

            # --- 3. Earnings Yield ---
            pe = computed.get("pe_ratio")
            earnings_yield = None
            if pe is not None and pe > 0:
                earnings_yield = round((1.0 / pe) * 100, 2)
            computed["earnings_yield"] = earnings_yield

            # --- 4. PEG Ratio ---
            growth_rate = yoy.get("net_profit_ttm")
            if growth_rate is None:
                growth_rate = yoy.get("Net Profit")
            peg_ratio = None
            if pe is not None and pe > 0 and growth_rate is not None and growth_rate > 0:
                peg_ratio = round(pe / growth_rate, 2)
            computed["peg_ratio"] = peg_ratio

            # --- 5. DuPont ROE Decomposition & Asset Turnover ---
            net_profit_ttm = computed.get("net_profit_ttm")
            if net_profit_ttm is None:
                net_profit_ttm = _ttm_flow(q_index, q, "Net Profit")

            rev_key, _ = _first_raw_key(raw, rev_keys)
            revenue_ttm = computed.get("revenue_ttm")
            if revenue_ttm is None and rev_key is not None:
                revenue_ttm = _ttm_flow(q_index, q, rev_key)

            total_assets = raw.get("Total Assets")
            total_equity = raw.get("Total Equity")

            net_margin = None
            dupont_asset_turnover = None
            equity_multiplier = None
            dupont_roe = None

            if net_profit_ttm is not None and revenue_ttm is not None and revenue_ttm != 0:
                net_margin = round((net_profit_ttm / revenue_ttm) * 100, 2)

            if revenue_ttm is not None and total_assets is not None and total_assets > 0:
                dupont_asset_turnover = round(revenue_ttm / total_assets, 4)

            if total_assets is not None and total_equity is not None and total_equity > 0:
                equity_multiplier = round(total_assets / total_equity, 2)

            if net_margin is not None and dupont_asset_turnover is not None and equity_multiplier is not None:
                dupont_roe = round(net_margin * dupont_asset_turnover * equity_multiplier, 2)

            computed["dupont_net_margin"] = net_margin
            computed["dupont_asset_turnover"] = dupont_asset_turnover
            computed["dupont_equity_multiplier"] = equity_multiplier
            computed["dupont_roe"] = dupont_roe

            # Keep NepseAlpha % asset_turnover intact when already stored; compute as % if missing
            if computed.get("asset_turnover") is None:
                if revenue_ttm is not None and total_assets is not None and total_assets > 0:
                    computed["asset_turnover"] = round((revenue_ttm / total_assets) * 100, 2)

            # --- 6. Debt-to-Equity Ratio ---
            borrowings = _first_raw(raw, ("Borrowings", "Loans and Borrowings"))
            debt_to_equity = None
            if borrowings is not None and total_equity is not None and total_equity > 0:
                debt_to_equity = round(borrowings / total_equity, 2)
            computed["debt_to_equity"] = debt_to_equity

            # --- 7. Net Interest Margin (NIM) for BFIs ---
            nim = None
            if is_bank_or_micro:
                ttm_nii = _ttm_flow(q_index, q, "Net Interest Income")
                if ttm_nii is not None and total_assets is not None and total_assets > 0:
                    nim = round((ttm_nii / total_assets) * 100, 2)
            computed["net_interest_margin"] = nim

            # --- 8. Operating Profit Margin & Operating Expense Ratio (TTM flows) ---
            op_key, op_curr = _first_raw_key(raw, ("Operating Profit", "Total Operating Profit"))
            int_key, int_curr = _first_raw_key(raw, _INTEREST_EXP_KEYS)
            pbt_key, pbt_curr = _first_raw_key(raw, ("Profit Before Tax", "Net Profit/(Loss) Before Tax", "Profit before income tax"))

            # When NepseAlpha stores Total Operating Profit = 0.0 sentinel and PBT exists, derive EBIT
            use_ebit_fallback = (
                not is_bank_or_micro
                and pbt_curr is not None
                and (op_curr is None or (op_key == "Total Operating Profit" and op_curr == 0.0))
            )

            if use_ebit_fallback:
                pbt_flow = _ttm_flow(q_index, q, pbt_key)
                int_flow_for_ebit = _ttm_flow(q_index, q, int_key) if int_key else 0.0
                op_flow = (pbt_flow + (int_flow_for_ebit or 0.0)) if pbt_flow is not None else None
            else:
                op_flow = _ttm_flow(q_index, q, op_key) if op_key else None

            rev_flow = _ttm_flow(q_index, q, rev_key) if rev_key else None

            op_margin = None
            if op_flow is not None and rev_flow is not None and rev_flow > 0:
                op_margin = round((op_flow / rev_flow) * 100, 2)
            computed["operating_profit_margin"] = op_margin

            op_expense_ratio = None
            if not is_bank_or_micro:
                if op_flow is not None and rev_flow is not None and rev_flow > 0:
                    op_expense_ratio = round(((rev_flow - op_flow) / rev_flow) * 100, 2)
            computed["operating_expense_ratio"] = op_expense_ratio

            # --- 9. Revenue per Share ---
            revenue_per_share = None
            shares = raw.get("Number of Shares")
            if revenue_ttm is not None and shares is not None and shares > 0:
                revenue_per_share = round(revenue_ttm / shares, 2)
            computed["revenue_per_share"] = revenue_per_share

            # --- 10. QoQ Profit Momentum ---
            qoq_momentum = None
            if idx > 0:
                curr_single = single_profits[idx]
                prev_single = single_profits[idx - 1]
                if curr_single is not None and prev_single is not None and prev_single > 0:
                    qoq_momentum = round(((curr_single - prev_single) / prev_single) * 100, 2)
            computed["qoq_profit_momentum"] = qoq_momentum

            # --- 11. Loan-to-Asset Ratio ---
            loans = raw.get("Loans and Advances to Customers")
            if loans is None:
                loans = raw.get("Loans and Advances to BFIs")
            loan_to_asset = None
            if is_bank_or_micro:
                if loans is not None and total_assets is not None and total_assets > 0:
                    loan_to_asset = round((loans / total_assets) * 100, 2)
            computed["loan_to_asset"] = loan_to_asset

            # --- 12. Efficiency Ratio ---
            total_op_income = _first_raw(raw, ("Total Operating Income", "Revenue"))
            efficiency_ratio = None
            if is_bank_or_micro:
                if total_op_income and op_curr is not None and total_op_income > 0:
                    op_expenses = total_op_income - op_curr
                    efficiency_ratio = round((op_expenses / total_op_income) * 100, 2)
            computed["efficiency_ratio"] = efficiency_ratio

            # --- 13. Interest Coverage Ratio ---
            # Undefined for BFIs (interest expense is already deducted in NII/OpProfit).
            # Use _ttm_flow() only when prior quarters have the same keys; else cumulative same-period.
            interest_coverage = None
            if not is_bank_or_micro:
                if int_key is not None and int_curr is not None and int_curr > 0:
                    ebit_val = None
                    int_val = None
                    if use_ebit_fallback:
                        if _has_prior_ttm_pair(q_index, q, pbt_key) and _has_prior_ttm_pair(q_index, q, int_key):
                            pbt_t = _ttm_flow(q_index, q, pbt_key)
                            int_t = _ttm_flow(q_index, q, int_key)
                            if pbt_t is not None and int_t is not None:
                                ebit_val = pbt_t + int_t
                                int_val = int_t
                        else:
                            ebit_val = pbt_curr + int_curr
                            int_val = int_curr
                    elif op_key is not None and op_curr is not None:
                        if _has_prior_ttm_pair(q_index, q, op_key) and _has_prior_ttm_pair(q_index, q, int_key):
                            ebit_val = _ttm_flow(q_index, q, op_key)
                            int_val = _ttm_flow(q_index, q, int_key)
                        else:
                            ebit_val = op_curr
                            int_val = int_curr

                    if ebit_val is not None and int_val is not None and int_val > 0:
                        interest_coverage = round(ebit_val / int_val, 2)
            computed["interest_coverage"] = interest_coverage

            # --- 14. Fixed Asset Turnover ---
            fixed_asset_turnover = None
            is_capital_heavy = any(k in sector_norm for k in ["hydro", "manufactur", "hotel", "trading", "telecom"])
            current_assets = _first_raw(raw, ("Current Assets", "Total Current Assets"))
            current_liab = _first_raw(raw, ("Current Liabilities", "Total Current Liabilities"))
            if is_capital_heavy:
                if revenue_ttm is not None and total_assets is not None and current_assets is not None:
                    fixed_assets = total_assets - current_assets
                    if fixed_assets > 0:
                        fixed_asset_turnover = round(revenue_ttm / fixed_assets, 2)
            computed["fixed_asset_turnover"] = fixed_asset_turnover

            # --- 15. Insurance Investment Yield & Combined Ratio ---
            investment_yield = None
            combined_ratio = None
            if is_insurance:
                ttm_inv_income = _ttm_flow(q_index, q, "Income From Investment Loans And Others")
                total_inv = raw.get("Total Investment and Loans")
                if ttm_inv_income is not None and total_inv is not None and total_inv > 0:
                    investment_yield = round((ttm_inv_income / total_inv) * 100, 2)

                net_claim = raw.get("Net Claim Payment")
                net_premium = raw.get("Net Premium")
                management_exp = raw.get("Management Expenses")
                if net_claim is not None and net_premium is not None and net_premium > 0:
                    claims_ratio = net_claim / net_premium
                    expense_ratio = (management_exp / net_premium) if management_exp else 0.0
                    combined_ratio = round((claims_ratio + expense_ratio) * 100, 2)
            computed["investment_yield"] = investment_yield
            computed["combined_ratio"] = combined_ratio

            # --- 16. Liquidity & Working Capital (Non-BFIs) ---
            current_ratio = None
            working_capital = None
            working_capital_turnover = None
            if not is_bank_or_micro:
                if current_assets is not None and current_liab is not None:
                    working_capital = round(current_assets - current_liab, 2)
                    if current_liab > 0:
                        current_ratio = round(current_assets / current_liab, 2)
                    if revenue_ttm is not None and working_capital > 0:
                        working_capital_turnover = round(revenue_ttm / working_capital, 2)
            computed["current_ratio"] = current_ratio
            computed["working_capital"] = working_capital
            computed["working_capital_turnover"] = working_capital_turnover

            # --- 17. Equity-to-Assets & Asset Coverage ---
            equity_to_assets = None
            asset_coverage = None
            total_liab = None
            if total_assets is not None and total_equity is not None:
                total_liab = total_assets - total_equity
                if total_assets > 0:
                    equity_to_assets = round((total_equity / total_assets) * 100, 2)
                    if total_liab > 0:
                        asset_coverage = round(total_assets / total_liab, 2)
            computed["equity_to_assets"] = equity_to_assets
            computed["asset_coverage"] = asset_coverage

            # --- 18. EBITDA TTM & Solvency Ratio ---
            depr_key, depr_curr = _first_raw_key(raw, _DEPRECIATION_KEYS)
            depr_ttm = _ttm_flow(q_index, q, depr_key) if depr_key else None

            ebitda_ttm = None
            if raw.get("EBITDA") is not None:
                ebitda_raw_ttm = _ttm_flow(q_index, q, "EBITDA")
                if ebitda_raw_ttm is not None:
                    ebitda_ttm = round(ebitda_raw_ttm, 2)
            elif not is_bank_or_micro and depr_key is not None and depr_ttm is not None and op_flow is not None:
                ebitda_ttm = round(op_flow + depr_ttm, 2)
            computed["ebitda_ttm"] = ebitda_ttm

            solvency_ratio = None
            if is_insurance:
                solv_val = raw.get("Solvency Ratio")
                if solv_val is not None:
                    solvency_ratio = round(solv_val, 2) if isinstance(solv_val, (int, float)) else solv_val
            elif is_bank_or_micro:
                car_val = raw.get("CAR")
                if car_val is not None:
                    solvency_ratio = round(car_val, 2) if isinstance(car_val, (int, float)) else car_val
            else:
                if depr_key is not None and depr_ttm is not None and net_profit_ttm is not None and total_liab is not None and total_liab > 0:
                    solvency_ratio = round(((net_profit_ttm + depr_ttm) / total_liab) * 100, 2)
            computed["solvency_ratio"] = solvency_ratio

            # --- 19. Days Sales Outstanding (DSO) ---
            dso = None
            if not is_bank_or_micro and not is_insurance:
                receivables = _first_raw(raw, _RECEIVABLES_KEYS)
                if receivables is not None and revenue_ttm is not None and revenue_ttm > 0:
                    dso = round((receivables / revenue_ttm) * 365.0, 1)
            computed["dso"] = dso

            # --- 20. Cash-Flow Ratios ---
            cfo_key, _ = _first_raw_key(raw, _CFO_KEYS)
            cfo_ttm = _ttm_flow(q_index, q, cfo_key) if cfo_key else None

            cash_flow_ratio = None
            cfo_to_ebitda = None
            cfo_to_net_profit = None
            cfo_to_revenue = None
            if cfo_ttm is not None:
                if current_liab is not None and current_liab > 0:
                    cash_flow_ratio = round(cfo_ttm / current_liab, 2)
                if ebitda_ttm is not None and ebitda_ttm > 0:
                    cfo_to_ebitda = round(cfo_ttm / ebitda_ttm, 2)
                if net_profit_ttm is not None and net_profit_ttm > 0:
                    cfo_to_net_profit = round(cfo_ttm / net_profit_ttm, 2)
                if revenue_ttm is not None and revenue_ttm > 0:
                    cfo_to_revenue = round((cfo_ttm / revenue_ttm) * 100, 2)

            computed["cash_flow_ratio"] = cash_flow_ratio
            computed["cfo_to_ebitda"] = cfo_to_ebitda
            computed["cfo_to_net_profit"] = cfo_to_net_profit
            computed["cfo_to_revenue"] = cfo_to_revenue

        # Write back to JSON file
        data["quarters"] = quarters_sorted
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    print("Derived metrics calculation complete!")


if __name__ == "__main__":
    calculate_derived_metrics()
