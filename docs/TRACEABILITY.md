# Requirements Traceability

| Requirement | Where implemented | How verified | Status | Gap |
|---|---|---|---|---|
| 2A Understand intent | backend/agent/orchestrator.py run_agent_turn | eval scenario 2 | Done | |
| 2A Identify missing info / contextual questions | orchestrator + simulator | scenario 2 trace | Done | |
| 2A Challenge assumptions | orchestrator | scenario 2 (challenged_first) | Done | |
| 2A Remember previous responses | Case.working_memory_json, messages | scenario 2 turn2 | Done | |
| 2A Avoid redundant questions | orchestrator prompt | inspection | Partial | no explicit test |
| 2A Determine sufficient info | orchestrator | scenario 2 | Done | |
| 2B Classify bug/feature/enhancement/config/duplicate | Case.classification | evals | Done | |
| 2B Explain classification | classification_rationale | GET case | Done | |
| 2B Revisit classification | classification_history | scenario 3 | Done | |
| 2C Investigate logs/APIs/DB/source | backend/agent/tools.py | scenario 1 trace tools | Done | |
| 2C Reproduce issue | sandbox tests | test_platform | Done | |
| 2C Root cause | orchestrator | scenario 1 | Done | |
| 2C Propose/implement fix | tools apply_patch | scenario 1 PR | Done | |
| 2C Run tests | run_sandbox_tests | PR test_status | Done | |
| 2C Create PR for review | PullRequest PENDING_APPROVAL | scenario 1 | Done | |
| 2C Escalate unresolved | Case ESCALATED + ticket | scenario 5 | Done | |
| 2C No unauthorized prod changes | isolated tempdir patch | test_platform | Done | |
| 2D PRD with AC + metrics | PRD/PRDVersion | scenario 2 | Done | |
| 2D Alternatives/edge cases | PRD content | inspection | Partial | not deeply tested |
| 2D Stakeholder approval | ApprovalRequest | scenario 4 | Done | |
| 2D Tickets | Ticket creation | scenario 2 | Done | |
| 2D PRD evolves, no overwrite | CONFLICT_HOLD | scenario 4 | Done | |
| 2E Track ticket status | Ticket.status | scenario 7 | Done | |
| 2E Follow-ups | FollowUp + sweep | scenario 7 | Done | |
| 2E Reopen on failed validation | reopen_count | scenario 7 | Done | |
| 2E Audit history | AuditLog | GET case audits | Done | |
| 2F Knowledge retrieval | backend/knowledge/store.py | scenario 8 | Done | |
| 2F Business rules | seed_knowledge_base | inspection | Partial | |
| 2F Human feedback | /api/knowledge/feedback | scenario 8 | Done | |
| 2F Conflicting/outdated info | superseded_by, is_outdated | inspection | Partial | |
| 3 Context mgmt | working_memory + messages | scenario traces | Done | |
| 3 Dynamic decision-making | orchestrator | evals | Done | |
| 3 Tool calling | tools.py | traces | Done | |
| 3 Persistent memory | SQLAlchemy | tests | Done | |
| 3 HITL | ApprovalRequest | scenario 4 | Done | |
| 3 RBAC | backend/core/rbac.py | test_platform | Done | |
| 3 Observability/audit | AuditLog | inspection | Done | |
| 3 Failure handling | rollback path | scenario 5 | Done | |
| 3 AI eval | evals/run_evals.py | 8/8 pass | Done | |
| 3 Latency/cost | turn latency_ms/cost_usd | eval report | Done | |
| 4 Scenario 1..5 | evals + traces | 5/5 pass | Done | |
| 5 Deliverables | README, docs, sandbox, evals | inspection | Partial | no demo video |
| 6 Decision log | docs/DECISION_LOG.md | exists | Done | |
