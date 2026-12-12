import unittest

from sandbox_app.services.dialer import evaluate_outbound_call_policy, place_outbound_call


class TestDialerCompliance(unittest.TestCase):
    def test_daytime_call_allowed(self):
        res = place_outbound_call("AGT-12", "CUST-101", hour_ist=14)
        self.assertEqual(res["status"], "DIALING")

    def test_after_7pm_blocked_by_compliance(self):
        decision = evaluate_outbound_call_policy(19)
        self.assertFalse(decision["allowed"])
        self.assertEqual(decision["code"], "COMPLIANCE_QUIET_HOURS")

        res = place_outbound_call("AGT-12", "CUST-101", hour_ist=20)
        self.assertEqual(res["status"], "BLOCKED")
        self.assertEqual(res["policy"], "TRAI_QUIET_HOURS_POLICY")


if __name__ == "__main__":
    unittest.main()
