"""Live contract tracking: append-only lifecycle events and derived timelines.

Every workflow operation that changes a contract records one tracking event
*after* the database operation it describes has succeeded. The tracker never
guesses: a stage is only marked complete when the matching event exists (or, for
approval stages, when the Approval row itself is decided).

The timeline is derived from persisted events plus the real Approval rows, so
progress percentages come from actual workflow steps rather than estimates.
"""
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session
from sqlalchemy import select, or_

from app.models.models import (
    Approval,
    ApprovalDecision,
    Contract,
    ContractTrackingEvent,
    Notification,
    User,
)

# Canonical tracker stages. Keys are stable; labels are what the UI renders.
STAGE_LABELS: Dict[str, str] = {
    "uploaded": "Contract Uploaded",
    "document_processing": "Document Processing",
    "analysis_started": "AI Analysis Started",
    "analysis_completed": "AI Analysis Completed",
    "duplicate_verified": "Duplicate Verification",
    "legal_review_pending": "Legal Review Pending",
    "legal_review_started": "Legal Review Started",
    "legal_approved": "Legal Approved",
    "manager_review_pending": "Manager Approval Pending",
    "manager_review_started": "Manager Review Started",
    "manager_approved": "Manager Approved",
    "finance_review_pending": "Finance Approval Pending",
    "finance_review_started": "Finance Review Started",
    "finance_approved": "Finance Approved",
    "compliance_review_pending": "Compliance Approval Pending",
    "compliance_review_started": "Compliance Review Started",
    "compliance_approved": "Compliance Approved",
    "final_approval": "Final Approval",
    "contract_executed": "Contract Execution",
    "active_contract": "Active Contract",
    "renewal_pending": "Renewal Pending",
    "renewed": "Renewed",
    "expired": "Expired",
    "terminated": "Terminated",
    "rejected": "Rejected",
    "changes_requested": "Changes Requested",
    "resubmitted": "Resubmitted",
    "cancelled": "Cancelled",
    "analysis_failed": "Analysis Failed",
    "approval_failed": "Approval Failed",
    "archived": "Archived",
}

# Which contract columns an event advances. Only these known event types touch
# lifecycle state; anything else is a pure history entry.
_EVENT_STATE: Dict[str, Dict[str, Optional[str]]] = {
    "contract_created": {"lifecycle_status": "uploaded"},
    "contract_uploaded": {"lifecycle_status": "uploaded"},
    "contract_assigned": {},
    "document_processing_started": {"lifecycle_status": "processing"},
    "document_processed": {"lifecycle_status": "processing"},
    "analysis_started": {"lifecycle_status": "processing", "analysis_status": "processing"},
    "analysis_completed": {"lifecycle_status": "analysis_complete", "analysis_status": "completed"},
    "analysis_failed": {"analysis_status": "failed"},
    "duplicate_verification_completed": {"lifecycle_status": "verified"},
    "approval_submitted": {"lifecycle_status": "in_approval", "approval_status": "pending"},
    "legal_review_pending": {"approval_status": "pending", "current_approval_level": "0"},
    "manager_review_pending": {"approval_status": "pending", "current_approval_level": "1"},
    "finance_review_pending": {"approval_status": "pending", "current_approval_level": "2"},
    "compliance_review_pending": {"approval_status": "pending", "current_approval_level": "3"},
    "legal_approved": {"approval_status": "in_progress"},
    "manager_approved": {"approval_status": "in_progress"},
    "finance_approved": {"approval_status": "in_progress"},
    "compliance_approved": {"approval_status": "in_progress"},
    "final_approval": {"lifecycle_status": "approved", "approval_status": "approved"},
    "approval_rejected": {"lifecycle_status": "rejected", "approval_status": "rejected"},
    "changes_requested": {"approval_status": "changes_requested", "lifecycle_status": "changes_requested"},
    "resubmitted": {"approval_status": "pending", "lifecycle_status": "in_approval"},
    "approval_failed": {"approval_status": "failed"},
    "contract_executed": {"lifecycle_status": "executed"},
    "contract_active": {"lifecycle_status": "active"},
    "renewal_pending": {"lifecycle_status": "renewal_pending"},
    "contract_renewed": {"lifecycle_status": "renewed"},
    "contract_expired": {"lifecycle_status": "expired"},
    "contract_terminated": {"lifecycle_status": "terminated"},
    "contract_archived": {"lifecycle_status": "archived"},
    "contract_deleted": {"lifecycle_status": "deleted"},
    "version_uploaded": {},
    "version_restored": {},
}

