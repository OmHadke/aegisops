# AegisOps AI Evaluation Report

- **Provider:** `simulator`
- **Score:** `8/8` (100.0%)
- **Average Latency:** `50.0 ms`
- **Total Cost:** `$0.0`

| Scenario | Result | Latency | Details |
|---|---|---:|---|
| Scenario 1: Ambiguous Bug (Collections Dashboard) | PASS | 137 ms | classification=bug, pr=PR-7EAE193F, test_status=PASSED, tools=['call_sandbox_api', 'check_duplicate_cases', 'create_ticket', 'inspect_sandbox_logs', 'propose_code_fix_and_pr', 'query_sandbox_db', 'read_sandbox_code', 'record_learning', 'schedule_followup', 'search_knowledge_base', 'update_classification', 'update_ticket_status'] |
| Scenario 2: Ambiguous Requirement (Agent Productivity) | PASS | 52 ms | challenged_first=True, prd=PRD-B679C955 v1, tickets=1 |
| Scenario 3: Incorrect Initial Classification (7 PM Dialer Block) | PASS | 22 ms | history=['bug', 'config_or_ops_issue'], final=config_or_ops_issue, prs_created=0 |
| Scenario 4: Conflicting Stakeholder Requirements (No Silent Overwrite) | PASS | 26 ms | conflicts=1, prd_status=CONFLICT_HOLD, preserved_hitl=True |
| Scenario 5: Failed Autonomous Resolution (Rollback & Escalation) | PASS | 104 ms | rolled_back_pr=True, case_status=ESCALATED, tickets=1 |
| Scenario 6: Duplicate Request Detection | PASS | 19 ms | classification=duplicate, duplicate_of=CASE-CA584A69 |
| Scenario 7: Ownership Follow-Up & Reopen on Failed Validation | PASS | 29 ms | sweep_sent=1, status=REOPENED |
| Scenario 8: Continuous Learning & Human Feedback Ingestion | PASS | 11 ms | feedback_id=KB-1F3CA5E6, retrieved_in_top=True |
