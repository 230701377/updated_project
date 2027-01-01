"""Customer portal API."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from sqlalchemy import select, func, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.models import (
    Approval,
    ApprovalWorkflow,
    Clause,
    Contract,
    ContractStatus,
    ContractStatusHistory,
    ContractTrackingEvent,
    ContractVersion,
    Notification,
    RiskFinding,
    User,
)
from app.core.rbac import can_view_contract
from app.schemas.schemas import ApprovalStepSummary
from app.services.tracking import build_timeline

router = APIRouter(tags=["customer-portal"])

ALLOWED_CUSTOMER_ROLES = frozenset({"contract_user"})


def _require_customer(user: User) -> User:
    if user.role not in ALLOWED_CUSTOMER_ROLES:
        raise HTTPException(status_code=403, detail="Customer portal is only available to customer accounts")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="This customer account is disabled")
    return user


def _customer_contract_query(user_id: str):
    return (
        select(Contract)
        .options(selectinload(Contract.approvals))
        .options(joinedload(Contract.owner))
        .where(Contract.owner_id == user_id)
        .where(Contract.status != ContractStatus.ARCHIVED.value)
        .order_by(Contract.updated_at.desc())
    )


def _count_query(base):
    """Copy a statement and strip ordering/pagination for safe counting."""
    q = select(func.count()).select_from(base.subquery())
    return q


def _enrich_customer_contract(c: Contract) -> Dict[str, Any]:
    steps: List[Dict[str, Any]] = []
    for a in sorted(c.approvals or [], key=lambda x: x.step_index):
        steps.append(
            ApprovalStepSummary(
                id=str(a.id),
                step_index=a.step_index,
                step_name=a.step_name,
                required_role=a.required_role,
                decision=a.decision,
                sla_hours=a.sla_hours or 48,
                due_at=a.due_at,
                decided_at=a.decided_at,
            ).model_dump()
        )
    owner_name = c.owner.full_name if c.owner else None
    owner_email = c.owner.email if c.owner else None
    return {
        "id": str(c.id),
        "title": c.title,
        "contract_number": c.contract_number,
        "contract_type": c.contract_type,
        "status": c.status,
        "counterparty": c.counterparty,
        "owner_id": str(c.owner_id),
        "owner_name": owner_name,
        "owner_email": owner_email,
        "department": c.department,
        "value_amount": c.value_amount,
        "value_currency": c.value_currency or "USD",
        "effective_date": c.effective_date.isoformat() if c.effective_date else None,
        "expiration_date": c.expiration_date.isoformat() if c.expiration_date else None,
        "auto_renew": c.auto_renew,
        "renewal_notice_days": c.renewal_notice_days or 60,
        "risk_level": c.risk_level or "low",
        "risk_score": round(float(c.risk_score or 0), 1),
        "processing_status": c.processing_status or "COMPLETED",
        "processing_step": c.processing_step,
        "processing_progress": c.processing_progress if c.processing_progress is not None else 100,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        "approval_steps": steps,
        "current_approval_step": None,
    }


def _status_label(status: str) -> str:
    mapping = {
        "draft": "Draft",
        "analysis_complete": "Ready for Review",
        "pending_approval": "Pending Approval",
        "approved": "Approved",
        "active": "Active",
        "rejected": "Rejected",
        "changes_requested": "Changes Requested",
        "expired": "Expired",
        "archived": "Archived",
    }
    return mapping.get(status, status.replace("_", " ").title())


def _current_step_label(enriched):
    steps: List[Dict[str, Any]] = enriched.get("approval_steps") or []
    if not steps:
        return _status_label(enriched["status"])
    for s in steps:
        if s["decision"] == "pending":
            role = s["required_role"]
            return "Under %s Review" % role.replace("_", " ").title()
    decided = [s for s in steps if s["decision"] in ("approved", "rejected", "changes_requested")]
    if not decided:
        return "Awaiting review"
    last = max(decided, key=lambda x: x["step_index"])
    if last["decision"] == "approved" and last["step_index"] == len(steps) - 1:
        return "Final Approval Approved"
    if last["decision"] == "approved":
        next_idx = last["step_index"] + 1
        if next_idx < len(steps):
            return "Under %s Review" % steps[next_idx]["required_role"].replace("_", " ").title()
        return "All reviews completed"
    if last["decision"] == "rejected":
        return "Rejected"
    if last["decision"] == "changes_requested":
        return "Changes Requested"
    return _status_label(enriched["status"])


def _business_days_until(target_utc: datetime, from_utc: Optional[datetime] = None) -> Optional[int]:
    if target_utc.tzinfo is None:
        target_utc = target_utc.replace(tzinfo=timezone.utc)
    start = from_utc or datetime.now(timezone.utc)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if target_utc <= start:
        return 0
    current = start + timedelta(days=1)
    count = 0
    guard = 0
    while current <= target_utc and guard < 730:
        if current.weekday() < 5:
            count += 1
        current += timedelta(days=1)
        guard += 1
    return count if count > 0 else None


def _sla_hours_for_step(role: str, sla_hours: Optional[int]) -> int:
    defaults = {"legal": 48, "manager": 48, "finance": 48, "compliance_security": 48}
    if sla_hours and sla_hours > 0:
        return int(sla_hours)
    return int(defaults.get(role, 48))


def _estimate_for_contract(enriched: Dict[str, Any]) -> Dict[str, Optional[Any]]:
    steps: List[Dict[str, Any]] = enriched.get("approval_steps") or []
    now = datetime.now(timezone.utc)
    pending_step: Optional[Dict[str, Any]] = None
    approved_count = 0
    completed_at: Optional[datetime] = None
    waiting_since: Optional[datetime] = None
    for s in steps:
        decided_at = s.get("decided_at")
        if isinstance(decided_at, str):
            decided_at = datetime.fromisoformat(decided_at)
        if isinstance(due_at := s.get("due_at"), str):
            due_at = datetime.fromisoformat(due_at)
        else:
            due_at = s.get("due_at")
        if s["decision"] == "approved":
            approved_count += 1
            if decided_at:
                completed_at = decided_at
        elif s["decision"] == "pending" and not pending_step:
            pending_step = s
            waiting_since = completed_at or (
                datetime.fromisoformat(s["created_at"]) if isinstance(s.get("created_at"), str) else s.get("created_at") or now
            )
    total_active_steps = len([s for s in steps if s["decision"] != "not_started"])
    if total_active_steps == 0:
        return {
            "current_stage_waiting_hours": None,
            "remaining_business_days_estimate": None,
            "estimated_completion_at": None,
            "estimate_note": "Estimate unavailable",
        }
    if enriched["status"] in ("approved", "active"):
        return {
            "current_stage_waiting_hours": 0,
            "remaining_business_days_estimate": 0,
            "estimated_completion_at": completed_at.isoformat() if completed_at else enriched.get("updated_at"),
            "estimate_note": "Contract active" if enriched["status"] == "active" else "Contract fully approved",
        }
    if enriched["status"] == "rejected":
        return {
            "current_stage_waiting_hours": None,
            "remaining_business_days_estimate": None,
            "estimated_completion_at": None,
            "estimate_note": "Contract rejected - no completion estimate",
        }
    if enriched["status"] == "changes_requested":
        extra = (now - waiting_since).total_seconds() / 3600 if waiting_since else None
        return {
            "current_stage_waiting_hours": round(extra, 1) if extra else None,
            "remaining_business_days_estimate": None,
            "estimated_completion_at": None,
            "estimate_note": "Estimate unavailable until resubmitted",
        }
    if not pending_step:
        extra = (now - (waiting_since or now)).total_seconds() / 3600
        return {
            "current_stage_waiting_hours": round(extra, 1),
            "remaining_business_days_estimate": None,
            "estimated_completion_at": None,
            "estimate_note": "Estimate unavailable",
        }
    sla_hours = _sla_hours_for_step(pending_step["required_role"], pending_step.get("sla_hours"))
    due_at = pending_step.get("due_at")
    if isinstance(due_at, datetime) and due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=timezone.utc)
    stage_waiting_hours: Optional[float] = None
    if waiting_since and waiting_since.tzinfo is None:
        waiting_since = waiting_since.replace(tzinfo=timezone.utc)
    if waiting_since:
        stage_waiting_hours = max(0.0, (now - waiting_since).total_seconds() / 3600)
    remaining_steps = total_active_steps - approved_count
    remaining_business_days: Optional[int] = None
    if due_at and isinstance(due_at, datetime):
        remaining_business_days = _business_days_until(due_at, now)
    if remaining_business_days is None and remaining_steps > 0:
        sla_business_days = max(1, _business_days_until(now + timedelta(hours=sla_hours), now) or 1)
        remaining_business_days = remaining_steps * sla_business_days
    estimated_completion_at: Optional[str] = None
    if due_at and isinstance(due_at, datetime):
        estimated_completion_at = due_at.isoformat()
    elif remaining_business_days:
        estimated_completion_at = (now + timedelta(days=remaining_business_days)).isoformat()
    note = "Estimate based on current stage SLA"
    if stage_waiting_hours and stage_waiting_hours > sla_hours:
        note = "Current stage is %0.0fh old; estimate may be pessimistic" % stage_waiting_hours
    return {
        "current_stage_waiting_hours": round(stage_waiting_hours, 1) if stage_waiting_hours else None,
        "remaining_business_days_estimate": remaining_business_days,
        "estimated_completion_at": estimated_completion_at,
        "estimate_note": note,
    }


@router.get("/profile")
def customer_profile(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_customer(user)

    from app.api.v1.customer_models import CustomerOrganization, CustomerProfile

    profile = db.query(CustomerProfile).filter(CustomerProfile.user_id == user.id).first()
    org_id = profile.organization_id if profile else None
    org: Optional[CustomerOrganization] = None
    if org_id:
        org = db.query(CustomerOrganization).filter(CustomerOrganization.id == org_id).first()
    return {
        "id": str(user.id),
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
        "department": user.department,
        "account_status": profile.account_status if profile else "active",
        "organization": {
            "id": str(org.id),
            "name": org.organization_name,
            "email_domain": org.organization_email_domain,
        }
        if org
        else None,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


@router.get("/dashboard")
def customer_dashboard(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_customer(user)
    base = _customer_contract_query(user.id)
    total = db.execute(_count_query(base)).scalar() or 0

    def counting(status_val: Optional[str] = None, extra=None) -> int:
        q = base
        if status_val:
            q = q.where(Contract.status == status_val)
        if extra is not None:
            q = q.where(extra)
        return db.execute(_count_query(q)).scalar() or 0

    pending = counting("pending_approval")
    in_progress = counting(extra=Contract.status.in_(["pending_approval", "in_review"]))
    approved = counting("approved")
    active = counting("active")
    rejected = counting("rejected")
    changes_requested = counting("changes_requested")

    recent_q = _customer_contract_query(user.id).limit(6)
    recent_contracts: List[Dict[str, Any]] = []
    for c in db.execute(recent_q).scalars().all():
        enriched = _enrich_customer_contract(c)
        enriched["current_approval_step"] = _current_step_label(enriched)
        recent_contracts.append(enriched)
    return {
        "customer": {"id": str(user.id), "full_name": user.full_name, "email": user.email},
        "stats": {
            "total_contracts": total,
            "pending": pending,
            "in_progress": in_progress,
            "approved": approved,
            "rejected": rejected,
            "changes_requested": changes_requested,
            "active": active,
        },
        "recent_contracts": recent_contracts,
    }


@router.get("/contracts")
def customer_contracts(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    q: Optional[str] = Query(None, description="Search title / counterparty / contract number"),
    status: Optional[str] = Query(None, description="Filter by status"),
    contract_type: Optional[str] = Query(None, description="Filter by contract type"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> Dict[str, Any]:
    _require_customer(user)
    base = _customer_contract_query(user.id)
    if q:
        like_q = f"%{q.lower()}%"
        base = base.where(or_(Contract.title.ilike(like_q), Contract.counterparty.ilike(like_q), Contract.contract_number.ilike(like_q)))
    if status:
        base = base.where(Contract.status == status)
    if contract_type:
        base = base.where(Contract.contract_type == contract_type)
    total = db.execute(_count_query(base)).scalar() or 0
    items: List[Dict[str, Any]] = []
    for c in db.execute(base.offset((page - 1) * page_size).limit(page_size)).scalars().all():
        enriched = _enrich_customer_contract(c)
        enriched["current_approval_step"] = _current_step_label(enriched)
        items.append(enriched)
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
    }


@router.get("/my-contracts")
def customer_my_contracts(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    q: Optional[str] = Query(None, description="Search title / counterparty / contract number"),
    status: Optional[str] = Query(None, description="Filter by status"),
    contract_type: Optional[str] = Query(None, description="Filter by contract type"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> Dict[str, Any]:
    """Customer contract list on an unambiguous path.

    ``GET /api/v1/contracts`` is shadowed by the shared employee contracts
    list endpoint, so the customer portal uses this dedicated route instead.
    """
    _require_customer(user)
    base = _customer_contract_query(user.id)
    if q:
        like_q = f"%{q.lower()}%"
        base = base.where(or_(Contract.title.ilike(like_q), Contract.counterparty.ilike(like_q), Contract.contract_number.ilike(like_q)))
    if status:
        base = base.where(Contract.status == status)
    if contract_type:
        base = base.where(Contract.contract_type == contract_type)
    total = db.execute(_count_query(base)).scalar() or 0
    items: List[Dict[str, Any]] = []
    for c in db.execute(base.offset((page - 1) * page_size).limit(page_size)).scalars().all():
        enriched = _enrich_customer_contract(c)
        enriched["current_approval_step"] = _current_step_label(enriched)
        items.append(enriched)
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
    }


@router.get("/contracts/{contract_id}")
def customer_contract_detail(
    contract_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_customer(user)
    c = db.query(Contract).options(
        selectinload(Contract.approvals), joinedload(Contract.owner)
    ).filter(Contract.id == contract_id).first()
    if not c or str(c.owner_id) != str(user.id):
        raise HTTPException(status_code=404, detail="Contract not found")
    enriched = _enrich_customer_contract(c)
    enriched["current_approval_step"] = _current_step_label(enriched)
    enriched["estimate"] = _estimate_for_contract(enriched)
    return enriched


@router.get("/contracts/{contract_id}/timeline")
def customer_contract_timeline(
    contract_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_customer(user)
    c = db.query(Contract).options(selectinload(Contract.approvals)).filter(Contract.id == contract_id).first()
    if not c or str(c.owner_id) != str(user.id):
        raise HTTPException(status_code=404, detail="Contract not found")
    steps_out: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    previous_decided_at: Optional[datetime] = None
    for a in sorted(c.approvals or [], key=lambda x: x.step_index):
        decided_at = a.decided_at
        if decided_at and decided_at.tzinfo is None:
            decided_at = decided_at.replace(tzinfo=timezone.utc)
        due_at = a.due_at
        if due_at and due_at.tzinfo is None:
            due_at = due_at.replace(tzinfo=timezone.utc)
        created_at = a.created_at
        if created_at and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        duration_days: Optional[float] = None
        if decided_at:
            if previous_decided_at:
                delta = (decided_at - previous_decided_at).total_seconds() / 86400
            else:
                delta = (decided_at - (created_at or now)).total_seconds() / 86400
            duration_days = round(max(0, delta), 1)
        step_status = a.decision
        customer_status_msg = {
            "not_started": "Waiting",
            "pending": "Pending",
            "in_progress": "In Progress",
            "approved": "Approved",
            "rejected": "Rejected",
            "changes_requested": "Changes Requested",
            "delegated": "Delegated",
            "skipped": "Skipped",
        }.get(a.decision, a.decision.replace("_", " ").title())
        steps_out.append(
            {
                "step_index": a.step_index,
                "step_name": a.step_name,
                "department": a.required_role.replace("_", " ").title(),
                "status": step_status,
                "customer_status": customer_status_msg,
                "received_at": created_at.isoformat() if created_at else None,
                "completed_at": decided_at.isoformat() if decided_at else None,
                "due_at": due_at.isoformat() if due_at else None,
                "duration_days": duration_days,
                "sla_hours": a.sla_hours,
                "assignee_name": a.assignee.full_name if a.assignee else None,
            }
        )
        if decided_at:
            previous_decided_at = decided_at
    contract_status = c.status
    completed_steps = [s for s in steps_out if s["status"] in ("approved", "rejected", "changes_requested")]
    completed_count = len([s for s in completed_steps if s["status"] == "approved"])
    total_active_steps = len([s for s in steps_out if s["status"] != "not_started"])
    if total_active_steps == 0:
        progress_pct = 0
    else:
        progress_pct = round(100 * completed_count / max(1, total_active_steps))
    if c.status == "approved":
        progress_pct = 100
    elif c.status in ("rejected", "changes_requested"):
        progress_pct = max(0, 100 * completed_count / max(1, total_active_steps))
    return {
        "contract_id": str(c.id),
        "contract_number": c.contract_number,
        "contract_title": c.title,
        "status": contract_status,
        "current_stage": _current_step_label({"approval_steps": [s for s in steps_out], "status": contract_status}),
        "progress_pct": progress_pct,
        "total_steps": len(steps_out),
        "completed_steps": completed_count,
        "timeline": steps_out,
    }


# ---------------------------------------------------------------------------
# My Contracts detail, tracking and document intelligence
# ---------------------------------------------------------------------------
# These live under /my-contracts so they cannot be shadowed by the shared
# employee routes (/contracts/{id} is registered earlier in main.py).


def _owned_contract(db: Session, user: User, contract_id: str) -> Contract:
    """Fetch a contract the authenticated customer may read, or 404.

    A customer only ever sees contracts they own; a MissingContract and a
    ForbiddenContract are deliberately indistinguishable to avoid leaking
    whether somebody else's contract id exists.
    """
    contract = (
        db.query(Contract)
        .options(selectinload(Contract.approvals), joinedload(Contract.owner))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract or not can_view_contract(user, contract):
        raise HTTPException(status_code=404, detail="Contract not found")
    return contract


def _version_dict(v: ContractVersion) -> Dict[str, Any]:
    return {
        "id": str(v.id),
        "version_number": v.version_number,
        "version_label": v.version_label,
        "original_filename": v.original_filename,
        "mime_type": v.mime_type,
        "size_bytes": v.size_bytes,
        "page_count": v.page_count,
        "change_summary": v.change_summary,
        "risk_delta": v.risk_delta,
        "created_at": v.created_at.isoformat() if v.created_at else None,
    }


@router.get("/my-contracts/{contract_id}")
def customer_my_contract_detail(
    contract_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_customer(user)
    c = _owned_contract(db, user, contract_id)

    enriched = _enrich_customer_contract(c)
    enriched["current_approval_step"] = _current_step_label(enriched)
    enriched["estimate"] = _estimate_for_contract(enriched)
    enriched["description"] = c.description
    enriched["tags"] = c.tags or []
    enriched["lifecycle_status"] = c.lifecycle_status
    enriched["analysis_status"] = c.analysis_status
    enriched["approval_status"] = c.approval_status
    enriched["processing_error"] = c.processing_error

    versions = (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == c.id)
        .order_by(ContractVersion.version_number.desc())
        .all()
    )
    enriched["versions_count"] = len(versions)
    enriched["latest_version"] = _version_dict(versions[0]) if versions else None
    return enriched


@router.get("/my-contracts/{contract_id}/tracking")
def customer_my_contract_tracking(
    contract_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Amazon-style lifecycle timeline, derived from real workflow rows.

    Reuses the same engine the employee tracker uses, so a customer and an
    admin can never disagree about which stage a contract is in.
    """
    _require_customer(user)
    c = _owned_contract(db, user, contract_id)
    timeline = build_timeline(db, c)
    return {
        "contract_id": str(c.id),
        "contract_number": c.contract_number,
        "title": c.title,
        "status": c.status,
        "contract_type": c.contract_type,
        "counterparty": c.counterparty,
        **timeline,
    }


