import json
import time
from typing import Any

from sqlalchemy.orm import Session

from backend.agent.simulator import SimulatorDriver
from backend.agent.tools import ToolExecutionContext, build_tool_registry
from backend.core.config import settings
from backend.db.models import Case, Message, PRD, PullRequest, RequirementConflict
from backend.db.session import new_id, record_audit
from backend.llm.client import LLMClient


SYSTEM_PROMPT_TEMPLATE = """You are AegisOps, an Autonomous AI Product & Engineering Agent for FinPulse (Collections, Dialer & Messaging).
You own problems end-to-end: understanding ambiguous requests, gathering missing context without rigid questionnaires, investigating evidence, deciding the right path, and following through to closure.

CURRENT CASE CONTEXT:
- Case ID: {case_id}
- Title: {title}
- Current Status: {status}
- Current Classification: {classification} (confidence={confidence})
- Classification History: {classification_history}
- Existing PRD Summary: {prd_summary}
- Open Stakeholder Conflicts: {open_conflicts}
- Existing Pull Requests: {open_prs}
- Working Memory: {working_memory}

OPERATING PRINCIPLES (FOLLOW STRICTLY):
1. INTELLIGENT REQUIREMENT GATHERING:
   - Never use a rigid questionnaire. Ask only high-leverage, non-redundant contextual questions when key information is missing.
   - Challenge vague requests (e.g., "We need AI to improve productivity") by checking actual metrics & capabilities first and asking which bottleneck/constraints matter.
2. DYNAMIC CLASSIFICATION & RECLASSIFICATION:
   - Always call `check_duplicate_cases` and `search_knowledge_base` early. Watch for `is_outdated=true` items in KB (do not follow superseded rules).
   - Before concluding something is a bug, inspect logs (`inspect_sandbox_logs`), configs (`read_sandbox_code`), and APIs (`call_sandbox_api`).
   - If new evidence disproves your initial classification (e.g., a "7 PM calling bug" turns out to be an intentional TRAI/RBI compliance rule), call `update_classification` to revisit it with clear rationale.
3. AUTONOMOUS BUG RESOLUTION & FAILURE RECOVERY:
   - Reproduce bugs via `call_sandbox_api` / `query_sandbox_db` / `inspect_sandbox_logs` and read source code (`read_sandbox_code`).
   - Propose fixes via `propose_code_fix_and_pr` (which runs tests in an isolated copy and automatically rolls back on test failure).
   - If `propose_code_fix_and_pr` returns `tests_failed`, NEVER bypass security/compliance tests. Revisit your assumptions, check if the issue is an external infra/secret dependency, and escalate via `escalate_case` with complete investigation details.
   - NEVER make unauthorized production changes; PR merges require human approval.
4. AUTONOMOUS PRODUCT MANAGEMENT & CONFLICT PROTECTION:
   - For product requirements, act like a senior PM: inspect existing capabilities/metrics, evaluate alternatives, edge cases, acceptance criteria, and measurable metrics, then call `upsert_prd`.
   - When multiple stakeholders provide requirements, NEVER silently overwrite previously agreed decisions. Pass `new_decisions` / `detected_conflicts` to `upsert_prd` so conflicts are surfaced explicitly for human resolution.
5. OWNERSHIP & CONTINUOUS LEARNING:
   - Create actionable tickets (`create_ticket`), schedule validation follow-ups (`schedule_followup`), and persist key findings (`record_learning`).
"""


