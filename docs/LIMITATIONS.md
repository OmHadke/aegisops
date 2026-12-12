# Known Limitations & Unresolved Problems

1. **In-Process Knowledge Retrieval (BM25/TF-IDF vs. Hybrid Vector Search):**
   - `backend/knowledge/store.py` uses token-weighted TF-IDF scoring rather than semantic embeddings. Paraphrased queries with zero lexical overlap (e.g., *"dialer freezes"* vs *"high RTP latency"*) may score lower unless tags overlap.

2. **Conflict Detection Coverage for Free-Text Nuance:**
   - Programmatic silent-overwrite protection in `upsert_prd` keys off `agreed_decisions` keys and explicit `detected_conflicts` passed by the model. Subtle semantic contradictions across unrelated prose paragraphs depend on the reasoning model flagging `detected_conflicts`.

3. **SQLite Concurrency Under Heavy Write Load:**
   - SQLite is ideal for single-node evaluation and Docker portability, but concurrent multi-worker FastAPI deployments (`--workers > 1`) should switch `DATABASE_URL` to PostgreSQL.

4. **Simulated External Integrations (GitHub / Jira / Slack):**
   - Pull requests, tickets, and stakeholder follow-up notifications are persisted locally in AegisOps tables rather than calling external GitHub/Jira/Slack APIs, keeping the evaluation self-contained without third-party tokens.

5. **Simulator Mode Scope:**
   - When no `GEMINI_API_KEY`, `OPENAI_API_KEY`, or `ANTHROPIC_API_KEY` is provided, `simulator` mode runs deterministic tool policies tuned for the core domain scenarios and a general clarifying fallback for unseen domains. True open-ended reasoning on arbitrary unseen problem statements requires configuring a live LLM API key in `.env`.

6. **Live Streaming UX:**
   - The UI currently awaits each agent turn response (`POST /api/cases` or `/messages`) synchronously rather than streaming intermediate ReAct steps over SSE/WebSockets; multi-step LLM turns can take 3–10 seconds before appearing.
