# AegisOps Architecture & Design

## 1. System Overview

AegisOps separates **Reasoning & Orchestration** (`backend/agent/`), **Policy & State** (`backend/core/`, `backend/db/`), **Organisational Knowledge** (`backend/knowledge/`), and the **Target System Under Investigation** (`sandbox_app/`).

```mermaid
flowchart LR
    UI["Control-Plane UI (frontend/)"] -->|"HTTP + X-User-Role / X-User-Name"| API["FastAPI API (backend/api/routes.py)"]
    API --> RBAC["RBAC Policy Engine (backend/core/rbac.py)"]
    API --> ORCH["Dynamic ReAct Orchestrator (backend/agent/orchestrator.py)"]
    ORCH --> LLM["Provider-Agnostic LLM Client (Gemini / OpenAI / Anthropic / Simulator)"]
    ORCH --> TOOLS["Typed Agent Tool Registry (backend/agent/tools.py)"]
    TOOLS --> KB["Knowledge & Feedback Store (backend/knowledge/store.py)"]
    TOOLS --> SBX["FinPulse Sandbox (sandbox_app/: SQLite RO, Logs, Code, Unittest)"]
    TOOLS --> DB["Platform State DB (Cases, Threads, PRDs, Conflicts, PRs, Approvals, AuditLog)"]
    FUP["Ownership & Follow-Up Engine (backend/agent/followups.py)"] --> DB
```

---

## 2. Dynamic Agent Loop & Guardrails

Instead of hardcoded per-scenario trees, `run_agent_turn()` runs a bounded ReAct loop (`MAX_AGENT_STEPS=10`, `MAX_RUN_COST_USD=0.25`):
1. **Context Hydration**: Loads case status, `classification_history`, existing PRD `agreed_decisions`, open `RequirementConflict`s, open `PullRequest`s, and the last 20 messages across all stakeholder threads for the case.
2. **Model Tiering**: Uses the `fast` model tier (e.g., `gemini-2.5-flash` / `gpt-4o-mini`) on step 0 for initial knowledge/duplicate/log triage, and escalates to the `reasoning` model tier (`gemini-2.5-pro` / `gpt-4o` / `claude-3-7-sonnet`) for root-cause synthesis, PRD structuring, and failure diagnosis.
3. **Loop & Error Protection**: Tracks a signature hash of `(tool_name, sorted_args)` per turn to prevent infinite identical tool loops; catches tool exceptions and feeds them back as structured observations so the model can recover.
4. **Telemetry**: Every LLM step and tool call writes an `AuditLog` record containing `model_used`, `tokens_in`, `tokens_out`, `cost_usd`, and `latency_ms`.

---

## 3. Isolated Patch Verification & Automatic Rollback

```mermaid
flowchart TD
    A["Agent calls propose_code_fix_and_pr"] --> B["Copy sandbox_app/ to isolated TemporaryDirectory"]
    B --> C["Verify target_snippet verbatim & apply patch + regression test"]
    C --> D["Generate unified git diff & run unittest in isolated subprocess"]
    D -->|All tests pass| E["Create PullRequest (PENDING_APPROVAL) + HITL ApprovalRequest"]
    D -->|Any test fails| F["Discard temp workspace (rolled_back=True) + AuditLog + return traceback"]
    F --> G["Agent revisits assumptions & escalates via escalate_case if blocked"]
```

Live source files in `sandbox_app/` are never overwritten during autonomous experimentation. Only after a human with `engineer` or `admin` role approves `MERGE_PR` is the PR marked `APPROVED_MERGED`.

---

## 4. PRD Versioning & Conflict Protection

`upsert_prd` maintains a `locked` `agreed_decisions` list per PRD:
- When a stakeholder introduces a decision on a `key` that already exists from another stakeholder with a different value, `upsert_prd` **refuses to overwrite** the prior decision.
- It creates a `RequirementConflict` record (`stakeholder_a` + `claim_a` vs `stakeholder_b` + `claim_b`), sets `PRD.status = "CONFLICT_HOLD"`, sets `Case.status = "CONFLICT_BLOCKED"`, increments `PRDVersion` preserving the full audit trail, and queues a `RESOLVE_CONFLICT` HITL approval for `product_manager` / `admin`.

---

## 5. Role-Based Access Control (RBAC)

| Role | Permitted Actions | Explicitly Blocked (HTTP 403 + `RBAC_DENIED` Audit) |
|---|---|---|
| `ops_reporter` | Create/view cases, message threads, validate delivery, view KB | Approve PRs, approve PRDs, resolve conflicts, view audit logs, reset sandbox |
| `product_manager` | Approve PRDs, resolve conflicts, create/update tickets, trigger follow-ups, record feedback | Approve/merge code PRs, override compliance policies |
| `engineer` | Inspect sandbox code/logs/DB, approve/reject PR merges, update tickets, view audit logs | Override compliance policies, approve PRDs |
| `compliance_officer` | Override compliance policies, resolve conflicts, view audit logs, record feedback | Merge code PRs |
| `admin` | Full control-plane permissions | — |
| `agent` (runtime) | Scoped to `AGENT_ALLOWED_TOOLS` (read-only SQLite `mode=ro`, isolated PR proposals) | Direct `main` merge, SQL writes, compliance bypass |
