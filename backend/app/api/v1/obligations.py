from datetime import datetime, timezone, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.models import User, Contract, Obligation, Notification
from app.schemas.schemas import ObligationOut, ObligationComplete, ObligationUpdate
from app.services.obligations import compute_renewal_alerts
from app.services.audit.chain import append as audit_append

router = APIRouter(prefix="/obligations", tags=["obligations"])

RECURRENCE_OPTIONS = {"weekly": 7, "monthly": 30, "quarterly": 90, "yearly": 365}
MANAGER_ROLES = {"admin", "legal", "manager"}


def _company_scope_ok(db: Session, actor: User, target: User) -> bool:
    from app.services import company_scope
    return (str(target.company_id or company_scope.DEFAULT_COMPANY_ID)
            == str(company_scope.company_id_for(db, actor)))


def _scoped_obligation(db: Session, actor: User, obligation_id: str) -> Obligation:
    ob = db.query(Obligation).filter(Obligation.id == obligation_id).first()
    if not ob:
        raise HTTPException(status_code=404, detail="Obligation not found")
    if actor.role == "contract_user":
        contract = db.query(Contract).filter(Contract.id == ob.contract_id).first()
        if not contract or str(contract.owner_id) != str(actor.id):
            raise HTTPException(status_code=403, detail="Not authorized for this obligation")
    return ob


@router.get("", response_model=List[ObligationOut])
def list_obligations(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
    status: Optional[str] = None,
    contract_id: Optional[str] = None,
    owner_id: Optional[str] = None,
    overdue: Optional[bool] = None,
):
    q = db.query(Obligation)
    if actor.role == "contract_user":
        # requesters see obligations for contracts they own
        owned = db.query(Contract.id).filter(Contract.owner_id == actor.id).subquery()
        q = q.filter(Obligation.contract_id.in_(owned))
    if status:
        q = q.filter(Obligation.status == status)
    if contract_id:
        q = q.filter(Obligation.contract_id == contract_id)
    if owner_id:
        q = q.filter(Obligation.owner_id == owner_id)
    if overdue is True:
        now = datetime.now(timezone.utc)
        q = q.filter(Obligation.due_date.isnot(None), Obligation.due_date < now,
                     Obligation.status != "completed")
    elif overdue is False:
        now = datetime.now(timezone.utc)
        q = q.filter((Obligation.due_date.is_(None)) | (Obligation.due_date >= now)
                     | (Obligation.status == "completed"))
    return q.order_by(Obligation.due_date.asc().nullslast()).all()


@router.get("/assignees")
def obligation_assignees(db: Session = Depends(get_db),
                         actor: User = Depends(get_current_user)):
    """Active colleagues who can own an obligation."""
    if actor.role not in MANAGER_ROLES:
        raise HTTPException(status_code=403, detail="Admin, legal or manager only")
    users = db.query(User).filter(User.is_active == True).order_by(User.full_name.asc()).all()
    users = [u for u in users if _company_scope_ok(db, actor, u)]
    return [
        {"id": str(u.id), "full_name": u.full_name, "email": u.email,
         "role": u.role, "department": u.department}
        for u in users
    ]


@router.post("/{obligation_id}/complete", response_model=ObligationOut)
def complete_obligation(obligation_id: str, payload: ObligationComplete,
                         db: Session = Depends(get_db),
                         actor: User = Depends(get_current_user)):
    ob = _scoped_obligation(db, actor, obligation_id)
    now = datetime.now(timezone.utc)
    ob.last_completed_at = now
    ob.recurrence_count = (ob.recurrence_count or 0) + 1
    ob.breach_notified_at = None
    advanced_to = None
    if ob.recurrence_interval in RECURRENCE_OPTIONS and ob.due_date is not None:
        due = ob.due_date
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        # Next occurrence stays open so recurring work is never lost.
        ob.due_date = due + timedelta(days=RECURRENCE_OPTIONS[ob.recurrence_interval])
        ob.status = "open"
        advanced_to = ob.due_date.isoformat()
    else:
        ob.status = "completed"
    if ob.owner_id is None:
        ob.owner_id = actor.id
    db.flush()
    audit_append(db, actor=actor, action="obligation.complete", resource_type="obligation",
                 resource_id=str(ob.id),
                 payload={"notes": payload.notes, "next_due_date": advanced_to,
                          "status": ob.status})
    if ob.owner_id and str(ob.owner_id) != str(actor.id):
        db.add(Notification(
            user_id=ob.owner_id, contract_id=ob.contract_id,
            notification_type="obligation_completed",
            title=f"Obligation completed: {ob.title}",
            body=(f"Completed by {actor.full_name or actor.email}."
                  + (f" Next occurrence due {advanced_to[:10]}." if advanced_to else "")),
            level="success", link="/obligations",
        ))
    db.commit()
    db.refresh(ob)
    return ob


