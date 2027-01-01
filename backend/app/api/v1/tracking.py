"""Live contract tracking API.

Read-only projections over persisted tracking events and Approval rows. Every
response is scoped to contracts the authenticated user is allowed to see; a
contract requester only ever sees their own assigned contracts.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import select

from app.db.session import get_db
from app.api.deps import get_current_user
from app.core.rbac import can_view_contract
from app.models.models import Approval, Contract, User, ContractTrackingEvent
from app.services.tracking import (
    build_timeline,
    record_event,
    tracking_summary,
    visible_contracts_query,
    serialize_event,
)
from app.api.v1.websockets import dispatch_global_event

router = APIRouter(prefix="/tracking", tags=["tracking"])

_ROLE_PREFIX = {
    "legal": "legal",
    "manager": "manager",
    "finance": "finance",
    "compliance_security": "compliance",
}

_ROLE_LABEL = {
    "legal": "Legal",
    "manager": "Manager",
    "finance": "Finance",
    "compliance_security": "Compliance",
}

CLOSED_STATUSES = {"archived", "deleted", "renewed", "expired", "terminated"}


@router.get("/contracts")
def list_tracked_contracts(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
    include_closed: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
):
    """Every contract the user may track, with its live stage and progress."""
    stmt = (
        select(Contract)
        .options(selectinload(Contract.owner), selectinload(Contract.approvals))
        .order_by(Contract.updated_at.desc())
        .limit(limit)
    )
    stmt = visible_contracts_query(stmt, actor)
    if not include_closed:
        stmt = stmt.where(Contract.status.notin_(CLOSED_STATUSES))
    contracts = db.execute(stmt).scalars().all()

    items = [tracking_summary(db, c) for c in contracts]
    return {
        "contracts": items,
        "total": len(items),
        "active": sum(1 for i in items if i["progress"]["percent"] < 100),
    }


@router.get("/contracts/{contract_id}")
def contract_tracking(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Full Amazon-style lifecycle timeline for one contract."""
    contract = (
        db.query(Contract)
        .options(selectinload(Contract.owner), selectinload(Contract.approvals))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not can_view_contract(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized to track this contract")

    timeline = build_timeline(db, contract)
    summary = tracking_summary(db, contract)
    return {
        "contract": summary,
        "title": contract.title,
        "contract_number": contract.contract_number,
        "contract_type": contract.contract_type,
        "status": contract.status,
        "counterparty": contract.counterparty,
        "value_amount": contract.value_amount,
        "value_currency": contract.value_currency,
        "effective_date": contract.effective_date.isoformat() if contract.effective_date else None,
        "expiration_date": contract.expiration_date.isoformat() if contract.expiration_date else None,
        "created_at": contract.created_at.isoformat() if contract.created_at else None,
        "updated_at": contract.updated_at.isoformat() if contract.updated_at else None,
        **timeline,
    }


@router.post("/contracts/{contract_id}/review-started")
def mark_review_started(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Record that this reviewer has actually opened their pending stage.

    Idempotent per (contract, role): the timestamp reflects when the reviewer
    first began, and a second view never rewrites it. Only the role that owns
    the active approval step may record it.
    """
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not can_view_contract(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized")

    approval = (
        db.query(Approval)
        .filter(
            Approval.contract_id == contract_id,
            Approval.required_role == actor.role,
            Approval.superseded_at.is_(None),
            Approval.decision == "pending",
        )
        .order_by(Approval.step_index.asc())
        .first()
    )
    if not approval:
        raise HTTPException(status_code=400, detail="No active review step for your role")

    prefix = _ROLE_PREFIX.get(actor.role, actor.role)
    event_type = f"{prefix}_review_started"
    existing = (
        db.query(ContractTrackingEvent)
        .filter(
            ContractTrackingEvent.contract_id == contract_id,
            ContractTrackingEvent.event_type == event_type,
        )
        .first()
    )
    if existing:
        return {"status": "already_started", "event_type": event_type}

    record_event(
        db, contract, event_type, stage=event_type,
        description=f"{_ROLE_LABEL.get(actor.role, actor.role)} review started by {actor.full_name}.",
        actor=actor,
    )
    db.commit()
    dispatch_global_event({"event": "tracking_updated", "contract_id": str(contract.id)})
    return {"status": "started", "event_type": event_type}


@router.get("/contracts/{contract_id}/events")
def contract_events(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not can_view_contract(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized to track this contract")
    rows = (
        db.execute(
            select(ContractTrackingEvent)
            .where(ContractTrackingEvent.contract_id == contract_id)
            .order_by(ContractTrackingEvent.created_at.asc())
        )
        .scalars()
        .all()
    )
    return [serialize_event(e) for e in rows]
