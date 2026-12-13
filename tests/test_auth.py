import os
import tempfile
import unittest

_TMP = tempfile.mkdtemp()
os.environ["LLM_PROVIDER"] = "simulator"
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP}/auth_test.db"
os.environ["AUTH_SECRET"] = "test-secret"

from fastapi.testclient import TestClient

from backend.core import auth
from backend.main import app


def _login(c, user, pw):
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


class TestAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TestClient(app)
        cls.c = cls.ctx.__enter__()
        cls.asha = _login(cls.c, "asha", "ops-demo")
        cls.ravi = _login(cls.c, "ravi", "ops-demo")
        cls.eng = _login(cls.c, "eng", "eng-demo")
        r = cls.c.post("/api/cases", json={"description": "Collection dashboard shows incorrect numbers"}, headers=cls.asha)
        assert r.status_code == 200, r.text
        cls.case_id = r.json()["case_id"]

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def test_no_token_rejected(self):
        self.assertEqual(self.c.get("/api/cases").status_code, 401)

    def test_legacy_role_header_no_longer_grants_anything(self):
        h = {"X-User-Role": "admin", "X-User-Name": "mallory"}
        self.assertEqual(self.c.post("/api/sandbox/reset", headers=h).status_code, 401)

    def test_bad_password_and_forged_token(self):
        self.assertEqual(self.c.post("/api/auth/login", json={"username": "asha", "password": "x"}).status_code, 401)
        body, _ = self.asha["Authorization"].split(" ", 1)[1].split(".")
        forged = {"Authorization": f"Bearer {body}.AAAA"}
        self.assertEqual(self.c.get("/api/cases", headers=forged).status_code, 401)

    def test_tampered_role_in_payload_rejected(self):
        import base64, json
        tok = self.asha["Authorization"].split(" ", 1)[1]
        body, sig = tok.split(".")
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        data["role"] = "admin"
        nb = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
        self.assertEqual(self.c.post("/api/sandbox/reset", headers={"Authorization": f"Bearer {nb}.{sig}"}).status_code, 401)

    def test_expired_token_rejected(self):
        old = auth.TOKEN_TTL_SECONDS
        auth.TOKEN_TTL_SECONDS = -10
        try:
            h = _login(self.c, "asha", "ops-demo")
        finally:
            auth.TOKEN_TTL_SECONDS = old
        self.assertEqual(self.c.get("/api/cases", headers=h).status_code, 401)

    def test_ops_cannot_use_privileged_endpoints(self):
        self.assertEqual(self.c.post("/api/sandbox/reset", headers=self.asha).status_code, 403)
        self.assertEqual(self.c.get("/api/sandbox/overview", headers=self.asha).status_code, 403)
        self.assertEqual(self.c.get("/api/metrics", headers=self.asha).status_code, 403)

    def test_case_isolation_between_ops_users(self):
        self.assertEqual(self.c.get(f"/api/cases/{self.case_id}", headers=self.asha).status_code, 200)
        self.assertEqual(self.c.get(f"/api/cases/{self.case_id}", headers=self.ravi).status_code, 403)
        self.assertEqual(
            self.c.post(f"/api/cases/{self.case_id}/messages", json={"content": "hi"}, headers=self.ravi).status_code, 403
        )
        ids = [x["id"] for x in self.c.get("/api/cases", headers=self.ravi).json()["cases"]]
        self.assertNotIn(self.case_id, ids)

    def test_engineer_can_see_case_and_reporter_cannot_be_spoofed(self):
        self.assertEqual(self.c.get(f"/api/cases/{self.case_id}", headers=self.eng).status_code, 200)
        r = self.c.post("/api/cases", json={"description": "spoof test", "reporter_name": "Priya (PM)"}, headers=self.ravi)
        cid = r.json()["case_id"]
        self.assertEqual(self.c.get(f"/api/cases/{cid}", headers=self.ravi).json()["case"]["reporter_name"], "Ravi (Ops)")


if __name__ == "__main__":
    unittest.main()
