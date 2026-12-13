# Failure Modes

| Failure | Expected behavior | Test |
|---|---|---|
| LLM timeout | simulator fallback, no crash | tests/test_platform.py (provider) |
| Malformed LLM JSON | retry then escalate | orchestrator structured output |
| Tool failure (DB/logs) | partial results + escalation | scenario 5 |
| Duplicate request | classified duplicate | scenario 6 eval |
| Concurrent update | last-write with audit | manual |
| Crash mid-workflow | resume from persisted state | Case state in DB |
| Contradictory input | CONFLICT_HOLD | scenario 4 |
| Outdated KB entry | is_outdated warning | knowledge store |
