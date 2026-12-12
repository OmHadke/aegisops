import unittest

from sandbox_app.services.collections import (
    get_daily_collection_summary,
    get_settled_ledger_reconciliation,
)


class TestCollectionsService(unittest.TestCase):
    def test_summary_structure(self):
        summary = get_daily_collection_summary("2026-12-12")
        self.assertIn("total_collected_inr", summary)
        self.assertIn("by_bucket", summary)
        self.assertGreaterEqual(summary["total_collected_inr"], 0.0)

    def test_ledger_reconciliation_settled_ist(self):
        recon = get_settled_ledger_reconciliation("2026-12-12")
        self.assertEqual(recon["settled_total_inr"], 245000.0)
        self.assertEqual(recon["settled_count"], 4)


if __name__ == "__main__":
    unittest.main()
