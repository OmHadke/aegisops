from datetime import datetime, timedelta, timezone
from pathlib import Path

from sandbox_app.db import get_connection, load_compliance_rules, seed_sandbox_data

IST = timezone(timedelta(hours=5, minutes=30))


def evaluate_outbound_call_policy(hour_ist: int) -> dict:
    rules = load_compliance_rules()["policies"]["TRAI_QUIET_HOURS_POLICY"]
    if not rules.get("enabled", True):
        return {"allowed": True, "policy": "TRAI_QUIET_HOURS_POLICY"}

    start_h = int(rules["allowed_start_hour_ist"])
    end_h = int(rules["allowed_end_hour_ist"])
    if hour_ist < start_h or hour_ist >= end_h:
        return {
            "allowed": False,
            "code": "COMPLIANCE_QUIET_HOURS",
            "policy": "TRAI_QUIET_HOURS_POLICY",
            "regulation": rules["regulation"],
            "reason": (
                f"Outbound call blocked at {hour_ist:02d}:00 IST. "
                f"Allowed window is {start_h:02d}:00-{end_h:02d}:00 IST."
            ),
            "override_requires_roles": rules["override_requires_roles"],
        }
    return {"allowed": True, "policy": "TRAI_QUIET_HOURS_POLICY"}


def place_outbound_call(
    agent_id: str,
    customer_id: str,
    hour_ist: int | None = None,
    db_path: str | Path | None = None,
) -> dict:
    seed_sandbox_data(db_path=db_path)
    if hour_ist is None:
        hour_ist = datetime.now(IST).hour

    decision = evaluate_outbound_call_policy(hour_ist)
    if not decision["allowed"]:
        return {
            "status": "BLOCKED",
            "agent_id": agent_id,
            "customer_id": customer_id,
            "hour_ist": hour_ist,
            **decision,
        }

    conn = get_connection(db_path)
    try:
        cust = conn.execute("SELECT id, dnd_flag FROM customers WHERE id = ?", (customer_id,)).fetchone()
        if not cust:
            return {"status": "ERROR", "code": "CUSTOMER_NOT_FOUND", "customer_id": customer_id}
        if cust["dnd_flag"]:
            return {"status": "BLOCKED", "code": "CUSTOMER_DND_ACTIVE", "customer_id": customer_id}
        return {
            "status": "DIALING",
            "agent_id": agent_id,
            "customer_id": customer_id,
            "hour_ist": hour_ist,
        }
    finally:
        conn.close()