def _build_case_context_vars(db: Session, case: Case) -> dict[str, str]:
    prd = db.query(PRD).filter(PRD.case_id == case.id).first()
    conflicts = (
        db.query(RequirementConflict)
        .filter(RequirementConflict.case_id == case.id, RequirementConflict.status == "OPEN")
        .all()
    )
    prs = db.query(PullRequest).filter(PullRequest.case_id == case.id).all()

    prd_summary = "None"
    if prd:
        prd_summary = (
            f"{prd.id} v{prd.current_version} (status={prd.status}), "
            f"agreed_decisions={prd.agreed_decisions_json}"
        )

    conflict_summary = "None"
    if conflicts:
        conflict_summary = json.dumps(
            [
                {
                    "id": c.id,
                    "field": c.field_name,
                    "a": f"{c.stakeholder_a}: {c.claim_a}",
                    "b": f"{c.stakeholder_b}: {c.claim_b}",
                }
                for c in conflicts
            ]
        )

    pr_summary = "None"
    if prs:
        pr_summary = json.dumps(
            [{"id": p.id, "status": p.status, "test_status": p.test_status, "branch": p.branch_name} for p in prs]
        )

    return {
        "case_id": case.id,
        "title": case.title,
        "status": case.status,
        "classification": case.classification,
        "confidence": str(case.classification_confidence),
        "classification_history": case.classification_history_json,
        "prd_summary": prd_summary,
        "open_conflicts": conflict_summary,
        "open_prs": pr_summary,
        "working_memory": case.working_memory_json,
    }


