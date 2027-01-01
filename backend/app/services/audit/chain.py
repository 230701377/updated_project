"""Tamper-evident audit log using a SHA-256 hash chain.

Each row contains the SHA-256 of (sequence || timestamp || actor || action ||
resource_type || resource_id || payload_json || previous_hash). Any tampering
breaks the chain.
"""
import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Optional, Dict, Any

from sqlalchemy.orm import Session
from sqlalchemy import select, text

from app.core.config import settings
from app.models.models import AuditLog, AuditAnchor

# Transaction-scoped advisory lock that serialises appends from concurrent
# requests, workers and processes on the single audit chain.
_AUDIT_LOCK_KEY = 0x434C4D41  # "CLMA"


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _digest(blob: bytes) -> str:
    """HMAC-SHA256 when a key is configured, plain SHA-256 otherwise.

    A keyed chain cannot be recomputed by someone who can write the table but
    does not hold the key. Enabling the key on an existing chain changes every
    digest, so the operator must re-anchor (or start a new chain) deliberately.
    """
    key = (settings.AUDIT_HMAC_KEY or "").encode("utf-8")
    if key:
        return hmac.new(key, blob, hashlib.sha256).hexdigest()
    return hashlib.sha256(blob).hexdigest()


def _hash_entry(sequence: int, ts: datetime, actor_id: Optional[str],
                actor_email: Optional[str], action: str,
                resource_type: Optional[str], resource_id: Optional[str],
                payload: Any, previous_hash: str) -> str:
    blob = "|".join([
        str(sequence),
        ts.astimezone(timezone.utc).isoformat(),
        str(actor_id or ""),
        str(actor_email or ""),
        str(action),
        str(resource_type or ""),
        str(resource_id or ""),
        _canonical(payload),
        previous_hash,
    ]).encode("utf-8")
    return _digest(blob)


def _lock_chain(db: Session) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _AUDIT_LOCK_KEY})


def _latest_entry(db: Session) -> Optional[AuditLog]:
    last = db.execute(select(AuditLog).order_by(AuditLog.sequence.desc()).limit(1)).scalar_one_or_none()
    # autoflush is disabled on SessionLocal, so entries appended earlier in this
    # same transaction are still pending and invisible to the query above.
    pending = [entry for entry in db.new if isinstance(entry, AuditLog)]
    if pending:
        newest = max(pending, key=lambda entry: entry.sequence)
        if last is None or newest.sequence > last.sequence:
            return newest
    return last


def next_sequence(db: Session) -> int:
    last = _latest_entry(db)
    return (last.sequence + 1) if last else 1


def append(db: Session, *, actor, action: str, resource_type: Optional[str] = None,
           resource_id: Optional[str] = None, payload: Optional[Dict[str, Any]] = None,
           ip_address: Optional[str] = None, user_agent: Optional[str] = None,
           commit: bool = True) -> AuditLog:
    payload = payload or {}
    _lock_chain(db)
    last = _latest_entry(db)
    seq = (last.sequence + 1) if last else 1
    prev_hash = last.entry_hash if last else "0" * 64
    ts = datetime.now(timezone.utc)
    actor_id = str(getattr(actor, "id", None)) if actor else None
    actor_email = getattr(actor, "email", None) if actor else None
    digest = _hash_entry(seq, ts, actor_id, actor_email, action,
                          resource_type, resource_id, payload, prev_hash)
    entry = AuditLog(
        sequence=seq,
        timestamp=ts,
        actor_id=actor_id,
        actor_email=actor_email,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        ip_address=ip_address,
        user_agent=user_agent,
        payload=payload,
        previous_hash=prev_hash,
        entry_hash=digest,
    )
    db.add(entry)
    if commit:
        db.commit()
    return entry


def get_recent_entries(db: Session, *, actor_id: Optional[str] = None,
                       resource_type: Optional[str] = None,
                       resource_id: Optional[str] = None,
                       limit: int = 50) -> list[Dict[str, Any]]:
    """Get recent audit log entries with optional filtering.

    Returns a list of audit entries as dictionaries for the customer
    activity timeline.
    """
    query = select(AuditLog).order_by(AuditLog.timestamp.desc())
    if actor_id:
        query = query.where(AuditLog.actor_id == actor_id)
    if resource_type:
        query = query.where(AuditLog.resource_type == resource_type)
    if resource_id:
        query = query.where(AuditLog.resource_id == resource_id)
    query = query.limit(limit)
    rows = db.execute(query).scalars().all()
    return [
        {
            "id": str(row.id),
            "sequence": row.sequence,
            "timestamp": row.timestamp,
            "actor_id": row.actor_id,
            "actor_email": row.actor_email,
            "action": row.action,
            "resource_type": row.resource_type,
            "resource_id": row.resource_id,
            "payload": row.payload or {},
        }
        for row in rows
    ]


def verify_rows(rows) -> Dict[str, Any]:
    """Verify an ordered row list without touching the database.

    ``rows`` may be ORM rows or simple objects with the same attributes. Keeping
    the algorithm here lets the tamper tests cover edited, deleted, reordered and
    truncated chains on any platform, with no real audit data involved.
    """
    prev = "0" * 64
    expected_seq = 1
    for row in rows:
        if row.sequence != expected_seq:
            return {"valid": False, "broken_at_sequence": row.sequence,
                    "total_entries": len(rows),
                    "message": f"Sequence gap detected at {row.sequence} (expected {expected_seq})."}
        digest = _hash_entry(row.sequence, row.timestamp, str(row.actor_id) if row.actor_id else None,
                              row.actor_email, row.action, row.resource_type, row.resource_id,
                              row.payload, prev)
        if digest != row.entry_hash or row.previous_hash != prev:
            return {"valid": False, "broken_at_sequence": row.sequence,
                    "total_entries": len(rows),
                    "message": "Hash chain integrity violation detected."}
        prev = row.entry_hash
        expected_seq += 1
    return {"valid": True, "total_entries": len(rows),
            "message": "Audit log hash chain is intact."}


def verify_chain(db: Session) -> Dict[str, Any]:
    rows = db.execute(select(AuditLog).order_by(AuditLog.sequence.asc())).scalars().all()
    return verify_rows(rows)


def chain_head(db: Session) -> Optional[AuditLog]:
    """Return the newest entry (the value that should be anchored)."""
    return _latest_entry(db)


def verify_anchor(db: Session) -> Dict[str, Any]:
    """Compare the chain against the most recently published head.

    An anchor is a (sequence, entry_hash) pair written outside the audit table.
    If the entry at that sequence no longer hashes to the anchored value, the
    chain below the anchor was rewritten, which an internal-only hash chain
    cannot otherwise reveal.
    """
    anchor = db.execute(
        select(AuditAnchor).order_by(AuditAnchor.sequence.desc(), AuditAnchor.id.desc()).limit(1)
    ).scalar_one_or_none()
    if anchor is None:
        return {"anchored": False, "anchor_matches": None,
                "message": "No published chain head yet."}
    row = db.execute(
        select(AuditLog).where(AuditLog.sequence == anchor.sequence)
    ).scalar_one_or_none()
    matches = row is not None and row.entry_hash == anchor.entry_hash
    return {
        "anchored": True,
        "anchor_matches": matches,
        "anchored_sequence": anchor.sequence,
        "anchored_hash": anchor.entry_hash,
        "anchored_at": anchor.created_at,
        "message": ("Anchored head matches the audit chain."
                    if matches else
                    "Anchored head does not match: history was rewritten below the anchor."),
    }
