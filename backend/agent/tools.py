import difflib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.rbac import AGENT_ALLOWED_TOOLS
from backend.db.models import (
    ApprovalRequest,
    Case,
    FollowUp,
    PRD,
    PRDVersion,
    PullRequest,
    RequirementConflict,
    Ticket,
)
from backend.db.session import new_id, record_audit
from backend.knowledge.store import add_knowledge_item, search_knowledge
from sandbox_app.db import DEFAULT_LOG_PATH, seed_sandbox_data
from sandbox_app.services.collections import (
    get_daily_collection_summary,
    get_settled_ledger_reconciliation,
)
from sandbox_app.services.dialer import place_outbound_call
from sandbox_app.services.whatsapp import send_payment_reminder

FORBIDDEN_SQL_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|vacuum|reindex|pragma\s+\w+\s*=)\b",
    re.IGNORECASE,
)


@dataclass
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], dict[str, Any]]


class ToolExecutionContext:
    def __init__(self, db: Session, case: Case, actor: str = "aegis_agent", actor_role: str = "agent"):
        self.db = db
        self.case = case
        self.actor = actor
        self.actor_role = actor_role


def _safe_sandbox_path(relative_path: str) -> Path:
    base = settings.sandbox_root.resolve()
    target = (base / relative_path.lstrip("/")).resolve()
    if base not in target.parents and target != base:
        raise ValueError(f"Path '{relative_path}' escapes sandbox_app root.")
    return target


