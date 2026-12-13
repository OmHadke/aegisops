# Vulnerability Audit

## Secrets
- No API keys committed. .env.example present. .env gitignored. Finding: none.

## RBAC
- Endpoints use _actor_from_headers + _check_perm. Agent tools gated by role in orchestrator. Finding: low risk. Verified test_rbac_blocks_ops_from_approving_pr_and_allows_engineer.

## Tool safety
- Patches applied in TemporaryDirectory, never production. PRs PENDING_APPROVAL, never auto-merged. Read-only SQLite (mode=ro). Path traversal guard tested.

## Input validation
- Pydantic schemas on requests. SQL via ORM. Path traversal guard tested (test_sql_readonly_and_path_traversal_guards).

## Resource leaks
- DB sessions via context manager. Agent loop bounded by orchestrator max steps. Gap: no explicit token budget cap per request (Partial).

## Cost/latency
- Model tiering fast/reasoning. Per-turn cost_usd tracked. Gap: no caching of identical LLM calls (Partial).

## Dependencies
- pip-audit not installed; run `pip install pip-audit && pip-audit` manually. No known high-severity from current pinned set (unverified).
