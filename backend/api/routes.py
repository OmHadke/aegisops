import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.agent.followups import run_followup_sweep, validate_case_delivery
from backend.agent.orchestrator import run_agent_turn
from backend.core.auth import authenticate, issue_token, verify_token
from backend.core.config import settings
from backend.core.rbac import RBACError, parse_role, require_permission
from backend.db.models import (
    ApprovalRequest,
    AuditLog,
    Case,
    ConversationThread,
    FollowUp,
    KnowledgeItem,
    Message,
    PRD,
    PRDVersion,
    PullRequest,
    RequirementConflict,
    Ticket,
)
from backend.db.session import get_db, new_id, record_audit
from backend.knowledge.store import add_knowledge_item, search_knowledge, seed_knowledge_base
from sandbox_app.db import DEFAULT_LOG_PATH, get_connection, seed_sandbox_data

router = APIRouter(prefix="/api")


def get_session():
    with get_db() as db:
        yield db


def _actor_from_headers(authorization: str | None = Header(default=None)) -> tuple[str, str]:
    """Identity comes from a signed bearer token; role is bound server-side."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    claims = verify_token(authorization.split(" ", 1)[1].strip())
    if not claims:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return claims["display"], claims["role"]


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/auth/login")
def login(req: LoginRequest):
    user = authenticate(req.username, req.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"token": issue_token(user), "name": user["display"], "role": user["role"]}


PRIVILEGED_VIEW_ROLES = {"product_manager", "engineer", "compliance_officer", "admin"}


def _check_case_access(db: Session, actor: str, role: str, case: Case) -> None:
    """ops_reporter may only touch cases they reported; other roles may see all."""
    if role in PRIVILEGED_VIEW_ROLES or case.reporter_name == actor:
        return
    record_audit(db, case_id=case.id, actor=actor, actor_role=role,
                 event_type="RBAC_DENIED", action="case:access_other_user", details={})
    db.commit()
    raise HTTPException(status_code=403, detail="You do not have access to this case")


def _check_perm(db: Session, actor: str, role: str, perm: str, case_id: str | None = None) -> None:
    try:
        require_permission(role, perm)
    except RBACError as exc:
        record_audit(
            db,
            case_id=case_id,
            actor=actor,
            actor_role=role,
            event_type="RBAC_DENIED",
            action=perm,
            details={"reason": str(exc)},
        )
        db.commit()
        raise HTTPException(status_code=403, detail=str(exc)) from exc


# --- Request Schemas ---

class CreateCaseRequest(BaseModel):
    title: str | None = None
    description: str = Field(..., min_length=3)
    reporter_name: str | None = None
    provider_override: str | None = None


class PostMessageRequest(BaseModel):
    content: str = Field(..., min_length=1)
    thread_id: str | None = None
    stakeholder_name: str | None = None
    stakeholder_role: str | None = None
    provider_override: str | None = None


class CreateThreadRequest(BaseModel):
    stakeholder_name: str
    stakeholder_role: str = "product_manager"
    topic: str = "Stakeholder Follow-up"


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    note: str = ""


class ResolveConflictRequest(BaseModel):
    chosen_decision: str
    resolution_note: str


class ValidateDeliveryRequest(BaseModel):
    passed: bool
    note: str


class FeedbackRequest(BaseModel):
    case_id: str | None = None
    title: str
    correction: str
    tags: list[str] = Field(default_factory=list)
    supersedes_id: str | None = None


# --- Endpoints ---

@router.get("/health")
def health(db: Session = Depends(get_session)):
    seed_knowledge_base(db)
    seed_sandbox_data(db_path=settings.sandbox_db_path, log_path=DEFAULT_LOG_PATH)
    return {
        "status": "ok",
        "provider": settings.active_provider(),
        "fast_model": {
            "gemini": settings.gemini_fast_model,
            "openai": settings.openai_fast_model,
            "anthropic": settings.anthropic_fast_model,
            "simulator": "simulator-v1",
        }[settings.active_provider()],
        "reasoning_model": {
            "gemini": settings.gemini_reasoning_model,
            "openai": settings.openai_reasoning_model,
            "anthropic": settings.anthropic_reasoning_model,
            "simulator": "simulator-v1",
        }[settings.active_provider()],
        "cases_count": db.query(Case).count(),
        "knowledge_count": db.query(KnowledgeItem).count(),
    }


@router.get("/cases")
def list_cases(
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "case:view")
    q = db.query(Case)
    if role not in PRIVILEGED_VIEW_ROLES:
        q = q.filter(Case.reporter_name == actor)
    cases = q.order_by(Case.updated_at.desc()).all()
    out = []
    for c in cases:
        pending_aprs = (
            db.query(ApprovalRequest)
            .filter(ApprovalRequest.case_id == c.id, ApprovalRequest.status == "PENDING")
            .count()
        )
        open_conflicts = (
            db.query(RequirementConflict)
            .filter(RequirementConflict.case_id == c.id, RequirementConflict.status == "OPEN")
            .count()
        )
        out.append(
            {
                "id": c.id,
                "title": c.title,
                "description": c.description,
                "reporter_name": c.reporter_name,
                "reporter_role": c.reporter_role,
                "status": c.status,
                "classification": c.classification,
                "classification_confidence": c.classification_confidence,
                "pending_approvals": pending_aprs,
                "open_conflicts": open_conflicts,
                "created_at": c.created_at.isoformat() if c.created_at else None,
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            }
        )
    return {"cases": out}


@router.post("/cases")
def create_case(
    req: CreateCaseRequest,
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "case:create")
    reporter = actor  # never trust a client-supplied reporter
    title = req.title or (req.description[:72] + ("..." if len(req.description) > 72 else ""))

    case = Case(
        id=new_id("CASE"),
        title=title,
        description=req.description,
        reporter_name=reporter,
        reporter_role=role,
        status="OPEN",
    )
    db.add(case)
    thread = ConversationThread(
        id=new_id("THR"),
        case_id=case.id,
        stakeholder_name=reporter,
        stakeholder_role=role,
        topic="Primary Intake",
    )
    db.add(thread)
    db.flush()

    turn = run_agent_turn(
        db,
        case=case,
        thread_id=thread.id,
        user_message=req.description,
        stakeholder_name=reporter,
        stakeholder_role=role,
        provider_override=req.provider_override,
    )
    return {"case_id": case.id, "thread_id": thread.id, "turn": turn}


@router.get("/cases/{case_id}")
def get_case_detail(
    case_id: str,
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "case:view", case_id=case_id)
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    _check_case_access(db, actor, role, case)

    threads = (
        db.query(ConversationThread)
        .filter(ConversationThread.case_id == case_id)
        .order_by(ConversationThread.created_at.asc())
        .all()
    )
    messages = (
        db.query(Message)
        .filter(Message.case_id == case_id)
        .order_by(Message.created_at.asc())
        .all()
    )
    prd = db.query(PRD).filter(PRD.case_id == case_id).first()
    prd_versions = (
        db.query(PRDVersion)
        .filter(PRDVersion.case_id == case_id)
        .order_by(PRDVersion.version.desc())
        .all()
    )
    conflicts = (
        db.query(RequirementConflict)
        .filter(RequirementConflict.case_id == case_id)
        .order_by(RequirementConflict.created_at.desc())
        .all()
    )
    tickets = db.query(Ticket).filter(Ticket.case_id == case_id).all()
    followups = db.query(FollowUp).filter(FollowUp.case_id == case_id).all()
    prs = db.query(PullRequest).filter(PullRequest.case_id == case_id).order_by(PullRequest.created_at.desc()).all()
    approvals = (
        db.query(ApprovalRequest)
        .filter(ApprovalRequest.case_id == case_id)
        .order_by(ApprovalRequest.created_at.desc())
        .all()
    )
    audits = (
        db.query(AuditLog)
        .filter(AuditLog.case_id == case_id)
        .order_by(AuditLog.created_at.desc())
        .limit(60)
        .all()
    )

    return {
        "case": {
            "id": case.id,
            "title": case.title,
            "description": case.description,
            "reporter_name": case.reporter_name,
            "reporter_role": case.reporter_role,
            "status": case.status,
            "classification": case.classification,
            "classification_confidence": case.classification_confidence,
            "classification_rationale": case.classification_rationale,
            "classification_history": json.loads(case.classification_history_json or "[]"),
            "duplicate_of_case_id": case.duplicate_of_case_id,
            "working_memory": json.loads(case.working_memory_json or "{}"),
            "created_at": case.created_at.isoformat() if case.created_at else None,
        },
        "threads": [
            {
                "id": t.id,
                "stakeholder_name": t.stakeholder_name,
                "stakeholder_role": t.stakeholder_role,
                "topic": t.topic,
            }
            for t in threads
        ],
        "messages": [
            {
                "id": m.id,
                "thread_id": m.thread_id,
                "sender_type": m.sender_type,
                "sender_name": m.sender_name,
                "sender_role": m.sender_role,
                "content": m.content,
                "metadata": json.loads(m.metadata_json or "{}"),
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in messages
        ],
        "prd": (
            {
                "id": prd.id,
                "current_version": prd.current_version,
                "status": prd.status,
                "content": json.loads(prd.content_json or "{}"),
                "agreed_decisions": json.loads(prd.agreed_decisions_json or "[]"),
                "versions": [
                    {
                        "version": v.version,
                        "change_summary": v.change_summary,
                        "author": v.author,
                        "content": json.loads(v.content_json or "{}"),
                        "created_at": v.created_at.isoformat() if v.created_at else None,
                    }
                    for v in prd_versions
                ],
            }
            if prd
            else None
        ),
        "conflicts": [
            {
                "id": c.id,
                "field_name": c.field_name,
                "stakeholder_a": c.stakeholder_a,
                "claim_a": c.claim_a,
                "stakeholder_b": c.stakeholder_b,
                "claim_b": c.claim_b,
                "status": c.status,
                "resolution_note": c.resolution_note,
                "resolved_by": c.resolved_by,
            }
            for c in conflicts
        ],
        "tickets": [
            {
                "id": t.id,
                "ticket_type": t.ticket_type,
                "title": t.title,
                "description": t.description,
                "status": t.status,
                "assignee_team": t.assignee_team,
                "blockers": json.loads(t.blockers_json or "[]"),
                "dependencies": json.loads(t.dependencies_json or "[]"),
                "acceptance_criteria": json.loads(t.acceptance_criteria_json or "[]"),
                "reopen_count": t.reopen_count,
            }
            for t in tickets
        ],
        "followups": [
            {
                "id": f.id,
                "ticket_id": f.ticket_id,
                "target_stakeholder": f.target_stakeholder,
                "target_role": f.target_role,
                "reason": f.reason,
                "status": f.status,
                "due_at": f.due_at.isoformat() if f.due_at else None,
            }
            for f in followups
        ],
        "pull_requests": [
            {
                "id": p.id,
                "branch_name": p.branch_name,
                "title": p.title,
                "root_cause": p.root_cause,
                "files_changed": json.loads(p.files_changed_json or "[]"),
                "diff_text": p.diff_text,
                "test_status": p.test_status,
                "test_output": p.test_output,
                "status": p.status,
                "reviewed_by": p.reviewed_by,
            }
            for p in prs
        ],
        "approvals": [
            {
                "id": a.id,
                "action_type": a.action_type,
                "target_id": a.target_id,
                "required_roles": json.loads(a.required_roles_json or "[]"),
                "summary": a.summary,
                "status": a.status,
                "decided_by": a.decided_by,
                "decision_note": a.decision_note,
            }
            for a in approvals
        ],
        "audit_logs": [
            {
                "id": l.id,
                "actor": l.actor,
                "actor_role": l.actor_role,
                "event_type": l.event_type,
                "action": l.action,
                "details": json.loads(l.details_json or "{}"),
                "model_used": l.model_used,
                "tokens_in": l.tokens_in,
                "tokens_out": l.tokens_out,
                "cost_usd": l.cost_usd,
                "latency_ms": l.latency_ms,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in audits
        ],
    }


@router.post("/cases/{case_id}/threads")
def create_thread(
    case_id: str,
    req: CreateThreadRequest,
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "case:message", case_id=case_id)
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    _check_case_access(db, actor, role, case)
    thr = ConversationThread(
        id=new_id("THR"),
        case_id=case_id,
        stakeholder_name=req.stakeholder_name,
        stakeholder_role=req.stakeholder_role,
        topic=req.topic,
    )
    db.add(thr)
    db.flush()
    return {"thread_id": thr.id, "stakeholder_name": thr.stakeholder_name, "stakeholder_role": thr.stakeholder_role}


@router.post("/cases/{case_id}/messages")
def post_message(
    case_id: str,
    req: PostMessageRequest,
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "case:message", case_id=case_id)
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    _check_case_access(db, actor, role, case)

    stakeholder_name = req.stakeholder_name or actor
    stakeholder_role = req.stakeholder_role or role

    thread_id = req.thread_id
    if not thread_id:
        thr = (
            db.query(ConversationThread)
            .filter(
                ConversationThread.case_id == case_id,
                ConversationThread.stakeholder_name == stakeholder_name,
            )
            .first()
        )
        if not thr:
            thr = ConversationThread(
                id=new_id("THR"),
                case_id=case_id,
                stakeholder_name=stakeholder_name,
                stakeholder_role=stakeholder_role,
                topic=f"Stakeholder Thread ({stakeholder_name})",
            )
            db.add(thr)
            db.flush()
        thread_id = thr.id

    turn = run_agent_turn(
        db,
        case=case,
        thread_id=thread_id,
        user_message=req.content,
        stakeholder_name=stakeholder_name,
        stakeholder_role=stakeholder_role,
        provider_override=req.provider_override,
    )
    return {"case_id": case_id, "thread_id": thread_id, "turn": turn}


@router.post("/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: str,
    req: ApprovalDecisionRequest,
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    apr = db.query(ApprovalRequest).filter(ApprovalRequest.id == approval_id).first()
    if not apr:
        raise HTTPException(status_code=404, detail="Approval request not found")

    required_roles = json.loads(apr.required_roles_json or "[]")
    if role != "admin" and role not in required_roles:
        record_audit(
            db,
            case_id=apr.case_id,
            actor=actor,
            actor_role=role,
            event_type="RBAC_DENIED",
            action=f"decide_approval:{apr.action_type}",
            details={"required_roles": required_roles, "approval_id": approval_id},
        )
        db.commit()
        raise HTTPException(
            status_code=403,
            detail=f"Role '{role}' cannot approve {apr.action_type}; requires one of {required_roles}.",
        )

    apr.status = req.decision
    apr.decided_by = f"{actor} ({role})"
    apr.decision_note = req.note
    apr.decided_at = datetime.now(timezone.utc)

    case = db.query(Case).filter(Case.id == apr.case_id).first()
    if apr.action_type == "MERGE_PR":
        pr = db.query(PullRequest).filter(PullRequest.id == apr.target_id).first()
        if pr:
            pr.status = "APPROVED_MERGED" if req.decision == "APPROVED" else "REJECTED"
            pr.reviewed_by = f"{actor} ({role})"
            if req.decision == "APPROVED" and case:
                case.status = "RESOLVED"
                for t in db.query(Ticket).filter(Ticket.case_id == case.id).all():
                    t.status = "DELIVERED"
    elif apr.action_type == "APPROVE_PRD":
        prd = db.query(PRD).filter(PRD.id == apr.target_id).first()
        if prd:
            prd.status = "APPROVED" if req.decision == "APPROVED" else "DRAFT"
            if req.decision == "APPROVED" and case:
                case.status = "RESOLVED"
                for t in db.query(Ticket).filter(Ticket.case_id == case.id).all():
                    t.status = "IN_PROGRESS"

    record_audit(
        db,
        case_id=apr.case_id,
        actor=actor,
        actor_role=role,
        event_type="HITL_DECISION",
        action=apr.action_type,
        details={"approval_id": apr.id, "decision": req.decision, "note": req.note},
    )
    return {"approval_id": apr.id, "status": apr.status, "case_status": case.status if case else None}


@router.post("/conflicts/{conflict_id}/resolve")
def resolve_conflict(
    conflict_id: str,
    req: ResolveConflictRequest,
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "conflict:resolve")
    cnf = db.query(RequirementConflict).filter(RequirementConflict.id == conflict_id).first()
    if not cnf:
        raise HTTPException(status_code=404, detail="Conflict not found")

    cnf.status = "RESOLVED"
    cnf.resolution_note = f"Chosen: {req.chosen_decision}. Rationale: {req.resolution_note}"
    cnf.resolved_by = f"{actor} ({role})"
    cnf.resolved_at = datetime.now(timezone.utc)

    prd = db.query(PRD).filter(PRD.id == cnf.prd_id).first()
    if prd:
        agreed = json.loads(prd.agreed_decisions_json or "[]")
        updated = False
        for d in agreed:
            if d.get("key") == cnf.field_name:
                d["value"] = req.chosen_decision
                d["stakeholder"] = f"Resolved by {actor} ({role})"
                updated = True
        if not updated:
            agreed.append({"key": cnf.field_name, "value": req.chosen_decision, "stakeholder": actor, "locked": True})
        prd.agreed_decisions_json = json.dumps(agreed)

        remaining = (
            db.query(RequirementConflict)
            .filter(RequirementConflict.case_id == cnf.case_id, RequirementConflict.status == "OPEN")
            .count()
        )
        if remaining == 0:
            prd.status = "PENDING_APPROVAL"
            case = db.query(Case).filter(Case.id == cnf.case_id).first()
            if case:
                case.status = "AWAITING_APPROVAL"

        prd.current_version += 1
        db.add(
            PRDVersion(
                id=new_id("PRDV"),
                prd_id=prd.id,
                case_id=cnf.case_id,
                version=prd.current_version,
                content_json=prd.content_json,
                change_summary=f"Conflict {cnf.id} resolved by {actor}: {req.chosen_decision}",
                author=actor,
            )
        )

    for apr in (
        db.query(ApprovalRequest)
        .filter(ApprovalRequest.target_id == conflict_id, ApprovalRequest.status == "PENDING")
        .all()
    ):
        apr.status = "APPROVED"
        apr.decided_by = f"{actor} ({role})"
        apr.decision_note = req.resolution_note
        apr.decided_at = datetime.now(timezone.utc)

    record_audit(
        db,
        case_id=cnf.case_id,
        actor=actor,
        actor_role=role,
        event_type="CONFLICT_RESOLVED",
        action="resolve_conflict",
        details={"conflict_id": cnf.id, "chosen_decision": req.chosen_decision},
    )
    return {"conflict_id": cnf.id, "status": cnf.status}


@router.post("/cases/{case_id}/validate")
def validate_delivery(
    case_id: str,
    req: ValidateDeliveryRequest,
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "case:validate_delivery", case_id=case_id)
    case = db.query(Case).filter(Case.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    _check_case_access(db, actor, role, case)
    return validate_case_delivery(
        db, case=case, validator_name=actor, validator_role=role, passed=req.passed, note=req.note
    )


@router.post("/followups/sweep")
def trigger_followups(
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "followup:trigger")
    return run_followup_sweep(db, actor=actor)


@router.get("/knowledge")
def list_or_search_knowledge(
    q: str = "",
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "knowledge:view")
    seed_knowledge_base(db)
    if q.strip():
        return {"items": search_knowledge(db, q, limit=15, include_outdated=True)}
    items = db.query(KnowledgeItem).order_by(KnowledgeItem.created_at.desc()).all()
    return {
        "items": [
            {
                "id": i.id,
                "kind": i.kind,
                "title": i.title,
                "content": i.content,
                "tags": json.loads(i.tags_json or "[]"),
                "source": i.source,
                "confidence": i.confidence,
                "is_outdated": i.is_outdated,
                "superseded_by": i.superseded_by,
                "conflict_note": i.conflict_note,
            }
            for i in items
        ]
    }


@router.post("/knowledge/feedback")
def submit_feedback(
    req: FeedbackRequest,
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    _check_perm(db, actor, role, "knowledge:feedback", case_id=req.case_id)
    item = add_knowledge_item(
        db,
        kind="human_feedback",
        title=req.title,
        content=req.correction,
        tags=req.tags or ["feedback"],
        source=f"Human Feedback ({actor}, {role})",
        confidence=0.99,
        supersedes_id=req.supersedes_id,
    )
    record_audit(
        db,
        case_id=req.case_id,
        actor=actor,
        actor_role=role,
        event_type="HUMAN_FEEDBACK",
        action="record_feedback",
        details={"knowledge_id": item.id, "title": req.title},
    )
    return {"knowledge_id": item.id, "title": item.title}


@router.get("/metrics")
def get_metrics(
    db: Session = Depends(get_session),
    actor_info: tuple[str, str] = Depends(_actor_from_headers),
):
    actor, role = actor_info
    if role not in PRIVILEGED_VIEW_ROLES:
        raise HTTPException(status_code=403, detail="Platform metrics are restricted.")
    total_tokens_in = db.query(func.coalesce(func.sum(AuditLog.tokens_in), 0)).scalar() or 0
    total_tokens_out = db.query(func.coalesce(func.sum(AuditLog.tokens_out), 0)).scalar() or 0
    total_cost = db.query(func.coalesce(func.sum(AuditLog.cost_usd), 0.0)).scalar() or 0.0
    avg_latency = db.query(func.coalesce(func.avg(AuditLog.latency_ms), 0.0)).filter(AuditLog.event_type == "AGENT_TURN").scalar() or 0.0
    rbac_denials = db.query(AuditLog).filter(AuditLog.event_type == "RBAC_DENIED").count()
    rollbacks = db.query(AuditLog).filter(AuditLog.event_type == "PATCH_TEST_FAILURE_ROLLBACK").count()

    recent_audits = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(30).all()
    return {
        "cases_total": db.query(Case).count(),
        "pending_approvals": db.query(ApprovalRequest).filter(ApprovalRequest.status == "PENDING").count(),
        "open_conflicts": db.query(RequirementConflict).filter(RequirementConflict.status == "OPEN").count(),
        "total_tokens_in": int(total_tokens_in),
        "total_tokens_out": int(total_tokens_out),
        "total_cost_usd": round(float(total_cost), 6),
        "avg_turn_latency_ms": round(float(avg_latency), 1),
        "rbac_denials": rbac_denials,
        "patch_rollbacks": rollbacks,
        "recent_audit_logs": [
            {
                "id": a.id,
                "case_id": a.case_id,
                "actor": a.actor,
                "actor_role": a.actor_role,
                "event_type": a.event_type,
                "action": a.action,
                "latency_ms": a.latency_ms,
                "cost_usd": a.cost_usd,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in recent_audits
        ],
    }


@router.get("/sandbox/overview")
def sandbox_overview(actor_info: tuple[str, str] = Depends(_actor_from_headers)):
    _, role = actor_info
    if role not in ("engineer", "admin", "compliance_officer"):
        raise HTTPException(status_code=403, detail="Sandbox data is restricted to engineering/compliance roles.")
    seed_sandbox_data(db_path=settings.sandbox_db_path, log_path=DEFAULT_LOG_PATH)
    conn = get_connection(settings.sandbox_db_path)
    try:
        payments = [dict(r) for r in conn.execute("SELECT * FROM payments").fetchall()]
        calls = [dict(r) for r in conn.execute("SELECT * FROM call_attempts").fetchall()]
        wa = [dict(r) for r in conn.execute("SELECT * FROM whatsapp_messages").fetchall()]
        metrics = [dict(r) for r in conn.execute("SELECT * FROM agent_metrics").fetchall()]
    finally:
        conn.close()
    logs = []
    if DEFAULT_LOG_PATH.exists():
        for line in DEFAULT_LOG_PATH.read_text(encoding="utf-8").splitlines():
            if line.strip():
                logs.append(json.loads(line))
    return {
        "payments": payments,
        "call_attempts": calls,
        "whatsapp_messages": wa,
        "agent_metrics": metrics,
        "logs": logs,
    }


@router.post("/sandbox/reset")
def reset_sandbox(actor_info: tuple[str, str] = Depends(_actor_from_headers)):
    actor, role = actor_info
    if role not in ("engineer", "admin"):
        raise HTTPException(status_code=403, detail="Only engineer or admin can reset sandbox data.")
    seed_sandbox_data(db_path=settings.sandbox_db_path, log_path=DEFAULT_LOG_PATH, reset=True)
    return {"status": "reset_complete"}


@router.get("/evals/latest")
def get_latest_eval_report(actor_info: tuple[str, str] = Depends(_actor_from_headers)):
    report_path = settings.root_dir / "evals" / "results" / "latest_report.json"
    if not report_path.exists():
        return {"status": "not_run_yet", "report": None}
    return {"status": "ok", "report": json.loads(report_path.read_text(encoding="utf-8"))}


@router.post("/evals/run")
def run_eval_suite(actor_info: tuple[str, str] = Depends(_actor_from_headers)):
    _, role = actor_info
    if role not in ("engineer", "admin", "product_manager"):
        raise HTTPException(status_code=403, detail="Insufficient role to trigger eval suite.")
    proc = subprocess.run(
        [sys.executable, "-m", "evals.run_evals"],
        cwd=str(settings.root_dir),
        capture_output=True,
        text=True,
        timeout=90,
    )
    report_path = settings.root_dir / "evals" / "results" / "latest_report.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else None
    return {
        "passed": proc.returncode == 0,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "report": report,
    }
