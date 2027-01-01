"""Independent audit verification, outside the application.

This script deliberately does **not** import the application, its settings or
its hash helpers. An auditor can copy it to another machine, point it at the
database or at an exported bundle, and check the chain with their own copy of
the algorithm. That independence is the point: a verifier that reuses the
application's code cannot prove the application is correct.

Modes
-----
``--bundle FILE``
    Verify an exported bundle (``GET /api/v1/audit/export``). Checks every entry,
    the head, the entry count, the anchor and, when an anchoring key is given,
    the HMAC signature.

``--database-url URL``
    Read ``audit_log`` and ``audit_anchors`` directly, in read-only queries, and
    recompute the chain.

Truncation
----------
A chain that is internally consistent but shorter than it should be is valid by
its own hash values. It is caught only by comparing against an anchor that lives
outside the chain. Pass ``--anchor-file`` (written by ``--write-anchor``) or use
the latest row of ``audit_anchors``. The script fails if the entry count or the
anchored hash does not match.

Exit codes: 0 = valid, 1 = invalid, 2 = could not run (missing dependency, bad
input).

Usage
-----
    python scripts/verify_audit_standalone.py --bundle audit_bundle.json \
        --anchor-key "$AUDIT_ANCHOR_KEY"
    python scripts/verify_audit_standalone.py \
        --database-url postgresql://contracts:contracts@localhost:5432/contracts \
        --hmac-key "$AUDIT_HMAC_KEY" --anchor-file anchor.json
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ZERO_HASH = "0" * 64


def canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def iso_utc(value: Any) -> str:
    """Reproduce the timestamp string used when an entry was hashed."""
    if isinstance(value, datetime):
        stamp = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).isoformat()


def entry_digest(sequence: int, timestamp: Any, actor_id: Optional[str],
                 actor_email: Optional[str], action: str,
                 resource_type: Optional[str], resource_id: Optional[str],
                 payload: Any, previous_hash: str, key: Optional[str]) -> str:
    blob = "|".join([
        str(int(sequence)),
        iso_utc(timestamp),
        str(actor_id or ""),
        str(actor_email or ""),
        str(action),
        str(resource_type or ""),
        str(resource_id or ""),
        canonical(payload if payload is not None else {}),
        previous_hash,
    ]).encode("utf-8")
    if key:
        return hmac.new(key.encode("utf-8"), blob, hashlib.sha256).hexdigest()
    return hashlib.sha256(blob).hexdigest()


def verify_entries(entries: List[Dict], key: Optional[str],
                   anchor: Optional[Dict] = None,
                   expected_count: Optional[int] = None) -> Dict:
    """Recompute every hash and compare with the stored values."""
    problems: List[str] = []
    previous = ZERO_HASH
    expected_sequence = 1
    for row in entries:
        sequence = int(row["sequence"])
        if sequence != expected_sequence:
            problems.append(
                f"sequence gap: found {sequence}, expected {expected_sequence}"
            )
            return {
                "valid": False,
                "checked": expected_sequence - 1,
                "problems": problems,
            }
        stored_previous = str(row.get("previous_hash") or "")
        if stored_previous != previous:
            problems.append(
                f"entry {sequence}: previous_hash does not match the previous entry"
            )
        recomputed = entry_digest(
            sequence, row["timestamp"], row.get("actor_id"), row.get("actor_email"),
            row.get("action"), row.get("resource_type"), row.get("resource_id"),
            row.get("payload"), previous, key,
        )
        if recomputed != str(row.get("entry_hash") or ""):
            problems.append(f"entry {sequence}: entry_hash does not recompute")
        previous = str(row.get("entry_hash") or "")
        expected_sequence += 1

    checked = expected_sequence - 1
    if expected_count is not None and checked != int(expected_count):
        problems.append(
            f"entry count mismatch: chain has {checked}, anchor says {expected_count}"
        )
    if anchor:
        sequence = int(anchor["sequence"])
        if sequence > checked:
            problems.append(
                f"anchor points at entry {sequence}, but the chain ends at {checked}"
            )
        else:
            row = entries[sequence - 1]
            if str(row.get("entry_hash")) != str(anchor["entry_hash"]):
                problems.append(
                    f"anchored hash does not match entry {sequence}: history was rewritten"
                )
    return {
        "valid": not problems,
        "checked": checked,
        "head": {"sequence": checked, "entry_hash": previous if entries else None},
        "problems": problems,
    }


def verify_signature(bundle: Dict, anchor_key: Optional[str]) -> Dict:
    signature = bundle.get("signature") or {}
    payload = signature.get("payload")
    provided = signature.get("signature")
    if not bundle.get("signed"):
        return {"signed": False, "valid": None,
                "reason": "bundle is unsigned: begin-of-chain key not configured"}
    if not anchor_key:
        return {"signed": True, "valid": None,
                "reason": "no --anchor-key supplied, signature not checked"}
    if not payload or not provided:
        return {"signed": True, "valid": False, "reason": "signature block is incomplete"}
    expected = hmac.new(anchor_key.encode("utf-8"), canonical(payload).encode("utf-8"),
                        hashlib.sha256).hexdigest()
    return {
        "signed": True,
        "valid": hmac.compare_digest(expected, provided),
        "reason": "signature matches" if hmac.compare_digest(expected, provided)
                    else "signature does not match the anchoring key",
        "key_id": signature.get("key_id"),
    }


def verify_bundle(bundle: Dict, hmac_key: Optional[str],
                  anchor_key: Optional[str]) -> Dict:
    if bundle.get("format") != "clm-audit-bundle/v1":
        return {"valid": False, "problems": [f"unknown bundle format: {bundle.get('format')}"]}
    entries = bundle.get("entries") or []
    chain = bundle.get("chain") or {}
    anchor = chain.get("anchor")
    count = chain.get("entry_count")
    result = verify_entries(entries, hmac_key, anchor, count)
    head = chain.get("head") or {}
    if entries and head.get("entry_hash") != entries[-1].get("entry_hash"):
        result["problems"].append("bundle head does not match the last entry")
        result["valid"] = False
    result["signature"] = verify_signature(bundle, anchor_key)
    if result["signature"].get("valid") is False:
        result["valid"] = False
        result["problems"].append(result["signature"]["reason"])
    result["entries"] = len(entries)
    return result


def load_database(url: str) -> Tuple[List[Dict], Optional[Dict]]:
    try:
        import psycopg2
        import psycopg2.extras
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise SystemExit(f"psycopg2 is required for --database-url: {exc}")
    connection = psycopg2.connect(url)
    try:
        connection.set_session(readonly=True, autocommit=True)
        with connection.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT sequence, timestamp, actor_id::text AS actor_id, actor_email,
                       action, resource_type, resource_id, payload,
                       previous_hash, entry_hash
                FROM audit_log
                ORDER BY sequence ASC
                """
            )
            entries = [dict(row) for row in cursor.fetchall()]
            cursor.execute(
                """
                SELECT sequence, entry_hash, created_at
                FROM audit_anchors
                ORDER BY sequence DESC, id DESC
                LIMIT 1
                """
            )
            row = cursor.fetchone()
            anchor = dict(row) if row else None
    finally:
        connection.close()
    return entries, anchor


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--bundle", help="exported bundle JSON file")
    source.add_argument("--database-url", help="PostgreSQL URL to read the audit tables")
    parser.add_argument("--hmac-key", help="chain key for a keyed chain")
    parser.add_argument("--hmac-key-file", help="file that holds the chain key")
    parser.add_argument("--anchor-key", help="separate key that signed the export")
    parser.add_argument("--anchor-key-file", help="file that holds the anchor key")
    parser.add_argument("--anchor-file", help="external anchor JSON to compare against")
    parser.add_argument("--write-anchor", help="write an external anchor JSON here")
    parser.add_argument("--json", action="store_true", help="print the full result as JSON")
    args = parser.parse_args(argv)

    hmac_key = args.hmac_key
    if args.hmac_key_file:
        hmac_key = Path(args.hmac_key_file).read_text(encoding="utf-8").strip()
    anchor_key = args.anchor_key
    if args.anchor_key_file:
        anchor_key = Path(args.anchor_key_file).read_text(encoding="utf-8").strip()
    external_anchor = None
    if args.anchor_file:
        external_anchor = json.loads(Path(args.anchor_file).read_text(encoding="utf-8"))

    if args.bundle:
        bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
        result = verify_bundle(bundle, hmac_key, anchor_key)
        if external_anchor and result.get("head"):
            if external_anchor.get("entry_hash") != result["head"].get("entry_hash"):
                result["problems"].append("chain head differs from the external anchor file")
                result["valid"] = False
    else:
        entries, db_anchor = load_database(args.database_url)
        anchor = external_anchor or (
            {"sequence": db_anchor["sequence"], "entry_hash": db_anchor["entry_hash"]}
            if db_anchor else None
        )
        expected_count = external_anchor.get("entry_count") if external_anchor else None
        result = verify_entries(entries, hmac_key, anchor, expected_count)
        result["entries"] = len(entries)

    result["source"] = args.bundle or args.database_url
    if result.get("valid") and args.write_anchor:
        head = result.get("head") or {}
        payload = {
            "sequence": head.get("sequence"),
            "entry_hash": head.get("entry_hash"),
            "entry_count": result.get("entries") or result.get("checked"),
            "written_at": datetime.now(timezone.utc).isoformat(),
            "source": result.get("source"),
        }
        Path(args.write_anchor).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        result["anchor_written"] = args.write_anchor

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        state = "VALID" if result.get("valid") else "INVALID"
        print(f"audit verification: {state}")
        print(f"  entries checked: {result.get('entries') or result.get('checked')}")
        signature = result.get("signature")
        if signature:
            print(f"  signature: {signature.get('reason')}")
        for problem in result.get("problems") or []:
            print(f"  problem: {problem}")
        if result.get("anchor_written"):
            print(f"  external anchor written: {result['anchor_written']}")
    return 0 if result.get("valid") else 1


if __name__ == "__main__":
    sys.exit(main())
