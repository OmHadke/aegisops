from datetime import datetime, timedelta, timezone
from pathlib import Path

from sandbox_app.db import get_connection, seed_sandbox_data

IST = timezone(timedelta(hours=5, minutes=30))


def get_daily_collection_summary(target_date: str, db_path: str | Path | None = None) -> dict:
    """
    Returns collection dashboard summary for `target_date` (YYYY-MM-DD).

    BUG (intentional for Scenario 1 investigation):
    1. Does not filter `status = 'SETTLED'` (includes REVERSED and FAILED rows).
    2. Slices `paid_at_utc` directly instead of converting UTC timestamps to IST (+05:30).
    """
    seed_sandbox_data(db_path=db_path)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, loan_id, amount_inr, status, paid_at_utc, bucket
            FROM payments
            WHERE substr(paid_at_utc, 1, 10) = ?
            """,
            (target_date,),
        ).fetchall()
        total = sum(float(r["amount_inr"]) for r in rows)
        by_bucket: dict[str, float] = {}
        for r in rows:
            b = r["bucket"]
            by_bucket[b] = by_bucket.get(b, 0.0) + float(r["amount_inr"])
        return {
            "date": target_date,
            "timezone": "UTC (BUG: dashboard uses raw paid_at_utc)",
            "total_collected_inr": total,
            "payment_count": len(rows),
            "by_bucket": by_bucket,
            "included_payment_ids": [r["id"] for r in rows],
        }
    finally:
        conn.close()


def get_settled_ledger_reconciliation(target_date: str, db_path: str | Path | None = None) -> dict:
    """
    Finance source-of-truth ledger calculation:
    Counts ONLY `SETTLED` payments whose IST (+05:30) timestamp falls on `target_date`.
    """
    seed_sandbox_data(db_path=db_path)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT id, amount_inr, status, paid_at_utc, bucket FROM payments"
        ).fetchall()
        settled_total = 0.0
        settled_ids: list[str] = []
        excluded: list[dict] = []

        for r in rows:
            dt_utc = datetime.fromisoformat(r["paid_at_utc"].replace("Z", "+00:00"))
            dt_ist = dt_utc.astimezone(IST)
            ist_date = dt_ist.strftime("%Y-%m-%d")
            if ist_date != target_date:
                continue
            if r["status"] == "SETTLED":
                settled_total += float(r["amount_inr"])
                settled_ids.append(r["id"])
            else:
                excluded.append({"id": r["id"], "status": r["status"], "amount_inr": float(r["amount_inr"])})

        return {
            "date_ist": target_date,
            "settled_total_inr": settled_total,
            "settled_count": len(settled_ids),
            "settled_payment_ids": settled_ids,
            "excluded_same_day_non_settled": excluded,
        }
    finally:
        conn.close()
