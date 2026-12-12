# Demonstration Video & Live Walkthrough Script (~3 Minutes)

This script guides a concise end-to-end screen recording covering all 5 mandatory scenarios, RBAC, and the AI evaluation framework.

## Preparation
1. Start the server: `uvicorn backend.main:app --port 8000`
2. Open **http://localhost:8000**
3. Confirm the top-right provider badge shows your configured LLM (`gemini` / `openai` / `anthropic`) or `simulator`.

---

## Walkthrough Sequence

### 0:00–0:45 — Scenario 1: Ambiguous Bug & Safe PR Approval (RBAC)
1. Ensure role is `ops_reporter`. Click **1. Dashboard Bug** (`"The collection dashboard is showing incorrect numbers."`) → **Launch Autonomous Agent**.
2. Open **Tool Trace** tab on the right to show the agent calling `inspect_sandbox_logs`, `call_sandbox_api`, `query_sandbox_db`, and `read_sandbox_code` (`services/collections.py`), identifying the missing `status = 'SETTLED'` filter and UTC→IST (+05:30) mismatch.
3. Open **PRs & Approvals** tab: inspect the real unified diff and `PASSED` test output.
4. Click **Approve** while still `ops_reporter` → show the **403 RBAC Denial toast**!
5. Switch top-right role to `engineer` → click **Approve** → PR merges cleanly.

### 0:45–1:30 — Scenario 2 & 4: Ambiguous Requirement → Clarify → Stakeholder Conflict
1. Switch role back to `ops_reporter` (`Meera`). Click **2. Vague Productivity** (`"We need AI to improve agent productivity."`).
2. Highlight that the agent **refuses to guess**, cites `agent_metrics` (`94s` wrap-up, `2.5%` QA), and asks targeted clarifying questions.
3. Reply: `"Focus on post-call wrap-up and disposition drafting. Agents must confirm before saving (HITL). Target wrap-up under 35s."` → Open **PRD & Conflicts** tab to show `PRD v1` with locked `agreed_decisions`.
4. Switch user to `"Karan (Sales)"`, role `product_manager`, click **+ New Stakeholder Thread**, and send: `"Actually, auto-submit all AI wrap-up notes without review."`
5. Show **`CONFLICT_HOLD`** banner preserving Meera's decision without silent overwrite, then click **Keep Meera** to resolve as PM.

### 1:30–2:10 — Scenario 3: Incorrect Initial Classification (7 PM Calling Block)
1. Click **3. 7 PM Call Block** (`"The system is not allowing agents to call customers after 7 PM. Please fix this."`).
2. Highlight the **Classification History** badge (`bug → config_or_ops_issue`), showing the agent discovered `TRAI_QUIET_HOURS_POLICY` in `compliance_rules.json` and ignored outdated 2024 SOP `KB-RULE-OLD`.

### 2:10–2:40 — Scenario 5: Failed Autonomous Resolution & Automatic Rollback
1. Click **5. WhatsApp Failure** (`"Customers are not receiving WhatsApp payment reminders."`).
2. Open **PRs & Approvals** tab to show the exploratory patch **FAILED** `test_v3_strict_enforces_hmac_security_invariant`, was **automatically rolled back**, and escalated to `infra_and_bsp`.

### 2:40–3:00 — Evals, Continuous Learning & Validation
1. Open **Evals & Audit** tab → click **Run Full Eval Suite** → show `8/8 (100%)` pass rate, latency, cost, and `RBAC Denials / Rollbacks` KPIs.
2. Open **Knowledge & Feedback** tab to show outdated-rule warnings and human feedback ingestion.
