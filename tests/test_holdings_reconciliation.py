"""Read-only reconciliation regression tests; all file access is temp-scoped."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import portfolio_db


CSV = "S.N,Scrip Name,WACC Calculated Quantity,WACC Rate\n1,AAA,10,100\n"


class HoldingsReconciliationTests(unittest.TestCase):
    def setUp(self):
        scratch = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".tmp"))
        os.makedirs(scratch, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.db_path = os.path.join(self.temp.name, "portfolio.json")
        self.db = {
            "holdings": [{"symbol": "AAA", "quantity": 8, "avgCost": 90}, {"symbol": "BBB", "quantity": 3, "avgCost": 50}],
            "transactions": [
                {"type": "BUY", "symbol": "AAA", "quantity": 8, "source": "manual"},
                {"type": "BUY", "symbol": "AAA", "quantity": 2, "source": "meroshare: IPO"},
                {"type": "SELL", "symbol": "BBB", "quantity": 3, "source": "manual"},
                {"type": "TRANSFER", "symbol": "CCC", "quantity": 99},
                {"type": "BUY", "symbol": "DDD", "quantity": 4, "source": "bulk-import: summary"},
                {"type": "BUY", "symbol": "EEE", "quantity": 5},
                {"type": "SELL", "symbol": "EEE", "quantity": 5},
            ],
        }
        with open(self.db_path, "w", encoding="utf-8") as f:
            json.dump(self.db, f)

    def tearDown(self):
        self.temp.cleanup()

    def test_preview_is_read_only_and_rejects_duplicate_symbols(self):
        with open(self.db_path, "rb") as f:
            before = f.read()
        with patch.object(portfolio_db, "DB_PATH", self.db_path):
            with self.assertRaisesRegex(ValueError, "Duplicate scrip symbol"):
                portfolio_db.preview_holdings_csv("Scrip Name,WACC Calculated Quantity,WACC Rate\nAAA,4,50\nAAA,6,100\n")
        with open(self.db_path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_non_finite_quantities_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Invalid quantity"):
            portfolio_db.parse_holdings_csv("Scrip Name,Quantity,Average Cost\nAAA,NaN,100\n")

    def test_mode_aware_membership_and_known_transaction_types(self):
        with patch.object(portfolio_db, "DB_PATH", self.db_path):
            replace = portfolio_db.preview_holdings_csv(CSV, "replace")
            merge = portfolio_db.preview_holdings_csv(CSV, "merge")
        replace_rows = {r["symbol"]: r for r in replace["rows"]}
        merge_rows = {r["symbol"]: r for r in merge["rows"]}
        self.assertTrue(replace_rows["BBB"]["willRemove"])
        self.assertFalse(replace_rows["BBB"]["willAdd"])
        self.assertEqual(replace_rows["BBB"]["recorded"], -3)
        self.assertNotIn("CCC", replace_rows)  # unknown transaction types do not count as BUY evidence
        self.assertNotIn("DDD", replace_rows)  # import summaries are not independent ledger rows
        self.assertNotIn("EEE", replace_rows)  # completed, absent history is not a live gap
        self.assertNotIn("BBB", merge_rows)  # no merge impact and no snapshot evidence

    def test_cost_only_change_is_an_update(self):
        with patch.object(portfolio_db, "DB_PATH", self.db_path):
            preview = portfolio_db.preview_holdings_csv("Scrip Name,Quantity,Average Cost\nAAA,8,95\n", "merge")
        row = next(r for r in preview["rows"] if r["symbol"] == "AAA")
        self.assertTrue(row["willUpdate"])
        self.assertEqual(row["currentQuantity"], row["quantity"])
        self.assertEqual(row["currentAvgCost"], 90)
        self.assertEqual(row["avgCost"], 95)

    def test_saved_explanation_is_bound_to_quantity_and_evidence(self):
        with patch.object(portfolio_db, "DB_PATH", self.db_path):
            gap_csv = "Scrip Name,Quantity,Average Cost\nAAA,12,100\n"
            row = next(r for r in portfolio_db.preview_holdings_csv(gap_csv)["rows"] if r["symbol"] == "AAA")
            portfolio_db.save_reconciliation_explanation(self.db, "AAA", 12, row["evidenceFingerprint"], "Older allotment")
            with open(self.db_path, "w", encoding="utf-8") as f:
                json.dump(self.db, f)
            saved = next(r for r in portfolio_db.preview_holdings_csv(gap_csv)["rows"] if r["symbol"] == "AAA")
            self.assertEqual(saved["explanation"], "Older allotment")
            with self.assertRaises(ValueError):
                portfolio_db.save_reconciliation_explanation(self.db, "AAA", 13, row["evidenceFingerprint"], "Stale")


if __name__ == "__main__":
    unittest.main()
