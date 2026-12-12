# Engineering Decision Log

This log documents key architectural choices considered, rejected, and implemented during the build, along with trade-offs.

---

### DEC-01: First-Principles ReAct Loop (`httpx`) vs. LangChain / LangGraph
- **Considered:** LangGraph state graph vs. CrewAI vs. a custom lightweight ReAct loop over raw provider HTTP tool-calling APIs.
- **Rejected:** Heavy agent frameworks (LangChain/CrewAI). They obscure prompt payloads, tool schemas, retry logic, and token accounting, making live modification during engineering review slower.
- **Implemented:** Custom `LLMClient` (`backend/llm/client.py`) + `run_agent_turn` (`backend/agent/orchestrator.py`) supporting Gemini, OpenAI, and Anthropic JSON-schema tool calling directly.
- **Trade-off:** ~250 lines of provider adapter code to maintain, in exchange for 100% visibility into latency, cost, retries, and tool behavior.

### DEC-02: Isolated `TemporaryDirectory` Patching vs. In-Place Git Checkout
- **Considered:** Creating git branches directly inside the working repository vs. copying `sandbox_app/` into an isolated temporary workspace during `propose_code_fix_and_pr`.
- **Rejected:** Mutating the shared working directory directly on every agent hypothesis, which risks race conditions with concurrent API requests or leaving dirty files if a process crashes mid-test.
- **Implemented:** Copy `sandbox_app/` into `tempfile.TemporaryDirectory`, apply patch + regression test, compute `difflib.unified_diff`, run `unittest` in an isolated `PYTHONPATH` subprocess, and discard on failure (`rolled_back=True`).
- **Trade-off:** Small copy overhead (~20ms for `sandbox_app/`) for guaranteed clean rollback and zero side effects on failed patches.

### DEC-03: Explicit `agreed_decisions` Key Locks vs. Pure LLM PRD Merging
- **Considered:** Letting the LLM rewrite the full PRD markdown on every stakeholder message.
- **Rejected:** LLMs frequently smooth over contradictions by silently overwriting Stakeholder A's requirement with the most recent message (violating Scenario 4).
- **Implemented:** `upsert_prd` enforces programmatic conflict checks on `agreed_decisions` keys (plus explicit `detected_conflicts`), placing the PRD on `CONFLICT_HOLD` and opening a `RequirementConflict` + `RESOLVE_CONFLICT` HITL gate whenever values diverge.
- **Trade-off:** Requires structured `new_decisions` extraction by the agent, which occasionally needs prompt clarity, but guarantees zero silent overwrites.

### DEC-04: Scoped Agent Execution Identity + RBAC Middleware
- **Considered:** Allowing the agent to merge fixes automatically when tests pass.
- **Rejected:** Violates *"must not make unauthorised production changes"* and creates high blast radius if test coverage is incomplete (as demonstrated in Scenario 1 vs Scenario 5).
- **Implemented:** `AGENT_ALLOWED_TOOLS` restricts the agent to read-only SQLite (`?mode=ro`), sandbox path confinement, and `PENDING_APPROVAL` PR creation. Only `engineer`/`admin` can approve `MERGE_PR`.

### DEC-05: Dual-Tier Model Routing + Run Cost Caps
- **Considered:** Using the largest reasoning model for every tool turn.
- **Rejected:** Unnecessary 5x-10x cost and latency on routine initial triage (`check_duplicate_cases`, `search_knowledge_base`).
- **Implemented:** `tier="fast"` on step 0 triage, `tier="reasoning"` on deep diagnosis/PRD synthesis, plus `MAX_AGENT_STEPS` and `MAX_RUN_COST_USD` circuit breakers.

### DEC-06: Deterministic `SimulatorDriver` Sharing Real Tools vs. Mocked HTTP Fixtures
- **Considered:** Returning static canned JSON strings when no API key is configured.
- **Rejected:** Canned strings mask tool bugs, database bugs, and test-runner regressions.
- **Implemented:** `SimulatorDriver` invokes the exact same `ToolRegistry` handlers (`query_sandbox_db`, `propose_code_fix_and_pr`, `upsert_prd`, etc.) against real SQLite data and `unittest` execution, while clearly labeling its outputs as `simulator/simulator-v1`.
