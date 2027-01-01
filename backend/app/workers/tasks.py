"""Background tasks."""
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlalchemy.orm import Session
from sqlalchemy import select

from app.workers.celery_app import celery_app
from app.core.config import settings
from app.db.session import SessionLocal
from app.models.models import (
    Contract, Approval, Notification, User, Obligation, ApprovalDelegation,
)


def _session() -> Session:
    return SessionLocal()


@celery_app.task(name="app.workers.tasks.audit_anchor_daily")
def audit_anchor_daily():
    """Append today's signed audit head to the external anchor file.

    The file lives outside the database. Ship it to off-site or WORM storage so
    a database-only rewrite or a removed tail is visible to an auditor.
    """
    from app.services.audit.external_anchor import append_anchor_record

    db = _session()
    try:
        record = append_anchor_record(db, settings.AUDIT_ANCHOR_FILE)
        return {"sequence": record["sequence"], "entry_count": record["entry_count"],
                "file": settings.AUDIT_ANCHOR_FILE}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.renewal_sweep")
def renewal_sweep(days: int = 60):
    """Notify owners when a contract's renewal notice deadline is within `days`."""
    db = _session()
    try:
        now = datetime.now(timezone.utc)
        horizon = now + timedelta(days=days)
        rows = db.query(Contract).filter(
            Contract.expiration_date.isnot(None),
            Contract.expiration_date <= horizon,
        ).all()
        for c in rows:
            notice_due = c.expiration_date - timedelta(days=c.renewal_notice_days or 60)
            if notice_due > now:
                continue
            owner_id = c.owner_id
            existing = db.query(Notification).filter(
                Notification.user_id == owner_id,
                Notification.title.like(f"%{c.title[:30]}%"),
                Notification.link == f"/contracts/{c.id}",
            ).first()
            if existing:
                continue
            db.add(Notification(
                user_id=owner_id,
                title=f"Renewal action required: {c.title}",
                body=(f"Contract expires on {c.expiration_date.strftime('%Y-%m-%d')}. "
                      f"Auto-renew: {c.auto_renew}. Please take action."),
                level="warning",
                link=f"/contracts/{c.id}",
            ))
        db.commit()
        return {"contracts_evaluated": len(rows)}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.approval_overdue_sweep")
def approval_overdue_sweep():
    db = _session()
    try:
        now = datetime.now(timezone.utc)
        rows = db.query(Approval).filter(
            Approval.decision == "pending",
            Approval.superseded_at.is_(None),
            Approval.due_at < now,
        ).all()
        escalated = 0
        for ap in rows:
            if not ap.assignee_id:
                continue
            existing = db.query(Notification).filter(
                Notification.user_id == ap.assignee_id,
                Notification.contract_id == ap.contract_id,
                Notification.title.like("Approval overdue%"),
            ).first()
            if not existing:
                db.add(Notification(
                    user_id=ap.assignee_id, contract_id=ap.contract_id,
                    notification_type="approval_overdue",
                    title=f"Approval overdue: step {ap.step_name}",
                    body="This approval step is past its SLA. Please act or escalate.",
                    level="error",
                    link="/approvals",
                ))
            # Escalate to active admins once per overdue step.
            admins = db.query(User).filter(User.role == "admin",
                                           User.is_active == True).all()
            for admin in admins:
                if str(admin.id) == str(ap.assignee_id):
                    continue
                esc = db.query(Notification).filter(
                    Notification.user_id == admin.id,
                    Notification.contract_id == ap.contract_id,
                    Notification.title == f"Escalation: approval overdue ({ap.step_name})",
                ).first()
                if esc:
                    continue
                db.add(Notification(
                    user_id=admin.id, contract_id=ap.contract_id,
                    notification_type="approval_escalation",
                    title=f"Escalation: approval overdue ({ap.step_name})",
                    body=(f"Step '{ap.step_name}' on contract {ap.contract_number or ap.contract_id} "
                          "is past its SLA and still pending."),
                    level="error",
                    link="/approvals",
                ))
                escalated += 1
        db.commit()
        return {"overdue": len(rows), "escalated": escalated}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.obligation_breach_sweep")
def obligation_breach_sweep():
    """Notify owners once when an open obligation passes its due date."""
    db = _session()
    try:
        now = datetime.now(timezone.utc)
        rows = db.query(Obligation).filter(
            Obligation.status != "completed",
            Obligation.due_date.isnot(None),
            Obligation.due_date < now,
            Obligation.breach_notified_at.is_(None),
        ).all()
        for ob in rows:
            contract = db.query(Contract).filter(Contract.id == ob.contract_id).first()
            recipient = ob.owner_id or (contract.owner_id if contract else None)
            if recipient:
                kind = "payment milestone" if ob.is_payment_milestone else "obligation"
                amount = ""
                if ob.payment_amount is not None:
                    amount = f" Amount: {ob.payment_currency or ''} {ob.payment_amount:,.2f}."
                db.add(Notification(
                    user_id=recipient, contract_id=ob.contract_id,
                    notification_type="obligation_breach",
                    title=f"Breach alert: overdue {kind}: {ob.title}",
                    body=(f"Due date {ob.due_date.strftime('%Y-%m-%d')} has passed and the "
                          f"{kind} is still open.{amount} Please act or update the due date."),
                    level="error",
                    link="/obligations",
                ))
            ob.breach_notified_at = now
        db.commit()
        return {"breaches_notified": len(rows)}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.delegation_expiry_sweep")
def delegation_expiry_sweep():
    """End expired delegations and return open approvals to the delegator."""
    db = _session()
    try:
        now = datetime.now(timezone.utc)
        rows = db.query(ApprovalDelegation).filter(
            ApprovalDelegation.is_active == True,
            ApprovalDelegation.ends_at.isnot(None),
            ApprovalDelegation.ends_at <= now,
        ).all()
        restored_total = 0
        for row in rows:
            ids = list(row.reassigned_approval_ids or [])
            if ids:
                for ap in db.query(Approval).filter(Approval.id.in_(ids)).all():
                    if (ap.superseded_at is None
                            and ap.decision in ("pending", "not_started")
                            and str(ap.assignee_id) == str(row.delegatee_id)):
                        ap.assignee_id = row.delegator_id
                        restored_total += 1
            row.is_active = False
            row.reassigned_approval_ids = []
            db.add(Notification(
                user_id=row.delegator_id,
                notification_type="delegation_expired",
                title="Your approval delegation has ended",
                body="Open approval steps were returned to you.",
                level="info", link="/approvals",
            ))
            db.add(Notification(
                user_id=row.delegatee_id,
                notification_type="delegation_expired",
                title="Approval delegation ended",
                body="Your temporary approval cover has ended.",
                level="info", link="/approvals",
            ))
        db.commit()
        return {"delegations_ended": len(rows), "approvals_restored": restored_total}
    finally:
        db.close()
