import os
import tempfile
import unittest
from pathlib import Path

# Use an isolated temporary SQLite DB for platform tests
_TMP_DB = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_TMP_DB.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP_DB.name}"
os.environ["LLM_PROVIDER"] = "simulator"
os.environ["AUTH_SECRET"] = "test-secret"

from fastapi.testclient import TestClient

from backend.core.auth import headers_for

from backend.agent.tools import ToolExecutionContext, build_tool_registry
from backend.db.models import Case
from backend.db.session import get_db, init_db
from backend.knowledge.store import seed_knowledge_base
from backend.main import app


class TestAegisOpsPlatform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        with get_db() as db:
            seed_knowledge_base(db)
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        try:
            Path(_TMP_DB.name).unlink(missing_ok=True)
        except Exception:
            pass

    def test_health_endpoint(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], "ok")
        self.assertGreaterEqual(data["knowledge_count"], 6)

    def test_sql_readonly_and_path_traversal_guards(self):
        with get_db() as db:
            c = Case(
                id="CASE-TESTSEC",
                title="Security test",
                description="Security test",
                reporter_name="Tester",
                reporter_role="engineer",
            )
            db.add(c)
            db.flush()
            reg = build_tool_registry(ToolExecutionContext(db=db, case=c))

            res_mut = reg["query_sandbox_db"].handler({"sql": "DELETE FROM payments"})
            self.assertIn("error", res_mut)

            res_multi = reg["query_sandbox_db"].handler({"sql": "SELECT 1; DROP TABLE payments"})
            self.assertIn("error", res_multi)

            res_path = reg["read_sandbox_code"].handler({"relative_path": "../backend/main.py"})
            self.assertIn("error", res_path)

            res_ok = reg["query_sandbox_db"].handler({"sql": "SELECT COUNT(*) AS cnt FROM payments"})
            self.assertEqual(res_ok["rows"][0]["cnt"], 6)

    def test_rbac_blocks_ops_from_approving_pr_and_allows_engineer(self):
        r = self.client.post(
            "/api/cases",
            headers=headers_for("Asha", "ops_reporter"),
            json={"description": "The collection dashboard is showing incorrect numbers."},
        )
        self.assertEqual(r.status_code, 200)
        case_id = r.json()["case_id"]

        detail = self.client.get(f"/api/cases/{case_id}", headers=headers_for("Eng On-call", "engineer")).json()
        self.assertEqual(detail["case"]["classification"], "bug")
        aprs = [a for a in detail["approvals"] if a["action_type"] == "MERGE_PR"]
        self.assertTrue(aprs)
        apr_id = aprs[0]["id"]

        # Ops reporter must be blocked with 403
        r_deny = self.client.post(
            f"/api/approvals/{apr_id}/decide",
            headers=headers_for("Asha", "ops_reporter"),
            json={"decision": "APPROVED", "note": "Trying unauthorized merge"},
        )
        self.assertEqual(r_deny.status_code, 403)

        # Engineer succeeds
        r_ok = self.client.post(
            f"/api/approvals/{apr_id}/decide",
            headers=headers_for("Vikram", "engineer"),
            json={"decision": "APPROVED", "note": "LGTM"},
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()["status"], "APPROVED")

    def test_patch_rollback_leaves_sandbox_intact(self):
        wa_path = Path(__file__).resolve().parents[1] / "sandbox_app" / "services" / "whatsapp.py"
        before_text = wa_path.read_text(encoding="utf-8")

        r = self.client.post(
            "/api/cases",
            headers=headers_for("Neha", "ops_reporter"),
            json={"description": "Customers are not receiving WhatsApp payment reminders."},
        )
        self.assertEqual(r.status_code, 200)
        case_id = r.json()["case_id"]
        detail = self.client.get(f"/api/cases/{case_id}", headers=headers_for("Eng On-call", "engineer")).json()

        self.assertEqual(detail["case"]["status"], "ESCALATED")
        rolled_back_prs = [p for p in detail["pull_requests"] if p["status"] == "ROLLED_BACK"]
        self.assertTrue(rolled_back_prs)
        self.assertEqual(wa_path.read_text(encoding="utf-8"), before_text)


if __name__ == "__main__":
    unittest.main()
