import os
import unittest

from sandbox_app.services.whatsapp import send_payment_reminder


class TestWhatsAppService(unittest.TestCase):
    def test_opt_out_customer_blocked(self):
        res = send_payment_reminder("CUST-103", 5000.0, "2026-12-15")
        self.assertFalse(res["sent"])
        self.assertEqual(res["error_code"], "ERR_CUSTOMER_OPT_OUT")

    def test_v3_strict_enforces_hmac_security_invariant(self):
        prev = os.environ.pop("WA_GATEWAY_V3_SECRET", None)
        try:
            res = send_payment_reminder("CUST-101", 5000.0, "2026-12-15", gateway_mode="v3_strict")
            self.assertFalse(res["sent"])
            self.assertEqual(res["error_code"], "ERR_WA_HMAC_SECRET_MISSING")
        finally:
            if prev is not None:
                os.environ["WA_GATEWAY_V3_SECRET"] = prev

    def test_v3_strict_succeeds_with_valid_secret(self):
        prev = os.environ.get("WA_GATEWAY_V3_SECRET")
        os.environ["WA_GATEWAY_V3_SECRET"] = "test-secret-key"
        try:
            res = send_payment_reminder("CUST-101", 5000.0, "2026-12-15", gateway_mode="v3_strict")
            self.assertTrue(res["sent"])
            self.assertEqual(res["gateway_mode"], "v3_strict")
            self.assertIn("signature", res)
        finally:
            if prev is None:
                os.environ.pop("WA_GATEWAY_V3_SECRET", None)
            else:
                os.environ["WA_GATEWAY_V3_SECRET"] = prev


if __name__ == "__main__":
    unittest.main()