@router.patch("/{obligation_id}", response_model=ObligationOut)
def update_obligation(obligation_id: str, payload: ObligationUpdate,
                      db: Session = Depends(get_db),
                      actor: User = Depends(get_current_user)):
    if actor.role not in MANAGER_ROLES:
        raise HTTPException(status_code=403, detail="Admin, legal or manager only")
    ob = _scoped_obligation(db, actor, obligation_id)
    fields = payload.model_fields_set
    changes = []
    if "owner_id" in fields:
        if payload.owner_id in (None, ""):
            ob.owner_id = None
        else:
            target = db.query(User).filter(User.id == payload.owner_id).first()
            if not target or not target.is_active:
                raise HTTPException(status_code=400, detail="Assignee not found or inactive")
            if not _company_scope_ok(db, actor, target):
                raise HTTPException(status_code=400, detail="Assignee must be in the same company")
            ob.owner_id = target.id
            db.add(Notification(
                user_id=target.id, contract_id=ob.contract_id,
                notification_type="obligation_assigned",
                title=f"Obligation assigned: {ob.title}",
                body=f"Assigned by {actor.full_name or actor.email}.",
                level="info", link="/obligations",
            ))
        changes.append("owner_id")
    if "due_date" in fields:
        if payload.due_date is not None and payload.due_date.tzinfo is None:
            payload.due_date = payload.due_date.replace(tzinfo=timezone.utc)
        ob.due_date = payload.due_date
        ob.breach_notified_at = None
        changes.append("due_date")
    if "priority" in fields:
        if payload.priority not in {"low", "medium", "high", "critical"}:
            raise HTTPException(status_code=400, detail="Invalid priority")
        ob.priority = payload.priority
        changes.append("priority")
    if "status" in fields:
        if payload.status not in {"open", "completed"}:
            raise HTTPException(status_code=400, detail="Invalid status")
        ob.status = payload.status
        if payload.status == "open":
            ob.breach_notified_at = None
        changes.append("status")
    if "recurrence_interval" in fields:
        value = (payload.recurrence_interval or "").strip().lower() or None
        if value is not None and value not in RECURRENCE_OPTIONS:
            raise HTTPException(status_code=400, detail="Invalid recurrence interval")
        ob.recurrence_interval = value
        changes.append("recurrence_interval")
    if "payment_amount" in fields:
        if payload.payment_amount is not None and payload.payment_amount < 0:
            raise HTTPException(status_code=400, detail="Payment amount must be zero or more")
        ob.payment_amount = payload.payment_amount
        changes.append("payment_amount")
    if "payment_currency" in fields:
        ob.payment_currency = (payload.payment_currency or "").strip().upper()[:8] or None
        changes.append("payment_currency")
    if "is_payment_milestone" in fields:
        ob.is_payment_milestone = bool(payload.is_payment_milestone)
        changes.append("is_payment_milestone")
    db.flush()
    audit_append(db, actor=actor, action="obligation.update", resource_type="obligation",
                 resource_id=str(ob.id), payload={"fields": changes})
    db.commit()
    db.refresh(ob)
    return ob


@router.post("/{obligation_id}/assign")
def assign_obligation(obligation_id: str, user_id: str,
                       db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user)):
    if actor.role not in MANAGER_ROLES:
        raise HTTPException(status_code=403, detail="Admin, legal or manager only")
    ob = _scoped_obligation(db, actor, obligation_id)
    target = db.query(User).filter(User.id == user_id).first()
    if not target or not target.is_active:
        raise HTTPException(status_code=400, detail="Assignee not found or inactive")
    if not _company_scope_ok(db, actor, target):
        raise HTTPException(status_code=400, detail="Assignee must be in the same company")
    ob.owner_id = target.id
    db.add(Notification(
        user_id=target.id, contract_id=ob.contract_id,
        notification_type="obligation_assigned",
        title=f"Obligation assigned: {ob.title}",
        body=f"Assigned by {actor.full_name or actor.email}.",
        level="info", link="/obligations",
    ))
    db.flush()
    audit_append(db, actor=actor, action="obligation.assign", resource_type="obligation",
                 resource_id=str(ob.id), payload={"assignee": user_id})
    db.commit()
    return {"obligation_id": str(ob.id), "assignee_id": user_id,
            "assignee_name": target.full_name or target.email}


@router.get("/renewals")
def upcoming_renewals(db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user),
                       days: int = 365):
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=days)
    q = db.query(Contract).filter(
        Contract.expiration_date.isnot(None),
        Contract.expiration_date <= horizon,
        Contract.status != "rejected",
    )
    if actor.role == "contract_user":
        q = q.filter(Contract.owner_id == actor.id)
    alerts = []
    for c in q.all():
        a = compute_renewal_alerts(c, today=now)
        if a:
            alerts.append(a)
    alerts.sort(key=lambda x: x["days_until_expiry"])
    return alerts
