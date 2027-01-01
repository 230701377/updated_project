"""Server-side token revocation (logout).

A revoked token is stored by its ``jti`` until its expiry time. The check
runs on every authenticated request. When migration ``0031_token_revocation``
is applied, revocations are stored in table ``revoked_tokens`` so they survive
a restart and are shared by all workers. If the table is absent (old SQLite
test schema), a process-local dictionary is used instead.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models.models import RevokedToken

_lock = threading.Lock()
_memory: dict[str, float] = {}


def _table_exists(db: Session) -> bool:
    try:
        return inspect(db.get_bind()).has_table("revoked_tokens")
    except Exception:
        return False


def clear_memory() -> None:
    """Drop the process-local fallback store (tests only)."""
    with _lock:
        _memory.clear()


def _prune(now: float) -> None:
    for jti in [k for k, exp in _memory.items() if exp <= now]:
        _memory.pop(jti, None)


def revoke_token(db: Session, payload: dict, actor_id: Optional[str] = None) -> bool:
    """Revoke one decoded token. Returns True when a new jti was stored."""
    jti = payload.get("jti")
    if not jti:
        return False
    exp = payload.get("exp")
    exp_ts = float(exp) if exp else time.time() + 86400.0
    now = time.time()
    with _lock:
        _prune(now)
        if jti in _memory and _memory[jti] > now:
            return False
        _memory[jti] = exp_ts
    if _table_exists(db):
        existing = db.query(RevokedToken).filter(RevokedToken.jti == jti).first()
        if existing is None:
            db.add(RevokedToken(
                jti=str(jti),
                actor_id=str(actor_id) if actor_id else (
                    str(payload.get("sub")) if payload.get("sub") else None),
                expires_at=datetime.fromtimestamp(exp_ts, tz=timezone.utc),
            ))
            db.flush()
    return True


def is_token_revoked(db: Session, jti: Optional[str]) -> bool:
    if not jti:
        return False
    now = time.time()
    with _lock:
        _prune(now)
        if jti in _memory and _memory[jti] > now:
            return True
    if not _table_exists(db):
        return False
    try:
        row = db.query(RevokedToken).filter(RevokedToken.jti == str(jti)).first()
    except Exception:
        return False
    return row is not None
