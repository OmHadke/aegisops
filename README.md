# AegisOps — Autonomous AI Product & Engineering Agent

**AegisOps** is a first-principles, AI-native Product & Engineering operations platform built to turn ambiguous business/operations requests into verified root-cause investigations, isolated bug-fix PRs, versioned PRDs, stakeholder conflict resolutions, and tracked engineering outcomes—without manual product/engineering babysitting.

It includes **FinPulse**, a live sample Collections, Dialer & WhatsApp sandbox application (`sandbox_app/`) with real SQLite data, structured logs, compliance policies, seeded defects, and unit tests so the agent investigates and verifies fixes against real artifacts.

---

## Key Capabilities Implemented

- **Intelligent Requirement Gathering**: Dynamic ReAct agent loop (`backend/agent/orchestrator.py`) that checks existing product docs/metrics, identifies missing context, challenges vague assumptions (e.g., *"We need AI to improve agent productivity"*), and avoids rigid questionnaires.
- **Dynamic Classification & Reclassification**: Classifies into `bug`, `new_feature`, `enhancement`, `config_or_ops_issue`, or `duplicate` with confidence, rationale, and full `classification_history` so initial hypotheses are revisited when evidence disproves them (e.g., 7 PM calling block → intentional TRAI compliance rule).
- **Autonomous Bug Resolution with Safe Rollback**: Reproduces issues via sandbox APIs, read-only SQLite queries (`mode=ro`), structured logs, and source inspection; applies patches in an isolated temporary copy (`tempfile.TemporaryDirectory`), runs `unittest`, creates a `PullRequest` + HITL `ApprovalRequest` if green, or **automatically rolls back** and escalates if tests fail.
- **Autonomous PM & Conflict-Safe PRDs**: Produces versioned PRDs (`PRDVersion`) with alternatives, edge cases, acceptance criteria, and measurable metrics. Automatically detects contradictions against locked `agreed_decisions` and puts the PRD on `CONFLICT_HOLD` without silently overwriting prior decisions.
- **Ownership, Follow-Ups & Validation**: Tracks `Ticket` blockers/dependencies, dispatches `FollowUp` reminders, supports post-delivery validation, and reopens cases/tickets (`reopen_count += 1`) when resolution fails validation.
- **Knowledge & Continuous Learning**: BM25/TF-IDF retrieval over resolved bugs, product docs, historical PRDs, business rules (surfacing `is_outdated` / `superseded_by` warnings), and human feedback corrections.
- **RBAC, Observability & Cost Awareness**: Role-based enforcement (`ops_reporter`, `product_manager`, `engineer`, `compliance_officer`, `admin`), model tiering (`fast` vs `reasoning`), per-run cost/step budgets, and full `AuditLog` telemetry.

---

## Quick Start (Local)

### 1. Prerequisites
- Python `3.10+`
- Optional: An API key for Google Gemini (`GEMINI_API_KEY`), OpenAI (`OPENAI_API_KEY`), or Anthropic (`ANTHROPIC_API_KEY`). If none is set, the platform runs in deterministic `simulator` mode using the exact same live tools and sandbox DB/tests.

### 2. Install & Configure
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Optionally add GEMINI_API_KEY=... (or OPENAI_API_KEY / ANTHROPIC_API_KEY) to .env
```

### 3. Run Unit Tests & AI Evaluation Suite
```bash
# Run FinPulse sandbox unit tests (7 tests)
python3 -m unittest discover -s sandbox_app/tests -v

# Run AegisOps platform, auth & RBAC/security integration tests (12 tests)
python3 -m unittest discover -s tests -v

# Run the 8-scenario AI Evaluation Framework (writes evals/results/latest_report.{json,md})
python3 -m evals.run_evals
```

### 4. Start the Platform
```bash
uvicorn backend.main:app --reload --port 8000
```
Open **http://localhost:8000** and log in (demo users: `asha`/`ravi` = ops_reporter `ops-demo`, `priya` = product_manager `pm-demo`, `eng` = engineer `eng-demo`, `comp` = compliance_officer `comp-demo`, `admin` = `admin-demo`). Set `AUTH_SECRET` and `AUTH_USERS_JSON` in `.env` for anything beyond a local demo.

---

## Quick Start (Docker)
```bash
cp .env.example .env
docker compose up --build
```
Then visit **http://localhost:8000**.

---

## Implemented vs. Not Implemented (Scope & Transparency)

| Area | Implemented | Not Implemented / Deferred (Why) |
|---|---|---|
| Agent Loop & Tool Calling | Custom ReAct loop (`httpx` + JSON schema tools) for Gemini, OpenAI, Anthropic + deterministic `simulator` | Multi-agent parallel swarm workers (kept single-orchestrator for predictable latency, cost & debuggability) |
| Sandbox Investigation | Real SQLite (`mode=ro`), JSON logs, service APIs, code search/read, `unittest` runner | Live remote GitHub/Jira webhook integration (simulated via local `PullRequest` + `Ticket` + `ApprovalRequest` tables so evaluation is self-contained) |
| Patch & Rollback | Isolated `TemporaryDirectory` patching, unified diff, test execution, auto-rollback on failure | Automated `git push` to remote branches (requires external OAuth tokens; merge approval stays local HITL) |
| Knowledge Retrieval | Local BM25/TF-IDF + provenance + outdated/superseded flagging + human feedback | Dense vector embeddings / Qdrant/pgvector (unnecessary overhead for <1k org docs; clean seam in `backend/knowledge/store.py`) |
| Evaluation Framework | 8-scenario automated end-to-end eval harness (`evals/run_evals.py`) + JSON/MD reports | Live LLM-as-judge multi-seed statistical grading across 50+ variants (kept fast & deterministic for CI) |

---

## Repository Structure
- `backend/` — Core FastAPI platform, SQLAlchemy models, RBAC, knowledge store, LLM adapters, ReAct orchestrator, follow-up engine.
- `sandbox_app/` — FinPulse Collections, Dialer Compliance & WhatsApp sandbox app + seeded SQLite data, logs, and unit tests.
- `frontend/` — Multi-panel Control-Plane SPA (Intake & Multi-Thread Chat, Tool Trace, PRD & Conflict Workbench, PR Diff Review, Ownership & Validation, Knowledge, Evals).
- `evals/` — Automated 8-scenario AI evaluation suite and saved reports.
- `tests/` — Platform security, RBAC, and rollback integration tests.
- `docs/` — Architecture ([ARCHITECTURE.md](docs/ARCHITECTURE.md)), Decision Log ([DECISION_LOG.md](docs/DECISION_LOG.md)), Known Limitations ([LIMITATIONS.md](docs/LIMITATIONS.md)), and Demo Script ([DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)).
