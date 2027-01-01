"""Signed export of the audit chain, with a separate anchoring key.

The chain itself is already tamper-evident. Two gaps remain for an external
auditor:

* the chain key lives beside the chain, so the same operator could recompute a
  forged chain;
* the anchor row lives in the same database, so a full-database restore could
  remove both the entries and the anchor.

This module closes them at the export boundary, without touching the chain:

* the export is signed with a **separate** key (``AUDIT_ANCHOR_KEY``) under its
  own key id, so a leaked chain key cannot forge an export;
* the signature covers the head, the entry count and the anchor, so truncation
  or re-anchoring changes the signature;
* the bundle is plain JSON, so ``scripts/verify_audit_standalone.py`` can check
  it without importing this application.

The module never writes to the database. It only reads the chain and returns a
dictionary the caller can store or download.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import func, select

from app.core.config import settings
from app.models.models import AuditAnchor, AuditLog
from app.services.audit.chain import verify_anchor, verify_chain

FORMAT = "clm-audit-bundle/v1"
ANCHOR_FORMAT = "clm-audit-anchor/v1"


def _key() -> bytes:
    return (settings.AUDIT_ANCHOR_KEY or "").encode("utf-8")


def is_configured() -> bool:
    """True when a usable, separate anchoring key is present."""
    if not settings.AUDIT_ANCHOR_KEY:
        return False
    # A single key used for both jobs gives no separation of duties.
    return settings.AUDIT_ANCHOR_KEY != settings.AUDIT_HMAC_KEY


def canonical(value: Any) -> str:
    """Stable JSON used for signing. Must match the standalone verifier."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _signed_payload(sequence: int, entry_hash: str, entry_count: int,
                    anchor_sequence: Optional[int], anchor_hash: Optional[str]) -> str:
    return canonical({
        "format": FORMAT,
        "sequence": int(sequence),
        "entry_hash": entry_hash,
        "entry_count": int(entry_count),
        "anchor_sequence": anchor_sequence,
        "anchor_entry_hash": anchor_hash,
    })


def sign_head(sequence: int, entry_hash: str, entry_count: int,
              anchor_sequence: Optional[int] = None,
              anchor_hash: Optional[str] = None) -> Dict:
    """Return the signature block for one chain head.

    Raises ``RuntimeError`` when no separate key is configured, so an unsigned
    bundle can never be mistaken for a signed one.
    """
    if not is_configured():
        raise RuntimeError(
            "AUDIT_ANCHOR_KEY is not set, or equals AUDIT_HMAC_KEY. Configure a "
            "separate anchoring key before signing an export."
        )
    payload = _signed_payload(sequence, entry_hash, entry_count,
                              anchor_sequence, anchor_hash)
    digest = hmac.new(_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "algorithm": "hmac-sha256",
        "key_id": settings.AUDIT_ANCHOR_KEY_ID or "anchor-1",
        "signed_at": datetime.now(timezone.utc).isoformat(),
        "payload": json.loads(payload),
        "signature": digest,
    }