def run_agent_turn(
    db: Session,
    *,
    case: Case,
    thread_id: str,
    user_message: str,
    stakeholder_name: str,
    stakeholder_role: str,
    provider_override: str | None = None,
) -> dict[str, Any]:
    t_start = time.perf_counter()
    ctx = ToolExecutionContext(db=db, case=case)
    registry = build_tool_registry(ctx)
    client = LLMClient(provider=provider_override)

    # Save incoming user message
    user_msg = Message(
        id=new_id("MSG"),
        thread_id=thread_id,
        case_id=case.id,
        sender_type="user",
        sender_name=stakeholder_name,
        sender_role=stakeholder_role,
        content=user_message,
    )
    db.add(user_msg)
    if case.status == "OPEN":
        case.status = "INVESTIGATING"
    db.flush()

    total_tokens_in = 0
    total_tokens_out = 0
    total_cost_usd = 0.0
    trace_steps: list[dict[str, Any]] = []
    model_used = client.select_model("reasoning")

    if client.provider == "simulator":
        sim = SimulatorDriver(ctx, registry)
        sim_out = sim.run(user_message, stakeholder_name, stakeholder_role)
        reply_text = sim_out["reply"]
        trace_steps = sim_out["steps"]
        model_used = sim_out["model"]
        for s in trace_steps:
            record_audit(
                db,
                case_id=case.id,
                actor="aegis_agent",
                actor_role="agent",
                event_type="TOOL_CALL",
                action=s["tool"],
                details={"args": s["args"], "result_summary": str(s["result"])[:600]},
                model_used=model_used,
            )
    else:
        system_prompt = SYSTEM_PROMPT_TEMPLATE.format(**_build_case_context_vars(db, case))
        all_msgs = (
            db.query(Message)
            .filter(Message.case_id == case.id)
            .order_by(Message.created_at.asc())
            .all()
        )
        llm_messages: list[dict[str, Any]] = []
        for m in all_msgs[-20:]:
            role = "user" if m.sender_type == "user" else "assistant"
            prefix = f"[{m.sender_name} ({m.sender_role})]: " if m.sender_type == "user" else ""
            llm_messages.append({"role": role, "content": f"{prefix}{m.content}"})

        tool_schemas = [
            {"name": t.name, "description": t.description, "parameters": t.parameters}
            for t in registry.values()
        ]

        seen_calls: set[str] = set()
        reply_text = ""

        for step_idx in range(settings.max_agent_steps):
            if total_cost_usd >= settings.max_run_cost_usd:
                reply_text = (
                    "Reached per-run cost budget guardrail before completing all steps. "
                    "Please review the investigation trace and continue."
                )
                break

            tier = "fast" if step_idx == 0 else "reasoning"
            resp = client.chat_with_tools(
                system_prompt=system_prompt,
                messages=llm_messages,
                tools=tool_schemas,
                tier=tier,
            )
            model_used = resp.model
            total_tokens_in += resp.tokens_in
            total_tokens_out += resp.tokens_out
            total_cost_usd += resp.cost_usd

            if not resp.tool_calls:
                reply_text = resp.text or "Completed investigation step."
                break

            llm_messages.append(
                {
                    "role": "assistant",
                    "content": resp.text,
                    "tool_calls": [
                        {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                        for tc in resp.tool_calls
                    ],
                }
            )

            for tc in resp.tool_calls:
                sig = f"{tc.name}:{json.dumps(tc.arguments, sort_keys=True)}"
                if sig in seen_calls:
                    tool_result = {"warning": "Duplicate identical tool call skipped to prevent loop."}
                elif tc.name not in registry:
                    tool_result = {"error": f"Tool '{tc.name}' is not permitted or does not exist."}
                else:
                    seen_calls.add(sig)
                    try:
                        tool_result = registry[tc.name].handler(tc.arguments)
                    except Exception as exc:
                        tool_result = {"error": f"Tool execution error: {exc}"}

                trace_steps.append({"tool": tc.name, "args": tc.arguments, "result": tool_result})
                record_audit(
                    db,
                    case_id=case.id,
                    actor="aegis_agent",
                    actor_role="agent",
                    event_type="TOOL_CALL",
                    action=tc.name,
                    details={"args": tc.arguments, "result_summary": str(tool_result)[:600]},
                    model_used=resp.model,
                    tokens_in=resp.tokens_in,
                    tokens_out=resp.tokens_out,
                    cost_usd=resp.cost_usd,
                    latency_ms=resp.latency_ms,
                )
                llm_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": tool_result,
                    }
                )

        if not reply_text:
            reply_text = "Completed maximum reasoning steps. Check trace, PRs, PRDs, or open approvals for details."

    total_latency_ms = int((time.perf_counter() - t_start) * 1000)

    # Persist working memory summary
    wm = json.loads(case.working_memory_json or "{}")
    wm["last_tools_used"] = [s["tool"] for s in trace_steps]
    wm["last_stakeholder"] = f"{stakeholder_name} ({stakeholder_role})"
    wm["last_provider"] = client.provider
    case.working_memory_json = json.dumps(wm)

    agent_msg = Message(
        id=new_id("MSG"),
        thread_id=thread_id,
        case_id=case.id,
        sender_type="agent",
        sender_name="AegisOps Agent",
        sender_role="agent",
        content=reply_text,
        metadata_json=json.dumps(
            {
                "provider": client.provider,
                "model": model_used,
                "tools_called": [s["tool"] for s in trace_steps],
                "step_count": len(trace_steps),
                "tokens_in": total_tokens_in,
                "tokens_out": total_tokens_out,
                "cost_usd": round(total_cost_usd, 6),
                "latency_ms": total_latency_ms,
                "trace": trace_steps,
            },
            default=str,
        ),
    )
    db.add(agent_msg)
    record_audit(
        db,
        case_id=case.id,
        actor="aegis_agent",
        actor_role="agent",
        event_type="AGENT_TURN",
        action="respond",
        details={
            "thread_id": thread_id,
            "tools_called": [s["tool"] for s in trace_steps],
            "classification": case.classification,
            "case_status": case.status,
        },
        model_used=model_used,
        tokens_in=total_tokens_in,
        tokens_out=total_tokens_out,
        cost_usd=round(total_cost_usd, 6),
        latency_ms=total_latency_ms,
    )
    db.flush()

    return {
        "message_id": agent_msg.id,
        "reply": reply_text,
        "classification": case.classification,
        "classification_confidence": case.classification_confidence,
        "case_status": case.status,
        "provider": client.provider,
        "model": model_used,
        "tokens_in": total_tokens_in,
        "tokens_out": total_tokens_out,
        "cost_usd": round(total_cost_usd, 6),
        "latency_ms": total_latency_ms,
        "trace": trace_steps,
    }
