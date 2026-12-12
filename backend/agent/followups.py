import json
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from backend.db.models import ApprovalRequest, Case, ConversationThread, FollowUp, Message, Ticket
from backend.db.session import new_id, record_audit


def run_followup_sweep(db: Session, *, actor: str = "aegis_followup_engine") -> dict:
    """
    Checks pending follow-ups, blocked tickets, and stale HITL approvals.
    Posts status/reminder messages into the case conversation and records audit entries.
    """
    sent_followups: list[str] = []
    reminders_posted: list[str] = []

    pending_fups = db.query(FollowUp).filter(FollowUp.status == "PENDING").all()
    for fu in pending_fups:
        thread = (
            db.query(ConversationThread)
            .filter(ConversationThread.case_id == fu.case_id)
            .order_by(ConversationThread.created_at.asc())
            .first()
        )
        if thread:
            msg = Message(
                id=new_id("MSG"),
                thread_id=thread.id,
                case_id=fu.case_id,
                sender_type="system",
                sender_name="AegisOps Ownership Bot",
                sender_role="agent",
                content=(
                    f"[Follow-Up Reminder for {fu.target_stakeholder} ({fu.target_role})]: "
                    f"{fu.reason}"
                ),
            )
            db.add(msg)
        fu.status = "SENT"
        sent_followups.append(fu.id)
        record_audit(
            db,
            case_id=fu.case_id,
            actor=actor,
            actor_role="agent",
            event_type="FOLLOWUP_SENT",
            action="send_followup",
            details={"followup_id": fu.id, "target": fu.target_stakeholder, "reason": fu.reason},
        )

    pending_aprs = db.query(ApprovalRequest).filter(ApprovalRequest.status == "PENDING").all()
    for apr in pending_aprs:
        reminders_posted.append(apr.id)

    blocked_tickets = db.query(Ticket).filter(Ticket.status == "BLOCKED").all()
    db.flush()
    return {
        "followups_dispatched": len(sent_followups),
        "followup_ids": sent_followups,
        "pending_approvals_count": len(reminders_posted),
        "blocked_tickets_count": len(blocked_tickets),
    }


def validate_case_delivery(
    db: Session,
    *,
    case: Case,
    validator_name: str,
    validator_role: str,
    passed: bool,
    note: str,
) -> dict:
    """
    Validates whether the delivered solution actually resolved the original problem.
    If validation fails, reopens the case and associated tickets.
    """
    tickets = db.query(Ticket).filter(Ticket.case_id == case.id).all()
    thread = (
        db.query(ConversationThread)
        .filter(ConversationThread.case_id == case.id)
        .order_by(ConversationThread.created_at.asc())
        .first()
    )

    if passed:
        case.status = "VALIDATED"
        for t in tickets:
            t.status = "VALIDATED"
        summary = f"Delivery validated by {validator_name} ({validator_role}): {note}"
    else:
        case.status = "REOPENED"
        for t in tickets:
            t.status = "REOPENED"
            t.reopen_count += 1
            blockers = json.loads(t.blockers_json or "[]")
            blockers.append(f"Reopened: {note}")
            t.blockers_json = json.dumps(blockers)
        db.add(
            FollowUp(
                id=new_id("FUP"),
                case_id=case.id,
                ticket_id=tickets[0].id if tickets else None,
                target_stakeholder="Engineering On-Call",
                target_role="engineer",
                reason=f"Reopened after failed validation: {note}",
                status="PENDING",
                due_at=datetime.now(timezone.utc),
            )
        )
        summary = f"Resolution validation FAILED ({validator_name}); case and tickets REOPENED: {note}"

    if thread:
        db.add(
            Message(
                id=new_id("MSG"),
                thread_id=thread.id,
                case_id=case.id,
                sender_type="system",
                sender_name="AegisOps Validation Gate",
                sender_role="agent",
                content=summary,
            )
        )

    record_audit(
        db,
        case_id=case.id,
        actor=validator_name,
        actor_role=validator_role,
        event_type="DELIVERY_VALIDATION",
        action="validate_delivery" if passed else "reopen_case",
        details={"passed": passed, "note": note, "new_case_status": case.status},
    )
    db.flush()
    return {"case_id": case.id, "status": case.status, "passed": passed, "summary": summary}