# Event type -> timeline stage it satisfies.
_EVENT_STAGE: Dict[str, str] = {
    "contract_created": "uploaded",
    "contract_uploaded": "uploaded",
    "document_processing_started": "document_processing",
    "document_processed": "document_processing",
    "analysis_started": "analysis_started",
    "analysis_completed": "analysis_completed",
    "analysis_failed": "analysis_failed",
    "duplicate_verification_completed": "duplicate_verified",
    "approval_submitted": "legal_review_pending",
    "legal_review_pending": "legal_review_pending",
    "legal_review_started": "legal_review_started",
    "legal_approved": "legal_approved",
    "manager_review_pending": "manager_review_pending",
    "manager_review_started": "manager_review_started",
    "manager_approved": "manager_approved",
    "finance_review_pending": "finance_review_pending",
    "finance_review_started": "finance_review_started",
    "finance_approved": "finance_approved",
    "compliance_review_pending": "compliance_review_pending",
    "compliance_review_started": "compliance_review_started",
    "compliance_approved": "compliance_approved",
    "final_approval": "final_approval",
    "approval_rejected": "rejected",
    "changes_requested": "changes_requested",
    "resubmitted": "resubmitted",
    "approval_failed": "approval_failed",
    "contract_executed": "contract_executed",
    "contract_active": "active_contract",
    "renewal_pending": "renewal_pending",
    "contract_renewed": "renewed",
    "contract_expired": "expired",
    "contract_terminated": "terminated",
    "contract_archived": "archived",
    "contract_cancelled": "cancelled",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def resolve_recipient_id(contract: Contract) -> Optional[str]:
    return getattr(contract, "assigned_user_id", None) or getattr(contract, "owner_id", None)


def notify(
    db: Session,
    *,
    user_id: Optional[str],
    contract: Optional[Contract],
    notification_type: str,
    title: str,
    description: str,
    level: str = "info",
    link: Optional[str] = None,
) -> Optional[Notification]:
    """Queue an in-app notification for a real lifecycle event."""
    if not user_id:
        return None
    link = link or (f"/tracking/{contract.id}" if contract is not None else None)
    row = Notification(
        user_id=user_id,
        contract_id=getattr(contract, "id", None),
        notification_type=notification_type,
        title=title,
        description=description,
        body=description,
        level=level,
        link=link,
    )
    db.add(row)
    # Pushed to this user's socket only after the caller's transaction commits.
    try:
        from app.services.realtime_bus import queue_event

        queue_event(
            db,
            user_id,
            {
                "event": "notification_created",
                "notification_type": notification_type,
                "title": title,
                "description": description,
                "level": level,
                "contract_id": str(getattr(contract, "id", "")) if contract is not None else None,
            },
        )
    except Exception:
        pass
    return row


def record_event(
    db: Session,
    contract: Contract,
    event_type: str,
    *,
    stage: Optional[str] = None,
    description: Optional[str] = None,
    actor: Optional[User] = None,
    department: Optional[str] = None,
    comments: Optional[str] = None,
    previous_status: Optional[str] = None,
    new_status: Optional[str] = None,
    notify_user_id: Optional[str] = None,
    notification_title: Optional[str] = None,
    notification_level: str = "info",
    notify_assignee: bool = False,
) -> ContractTrackingEvent:
    """Append one lifecycle event and advance the contract's tracking columns.

    The caller is responsible for committing; events are written in the same
    transaction as the operation they describe, so they can never claim a step
    that later rolled back.
    """
    stage_key = stage or _EVENT_STAGE.get(event_type)
    event = ContractTrackingEvent(
        contract_id=contract.id,
        assigned_user_id=resolve_recipient_id(contract),
        event_type=event_type,
        stage=stage_key,
        previous_status=previous_status or getattr(contract, "status", None),
        new_status=new_status or getattr(contract, "status", None),
        event_description=description,
        performed_by=getattr(actor, "id", None),
        performed_by_name=getattr(actor, "full_name", None),
        performed_by_role=getattr(actor, "role", None),
        department=department or getattr(actor, "department", None) or getattr(contract, "department", None),
        comments=comments,
    )
    db.add(event)

    changes = _EVENT_STATE.get(event_type, {})
    for column, value in changes.items():
        if value is None:
            continue
        if column == "current_approval_level":
            try:
                contract.current_approval_level = int(value)
            except (TypeError, ValueError):
                continue
        else:
            setattr(contract, column, value)

    # The contract's owner is told about every lifecycle change on commit, so
    # their dashboard and tracker refresh without polling.
    try:
        from app.services.realtime_bus import queue_event

        queue_event(
            db,
            resolve_recipient_id(contract),
            {
                "event": "contract_updated",
                "contract_id": str(contract.id),
                "event_type": event_type,
                "stage": stage_key,
                "status": getattr(contract, "status", None),
            },
        )
    except Exception:
        pass

    if notify_user_id or notify_assignee:
        recipient = notify_user_id or resolve_recipient_id(contract)
        notify(
            db,
            user_id=recipient,
            contract=contract,
            notification_type=event_type,
            title=notification_title or (STAGE_LABELS.get(stage_key or "", "Contract update")),
            description=description or (STAGE_LABELS.get(stage_key or "", "Contract update")),
            level=notification_level,
        )

    db.flush()
    return event


def serialize_event(event: ContractTrackingEvent) -> dict:
    return {
        "id": str(event.id),
        "contract_id": str(event.contract_id),
        "event_type": event.event_type,
        "stage": event.stage,
        "previous_status": event.previous_status,
        "new_status": event.new_status,
        "event_description": event.event_description,
        "performed_by": str(event.performed_by) if event.performed_by else None,
        "performed_by_name": event.performed_by_name,
        "performed_by_role": event.performed_by_role,
        "department": event.department,
        "comments": event.comments,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


# ---------------------------------------------------------------------------
# Timeline derivation
# ---------------------------------------------------------------------------

_ROLE_LABELS = {
    "legal": "Legal",
    "manager": "Manager",
    "finance": "Finance",
    "compliance_security": "Compliance",
}

# Fallback approval chain shown as *upcoming* when no workflow rows exist yet.
_DEFAULT_CHAIN = [
    {"role": "legal", "step_name": "Legal Review"},
    {"role": "manager", "step_name": "Manager Review"},
    {"role": "finance", "step_name": "Finance Review"},
    {"role": "compliance_security", "step_name": "Security & Compliance Review"},
]


def _approval_status(decision: str) -> str:
    if decision in (ApprovalDecision.APPROVED.value, ApprovalDecision.SKIPPED.value):
        return "completed"
    if decision == ApprovalDecision.REJECTED.value:
        return "rejected"
    if decision == ApprovalDecision.CHANGES_REQUESTED.value:
        return "changes_requested"
    if decision == ApprovalDecision.PENDING.value:
        return "active"
    return "upcoming"


def _milestone(
    key: str,
    label: str,
    status: str,
    *,
    occurred_at: Optional[datetime] = None,
    actor_name: Optional[str] = None,
    actor_role: Optional[str] = None,
    department: Optional[str] = None,
    comments: Optional[str] = None,
    description: Optional[str] = None,
    step_index: Optional[int] = None,
) -> dict:
    return {
        "key": key,
        "label": label,
        "status": status,  # completed | active | upcoming | rejected | changes_requested
        "occurred_at": occurred_at.isoformat() if occurred_at else None,
        "actor_name": actor_name,
        "actor_role": actor_role,
        "department": department,
        "comments": comments,
        "description": description,
        "step_index": step_index,
    }


def build_timeline(db: Session, contract: Contract) -> dict:
    """Build the ordered tracker timeline from real persisted state."""
    events = (
        db.execute(
            select(ContractTrackingEvent)
            .where(ContractTrackingEvent.contract_id == contract.id)
            .order_by(ContractTrackingEvent.created_at.asc())
        )
        .scalars()
        .all()
    )
    by_stage: Dict[str, ContractTrackingEvent] = {}
    for event in events:
        if event.stage and event.stage not in by_stage:
            by_stage[event.stage] = event

    def from_event(key: str) -> Optional[dict]:
        event = by_stage.get(key)
        if not event:
            return None
        return _milestone(
            key,
            STAGE_LABELS.get(key, key.replace("_", " ").title()),
            "completed",
            occurred_at=event.created_at,
            actor_name=event.performed_by_name,
            actor_role=event.performed_by_role,
            department=event.department,
            comments=event.comments,
            description=event.event_description,
        )

    milestones: List[dict] = []

    # 1. Upload / document / AI / duplicate
    uploaded = from_event("uploaded")
    milestones.append(
        uploaded
        or _milestone(
            "uploaded",
            STAGE_LABELS["uploaded"],
            "completed" if contract.created_at else "upcoming",
            occurred_at=contract.created_at,
            description="Contract record created.",
        )
    )

    processing_status_detail = (contract.processing_status or "").upper()
    analysis_status_detail = (contract.analysis_status or "").lower()
    # A contract that has already moved past a stage has demonstrably completed
    # it. This matters for rows created before event logging existed: their
    # history was not captured, but their current lifecycle state still proves
    # the stage happened. Nothing is marked complete on a guess.
    past_analysis = analysis_status_detail in {"completed", "failed"} or contract.status in {
        "analysis_complete", "pending_approval", "approved", "active", "renewed", "expired", "terminated",
    }
    past_processing = past_analysis or processing_status_detail == "COMPLETED"

    doc = from_event("document_processing")
    if doc:
        milestones.append(doc)
    elif processing_status_detail in {"PROCESSING", "QUEUED"}:
        milestones.append(
            _milestone("document_processing", STAGE_LABELS["document_processing"], "active",
                       description=contract.processing_step or "Document processing in progress.")
        )
    elif past_processing:
        milestones.append(_milestone("document_processing", STAGE_LABELS["document_processing"], "completed",
                                     description=contract.processing_step or "Document processed."))
    else:
        milestones.append(_milestone("document_processing", STAGE_LABELS["document_processing"], "upcoming"))

    ai_started = from_event("analysis_started")
    milestones.append(
        ai_started
        or _milestone(
            "analysis_started",
            STAGE_LABELS["analysis_started"],
            "completed" if past_analysis else (
                "active" if processing_status_detail in {"PROCESSING", "QUEUED"} else "upcoming"
            ),
        )
    )

    ai_done = from_event("analysis_completed")
    if ai_done:
        milestones.append(ai_done)
    elif analysis_status_detail == "completed":
        milestones.append(_milestone("analysis_completed", STAGE_LABELS["analysis_completed"], "completed",
                                     description=contract.processing_step or "AI analysis completed."))
    elif analysis_status_detail == "failed" or processing_status_detail == "FAILED":
        milestones.append(_milestone("analysis_completed", STAGE_LABELS["analysis_completed"], "upcoming",
                                     description=contract.processing_error or "AI analysis did not complete."))
    else:
        milestones.append(_milestone("analysis_completed", STAGE_LABELS["analysis_completed"], "upcoming"))

    dup = from_event("duplicate_verified")
    if dup:
        milestones.append(dup)
    elif contract.status in {"pending_approval", "approved", "active", "renewed", "expired", "terminated"}:
        milestones.append(_milestone("duplicate_verified", STAGE_LABELS["duplicate_verified"], "completed",
                                     description="Duplicate verification passed before approval."))
    else:
        milestones.append(_milestone("duplicate_verified", STAGE_LABELS["duplicate_verified"], "upcoming"))

    # 2. Approval chain from the real Approval rows (fallback chain is upcoming)
    approvals = (
        db.execute(
            select(Approval)
            .where(Approval.contract_id == contract.id,
                   Approval.superseded_at.is_(None))
            .order_by(Approval.step_index.asc())
        )
        .scalars()
        .all()
    )
    chain = approvals if approvals else []
    if chain:
        first_active_seen = False
        role_prefix = {
            "legal": "legal", "manager": "manager", "finance": "finance",
            "compliance_security": "compliance",
        }
        for ap in chain:
            status = _approval_status(ap.decision)
            if status == "active":
                if first_active_seen:
                    status = "upcoming"
                first_active_seen = True
            # "Review Started" is shown before the step outcome so the
            # timeline reads in the order the work actually happened.
            prefix = role_prefix.get(ap.required_role, ap.required_role)
            started = from_event(f"{prefix}_review_started")
            if started:
                started["key"] = f"approval_step_{ap.step_index}_started"
                started["label"] = f"{_ROLE_LABELS.get(ap.required_role, ap.required_role)} Review Started"
                started["step_index"] = ap.step_index
                milestones.append(started)

            milestone = _milestone(
                f"approval_step_{ap.step_index}",
                ap.step_name,
                status,
                occurred_at=ap.decided_at,
                department=_ROLE_LABELS.get(ap.required_role, ap.required_role),
                comments=ap.comments,
                description={
                    "active": f"Awaiting {_ROLE_LABELS.get(ap.required_role, ap.required_role)} review.",
                    "upcoming": "Waiting for the previous approval step.",
                    "rejected": "Rejected at this step.",
                    "changes_requested": "Changes were requested at this step.",
                    "completed": "Step approved.",
                }.get(status),
                step_index=ap.step_index,
            )
            if ap.assignee is not None:
                milestone["actor_name"] = ap.assignee.full_name
                milestone["actor_role"] = ap.assignee.role
            milestones.append(milestone)
    else:
        chain_already_passed = contract.status in {"approved", "active", "renewed", "expired", "terminated"} or \
            (contract.approval_status or "") == "approved"
        for idx, step in enumerate(_DEFAULT_CHAIN):
            milestones.append(
                _milestone(
                    f"approval_step_{idx}",
                    step["step_name"],
                    "completed" if chain_already_passed else "upcoming",
                    department=_ROLE_LABELS.get(step["role"], step["role"]),
                    description=(
                        "Approval chain completed before tracking was enabled."
                        if chain_already_passed else "Approval workflow has not been started."
                    ),
                    step_index=idx,
                )
            )

    # 3. Final approval / execution / active
    final = from_event("final_approval")
    if final:
        milestones.append(final)
    elif contract.status in {"approved", "active", "renewed"} or (contract.approval_status or "") == "approved":
        milestones.append(_milestone("final_approval", STAGE_LABELS["final_approval"], "completed",
                                     description="All approval stages completed."))
    else:
        milestones.append(_milestone("final_approval", STAGE_LABELS["final_approval"], "upcoming"))

    executed = from_event("contract_executed")
    milestones.append(
        executed
        or _milestone(
            "contract_executed",
            STAGE_LABELS["contract_executed"],
            "completed" if contract.status in {"active", "expired", "renewed", "terminated"} else "upcoming",
        )
    )

    active = from_event("active_contract")
    if active:
        milestones.append(active)
    elif contract.status in {"active", "expired", "renewed", "terminated"}:
        milestones.append(_milestone("active_contract", STAGE_LABELS["active_contract"], "completed"))
    else:
        milestones.append(_milestone("active_contract", STAGE_LABELS["active_contract"], "upcoming"))

    # 4. Renewal / terminal state
    renewal_pending = from_event("renewal_pending")
    milestones.append(
        renewal_pending
        or _milestone(
            "renewal_pending",
            STAGE_LABELS["renewal_pending"],
            "active" if contract.status == "renewal_pending" else "upcoming",
        )
    )

    closed_key = None
    if contract.status == "renewed":
        closed_key = "renewed"
    elif contract.status == "expired":
        closed_key = "expired"
    elif contract.status == "terminated":
        closed_key = "terminated"
    closed = from_event(closed_key) if closed_key else None
    if closed:
        milestones.append(closed)
    elif closed_key:
        milestones.append(_milestone(closed_key, STAGE_LABELS[closed_key], "completed"))
    else:
        milestones.append(_milestone("expired", "Renewed / Expired / Terminated", "upcoming"))

    # 5. Exception marker (rejected / changes requested) shown at the end so it
    # is never hidden by the approval chain.
    for key in ("rejected", "changes_requested", "approval_failed"):
        marker = from_event(key)
        if marker:
            milestones.append(marker)

    # A stage that the contract has not reached yet must not be counted: an
    # approved contract cannot show 100% while execution and activation wait in
    # the denominator, which is exactly why the tracker used to report zero
    # fully approved contracts while the dashboard reported five.
    progress_milestones = applicable_progress_milestones(milestones, contract.status)
    completed = sum(1 for m in progress_milestones if m["status"] == "completed")
    total = len(progress_milestones)
    percent = int(round((completed / total) * 100)) if total else 0

    current = next((m for m in milestones if m["status"] in {"active", "rejected", "changes_requested"}), None)
    if current is None:
        if percent >= 100 or contract.status in {"approved", "active", "renewed", "expired", "terminated"}:
            # Fully approved/active contracts: the last completed stage is the
            # contract's real current state.
            current = next((m for m in reversed(milestones) if m["status"] == "completed"), None)
        else:
            # Otherwise point at the next stage still to happen rather than at
            # the stage that just finished.
            current = next((m for m in milestones if m["status"] == "upcoming"), None)

    current_approval = next((ap for ap in approvals if ap.decision == ApprovalDecision.PENDING.value), None)
    if current_approval:
        current_department = _ROLE_LABELS.get(
            current_approval.required_role, current_approval.required_role
        )
    elif current and current["status"] == "active":
        current_department = current.get("department")
    else:
        # Nothing is pending: the contract is no longer sitting in a
        # department, so no department is reported as current.
        current_department = None
    current_reviewer = None
    if current_approval and current_approval.assignee is not None:
        current_reviewer = current_approval.assignee.full_name

    return {
        "milestones": milestones,
        "events": [serialize_event(e) for e in events],
        "progress": {"completed": completed, "total": total, "percent": percent,
                 "is_complete": percent == 100 and contract.status not in {"rejected", "expired", "terminated"}},
        "current_stage": (current or {}).get("label"),
        "current_stage_key": (current or {}).get("key"),
        "current_department": current_department,
        "current_reviewer": current_reviewer,
        "current_approval_id": str(current_approval.id) if current_approval else None,
        "approval_status": contract.approval_status,
        "analysis_status": contract.analysis_status,
        "lifecycle_status": contract.lifecycle_status,
    }


EXECUTED_STATUSES = frozenset({"active", "renewed", "expired", "terminated"})
TAIL_STATUSES = frozenset({"renewal_pending", "renewed", "expired", "terminated"})


def applicable_progress_milestones(milestones: List[dict], contract_status: str) -> List[dict]:
    """Milestones that count toward progress for a contract in this state.

    Execution, activation and closure are future stages for a contract that is
    still in approval. Counting them made a fully approved contract top out
    below 100%, so the tracker's "Fully approved" tile disagreed with the
    dashboard. Only stages the contract has actually reached are counted; the
    timeline still shows the future ones as upcoming.
    """
    at_tail = contract_status in TAIL_STATUSES
    executed = contract_status in EXECUTED_STATUSES
    counted: List[dict] = []
    for milestone in milestones:
        key = milestone["key"]
        if not at_tail and key in {"renewal_pending", "expired"}:
            continue
        if not executed and key in {"contract_executed", "active_contract"}:
            continue
        counted.append(milestone)
    return counted


def tracking_summary(db: Session, contract: Contract) -> dict:
    timeline = build_timeline(db, contract)
    owner = getattr(contract, "owner", None)
    return {
        "id": str(contract.id),
        "title": contract.title,
        "contract_number": contract.contract_number,
        "contract_type": contract.contract_type,
        "status": contract.status,
        "lifecycle_status": contract.lifecycle_status,
        "analysis_status": contract.analysis_status,
        "approval_status": contract.approval_status,
        "current_stage": timeline["current_stage"],
        "current_stage_key": timeline["current_stage_key"],
        "current_department": timeline["current_department"],
        "current_reviewer": timeline["current_reviewer"],
        "progress": timeline["progress"],
        "assigned_user_name": (
            contract.contract_user_name
            or (owner.full_name if owner is not None else None)
        ),
        "assigned_user_email": (
            contract.contract_user_email
            or (owner.email if owner is not None else None)
        ),
        "risk_level": contract.risk_level,
        "updated_at": contract.updated_at.isoformat() if contract.updated_at else None,
        "created_at": contract.created_at.isoformat() if contract.created_at else None,
        "expiration_date": contract.expiration_date.isoformat() if contract.expiration_date else None,
    }


def visible_contracts_query(query, actor: User):
    """Scope a Contract query to what ``actor`` may see."""
    if actor.role == "contract_user":
        return query.filter(or_(Contract.owner_id == actor.id,
                                Contract.assigned_user_id == actor.id))
    return query
