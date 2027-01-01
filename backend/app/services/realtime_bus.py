"""Commit-time realtime outbox.

Services queue an event against the session while they work; nothing is pushed
until that transaction actually commits. This guarantees a socket can never
announce an operation that later rolled back.

Usage (from any service):

    from app.services.realtime_bus import queue_event
    queue_event(db, user_id, {"event": "contract_updated", "contract_id": ...})

The flush is registered on the SQLAlchemy ``Session`` class, so it covers the
API request session, background workers and scripts alike.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy import event
from sqlalchemy.orm import Session as ORMSession

logger = logging.getLogger(__name__)

_QUEUE_KEY = "realtime_events"


def queue_event(db: ORMSession, user_id: Optional[str], payload: Dict[str, Any]) -> None:
    """Queue one user-targeted event for delivery after the commit."""
    if not user_id or not isinstance(payload, dict):
        return
    db.info.setdefault(_QUEUE_KEY, []).append(
        {"user_id": str(user_id), "payload": payload}
    )


@event.listens_for(ORMSession, "after_commit")
def _flush_realtime_events(session: ORMSession) -> None:
    pending = session.info.pop(_QUEUE_KEY, None)
    if not pending:
        return
    try:
        # Imported lazily: the API layer must not be imported during ORM setup.
        from app.api.v1.websockets import dispatch_user_event
    except Exception:  # pragma: no cover - import problems must not break writes
        logger.warning("Realtime dispatch unavailable; dropping %d event(s)", len(pending))
        return

    for item in pending:
        try:
            dispatch_user_event(item["user_id"], item["payload"])
        except Exception as exc:
            logger.warning("Realtime dispatch failed (%s)", exc.__class__.__name__)


@event.listens_for(ORMSession, "after_rollback")
def _discard_realtime_events(session: ORMSession) -> None:
    # A rolled-back transaction must never announce anything.
    session.info.pop(_QUEUE_KEY, None)
