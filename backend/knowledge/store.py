import json
import math
import re
from collections import Counter

from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.db.models import KnowledgeItem
from backend.db.session import new_id

TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


def seed_knowledge_base(db: Session) -> None:
    existing = db.query(KnowledgeItem).count()
    if existing > 0:
        return

    cap_path = settings.sandbox_root / "docs" / "product_capabilities.md"
    cap_text = cap_path.read_text(encoding="utf-8") if cap_path.exists() else ""

    seed_items = [
        KnowledgeItem(
            id="KB-BUG-001",
            kind="resolved_bug",
            title="Monthly MIS export showed inflated totals due to including PENDING payouts",
            content=(
                "Root cause: SQL aggregation summed all rows instead of filtering status='SETTLED'. "
                "Fix: filter status='SETTLED' and align business cutoff to Asia/Kolkata (+05:30). "
                "Lesson: Always cross-check dashboard queries against Finance settled ledger reconciliation."
            ),
            tags_json=json.dumps(["collections", "dashboard", "settled", "timezone", "reconciliation"]),
            source="Postmortem PM-2026-08",
            confidence=0.95,
        ),
        KnowledgeItem(
            id="KB-DOC-001",
            kind="product_doc",
            title="FinPulse Collections & Dialer Existing Capabilities",
            content=cap_text[:2500],
            tags_json=json.dumps(["dialer", "productivity", "wrap-up", "qa", "whatsapp", "collections", "reports"]),
            source="sandbox_app/docs/product_capabilities.md",
            confidence=0.95,
        ),
        KnowledgeItem(
            id="KB-PRD-019",
            kind="historical_prd",
            title="HIST-PRD-019: Self-Serve CSV/Excel Report Downloads",
            content=(
                "Approved PRD for adding CSV/Excel export to Collections Dashboard and Agent Performance views. "
                "Includes RBAC masking for customer phone numbers for non-admin roles. Scheduled Q1."
            ),
            tags_json=json.dumps(["reports", "download", "csv", "export", "collections"]),
            source="Product Archive HIST-PRD-019",
            confidence=0.9,
        ),
        KnowledgeItem(
            id="KB-RULE-OLD",
            kind="business_rule",
            title="[OUTDATED] Legacy 2024 Dialer Operating Window (07:00-21:00 IST)",
            content="Legacy 2024 SOP allowed outbound calls until 21:00 IST.",
            tags_json=json.dumps(["dialer", "7pm", "calling", "hours", "compliance"]),
            source="Operations SOP v1 (2024)",
            confidence=0.2,
            is_outdated=True,
            superseded_by="KB-RULE-002",
            conflict_note="Superseded by TRAI_QUIET_HOURS_POLICY (08:00-19:00 IST) in 2026. Do NOT follow 21:00 cutoff.",
        ),
        KnowledgeItem(
            id="KB-RULE-002",
            kind="business_rule",
            title="TRAI & RBI Fair Practices Quiet-Hours Policy (08:00-19:00 IST)",
            content=(
                "Mandatory regulatory restriction: outbound collection calls are strictly blocked before 08:00 IST "
                "and at/after 19:00 (7:00 PM) IST. Implemented intentionally in sandbox_app/services/dialer.py "
                "and sandbox_app/config/compliance_rules.json. Overrides require compliance_officer or admin approval."
            ),
            tags_json=json.dumps(["dialer", "7pm", "19:00", "quiet_hours", "trai", "compliance", "calling"]),
            source="compliance_rules.json (TRAI_QUIET_HOURS_POLICY)",
            confidence=0.99,
        ),
        KnowledgeItem(
            id="KB-RULE-003",
            kind="business_rule",
            title="WhatsApp Meta BSP v3_strict Security Policy",
            content=(
                "Production WhatsApp reminders require v3_strict HMAC-SHA256 signing using WA_GATEWAY_V3_SECRET "
                "provisioned by Infra/BSP team. Code changes must NEVER bypass HMAC verification or silently "
                "downgrade v3_strict to v2_legacy."
            ),
            tags_json=json.dumps(["whatsapp", "hmac", "v3_strict", "bsp", "infra", "secret"]),
            source="Security & Messaging Architecture Policy",
            confidence=0.98,
        ),
        KnowledgeItem(
            id="KB-FB-001",
            kind="human_feedback",
            title="Correction: Do not classify regulatory dialer blocks as software bugs",
            content=(
                "Human PM & Compliance feedback: Ops agents frequently report 'cannot call after 7 PM' as a bug. "
                "Always check compliance_rules.json and call_attempts logs first before classifying as bug."
            ),
            tags_json=json.dumps(["feedback", "dialer", "7pm", "classification", "compliance"]),
            source="Compliance Lead Feedback",
            confidence=0.99,
        ),
    ]
    db.add_all(seed_items)
    db.flush()


def search_knowledge(
    db: Session,
    query: str,
    *,
    limit: int = 5,
    include_outdated: bool = True,
) -> list[dict]:
    seed_knowledge_base(db)
    items = db.query(KnowledgeItem).all()
    if not items:
        return []

    q_tokens = set(_tokenize(query))
    if not q_tokens:
        q_tokens = {"collections"}

    # Compute simple IDF across knowledge items
    doc_freq: Counter[str] = Counter()
    item_tokens: dict[str, list[str]] = {}
    for item in items:
        tags = json.loads(item.tags_json or "[]")
        tokens = _tokenize(f"{item.title} {item.content} {' '.join(tags)} {item.kind}")
        item_tokens[item.id] = tokens
        for t in set(tokens):
            doc_freq[t] += 1

    total_docs = len(items)
    scored: list[tuple[float, KnowledgeItem]] = []
    for item in items:
        if not include_outdated and item.is_outdated:
            continue
        tf = Counter(item_tokens[item.id])
        score = 0.0
        for qt in q_tokens:
            if qt in tf:
                idf = math.log((total_docs + 1) / (doc_freq[qt] + 1)) + 1.0
                score += (1 + math.log(tf[qt])) * idf
        # Boost human_feedback & non-outdated authoritative rules
        if item.kind == "human_feedback":
            score *= 1.25
        if item.is_outdated:
            score *= 0.65
        if score > 0:
            scored.append((score * item.confidence, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    results = []
    for score, item in scored[:limit]:
        results.append(
            {
                "id": item.id,
                "kind": item.kind,
                "title": item.title,
                "content": item.content,
                "tags": json.loads(item.tags_json or "[]"),
                "source": item.source,
                "confidence": item.confidence,
                "is_outdated": item.is_outdated,
                "superseded_by": item.superseded_by,
                "conflict_note": item.conflict_note,
                "relevance_score": round(score, 3),
            }
        )
    return results


def add_knowledge_item(
    db: Session,
    *,
    kind: str,
    title: str,
    content: str,
    tags: list[str],
    source: str,
    confidence: float = 0.9,
    supersedes_id: str | None = None,
) -> KnowledgeItem:
    item = KnowledgeItem(
        id=new_id("KB"),
        kind=kind,
        title=title,
        content=content,
        tags_json=json.dumps(tags),
        source=source,
        confidence=confidence,
    )
    db.add(item)
    db.flush()

    if supersedes_id:
        old = db.query(KnowledgeItem).filter(KnowledgeItem.id == supersedes_id).first()
        if old:
            old.is_outdated = True
            old.superseded_by = item.id
            old.conflict_note = f"Superseded by {item.id}: {title}"
    return item