def build_tool_registry(ctx: ToolExecutionContext) -> dict[str, ToolDefinition]:
    seed_sandbox_data(db_path=settings.sandbox_db_path, log_path=DEFAULT_LOG_PATH)

    def search_kb(args: dict[str, Any]) -> dict[str, Any]:
        results = search_knowledge(
            ctx.db,
            args.get("query", ""),
            limit=int(args.get("limit", 5)),
            include_outdated=bool(args.get("include_outdated", True)),
        )
        return {"count": len(results), "items": results}

    def check_duplicates(args: dict[str, Any]) -> dict[str, Any]:
        q_tokens = set(re.findall(r"[a-z0-9_]+", args.get("query", "").lower()))
        others = ctx.db.query(Case).filter(Case.id != ctx.case.id).all()
        matches = []
        for c in others:
            c_tokens = set(re.findall(r"[a-z0-9_]+", f"{c.title} {c.description}".lower()))
            if not q_tokens or not c_tokens:
                continue
            overlap = len(q_tokens & c_tokens) / max(1, len(q_tokens | c_tokens))
            if overlap >= 0.2:
                matches.append(
                    {
                        "case_id": c.id,
                        "title": c.title,
                        "status": c.status,
                        "classification": c.classification,
                        "similarity": round(overlap, 3),
                    }
                )
        matches.sort(key=lambda x: x["similarity"], reverse=True)
        return {"matches": matches[:5]}

    def inspect_logs(args: dict[str, Any]) -> dict[str, Any]:
        service_filter = (args.get("service") or "").strip().lower()
        level_filter = (args.get("level") or "").strip().upper()
        limit = min(int(args.get("limit", 25)), 100)
        if not DEFAULT_LOG_PATH.exists():
            return {"entries": []}
        entries = []
        for line in DEFAULT_LOG_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if service_filter and service_filter not in str(obj.get("service", "")).lower():
                continue
            if level_filter and level_filter != str(obj.get("level", "")).upper():
                continue
            entries.append(obj)
        return {"count": len(entries[-limit:]), "entries": entries[-limit:]}

    def query_db(args: dict[str, Any]) -> dict[str, Any]:
        sql = (args.get("sql") or "").strip().rstrip(";")
        if not sql:
            return {"error": "Empty SQL query."}
        if ";" in sql:
            return {"error": "Multiple SQL statements are not permitted."}
        if FORBIDDEN_SQL_RE.search(sql):
            return {"error": "RBAC/Security violation: only read-only SELECT or PRAGMA table_info queries are allowed."}
        if not re.match(r"^(select|with|pragma\s+table_info)\b", sql, re.IGNORECASE):
            return {"error": "Only SELECT / WITH / PRAGMA table_info queries are permitted."}

        db_uri = f"file:{settings.sandbox_db_path.resolve()}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(sql).fetchmany(50)
            return {"row_count": len(rows), "rows": [dict(r) for r in rows]}
        except Exception as exc:
            return {"error": f"SQL error: {exc}"}
        finally:
            conn.close()

    def call_api(args: dict[str, Any]) -> dict[str, Any]:
        endpoint = (args.get("endpoint") or "").strip()
        params = args.get("params") or {}
        if endpoint == "collections_summary":
            return get_daily_collection_summary(params.get("date", "2026-12-12"), db_path=settings.sandbox_db_path)
        if endpoint == "settled_reconciliation":
            return get_settled_ledger_reconciliation(params.get("date", "2026-12-12"), db_path=settings.sandbox_db_path)
        if endpoint == "place_outbound_call":
            return place_outbound_call(
                agent_id=params.get("agent_id", "AGT-12"),
                customer_id=params.get("customer_id", "CUST-101"),
                hour_ist=params.get("hour_ist"),
                db_path=settings.sandbox_db_path,
            )
        if endpoint == "send_payment_reminder":
            return send_payment_reminder(
                customer_id=params.get("customer_id", "CUST-101"),
                amount_inr=float(params.get("amount_inr", 5000.0)),
                due_date=params.get("due_date", "2026-12-15"),
                gateway_mode=params.get("gateway_mode", "v3_strict"),
                db_path=settings.sandbox_db_path,
            )
        return {"error": f"Unknown sandbox endpoint '{endpoint}'."}

    def read_code(args: dict[str, Any]) -> dict[str, Any]:
        rel = args.get("relative_path", "")
        try:
            p = _safe_sandbox_path(rel)
            if not p.exists() or not p.is_file():
                return {"error": f"File not found: {rel}"}
            content = p.read_text(encoding="utf-8")
            lines = content.splitlines()
            numbered = "\n".join(f"{i+1}: {line}" for i, line in enumerate(lines[:220]))
            return {"path": rel, "line_count": len(lines), "content": numbered}
        except Exception as exc:
            return {"error": str(exc)}

    def search_code(args: dict[str, Any]) -> dict[str, Any]:
        pattern = (args.get("pattern") or "").strip().lower()
        if not pattern:
            return {"error": "Empty search pattern."}
        hits = []
        for p in sorted(settings.sandbox_root.rglob("*")):
            if not p.is_file() or p.suffix not in {".py", ".json", ".md"}:
                continue
            if "__pycache__" in p.parts:
                continue
            rel = str(p.relative_to(settings.sandbox_root))
            for idx, line in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1):
                if pattern in line.lower():
                    hits.append({"file": rel, "line": idx, "text": line.strip()})
                    if len(hits) >= 25:
                        return {"hits": hits, "truncated": True}
        return {"hits": hits, "truncated": False}

    def run_tests(_: dict[str, Any]) -> dict[str, Any]:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "sandbox_app/tests", "-v"],
            cwd=str(settings.root_dir),
            capture_output=True,
            text=True,
            timeout=30,
        )
        return {
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "output": (proc.stdout + "\n" + proc.stderr).strip(),
        }

    def propose_fix_and_pr(args: dict[str, Any]) -> dict[str, Any]:
        branch_name = args.get("branch_name") or f"fix/{ctx.case.id.lower()}"
        title = args.get("title") or f"Fix for {ctx.case.id}"
        root_cause = args.get("root_cause") or ""
        target_file = args.get("target_file") or ""
        target_snippet = args.get("target_snippet") or ""
        replacement_snippet = args.get("replacement_snippet") or ""
        reg_file = (args.get("regression_test_file") or "").strip()
        reg_content = args.get("regression_test_content") or ""

        try:
            src_target = _safe_sandbox_path(target_file)
            if not src_target.exists():
                return {"status": "error", "error": f"Target file '{target_file}' does not exist."}
            original_text = src_target.read_text(encoding="utf-8")
            if target_snippet not in original_text:
                return {
                    "status": "error",
                    "error": "target_snippet not found verbatim in target_file; read_sandbox_code first.",
                }
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

        # Execute patch & test inside an isolated temporary copy so `main` is never dirtied on failure
        with tempfile.TemporaryDirectory(prefix="aegis_pr_") as tmpdir:
            tmp_root = Path(tmpdir)
            tmp_sandbox = tmp_root / "sandbox_app"
            shutil.copytree(
                settings.sandbox_root,
                tmp_sandbox,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "sandbox.db"),
            )
            tmp_target = (tmp_sandbox / target_file.lstrip("/")).resolve()
            patched_text = original_text.replace(target_snippet, replacement_snippet, 1)
            tmp_target.write_text(patched_text, encoding="utf-8")

            files_changed = [target_file]
            diff_lines = list(
                difflib.unified_diff(
                    original_text.splitlines(keepends=True),
                    patched_text.splitlines(keepends=True),
                    fromfile=f"a/sandbox_app/{target_file}",
                    tofile=f"b/sandbox_app/{target_file}",
                )
            )

            if reg_file and reg_content:
                reg_rel = reg_file.lstrip("/")
                tmp_reg = (tmp_sandbox / reg_rel).resolve()
                if tmp_sandbox not in tmp_reg.parents:
                    return {"status": "error", "error": "Invalid regression_test_file path."}
                old_reg = tmp_reg.read_text(encoding="utf-8") if tmp_reg.exists() else ""
                tmp_reg.parent.mkdir(parents=True, exist_ok=True)
                tmp_reg.write_text(reg_content, encoding="utf-8")
                files_changed.append(reg_rel)
                diff_lines.extend(
                    difflib.unified_diff(
                        old_reg.splitlines(keepends=True),
                        reg_content.splitlines(keepends=True),
                        fromfile=f"a/sandbox_app/{reg_rel}",
                        tofile=f"b/sandbox_app/{reg_rel}",
                    )
                )

            diff_text = "".join(diff_lines)
            env = dict(os.environ)
            env["PYTHONPATH"] = str(tmp_root)
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "sandbox_app/tests", "-v"],
                cwd=str(tmp_root),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            test_output = (proc.stdout + "\n" + proc.stderr).strip()
            tests_passed = proc.returncode == 0

        if not tests_passed:
            pr = PullRequest(
                id=new_id("PR"),
                case_id=ctx.case.id,
                branch_name=branch_name,
                title=title,
                root_cause=root_cause,
                files_changed_json=json.dumps(files_changed),
                diff_text=diff_text,
                test_status="FAILED",
                test_output=test_output,
                status="ROLLED_BACK",
            )
            ctx.db.add(pr)
            record_audit(
                ctx.db,
                case_id=ctx.case.id,
                actor=ctx.actor,
                actor_role=ctx.actor_role,
                event_type="PATCH_TEST_FAILURE_ROLLBACK",
                action="propose_code_fix_and_pr",
                details={"pr_id": pr.id, "branch": branch_name, "test_output": test_output[:1200]},
            )
            ctx.db.flush()
            return {
                "status": "tests_failed",
                "pr_id": pr.id,
                "rolled_back": True,
                "message": "Proposed fix failed test suite in isolated sandbox; patch was rolled back cleanly.",
                "test_output": test_output,
            }

        pr = PullRequest(
            id=new_id("PR"),
            case_id=ctx.case.id,
            branch_name=branch_name,
            title=title,
            root_cause=root_cause,
            files_changed_json=json.dumps(files_changed),
            diff_text=diff_text,
            test_status="PASSED",
            test_output=test_output,
            status="PENDING_APPROVAL",
        )
        ctx.db.add(pr)

        approval = ApprovalRequest(
            id=new_id("APR"),
            case_id=ctx.case.id,
            action_type="MERGE_PR",
            target_id=pr.id,
            required_roles_json=json.dumps(["engineer", "admin"]),
            summary=f"Approve & merge {pr.id} ({branch_name}): {title}",
            status="PENDING",
        )
        ctx.db.add(approval)
        ctx.case.status = "AWAITING_APPROVAL"
        ctx.db.flush()
        return {
            "status": "pr_created_pending_approval",
            "pr_id": pr.id,
            "approval_id": approval.id,
            "branch_name": branch_name,
            "files_changed": files_changed,
            "test_status": "PASSED",
            "test_output": test_output,
        }

    def update_classification(args: dict[str, Any]) -> dict[str, Any]:
        allowed = {"bug", "new_feature", "enhancement", "config_or_ops_issue", "duplicate"}
        new_cls = (args.get("classification") or "").strip().lower()
        if new_cls not in allowed:
            return {"error": f"Invalid classification '{new_cls}'. Must be one of {sorted(allowed)}."}
        confidence = float(args.get("confidence", 0.85))
        rationale = args.get("rationale") or ""
        evidence = args.get("evidence") or []

        history = json.loads(ctx.case.classification_history_json or "[]")
        prev_cls = ctx.case.classification
        if prev_cls != new_cls or not history:
            history.append(
                {
                    "from": prev_cls,
                    "to": new_cls,
                    "confidence": confidence,
                    "rationale": rationale,
                    "evidence": evidence,
                    "at": datetime.now(timezone.utc).isoformat(),
                }
            )
        ctx.case.classification = new_cls
        ctx.case.classification_confidence = confidence
        ctx.case.classification_rationale = rationale
        ctx.case.classification_history_json = json.dumps(history)
        if args.get("duplicate_of_case_id"):
            ctx.case.duplicate_of_case_id = args["duplicate_of_case_id"]
        ctx.db.flush()
        return {
            "previous_classification": prev_cls,
            "classification": new_cls,
            "reclassified": prev_cls not in ("pending", new_cls),
            "history_count": len(history),
        }

    def upsert_prd(args: dict[str, Any]) -> dict[str, Any]:
        prd = ctx.db.query(PRD).filter(PRD.case_id == ctx.case.id).first()
        existing_content = json.loads(prd.content_json) if prd else {}
        agreed_decisions: list[dict[str, Any]] = json.loads(prd.agreed_decisions_json) if prd else []

        stakeholder_name = args.get("stakeholder_name") or ctx.case.reporter_name
        new_decisions: list[dict[str, Any]] = args.get("new_decisions") or []
        explicit_conflicts: list[dict[str, Any]] = args.get("detected_conflicts") or []

        conflicts_created: list[dict[str, Any]] = []
        agreed_by_key = {d.get("key"): d for d in agreed_decisions if d.get("key")}

        for nd in new_decisions:
            key = nd.get("key")
            val = str(nd.get("value", "")).strip()
            who = nd.get("stakeholder") or stakeholder_name
            if not key or not val:
                continue
            if key in agreed_by_key:
                prev = agreed_by_key[key]
                prev_val = str(prev.get("value", "")).strip()
                prev_who = prev.get("stakeholder", "Previous Stakeholder")
                if prev_val.lower() != val.lower():
                    conflict = RequirementConflict(
                        id=new_id("CNF"),
                        case_id=ctx.case.id,
                        prd_id=prd.id if prd else None,
                        field_name=key,
                        stakeholder_a=prev_who,
                        claim_a=prev_val,
                        stakeholder_b=who,
                        claim_b=val,
                        status="OPEN",
                    )
                    ctx.db.add(conflict)
                    conflicts_created.append(
                        {
                            "conflict_id": conflict.id,
                            "field": key,
                            "preserved_decision": f"{prev_who}: {prev_val}",
                            "conflicting_claim": f"{who}: {val}",
                        }
                    )
                    continue
            else:
                entry = {"key": key, "value": val, "stakeholder": who, "locked": bool(nd.get("locked", True))}
                agreed_decisions.append(entry)
                agreed_by_key[key] = entry

        for ec in explicit_conflicts:
            conflict = RequirementConflict(
                id=new_id("CNF"),
                case_id=ctx.case.id,
                prd_id=prd.id if prd else None,
                field_name=ec.get("field_name", "requirement_scope"),
                stakeholder_a=ec.get("stakeholder_a", "Stakeholder A"),
                claim_a=ec.get("claim_a", ""),
                stakeholder_b=ec.get("stakeholder_b", stakeholder_name),
                claim_b=ec.get("claim_b", ""),
                status="OPEN",
            )
            ctx.db.add(conflict)
            conflicts_created.append(
                {
                    "conflict_id": conflict.id,
                    "field": conflict.field_name,
                    "preserved_decision": f"{conflict.stakeholder_a}: {conflict.claim_a}",
                    "conflicting_claim": f"{conflict.stakeholder_b}: {conflict.claim_b}",
                }
            )

        merged_content = {
            "title": args.get("title") or existing_content.get("title") or ctx.case.title,
            "problem_statement": args.get("problem_statement") or existing_content.get("problem_statement") or ctx.case.description,
            "affected_users": args.get("affected_users") or existing_content.get("affected_users") or [],
            "business_impact": args.get("business_impact") or existing_content.get("business_impact") or "",
            "proposed_solution": (
                existing_content.get("proposed_solution")
                if conflicts_created and existing_content.get("proposed_solution")
                else (args.get("proposed_solution") or existing_content.get("proposed_solution") or "")
            ),
            "alternatives_considered": args.get("alternatives_considered") or existing_content.get("alternatives_considered") or [],
            "dependencies": args.get("dependencies") or existing_content.get("dependencies") or [],
            "edge_cases": args.get("edge_cases") or existing_content.get("edge_cases") or [],
            "open_questions": args.get("open_questions") or existing_content.get("open_questions") or [],
            "acceptance_criteria": args.get("acceptance_criteria") or existing_content.get("acceptance_criteria") or [],
            "success_metrics": args.get("success_metrics") or existing_content.get("success_metrics") or [],
        }

        if not prd:
            prd = PRD(
                id=new_id("PRD"),
                case_id=ctx.case.id,
                current_version=1,
                status="DRAFT",
                content_json=json.dumps(merged_content),
                agreed_decisions_json=json.dumps(agreed_decisions),
            )
            ctx.db.add(prd)
            ctx.db.flush()
            for c_obj in ctx.db.query(RequirementConflict).filter(RequirementConflict.case_id == ctx.case.id, RequirementConflict.prd_id.is_(None)).all():
                c_obj.prd_id = prd.id
        else:
            prd.current_version += 1
            prd.content_json = json.dumps(merged_content)
            prd.agreed_decisions_json = json.dumps(agreed_decisions)

        open_conflicts = (
            ctx.db.query(RequirementConflict)
            .filter(RequirementConflict.case_id == ctx.case.id, RequirementConflict.status == "OPEN")
            .count()
        )
        if conflicts_created or open_conflicts > 0:
            prd.status = "CONFLICT_HOLD"
            ctx.case.status = "CONFLICT_BLOCKED"
            for cc in conflicts_created:
                ctx.db.add(
                    ApprovalRequest(
                        id=new_id("APR"),
                        case_id=ctx.case.id,
                        action_type="RESOLVE_CONFLICT",
                        target_id=cc["conflict_id"],
                        required_roles_json=json.dumps(["product_manager", "admin"]),
                        summary=f"Resolve requirement conflict on '{cc['field']}': ({cc['preserved_decision']}) vs ({cc['conflicting_claim']})",
                        status="PENDING",
                    )
                )
        elif args.get("ready_for_approval"):
            prd.status = "PENDING_APPROVAL"
            ctx.case.status = "AWAITING_APPROVAL"
            existing_apr = (
                ctx.db.query(ApprovalRequest)
                .filter(
                    ApprovalRequest.case_id == ctx.case.id,
                    ApprovalRequest.action_type == "APPROVE_PRD",
                    ApprovalRequest.status == "PENDING",
                )
                .first()
            )
            if not existing_apr:
                ctx.db.add(
                    ApprovalRequest(
                        id=new_id("APR"),
                        case_id=ctx.case.id,
                        action_type="APPROVE_PRD",
                        target_id=prd.id,
                        required_roles_json=json.dumps(["product_manager", "admin"]),
                        summary=f"Sign off on PRD {prd.id} v{prd.current_version}: {merged_content['title']}",
                        status="PENDING",
                    )
                )

        ver = PRDVersion(
            id=new_id("PRDV"),
            prd_id=prd.id,
            case_id=ctx.case.id,
            version=prd.current_version,
            content_json=prd.content_json,
            change_summary=args.get("change_summary") or "PRD updated",
            author=ctx.actor,
        )
        ctx.db.add(ver)
        ctx.db.flush()
        return {
            "prd_id": prd.id,
            "version": prd.current_version,
            "status": prd.status,
            "agreed_decisions_count": len(agreed_decisions),
            "conflicts_detected": conflicts_created,
            "silent_overwrite_prevented": bool(conflicts_created),
        }

    def create_ticket(args: dict[str, Any]) -> dict[str, Any]:
        t = Ticket(
            id=new_id("TKT"),
            case_id=ctx.case.id,
            ticket_type=args.get("ticket_type", "engineering_bug"),
            title=args.get("title", ctx.case.title),
            description=args.get("description", ctx.case.description),
            status=args.get("status", "OPEN"),
            assignee_team=args.get("assignee_team", "engineering"),
            blockers_json=json.dumps(args.get("blockers") or []),
            dependencies_json=json.dumps(args.get("dependencies") or []),
            acceptance_criteria_json=json.dumps(args.get("acceptance_criteria") or []),
        )
        ctx.db.add(t)
        ctx.db.flush()
        return {"ticket_id": t.id, "status": t.status, "assignee_team": t.assignee_team}

    def update_ticket(args: dict[str, Any]) -> dict[str, Any]:
        t = ctx.db.query(Ticket).filter(Ticket.id == args.get("ticket_id"), Ticket.case_id == ctx.case.id).first()
        if not t:
            return {"error": "Ticket not found for this case."}
        if args.get("status"):
            t.status = args["status"]
        if args.get("blockers") is not None:
            t.blockers_json = json.dumps(args["blockers"])
        ctx.db.flush()
        return {"ticket_id": t.id, "status": t.status}

    def schedule_followup(args: dict[str, Any]) -> dict[str, Any]:
        hours = int(args.get("due_in_hours", 24))
        fu = FollowUp(
            id=new_id("FUP"),
            case_id=ctx.case.id,
            ticket_id=args.get("ticket_id"),
            target_stakeholder=args.get("target_stakeholder", ctx.case.reporter_name),
            target_role=args.get("target_role", ctx.case.reporter_role),
            reason=args.get("reason", "Follow up on pending action or validation"),
            status="PENDING",
            due_at=datetime.now(timezone.utc) + timedelta(hours=hours),
        )
        ctx.db.add(fu)
        ctx.db.flush()
        return {"followup_id": fu.id, "status": fu.status, "target_stakeholder": fu.target_stakeholder}

    def request_approval(args: dict[str, Any]) -> dict[str, Any]:
        apr = ApprovalRequest(
            id=new_id("APR"),
            case_id=ctx.case.id,
            action_type=args.get("action_type", "COMPLIANCE_OVERRIDE"),
            target_id=args.get("target_id", ctx.case.id),
            required_roles_json=json.dumps(args.get("required_roles") or ["product_manager", "admin"]),
            summary=args.get("summary", "Human review required"),
            status="PENDING",
        )
        ctx.db.add(apr)
        ctx.case.status = "AWAITING_APPROVAL"
        ctx.db.flush()
        return {"approval_id": apr.id, "status": apr.status}

    def escalate_case(args: dict[str, Any]) -> dict[str, Any]:
        team = args.get("assignee_team", "infra_and_platform")
        reason = args.get("reason", "Automated resolution could not safely pass validation.")
        t = Ticket(
            id=new_id("TKT"),
            case_id=ctx.case.id,
            ticket_type="infra_escalation",
            title=args.get("title") or f"Escalation: {ctx.case.title}",
            description=reason,
            status="BLOCKED",
            assignee_team=team,
            blockers_json=json.dumps(args.get("blockers") or [reason]),
            dependencies_json=json.dumps(args.get("dependencies") or []),
        )
        ctx.db.add(t)
        ctx.case.status = "ESCALATED"
        ctx.db.add(
            ApprovalRequest(
                id=new_id("APR"),
                case_id=ctx.case.id,
                action_type="ESCALATION_ACK",
                target_id=t.id,
                required_roles_json=json.dumps(["engineer", "admin"]),
                summary=f"Acknowledge escalation {t.id} -> {team}: {reason[:160]}",
                status="PENDING",
            )
        )
        ctx.db.flush()
        return {"case_status": ctx.case.status, "escalation_ticket_id": t.id, "assignee_team": team}

    def record_learning(args: dict[str, Any]) -> dict[str, Any]:
        item = add_knowledge_item(
            ctx.db,
            kind=args.get("kind", "resolved_bug"),
            title=args.get("title", ctx.case.title),
            content=args.get("content", ""),
            tags=args.get("tags") or [],
            source=f"Case {ctx.case.id}",
            confidence=float(args.get("confidence", 0.9)),
            supersedes_id=args.get("supersedes_id"),
        )
        return {"knowledge_id": item.id, "kind": item.kind}

    registry = {
        "search_knowledge_base": ToolDefinition(
            name="search_knowledge_base",
            description="Search historical bugs, product capabilities, PRDs, business rules, and human feedback.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                    "include_outdated": {"type": "boolean"},
                },
                "required": ["query"],
            },
            handler=search_kb,
        ),
        "check_duplicate_cases": ToolDefinition(
            name="check_duplicate_cases",
            description="Check if similar or duplicate cases already exist in the platform.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            handler=check_duplicates,
        ),
        "inspect_sandbox_logs": ToolDefinition(
            name="inspect_sandbox_logs",
            description="Inspect structured application logs from FinPulse sandbox.",
            parameters={
                "type": "object",
                "properties": {
                    "service": {"type": "string"},
                    "level": {"type": "string"},
                    "limit": {"type": "integer"},
                },
            },
            handler=inspect_logs,
        ),
        "query_sandbox_db": ToolDefinition(
            name="query_sandbox_db",
            description="Run a read-only SQL SELECT query against the FinPulse sandbox SQLite database.",
            parameters={
                "type": "object",
                "properties": {"sql": {"type": "string"}},
                "required": ["sql"],
            },
            handler=query_db,
        ),
        "call_sandbox_api": ToolDefinition(
            name="call_sandbox_api",
            description="Call a FinPulse sandbox service endpoint (collections_summary, settled_reconciliation, place_outbound_call, send_payment_reminder) to reproduce behavior.",
            parameters={
                "type": "object",
                "properties": {
                    "endpoint": {"type": "string"},
                    "params": {"type": "object"},
                },
                "required": ["endpoint"],
            },
            handler=call_api,
        ),
        "read_sandbox_code": ToolDefinition(
            name="read_sandbox_code",
            description="Read a source or config file inside sandbox_app/ (e.g., services/collections.py, config/compliance_rules.json).",
            parameters={
                "type": "object",
                "properties": {"relative_path": {"type": "string"}},
                "required": ["relative_path"],
            },
            handler=read_code,
        ),
        "search_sandbox_code": ToolDefinition(
            name="search_sandbox_code",
            description="Search across sandbox_app source, config, and docs files for a keyword.",
            parameters={
                "type": "object",
                "properties": {"pattern": {"type": "string"}},
                "required": ["pattern"],
            },
            handler=search_code,
        ),
        "run_sandbox_tests": ToolDefinition(
            name="run_sandbox_tests",
            description="Run the sandbox_app unit test suite.",
            parameters={"type": "object", "properties": {}},
            handler=run_tests,
        ),
        "propose_code_fix_and_pr": ToolDefinition(
            name="propose_code_fix_and_pr",
            description="Apply a code patch in an isolated sandbox workspace, run all tests, and either create a PR awaiting human approval or automatically roll back if tests fail.",
            parameters={
                "type": "object",
                "properties": {
                    "branch_name": {"type": "string"},
                    "title": {"type": "string"},
                    "root_cause": {"type": "string"},
                    "target_file": {"type": "string"},
                    "target_snippet": {"type": "string"},
                    "replacement_snippet": {"type": "string"},
                    "regression_test_file": {"type": "string"},
                    "regression_test_content": {"type": "string"},
                },
                "required": ["title", "root_cause", "target_file", "target_snippet", "replacement_snippet"],
            },
            handler=propose_fix_and_pr,
        ),
        "update_classification": ToolDefinition(
            name="update_classification",
            description="Set or revisit the case classification (bug, new_feature, enhancement, config_or_ops_issue, duplicate) with rationale and evidence.",
            parameters={
                "type": "object",
                "properties": {
                    "classification": {"type": "string"},
                    "confidence": {"type": "number"},
                    "rationale": {"type": "string"},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                    "duplicate_of_case_id": {"type": "string"},
                },
                "required": ["classification", "rationale"],
            },
            handler=update_classification,
        ),
        "upsert_prd": ToolDefinition(
            name="upsert_prd",
            description="Create or update a versioned PRD. Automatically detects conflicts against previously agreed stakeholder decisions without silently overwriting them.",
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "problem_statement": {"type": "string"},
                    "affected_users": {"type": "array", "items": {"type": "string"}},
                    "business_impact": {"type": "string"},
                    "proposed_solution": {"type": "string"},
                    "alternatives_considered": {"type": "array", "items": {"type": "string"}},
                    "dependencies": {"type": "array", "items": {"type": "string"}},
                    "edge_cases": {"type": "array", "items": {"type": "string"}},
                    "open_questions": {"type": "array", "items": {"type": "string"}},
                    "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
                    "success_metrics": {"type": "array", "items": {"type": "string"}},
                    "new_decisions": {"type": "array", "items": {"type": "object"}},
                    "detected_conflicts": {"type": "array", "items": {"type": "object"}},
                    "stakeholder_name": {"type": "string"},
                    "change_summary": {"type": "string"},
                    "ready_for_approval": {"type": "boolean"},
                },
            },
            handler=upsert_prd,
        ),
        "create_ticket": ToolDefinition(
            name="create_ticket",
            description="Create an actionable engineering or operational ticket.",
            parameters={
                "type": "object",
                "properties": {
                    "ticket_type": {"type": "string"},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "assignee_team": {"type": "string"},
                    "blockers": {"type": "array", "items": {"type": "string"}},
                    "dependencies": {"type": "array", "items": {"type": "string"}},
                    "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "description"],
            },
            handler=create_ticket,
        ),
        "update_ticket_status": ToolDefinition(
            name="update_ticket_status",
            description="Update status or blockers of an existing ticket on this case.",
            parameters={
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "string"},
                    "status": {"type": "string"},
                    "blockers": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["ticket_id"],
            },
            handler=update_ticket,
        ),
        "schedule_followup": ToolDefinition(
            name="schedule_followup",
            description="Schedule a stakeholder follow-up or post-delivery validation reminder.",
            parameters={
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "string"},
                    "target_stakeholder": {"type": "string"},
                    "target_role": {"type": "string"},
                    "reason": {"type": "string"},
                    "due_in_hours": {"type": "integer"},
                },
                "required": ["reason"],
            },
            handler=schedule_followup,
        ),
        "request_human_approval": ToolDefinition(
            name="request_human_approval",
            description="Create a human-in-the-loop approval request (e.g., compliance override, risky change).",
            parameters={
                "type": "object",
                "properties": {
                    "action_type": {"type": "string"},
                    "target_id": {"type": "string"},
                    "required_roles": {"type": "array", "items": {"type": "string"}},
                    "summary": {"type": "string"},
                },
                "required": ["action_type", "summary"],
            },
            handler=request_approval,
        ),
        "escalate_case": ToolDefinition(
            name="escalate_case",
            description="Escalate an unresolved or infra-blocked issue with full investigation details.",
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "reason": {"type": "string"},
                    "assignee_team": {"type": "string"},
                    "blockers": {"type": "array", "items": {"type": "string"}},
                    "dependencies": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["reason"],
            },
            handler=escalate_case,
        ),
        "record_learning": ToolDefinition(
            name="record_learning",
            description="Persist a resolved bug root cause, business rule, or feedback lesson into the knowledge base.",
            parameters={
                "type": "object",
                "properties": {
                    "kind": {"type": "string"},
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "supersedes_id": {"type": "string"},
                },
                "required": ["title", "content"],
            },
            handler=record_learning,
        ),
    }

    # Filter strictly by AGENT_ALLOWED_TOOLS
    return {k: v for k, v in registry.items() if k in AGENT_ALLOWED_TOOLS}