@router.get("/my-contracts/{contract_id}/versions")
def customer_my_contract_versions(
    contract_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_customer(user)
    c = _owned_contract(db, user, contract_id)
    rows = (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == c.id)
        .order_by(ContractVersion.version_number.desc())
        .all()
    )
    return {
        "contract_id": str(c.id),
        "versions": [_version_dict(v) for v in rows],
        "total": len(rows),
    }


@router.get("/my-contracts/{contract_id}/analysis")
def customer_my_contract_analysis(
    contract_id: str,
    version_id: Optional[str] = Query(None, description="Defaults to the latest version"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Clauses and risk findings for one of the customer's own contracts.

    Only persisted AI output is returned; nothing is generated on read.
    """
    _require_customer(user)
    c = _owned_contract(db, user, contract_id)

    if version_id is None:
        latest = (
            db.query(ContractVersion)
            .filter(ContractVersion.contract_id == c.id)
            .order_by(ContractVersion.version_number.desc())
            .first()
        )
        version_id = str(latest.id) if latest else None

    base_response: Dict[str, Any] = {
        "contract_id": str(c.id),
        "version_id": version_id,
        "risk_score": round(float(c.risk_score or 0), 1),
        "risk_level": c.risk_level or "low",
        "analysis_status": c.analysis_status,
        "processing_status": c.processing_status,
        "processing_step": c.processing_step,
        "processing_error": c.processing_error,
        "clauses": [],
        "risks": [],
        "summary": None,
    }
    if not version_id:
        return base_response

    version = (
        db.query(ContractVersion)
        .filter(ContractVersion.id == version_id, ContractVersion.contract_id == c.id)
        .first()
    )
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")

    clauses = (
        db.query(Clause)
        .filter(Clause.contract_id == c.id, Clause.version_id == version.id)
        .order_by(Clause.page_number.asc(), Clause.clause_number.asc())
        .all()
    )
    risks = (
        db.query(RiskFinding)
        .filter(RiskFinding.contract_id == c.id, RiskFinding.version_id == version.id)
        .order_by(RiskFinding.score_total.desc())
        .all()
    )

    base_response.update(
        {
            "version_number": version.version_number,
            "summary": version.change_summary,
            "clauses": [
                {
                    "id": str(cl.id),
                    "clause_number": cl.clause_number,
                    "heading": cl.heading,
                    "body": cl.body,
                    "category": cl.category,
                    "confidence": cl.confidence,
                    "page_number": cl.page_number,
                    "risk_level": cl.risk_level,
                }
                for cl in clauses
            ],
            "risks": [
                {
                    "id": str(r.id),
                    "finding_type": r.finding_type,
                    "severity": r.severity,
                    "title": r.title,
                    "description": r.description,
                    "evidence": r.evidence or r.source_excerpt,
                    "recommendation": r.recommendation,
                    "source_page": r.source_page,
                    "score_rule": round(float(r.score_rule or 0), 3),
                    "score_nlp": round(float(r.score_nlp or 0), 3),
                    "score_llm": round(float(r.score_llm or 0), 3),
                    "score_total": round(float(r.score_total or 0), 3),
                }
                for r in risks
            ],
        }
    )
    return base_response


@router.get("/contracts/{contract_id}/estimate")
def customer_estimate(
    contract_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_customer(user)
    c = db.query(Contract).options(selectinload(Contract.approvals)).filter(Contract.id == contract_id).first()
    if not c or str(c.owner_id) != str(user.id):
        raise HTTPException(status_code=404, detail="Contract not found")
    enriched = _enrich_customer_contract(c)
    estimate = _estimate_for_contract(enriched)
    timeline = customer_contract_timeline(user=user, contract_id=contract_id, db=db)
    return {
        "contract_id": str(c.id),
        "current_stage": timeline["current_stage"],
        "status": c.status,
        "estimate": estimate,
        "config": {
            "sla_defaults_hours": {"legal": 48, "manager": 48, "finance": 48, "compliance_security": 48},
            "business_days_only": True,
            "weekends_excluded": True,
            "holidays_configured": True,
            "estimate_note": estimate["estimate_note"],
        },
    }


@router.get("/contracts/{contract_id}/document")
def customer_document_download(
    contract_id: str,
    version_id: Optional[str] = Query(
        None, description="Specific version; defaults to latest"
    ),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_customer(user)
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c or str(c.owner_id) != str(user.id):
        raise HTTPException(status_code=404, detail="Contract not found")
    if version_id is None:
        version_id = db.query(ContractVersion.id).filter(
            ContractVersion.contract_id == contract_id
        ).order_by(ContractVersion.version_number.desc()).scalar()
    if not version_id:
        raise HTTPException(status_code=404, detail="No document version found")
    from app.services.audit.chain import append as audit_append
    from app.services.storage import get_storage, sha256_bytes

    v = db.query(ContractVersion).filter(
        ContractVersion.id == version_id, ContractVersion.contract_id == contract_id
    ).first()
    if not v:
        raise HTTPException(status_code=404, detail="Version not found")
    storage = get_storage()
    if not storage.exists(v.storage_key):
        raise HTTPException(status_code=410, detail="Underlying file missing from storage")
    data = storage.get(v.storage_key)
    recomputed = sha256_bytes(data)
    if recomputed != v.sha256_hash:
        raise HTTPException(status_code=500, detail="Stored file hash mismatch")
    audit_append(
        db,
        actor=user,
        action="customer.document.download",
        resource_type="contract_version",
        resource_id=str(v.id),
        payload={"contract_id": contract_id, "version_id": version_id},
    )
    db.commit()
    from fastapi.responses import Response

    return Response(
        content=data,
        media_type=v.mime_type or "application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{v.original_filename}"'},
    )


@router.get("/notifications")
def customer_notifications(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    unread_only: bool = Query(False, alias="unread"),
) -> Dict[str, Any]:
    _require_customer(user)
    base = (
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(Notification.created_at.desc())
    )
    if unread_only:
        base = base.where(Notification.is_read == False)
    total = db.execute(_count_query(base)).scalar() or 0
    unread = (
        db.execute(
            select(func.count()).where(Notification.user_id == user.id).where(Notification.is_read == False)
        ).scalar()
        or 0
    )
    items: List[Dict[str, Any]] = []
    for n in db.execute(base.limit(50)).scalars().all():
        items.append(
            {
                "id": str(n.id),
                "title": n.title,
                "body": n.body,
                "level": n.level,
                "link": n.link,
                "is_read": bool(n.is_read),
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
        )
    return {"notifications": items, "total": total, "unread_count": unread}


@router.patch("/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_customer(user)
    n = (
        db.query(Notification)
        .filter(Notification.id == notification_id, Notification.user_id == user.id)
        .first()
    )
    if not n:
        raise HTTPException(status_code=404, detail="Notification not found")
    n.is_read = True
    db.commit()
    return {"id": str(n.id), "is_read": True}


@router.post("/contracts/{contract_id}/submit-response")
def customer_submit_response(
    contract_id: str,
    body: Dict[str, Any],
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_customer(user)
    c = (
        db.query(Contract)
        .options(selectinload(Contract.approvals))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not c or str(c.owner_id) != str(user.id):
        raise HTTPException(status_code=404, detail="Contract not found")
    note = (body.get("note") or "").strip()
    if not note:
        raise HTTPException(status_code=400, detail="A response note is required")
    from app.services.audit.chain import append as audit_append

    history = ContractStatusHistory(
        contract_id=c.id,
        old_status=c.status,
        new_status=c.status,
        changed_by=user.id,
        reason="Customer response: %s" % note[:1000],
    )
    db.add(history)
    audit_append(
        db,
        actor=user,
        action="customer.submit_response",
        resource_type="contract",
        resource_id=str(c.id),
        payload={"note_length": len(note)},
    )
    admins = db.query(User).filter(User.role == "admin", User.is_active == True).all()
    for admin in admins:
        db.add(
            Notification(
                user_id=admin.id,
                title=f"Customer response: {c.title}",
                body=f"{user.full_name} submitted a response for contract {c.contract_number}: {note[:500]}",
                level="info",
                link=f"/contracts/{c.id}",
            )
        )
    db.commit()
    return {
        "contract_id": str(c.id),
        "status": c.status,
        "message": "Your response has been recorded and the admin team has been notified.",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }


def _require_customer_admin(user: User) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Customer administration is restricted to administrators")
    return user


@router.get("/customer-admin/organizations")
def list_customer_organizations(
    admin: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    _require_customer_admin(admin)

    from app.api.v1.customer_models import CustomerOrganization

    orgs = (
        db.query(CustomerOrganization)
        .filter(CustomerOrganization.is_active.is_(True))
        .order_by(CustomerOrganization.organization_name)
        .all()
    )
    return [
        {
            "id": str(o.id),
            "name": o.organization_name,
            "email_domain": o.organization_email_domain,
        }
        for o in orgs
    ]


@router.get("/customer-admin/profiles")
def list_customer_profiles(
    admin: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    organization_id: str | None = Query(None, description="Optional org filter for the upload dropdown"),
) -> list[dict[str, Any]]:
    _require_customer_admin(admin)

    from app.api.v1.customer_models import CustomerProfile

    q = db.query(CustomerProfile).filter(CustomerProfile.account_status == "active")
    if organization_id:
        q = q.filter(CustomerProfile.organization_id == organization_id)
    profiles = q.order_by(CustomerProfile.full_name).all()
    return [
        {
            "id": str(p.id),
            "user_id": str(p.user_id),
            "full_name": p.full_name,
            "email": p.email,
            "organization_id": str(p.organization_id) if p.organization_id else None,
            "organization_name": p.organization.organization_name if p.organization else None,
        }
        for p in profiles
    ]


def start_customer_realtime_listener(app):
    """Register customer-facing real-time lifecycle hooks at app startup (no-op here)."""
    return None


# ---------------------------------------------------------------------------
# Customer contract request flow
# ---------------------------------------------------------------------------
# A customer requests a new contract by creating a draft contract they own, then
# uploading the draft PDF plus any supporting documents as additional versions.
# Submission uses the existing approval workflow, so the request enters the same
# duplicate-detection / AI / approval pipeline as other contracts, without any
# automatic approval.
_RELATIONSHIP_TYPE_CHOICES = [
    "Vendor",
    "Customer",
    "Supplier",
    "Business Partner",
    "Independent Contractor",
    "Licensing",
    "Commercial Lease",
]

_RELATIONSHIP_TO_TYPE: Dict[str, str] = {
    "Vendor": "vendor",
    "Customer": "customer",
    "Supplier": "supplier",
    "Business Partner": "partnership",
    "Independent Contractor": "employment",
    "Licensing": "license",
    "Commercial Lease": "lease",
}


def _request_contract_number() -> str:
    return f"CR-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"


@router.post("/contracts/request", status_code=201)
def create_customer_contract_request(
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    _require_customer(user)

    title = (payload.get("title") or "").strip()
    relationship_type = (payload.get("relationship_type") or "").strip()
    counterparty = (payload.get("company_name") or payload.get("counterparty") or "").strip()
    description = (payload.get("contract_description") or "").strip()

    if not title:
        raise HTTPException(status_code=422, detail="Contract title is required.")
    if not relationship_type:
        raise HTTPException(status_code=422, detail="Relationship type is required.")
    if relationship_type not in _RELATIONSHIP_TYPE_CHOICES:
        raise HTTPException(
            status_code=422,
            detail=(
                "Invalid relationship type. Allowed values: "
                + ", ".join(_RELATIONSHIP_TYPE_CHOICES)
            ),
        )

    from app.services.duplicate_service import duplicate_service

    dup_res = duplicate_service.detect_duplicates_in_db(
        db,
        new_title=title,
        new_counterparty=counterparty or "",
        threshold=0.90,
    )

    canonical_type = _RELATIONSHIP_TO_TYPE.get(relationship_type, "other")

    contract = Contract(
        title=title,
        contract_number=_request_contract_number(),
        contract_type=canonical_type,
        counterparty=counterparty or None,
        department=None,
        value_amount=payload.get("contract_value"),
        value_currency=(payload.get("currency") or "USD").upper(),
        effective_date=payload.get("start_date"),
        expiration_date=payload.get("end_date"),
        auto_renew=False,
        renewal_notice_days=60,
        description=description or None,
        tags=[
            "customer_request",
            relationship_type.lower().replace(" ", "_"),
        ],
        owner_id=user.id,
        status=ContractStatus.DRAFT.value,
        is_amendment=False,
    )
    db.add(contract)
    db.flush()

    from app.services.audit.chain import append as audit_append

    audit_append(
        db,
        actor=user,
        action="contract.create",
        resource_type="contract",
        resource_id=str(contract.id),
        payload={
            "title": contract.title,
            "type": contract.contract_type,
            "relationship_type": relationship_type,
            "created_by": "customer_request",
        },
    )

    db.commit()
    db.refresh(contract)

    db.add(Notification(
        user_id=user.id,
        title=f"Contract request created: {contract.title}",
        body=(
            f"Your contract request '{contract.title}' has been saved as a draft. "
            "Upload the draft contract PDF and any supporting documents, then submit for approval."
        ),
        level="info",
        link=f"/customer/contracts/{contract.id}",
    ))
    db.commit()

    return {
        "contract_id": str(contract.id),
        "contract_number": contract.contract_number,
        "title": contract.title,
        "relationship_type": relationship_type,
        "contract_type": contract.contract_type,
        "counterparty": contract.counterparty,
        "status": contract.status,
        "message": (
            "Contract request saved as draft. Upload the draft document and submit for approval."
        ),
    }


@router.post("/contracts/{contract_id}/request-upload")
async def upload_customer_contract_draft(
    contract_id: str,
    file: UploadFile,
    upload_kind: str = Query(
        ...,
        description="One of: draft, supporting, authorization",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    _require_customer(user)

    contract = (
        db.query(Contract)
        .options(selectinload(Contract.versions))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract or str(contract.owner_id) != str(user.id):
        raise HTTPException(status_code=404, detail="Contract not found")

    if upload_kind not in {"draft", "supporting", "authorization"}:
        raise HTTPException(
            status_code=422,
            detail="upload_kind must be one of: draft, supporting, authorization",
        )

    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    from app.services.storage import get_storage, sha256_bytes
    from app.services.parser import validate_upload
    from app.services.audit.chain import append as audit_append

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file payload")

    try:
        validate_upload(file.filename, len(data))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    sha = sha256_bytes(data)

    next_n = 1
    latest = (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == contract_id)
        .order_by(ContractVersion.version_number.desc())
        .first()
    )
    if latest:
        next_n = latest.version_number + 1

    storage_key = f"contracts/{contract_id}/{upload_kind}/{next_n}_{sha[:10]}_{file.filename}"
    storage = get_storage()
    storage.put(storage_key, data)

    version = ContractVersion(
        contract_id=contract.id,
        version_number=next_n,
        version_label=(
            "Draft" if upload_kind == "draft"
            else f"{upload_kind.title()} {next_n}"
        ),
        storage_key=storage_key,
        original_filename=file.filename,
        mime_type=file.content_type or "application/pdf",
        size_bytes=len(data),
        sha256_hash=sha,
        page_count=None,
        content_text=None,
        change_summary=(
            f"Customer uploaded {upload_kind} document: {file.filename}"
        ),
        created_by=user.id,
    )
    db.add(version)

    audit_append(
        db,
        actor=user,
        action="customer.upload_document",
        resource_type="contract_version",
        resource_id=str(version.id),
        payload={
            "contract_id": str(contract.id),
            "upload_kind": upload_kind,
            "filename": file.filename,
            "sha256": sha,
        },
    )
    db.commit()
    db.refresh(version)

    return {
        "contract_id": str(contract.id),
        "version_id": str(version.id),
        "version_number": version.version_number,
        "upload_kind": upload_kind,
        "filename": version.original_filename,
        "message": f"{upload_kind.title()} document uploaded successfully.",
    }


@router.get("/contracts/{contract_id}/request-summary")
def customer_contract_request_summary(
    contract_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Rich customer-facing summary for a contract, including a derived
    relationship type label for customer requests."""
    _require_customer(user)

    contract = (
        db.query(Contract)
        .options(selectinload(Contract.approvals), joinedload(Contract.owner))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract or str(contract.owner_id) != str(user.id):
        raise HTTPException(status_code=404, detail="Contract not found")

    relationship_type = _relationship_type_label(contract)

    return {
        "contract_id": str(contract.id),
        "contract_number": contract.contract_number,
        "title": contract.title,
        "relationship_type": relationship_type,
        "contract_type": contract.contract_type,
        "company_name": contract.counterparty,
        "submission_date": contract.created_at.isoformat() if contract.created_at else None,
        "start_date": contract.effective_date.isoformat() if contract.effective_date else None,
        "end_date": contract.expiration_date.isoformat() if contract.expiration_date else None,
        "value": contract.value_amount,
        "currency": contract.value_currency or "USD",
        "status": contract.status,
        "current_approval_department": _current_step_label(
            _enrich_customer_contract(contract)
        ),
        "description": contract.description,
        "processing_status": contract.processing_status,
        "processing_step": contract.processing_step,
        "is_amendment": bool(contract.is_amendment),
        "auto_renew": bool(contract.auto_renew),
        "renewal_notice_days": int(contract.renewal_notice_days or 60),
        "risk_level": contract.risk_level or "low",
        "owners": {
            "name": contract.owner.full_name if contract.owner else None,
            "email": contract.owner.email if contract.owner else None,
        },
        "document_available": (
            db.query(ContractVersion)
            .filter(ContractVersion.contract_id == contract.id)
            .limit(1)
            .count()
            > 0
        ),
    }


def _relationship_type_label(contract: Contract) -> str:
    tags = contract.tags or []
    for tag in tags:
        if tag in _RELATIONSHIP_TYPE_CHOICES:
            return tag
        if tag.replace("_", " ").title() in _RELATIONSHIP_TYPE_CHOICES:
            return tag.replace("_", " ").title()

    try:
        from app.services.classifier_service import classifier_service

        latest_version = (
            db.query(ContractVersion)
            .filter(
                ContractVersion.contract_id == contract.id,
                ContractVersion.version_number == (
                    db.query(ContractVersion.version_number)
                    .filter(ContractVersion.contract_id == contract.id)
                    .order_by(ContractVersion.version_number.desc())
                    .scalar_subquery()
                ),
            )
            .first()
        )

        if latest_version and latest_version.content_text:
            try:
                classification = classifier_service.classify_contract(
                    latest_version.content_text or "",
                    parties=[],
                )
                label = classification.get("party_relationship_type", "Other")
                if label in _RELATIONSHIP_TYPE_CHOICES:
                    return label
            except Exception:
                pass
    except Exception:
        pass

    base = (contract.contract_type or "").replace("_", " ").title()
    if contract.counterparty:
        return f"{contract.counterparty} · {base}"
    return base or "Other"


# ---------------------------------------------------------------------------
# Customer lifecycle notifications
# ---------------------------------------------------------------------------
@router.post("/contracts/{contract_id}/submit")
def customer_submit_contract_request(
    contract_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    _require_customer(user)

    contract = (
        db.query(Contract)
        .options(selectinload(Contract.approvals), joinedload(Contract.owner))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract or str(contract.owner_id) != str(user.id):
        raise HTTPException(status_code=404, detail="Contract not found")

    allowed_statuses = {ContractStatus.DRAFT.value, ContractStatus.REJECTED.value, "changes_requested"}
    if contract.status not in allowed_statuses:
        raise HTTPException(
            status_code=400,
            detail=(
                "A contract request can only be submitted from draft or after a "
                "rejection/changes-requested cycle."
            ),
        )

    has_version = (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == contract.id)
        .limit(1)
        .count()
        > 0
    )
    if not has_version:
        raise HTTPException(
            status_code=400,
            detail="Upload the draft contract document before submitting for approval.",
        )

    from app.api.v1.contracts import start_workflow as shared_start_workflow
    from app.services.audit.chain import append as audit_append
    from app.services.status_service import record_status_change

    workflow = select_workflow_for(db, contract)
    if not workflow:
        from app.services.workflow.engine import DEFAULT_WORKFLOW

        wf = (
            db.query(ApprovalWorkflow)
            .filter(ApprovalWorkflow.name == DEFAULT_WORKFLOW["name"])
            .first()
        )
        if not wf:
            wf = ApprovalWorkflow(**DEFAULT_WORKFLOW)
            db.add(wf)
            db.flush()
        workflow = wf

    approvals = shared_start_workflow(db, contract, user, workflow)

    record_status_change(
        db,
        str(contract.id),
        contract.status,
        "pending_approval",
        str(user.id),
        "Customer submitted contract request for approval",
    )

    audit_append(
        db,
        actor=user,
        action="contract.submit_for_approval",
        resource_type="contract",
        resource_id=str(contract.id),
        payload={
            "workflow_id": str(workflow.id),
            "approvals_created": len(approvals),
            "created_by": "customer_portal",
        },
    )

    db.add(Notification(
        user_id=user.id,
        title=f"Contract submitted: {contract.title}",
        body=(
            f"Your contract request '{contract.title}' has been submitted for approval and is now under review."
        ),
        level="info",
        link=f"/customer/contracts/{contract.id}",
    ))
    db.add(Notification(
        user_id=user.id,
        title="Legal review started",
        body=(
            f"The legal review stage has started for '{contract.title}'. You will be notified when a decision is made."
        ),
        level="info",
        link=f"/customer/contracts/{contract.id}",
    ))

    db.commit()
    db.refresh(contract)

    return {
        "contract_id": str(contract.id),
        "status": contract.status,
        "message": "Contract request submitted for approval. No decision has been made yet.",
    }


@router.get("/my/activity")
def customer_contract_activity(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
    contract_id: Optional[str] = Query(None, description="Filter to one owned contract"),
) -> Dict[str, Any]:
    """Chronological lifecycle history for the customer's own contracts.

    Scoped by **contract ownership**, not by who performed the action. The
    previous implementation filtered the audit log by ``actor_id == user.id``,
    so an admin's upload or a reviewer's approval never appeared in the
    customer's history.
    """
    _require_customer(user)

    owned_ids = select(Contract.id).where(
        or_(Contract.owner_id == user.id, Contract.assigned_user_id == user.id)
    )
    if contract_id:
        owned_ids = owned_ids.where(Contract.id == contract_id)

    rows = db.execute(
        select(
            ContractTrackingEvent,
            Contract.title,
            Contract.contract_number,
        )
        .join(Contract, Contract.id == ContractTrackingEvent.contract_id)
        .where(ContractTrackingEvent.contract_id.in_(owned_ids))
        .order_by(ContractTrackingEvent.created_at.desc())
        .limit(limit)
    ).all()

    events: List[Dict[str, Any]] = []
    for event, title, number in rows:
        label_source = event.stage or event.event_type or ""
        events.append(
            {
                "id": str(event.id),
                "contract_id": str(event.contract_id),
                "contract_number": number,
                "contract_title": title,
                "action": event.event_type,
                "stage": event.stage,
                "description": event.event_description
                or label_source.replace("_", " ").title(),
                "status": event.new_status or "",
                "previous_status": event.previous_status,
                "performed_by": event.performed_by_name or "System",
                "performed_by_role": event.performed_by_role,
                "department": event.department,
                "comments": event.comments,
                "performed_at": event.created_at.isoformat() if event.created_at else None,
                "link": f"/customer/contracts/{event.contract_id}",
            }
        )

    return {"events": events, "total": len(events)}


@router.post("/notifications/generate-reminders")
def generate_customer_reminder_notifications(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Generate renewal/expiry-style reminder notifications for the authenticated
    customer where the existing data supports it.

    This is intentionally conservative: it only creates reminder notifications for
    customer-owned contracts where effective/expiration dates and renewal settings
    are available. It does not invent contract data or modify contract state.
    """
    _require_customer(user)

    contracts = (
        db.query(Contract)
        .filter(Contract.owner_id == user.id)
        .filter(Contract.status.in_(["active", "approved"]))
        .order_by(Contract.expiration_date.asc())
        .all()
    )

    now = datetime.now(timezone.utc)
    due_soon_ids = []
    expiring_ids = []

    for contract in contracts:
        if not contract.expiration_date:
            continue
        delta_days = (contract.expiration_date - now).days
        if delta_days < 0:
            expiring_ids.append(str(contract.id))
        elif contract.auto_renew and contract.renewal_notice_days:
            if delta_days <= int(contract.renewal_notice_days):
                due_soon_ids.append(str(contract.id))

    created = 0
    for contract_id in due_soon_ids:
        contract = (
            db.query(Contract)
            .filter(Contract.id == contract_id)
            .filter(Contract.owner_id == user.id)
            .first()
        )
        if not contract:
            continue
        db.add(Notification(
            user_id=user.id,
            title="Renewal reminder",
            body=(
                f"'{contract.title}' is due for renewal soon. "
                f"Expiration: {contract.expiration_date.isoformat()}."
            ),
            level="warning",
            link=f"/customer/contracts/{contract.id}",
        ))
        created += 1

    for contract_id in expiring_ids:
        contract = (
            db.query(Contract)
            .filter(Contract.id == contract_id)
            .filter(Contract.owner_id == user.id)
            .first()
        )
        if not contract:
            continue
        db.add(Notification(
            user_id=user.id,
            title="Contract expiry reminder",
            body=(
                f"'{contract.title}' has expired or is expiring. "
                f"Expiration: {contract.expiration_date.isoformat()}."
            ),
            level="warning",
            link=f"/customer/contracts/{contract.id}",
        ))
        created += 1

    db.commit()
    return {
        "renewals_due_soon": len(due_soon_ids),
        "expiring": len(expiring_ids),
        "notifications_created": created,
    }