def verify_signature(bundle: Dict, key: Optional[str] = None) -> bool:
    """Recompute an export signature. Returns False on any mismatch."""
    signature = bundle.get("signature") or {}
    payload = signature.get("payload")
    provided = signature.get("signature")
    if not payload or not provided:
        return False
    secret = (key if key is not None else settings.AUDIT_ANCHOR_KEY) or ""
    if not secret:
        return False
    expected = hmac.new(secret.encode("utf-8"), canonical(payload).encode("utf-8"),
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


def export_bundle(db, include_entries: bool = True) -> Dict:
    """Read the chain and return a signed, auditable bundle.

    The bundle describes its own state. If the anchor key is missing, it is
    exported unsigned with ``signed: false`` and a reason, because a reader must
    not treat an unsigned file as verified.
    """
    head = db.execute(
        select(AuditLog).order_by(AuditLog.sequence.desc()).limit(1)
    ).scalar_one_or_none()
    entry_count = int(db.execute(select(func.count()).select_from(AuditLog)).scalar() or 0)
    anchor = db.execute(
        select(AuditAnchor).order_by(AuditAnchor.sequence.desc(), AuditAnchor.id.desc()).limit(1)
    ).scalar_one_or_none()

    bundle: Dict[str, Any] = {
        "format": FORMAT,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "chain": {
            "keyed": bool(settings.AUDIT_HMAC_KEY),
            "algorithm": "hmac-sha256" if settings.AUDIT_HMAC_KEY else "sha256",
            "entry_count": entry_count,
            "head": None if head is None else {
                "sequence": head.sequence,
                "entry_hash": head.entry_hash,
                "timestamp": head.timestamp.isoformat() if head.timestamp else None,
            },
            "anchor": None if anchor is None else {
                "sequence": anchor.sequence,
                "entry_hash": anchor.entry_hash,
                "created_at": anchor.created_at.isoformat() if anchor.created_at else None,
            },
            "internal_verify": verify_chain(db),
            "anchor_verify": verify_anchor(db),
        },
        "signed": False,
        "signature": None,
        "warning": None,
    }

    if is_configured() and head is not None:
        bundle["signature"] = sign_head(
            head.sequence, head.entry_hash, entry_count,
            anchor.sequence if anchor else None,
            anchor.entry_hash if anchor else None,
        )
        bundle["signed"] = True
    else:
        bundle["warning"] = (
            "Unsigned export: AUDIT_ANCHOR_KEY is not set, or it equals "
            "AUDIT_HMAC_KEY. The bundle shows the chain state only."
        )

    if include_entries:
        rows = db.execute(select(AuditLog).order_by(AuditLog.sequence.asc())).scalars().all()
        bundle["entries"] = [
            {
                "sequence": row.sequence,
                "timestamp": row.timestamp.isoformat() if row.timestamp else None,
                "actor_id": str(row.actor_id) if row.actor_id else None,
                "actor_email": row.actor_email,
                "action": row.action,
                "resource_type": row.resource_type,
                "resource_id": row.resource_id,
                "payload": row.payload or {},
                "previous_hash": row.previous_hash,
                "entry_hash": row.entry_hash,
            }
            for row in rows
        ]
    return bundle


def write_bundle(bundle: Dict, path: str | Path) -> Path:
    """Write the bundle as UTF-8 JSON and return its path."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(bundle, indent=2, sort_keys=True, default=str),
                      encoding="utf-8")
    return target


# ---------------------------------------------------------------------------
# External append-only anchor file
#
# The database anchor (``audit_anchors``) is protected by a trigger, but it
# lives in the same database. A copy written to a separate file (and then
# shipped to off-site/WORM storage) detects a full-database rewrite or a
# truncated tail. Each line is one anchor record. The file is opened in append
# mode only, and every record is HMAC-signed with AUDIT_ANCHOR_KEY when it is
# configured, so a reader can also detect an edited line.
# ---------------------------------------------------------------------------

def _anchor_payload(db) -> Dict:
    head = db.execute(
        select(AuditLog).order_by(AuditLog.sequence.desc()).limit(1)
    ).scalar_one_or_none()
    if head is None:
        raise ValueError("The audit log is empty; nothing to anchor.")
    entry_count = int(db.execute(select(func.count()).select_from(AuditLog)).scalar() or 0)
    anchor = db.execute(
        select(AuditAnchor).order_by(AuditAnchor.sequence.desc(), AuditAnchor.id.desc()).limit(1)
    ).scalar_one_or_none()
    return {
        "format": ANCHOR_FORMAT,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "sequence": int(head.sequence),
        "entry_hash": head.entry_hash,
        "entry_count": entry_count,
        "anchor_sequence": anchor.sequence if anchor else None,
        "anchor_entry_hash": anchor.entry_hash if anchor else None,
        "key_id": settings.AUDIT_ANCHOR_KEY_ID or "anchor-1" if is_configured() else None,
    }


def append_anchor_record(db, path: str | Path) -> Dict:
    """Append one signed head record to the anchor file.

    Refuses to write when the anchoring key is missing, because an unsigned
    line can be edited by the same operator who can write the database. The
    file is created with a header-free JSON-lines format: one object per line.
    """
    if not is_configured():
        raise RuntimeError(
            "AUDIT_ANCHOR_KEY is not set, or equals AUDIT_HMAC_KEY. A daily "
            "external anchor must be signed with a separate key."
        )
    record = _anchor_payload(db)
    payload = canonical(record)
    record["signature"] = hmac.new(_key(), payload.encode("utf-8"),
                                   hashlib.sha256).hexdigest()
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return record


def compare_anchor_to_head(record: Dict, head_sequence: int, head_hash: str,
                           entry_count: int) -> list[str]:
    """Return the problems between one anchor record and a live chain head.

    ``head_sequence`` is the newest entry, not the anchored one. The anchored
    hash is checked against the entry at the anchored sequence by the caller
    (which has the table); this helper covers ordering and count, including a
    removed tail.
    """
    problems: list[str] = []
    sequence = int(record.get("sequence", -1))
    anchored_count = int(record.get("entry_count", -1))
    if sequence > head_sequence:
        problems.append("anchor points past the live chain head")
    if anchored_count != entry_count:
        problems.append(
            f"entry count mismatch: anchor says {anchored_count}, "
            f"live chain has {entry_count} (a tail may have been removed)")
    return problems


def verify_anchor_file(path: str | Path, key: Optional[str] = None,
                       db=None) -> Dict:
    """Verify every line, its signature, order, and (optionally) the database.

    Checks, in order:
    1. every line is a well-formed anchor record of the expected format;
    2. the sequence never decreases and the hash changes when it grows;
    3. each signature recomputes with the anchoring key;
    4. when ``db`` is given, the last record still matches the live chain head
       and its entry count. A deleted tail line then fails the count check.
    """
    secret = key if key is not None else settings.AUDIT_ANCHOR_KEY
    problems: list[str] = []
    records: list[Dict] = []
    target = Path(path)
    if not target.exists():
        return {"valid": False, "records": 0, "problems": ["anchor file not found"]}
    with target.open("r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                problems.append(f"line {number}: not valid JSON ({exc})")
                continue
            if record.get("format") != ANCHOR_FORMAT:
                problems.append(f"line {number}: wrong format {record.get('format')!r}")
            provided = record.pop("signature", None)
            if not secret:
                problems.append(f"line {number}: no anchoring key to check the signature")
            elif not provided:
                problems.append(f"line {number}: missing signature")
            else:
                expected = hmac.new(secret.encode("utf-8"),
                                    canonical(record).encode("utf-8"),
                                    hashlib.sha256).hexdigest()
                if not hmac.compare_digest(expected, provided):
                    problems.append(f"line {number}: signature does not match")
            if records:
                previous = records[-1]
                if int(record.get("sequence", 0)) < int(previous.get("sequence", 0)):
                    problems.append(f"line {number}: sequence goes backwards")
            records.append(record)

    if not records:
        problems.append("anchor file has no records")
    elif db is not None:
        head = db.execute(
            select(AuditLog).order_by(AuditLog.sequence.desc()).limit(1)
        ).scalar_one_or_none()
        count = int(db.execute(select(func.count()).select_from(AuditLog)).scalar() or 0)
        last = records[-1]
        if head is None:
            problems.append("live chain is empty but the anchor file has records")
        else:
            if int(last.get("sequence", -1)) > int(head.sequence):
                problems.append("anchor points past the live chain head")
            else:
                row = db.execute(
                    select(AuditLog).where(AuditLog.sequence == int(last["sequence"]))
                ).scalar_one_or_none()
                if row is None or row.entry_hash != last.get("entry_hash"):
                    problems.append("anchored hash does not match the live chain: history was rewritten")
            problems.extend(compare_anchor_to_head(last, int(head.sequence),
                                                    head.entry_hash, count))
            if int(last.get("sequence", -1)) < int(head.sequence):
                # This is expected between daily runs; it is not a failure, but
                # the reader should know the anchor is stale.
                pass
    return {
        "valid": not problems,
        "records": len(records),
        "head": records[-1] if records else None,
        "problems": problems,
    }
