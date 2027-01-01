"""In-app notification API, backed by the notifications table.

Notifications are written inside the same transaction as the lifecycle event
they describe, so a notification can never reference an operation that failed.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import select, func, update

from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.models import Notification, User

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _serialize(n: Notification) -> dict:
    # ``body`` and ``message`` are kept for the existing customer-portal pages
    # and toasts; ``description`` is the tracking-era field name.
    text = n.description or n.body
    return {
        "id": str(n.id),
        "contract_id": str(n.contract_id) if n.contract_id else None,
        "notification_type": n.notification_type or "system",
        "title": n.title,
        "description": text,
        "body": text,
        "message": text,
        "level": n.level,
        "link": n.link,
        "is_read": bool(n.is_read),
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }


@router.get("")
def list_notifications(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
    unread_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
):
    """The caller's own notifications. Never another user's."""
    stmt = (
        select(Notification)
        .where(Notification.user_id == actor.id)
        .order_by(Notification.created_at.desc())
        .limit(limit)
    )
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    rows = db.execute(stmt).scalars().all()
    unread = (
        db.query(func.count(Notification.id))
        .filter(Notification.user_id == actor.id, Notification.is_read.is_(False))
        .scalar()
        or 0
    )
    return {
        "notifications": [_serialize(n) for n in rows],
        "total": len(rows),
        "unread_count": int(unread),
    }


@router.get("/unread-count")
def unread_count(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    count = (
        db.query(func.count(Notification.id))
        .filter(Notification.user_id == actor.id, Notification.is_read.is_(False))
        .scalar()
        or 0
    )
    return {"unread_count": int(count)}


@router.post("/{notification_id}/read")
@router.patch("/{notification_id}/read")
def mark_read(
    notification_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    n = (
        db.query(Notification)
        .filter(Notification.id == notification_id, Notification.user_id == actor.id)
        .first()
    )
    if not n:
        raise HTTPException(status_code=404, detail="Notification not found")
    n.is_read = True
    db.commit()
    db.refresh(n)
    return _serialize(n)


@router.post("/read-all")
def mark_all_read(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    db.execute(
        update(Notification)
        .where(Notification.user_id == actor.id, Notification.is_read.is_(False))
        .values(is_read=True)
    )
    db.commit()
    return {"status": "ok", "unread_count": 0}
