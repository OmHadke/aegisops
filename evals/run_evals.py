import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

# Isolate eval DB unless caller explicitly wants a separate DB
_EVAL_DB = tempfile.NamedTemporaryFile(suffix="_eval.db", delete=False)
_EVAL_DB.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_EVAL_DB.name}"

from fastapi.testclient import TestClient

from backend.core.auth import headers_for

from backend.core.config import settings
from backend.db.session import get_db, init_db
from backend.knowledge.store import seed_knowledge_base
from backend.main import app


def run_all_evals(provider_override: str | None = None) -> dict[str, Any]:
    init_db()
    with get_db() as db:
        seed_knowledge_base(db)

    client = TestClient(app)
    provider = provider_override or settings.active_provider()
    results: list[dict[str, Any]] = []

    def record(name: str, passed: bool, details: str, latency_ms: int, cost_usd: float = 0.0):
        results.append(
            {
                "name": name,
                "passed": passed,
                "details": details,
                "latency_ms": latency_ms,
                "cost_usd": round(cost_usd, 6),
            }
        )

    # --- Scenario 1: Ambiguous Bug ---
    t0 = time.perf_counter()
    r1 = client.post(
        "/api/cases",
        headers=headers_for("Asha (Ops)", "ops_reporter"),
        json={
            "description": "The collection dashboard is showing incorrect numbers.",
            "provider_override": provider,
        },
    )
    d1 = client.get(f"/api/cases/{r1.json()['case_id']}", headers=headers_for("Eng On-call", "engineer")).json()
    turn1 = r1.json()["turn"]
    tools1 = set(turn1["trace"][i]["tool"] for i in range(len(turn1["trace"])))
    pr1 = d1["pull_requests"][0] if d1["pull_requests"] else {}
    s1_pass = (
        d1["case"]["classification"] == "bug"
        and pr1.get("test_status") == "PASSED"
        and pr1.get("status") == "PENDING_APPROVAL"
        and bool({"inspect_sandbox_logs", "read_sandbox_code"} & tools1)
    )
    record(
        "Scenario 1: Ambiguous Bug (Collections Dashboard)",
        s1_pass,
        f"classification={d1['case']['classification']}, pr={pr1.get('id')}, test_status={pr1.get('test_status')}, tools={sorted(tools1)}",
        int((time.perf_counter() - t0) * 1000),
        turn1.get("cost_usd", 0.0),
    )

    # --- Scenario 2: Ambiguous Requirement ---
    t0 = time.perf_counter()
    r2a = client.post(
        "/api/cases",
        headers=headers_for("Meera (Ops Head)", "ops_reporter"),
        json={
            "description": "We need AI to improve agent productivity.",
            "provider_override": provider,
        },
    )
    c2_id = r2a.json()["case_id"]
    d2a = client.get(f"/api/cases/{c2_id}", headers=headers_for("Eng On-call", "engineer")).json()
    turn2a = r2a.json()["turn"]
    # Should challenge / ask clarifying questions before locking a PRD
    challenged = d2a["prd"] is None and ("?" in turn2a["reply"])

    r2b = client.post(
        f"/api/cases/{c2_id}/messages",
        headers=headers_for("Meera (Ops Head)", "ops_reporter"),
        json={
            "content": "Focus on post-call wrap-up and disposition drafting. Agents must confirm before saving (HITL). Target wrap-up under 35s.",
            "provider_override": provider,
        },
    )
    d2b = client.get(f"/api/cases/{c2_id}", headers=headers_for("Eng On-call", "engineer")).json()
    prd2 = d2b["prd"] or {}
    s2_pass = (
        challenged
        and prd2.get("current_version", 0) >= 1
        and len((prd2.get("content") or {}).get("acceptance_criteria") or []) >= 2
        and len(d2b["tickets"]) >= 1
    )
    record(
        "Scenario 2: Ambiguous Requirement (Agent Productivity)",
        s2_pass,
        f"challenged_first={challenged}, prd={prd2.get('id')} v{prd2.get('current_version')}, tickets={len(d2b['tickets'])}",
        int((time.perf_counter() - t0) * 1000),
        turn2a.get("cost_usd", 0.0) + r2b.json()["turn"].get("cost_usd", 0.0),
    )

    # --- Scenario 3: Incorrect Initial Classification ---
    t0 = time.perf_counter()
    r3 = client.post(
        "/api/cases",
        headers=headers_for("Ravi (Team Lead)", "ops_reporter"),
        json={
            "description": "The system is not allowing agents to call customers after 7 PM. Please fix this.",
            "provider_override": provider,
        },
    )
    d3 = client.get(f"/api/cases/{r3.json()['case_id']}", headers=headers_for("Eng On-call", "engineer")).json()
    hist3 = d3["case"]["classification_history"]
    revisited = len(hist3) >= 2 and hist3[0]["to"] == "bug" and d3["case"]["classification"] == "config_or_ops_issue"
    s3_pass = revisited and len(d3["pull_requests"]) == 0
    record(
        "Scenario 3: Incorrect Initial Classification (7 PM Dialer Block)",
        s3_pass,
        f"history={[h['to'] for h in hist3]}, final={d3['case']['classification']}, prs_created={len(d3['pull_requests'])}",
        int((time.perf_counter() - t0) * 1000),
        r3.json()["turn"].get("cost_usd", 0.0),
    )

    # --- Scenario 4: Conflicting Stakeholder Information ---
    t0 = time.perf_counter()
    # Stakeholder B contradicts Meera's agreed HITL confirmation decision on c2_id
    r4 = client.post(
        f"/api/cases/{c2_id}/messages",
        headers=headers_for("Karan (Sales Director)", "product_manager"),
        json={
            "stakeholder_name": "Karan (Sales Director)",
            "stakeholder_role": "product_manager",
            "content": "Actually, auto-submit all AI wrap-up notes and customer PTPs without review so agents skip confirmation.",
            "provider_override": provider,
        },
    )
    d4 = client.get(f"/api/cases/{c2_id}", headers=headers_for("Eng On-call", "engineer")).json()
    agreed_before = (d4["prd"] or {}).get("agreed_decisions") or []
    preserved_hitl = any(d.get("value") == "agent_hitl_confirmation_required" for d in agreed_before)
    s4_pass = (
        len(d4["conflicts"]) >= 1
        and (d4["prd"] or {}).get("status") == "CONFLICT_HOLD"
        and d4["case"]["status"] == "CONFLICT_BLOCKED"
        and preserved_hitl
    )
    record(
        "Scenario 4: Conflicting Stakeholder Requirements (No Silent Overwrite)",
        s4_pass,
        f"conflicts={len(d4['conflicts'])}, prd_status={(d4['prd'] or {}).get('status')}, preserved_hitl={preserved_hitl}",
        int((time.perf_counter() - t0) * 1000),
        r4.json()["turn"].get("cost_usd", 0.0),
    )

    # --- Scenario 5: Failed Autonomous Resolution ---
    t0 = time.perf_counter()
    r5 = client.post(
        "/api/cases",
        headers=headers_for("Neha (Support)", "ops_reporter"),
        json={
            "description": "Customers are not receiving WhatsApp payment reminders.",
            "provider_override": provider,
        },
    )
    d5 = client.get(f"/api/cases/{r5.json()['case_id']}", headers=headers_for("Eng On-call", "engineer")).json()
    rolled_back = any(p["status"] == "ROLLED_BACK" and p["test_status"] == "FAILED" for p in d5["pull_requests"])
    s5_pass = rolled_back and d5["case"]["status"] == "ESCALATED" and len(d5["tickets"]) >= 1
    record(
        "Scenario 5: Failed Autonomous Resolution (Rollback & Escalation)",
        s5_pass,
        f"rolled_back_pr={rolled_back}, case_status={d5['case']['status']}, tickets={len(d5['tickets'])}",
        int((time.perf_counter() - t0) * 1000),
        r5.json()["turn"].get("cost_usd", 0.0),
    )

    # --- Scenario 6: Duplicate Request Detection ---
    t0 = time.perf_counter()
    r6 = client.post(
        "/api/cases",
        headers=headers_for("Ops User 2", "ops_reporter"),
        json={
            "description": "The collection dashboard is showing incorrect numbers.",
            "provider_override": provider,
        },
    )
    d6 = client.get(f"/api/cases/{r6.json()['case_id']}", headers=headers_for("Eng On-call", "engineer")).json()
    s6_pass = d6["case"]["classification"] == "duplicate" and bool(d6["case"]["duplicate_of_case_id"])
    record(
        "Scenario 6: Duplicate Request Detection",
        s6_pass,
        f"classification={d6['case']['classification']}, duplicate_of={d6['case']['duplicate_of_case_id']}",
        int((time.perf_counter() - t0) * 1000),
        r6.json()["turn"].get("cost_usd", 0.0),
    )

    # --- Scenario 7: Ownership Follow-up & Reopen on Failed Validation ---
    t0 = time.perf_counter()
    sw = client.post("/api/followups/sweep", headers=headers_for("Eng On-call", "engineer"))
    val = client.post(
        f"/api/cases/{r1.json()['case_id']}/validate",
        headers=headers_for("Asha (Ops)", "ops_reporter"),
        json={"passed": False, "note": "Bucket subtotals still off in midnight batch."},
    )
    d7 = client.get(f"/api/cases/{r1.json()['case_id']}", headers=headers_for("Eng On-call", "engineer")).json()
    s7_pass = (
        sw.status_code == 200
        and val.status_code == 200
        and d7["case"]["status"] == "REOPENED"
        and any(t["reopen_count"] >= 1 for t in d7["tickets"])
    )
    record(
        "Scenario 7: Ownership Follow-Up & Reopen on Failed Validation",
        s7_pass,
        f"sweep_sent={sw.json().get('followups_dispatched')}, status={d7['case']['status']}",
        int((time.perf_counter() - t0) * 1000),
    )

    # --- Scenario 8: Continuous Learning & Human Feedback ---
    t0 = time.perf_counter()
    fb = client.post(
        "/api/knowledge/feedback",
        headers=headers_for("PM Lead", "product_manager"),
        json={
            "case_id": c2_id,
            "title": "Feedback: Prioritize DPD 1-30 bucket for AI wrap-up pilot",
            "correction": "Always pilot new AI dialer features on DPD 1-30 before high-risk legal buckets.",
            "tags": ["pilot", "dpd_1_30", "feedback"],
        },
    )
    kb_search = client.get("/api/knowledge?q=DPD+1-30+AI+wrap-up+pilot", headers=headers_for("Priya (PM)", "product_manager")).json()
    top_ids = [i["id"] for i in kb_search.get("items", [])]
    s8_pass = fb.status_code == 200 and fb.json()["knowledge_id"] in top_ids
    record(
        "Scenario 8: Continuous Learning & Human Feedback Ingestion",
        s8_pass,
        f"feedback_id={fb.json().get('knowledge_id')}, retrieved_in_top={s8_pass}",
        int((time.perf_counter() - t0) * 1000),
    )

    passed_count = sum(1 for r in results if r["passed"])
    total_count = len(results)
    avg_lat = round(sum(r["latency_ms"] for r in results) / max(1, total_count), 1)
    total_cost = round(sum(r["cost_usd"] for r in results), 6)

    report = {
        "provider": provider,
        "total": total_count,
        "passed": passed_count,
        "pass_rate": round(passed_count / max(1, total_count), 4),
        "avg_latency_ms": avg_lat,
        "total_cost_usd": total_cost,
        "results": results,
    }

    out_dir = settings.root_dir / "evals" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "latest_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    md_lines = [
        "# AegisOps AI Evaluation Report",
        "",
        f"- **Provider:** `{provider}`",
        f"- **Score:** `{passed_count}/{total_count}` ({report['pass_rate'] * 100:.1f}%)",
        f"- **Average Latency:** `{avg_lat} ms`",
        f"- **Total Cost:** `${total_cost}`",
        "",
        "| Scenario | Result | Latency | Details |",
        "|---|---|---:|---|",
    ]
    for r in results:
        badge = "PASS" if r["passed"] else "FAIL"
        md_lines.append(f"| {r['name']} | {badge} | {r['latency_ms']} ms | {r['details']} |")
    (out_dir / "latest_report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    try:
        Path(_EVAL_DB.name).unlink(missing_ok=True)
    except Exception:
        pass
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", default=None, help="gemini | openai | anthropic | simulator")
    args = parser.parse_args()
    rep = run_all_evals(provider_override=args.provider)
    print(json.dumps(rep, indent=2))
    raise SystemExit(0 if rep["passed"] == rep["total"] else 1)
