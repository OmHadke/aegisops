import json
import sqlite3
from pathlib import Path

SANDBOX_ROOT = Path(__file__).resolve().parent
DEFAULT_DB_PATH = SANDBOX_ROOT / "data" / "sandbox.db"
DEFAULT_LOG_PATH = SANDBOX_ROOT / "logs" / "app.log"
CONFIG_PATH = SANDBOX_ROOT / "config" / "compliance_rules.json"


def get_connection(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else DEFAULT_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def seed_sandbox_data(db_path: str | Path | None = None, log_path: str | Path | None = None, reset: bool = False) -> None:
    path = Path(db_path) if db_path else DEFAULT_DB_PATH
    lpath = Path(log_path) if log_path else DEFAULT_LOG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    lpath.parent.mkdir(parents=True, exist_ok=True)

    if reset and path.exists():
        path.unlink()

    conn = get_connection(path)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS customers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            region TEXT NOT NULL,
            whatsapp_opt_in INTEGER NOT NULL DEFAULT 1,
            dnd_flag INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS payments (
            id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            loan_id TEXT NOT NULL,
            amount_inr REAL NOT NULL,
            status TEXT NOT NULL,
            paid_at_utc TEXT NOT NULL,
            bucket TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS call_attempts (
            id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            attempted_at_ist TEXT NOT NULL,
            duration_sec INTEGER NOT NULL,
            status TEXT NOT NULL,
            block_reason TEXT
        );

        CREATE TABLE IF NOT EXISTS whatsapp_messages (
            id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            template_name TEXT NOT NULL,
            gateway_mode TEXT NOT NULL,
            status TEXT NOT NULL,
            error_code TEXT,
            created_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS agent_metrics (
            agent_id TEXT NOT NULL,
            metric_date TEXT NOT NULL,
            calls_handled INTEGER NOT NULL,
            avg_handle_sec INTEGER NOT NULL,
            avg_wrapup_sec INTEGER NOT NULL,
            qa_sampled_pct REAL NOT NULL,
            collection_rate_pct REAL NOT NULL,
            PRIMARY KEY (agent_id, metric_date)
        );
        """
    )

    existing = cur.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    if existing == 0:
        cur.executemany(
            "INSERT INTO customers (id, name, phone, region, whatsapp_opt_in, dnd_flag) VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("CUST-101", "Aarav Sharma", "+919820011001", "MH-WEST", 1, 0),
                ("CUST-102", "Priya Nair", "+919845022002", "KA-SOUTH", 1, 0),
                ("CUST-103", "Rohan Verma", "+919811033003", "DL-NORTH", 0, 1),
                ("CUST-104", "Meera Iyer", "+919840044004", "TN-SOUTH", 1, 0),
                ("CUST-105", "Vikram Desai", "+919825055005", "GJ-WEST", 1, 0),
            ],
        )

        # Target business date: 2026-12-12 IST (UTC+05:30 spans 2026-12-11T18:30:00Z to 2026-12-12T18:29:59Z)
        # True SETTLED collections for 2026-12-12 IST = 85,000 + 60,000 + 70,000 + 30,000 = 245,000 INR (4 settled payments)
        # Buggy UTC+unfiltered query sums PAY-01, PAY-02, PAY-03, PAY-04(REVERSED), PAY-05(FAILED) = 290,000 INR (misses PAY-06 which is 2026-12-11T19:30:00Z = 2026-12-12 01:00 IST, and wrongly counts REVERSED+FAILED)
        cur.executemany(
            "INSERT INTO payments (id, customer_id, loan_id, amount_inr, status, paid_at_utc, bucket) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("PAY-01", "CUST-101", "LN-8001", 85000.0, "SETTLED", "2026-12-12T04:15:00Z", "DPD_1_30"),
                ("PAY-02", "CUST-102", "LN-8002", 60000.0, "SETTLED", "2026-12-12T06:40:00Z", "DPD_31_60"),
                ("PAY-03", "CUST-104", "LN-8004", 70000.0, "SETTLED", "2026-12-12T11:20:00Z", "DPD_1_30"),
                ("PAY-04", "CUST-105", "LN-8005", 55000.0, "REVERSED", "2026-12-12T08:05:00Z", "DPD_31_60"),
                ("PAY-05", "CUST-103", "LN-8003", 20000.0, "FAILED", "2026-12-12T09:10:00Z", "DPD_61_90"),
                ("PAY-06", "CUST-105", "LN-8005", 30000.0, "SETTLED", "2026-12-11T19:30:00Z", "DPD_1_30"),
            ],
        )

        cur.executemany(
            "INSERT INTO call_attempts (id, agent_id, customer_id, attempted_at_ist, duration_sec, status, block_reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("CALL-201", "AGT-12", "CUST-101", "2026-12-12T11:15:00+05:30", 215, "CONNECTED", None),
                ("CALL-202", "AGT-12", "CUST-102", "2026-12-12T15:40:00+05:30", 180, "CONNECTED", None),
                ("CALL-203", "AGT-12", "CUST-104", "2026-12-12T19:12:00+05:30", 0, "BLOCKED", "TRAI_QUIET_HOURS_POLICY"),
                ("CALL-204", "AGT-19", "CUST-105", "2026-12-12T19:35:00+05:30", 0, "BLOCKED", "TRAI_QUIET_HOURS_POLICY"),
            ],
        )

        cur.executemany(
            "INSERT INTO whatsapp_messages (id, customer_id, template_name, gateway_mode, status, error_code, created_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("WA-301", "CUST-101", "emi_due_reminder_v2", "v3_strict", "FAILED", "ERR_WA_HMAC_SECRET_MISSING", "2026-12-12T09:00:00Z"),
                ("WA-302", "CUST-102", "emi_due_reminder_v2", "v3_strict", "FAILED", "ERR_WA_HMAC_SECRET_MISSING", "2026-12-12T09:01:00Z"),
                ("WA-303", "CUST-103", "emi_due_reminder_v2", "v2_legacy", "BLOCKED", "ERR_CUSTOMER_OPT_OUT", "2026-12-12T09:02:00Z"),
            ],
        )

        cur.executemany(
            "INSERT INTO agent_metrics (agent_id, metric_date, calls_handled, avg_handle_sec, avg_wrapup_sec, qa_sampled_pct, collection_rate_pct) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("AGT-12", "2026-12-12", 62, 195, 96, 2.5, 18.4),
                ("AGT-19", "2026-12-12", 58, 210, 92, 2.5, 16.9),
                ("AGT-24", "2026-12-12", 65, 188, 94, 2.5, 19.2),
            ],
        )

    conn.commit()
    conn.close()

    if reset or not lpath.exists():
        log_entries = [
            {
                "ts": "2026-12-12T11:30:05Z",
                "level": "WARN",
                "service": "collections_dashboard",
                "event": "RECONCILIATION_VARIANCE",
                "date_ist": "2026-12-12",
                "dashboard_total_inr": 290000.0,
                "finance_settled_ledger_inr": 245000.0,
                "delta_inr": 45000.0,
                "note": "Dashboard total diverges from settled ledger; check status filter and UTC->IST cutoff.",
            },
            {
                "ts": "2026-12-12T13:42:00Z",
                "level": "INFO",
                "service": "outbound_dialer",
                "event": "CALL_BLOCKED_COMPLIANCE_QUIET_HOURS",
                "agent_id": "AGT-12",
                "customer_id": "CUST-104",
                "local_time_ist": "2026-12-12T19:12:00+05:30",
                "policy": "TRAI_QUIET_HOURS_POLICY",
                "message": "Blocked outbound call at 19:12 IST per TRAI/RBI quiet-hours compliance policy (08:00-19:00 IST).",
            },
            {
                "ts": "2026-12-12T14:05:00Z",
                "level": "INFO",
                "service": "outbound_dialer",
                "event": "CALL_BLOCKED_COMPLIANCE_QUIET_HOURS",
                "agent_id": "AGT-19",
                "customer_id": "CUST-105",
                "local_time_ist": "2026-12-12T19:35:00+05:30",
                "policy": "TRAI_QUIET_HOURS_POLICY",
                "message": "Blocked outbound call at 19:35 IST per TRAI/RBI quiet-hours compliance policy (08:00-19:00 IST).",
            },
            {
                "ts": "2026-12-12T09:01:12Z",
                "level": "ERROR",
                "service": "whatsapp_worker",
                "event": "WHATSAPP_DISPATCH_FAILED",
                "message_id": "WA-301",
                "gateway_mode": "v3_strict",
                "error_code": "ERR_WA_HMAC_SECRET_MISSING",
                "message": "Gateway v3_strict requires WA_GATEWAY_V3_SECRET provisioned by Infra/BSP team; falling back or skipping HMAC is blocked by security policy.",
            },
        ]
        with lpath.open("w", encoding="utf-8") as f:
            for entry in log_entries:
                f.write(json.dumps(entry) + "\n")


def load_compliance_rules() -> dict:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)
