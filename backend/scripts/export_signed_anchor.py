"""Export a signed external anchor for the audit chain (Task F6).

Writes one JSON-lines file outside the database with:

* the chain head sequence and entry hash,
* the entry count,
* the creation timestamp (UTC),
* the latest database anchor values,
* an HMAC-SHA256 signature made with the separate anchor key
  (``AUDIT_ANCHOR_KEY``, never the chain key ``AUDIT_HMAC_KEY``).

Store the file on another machine or in WORM/off-site storage. A database
administrator who rewrites the chain and the database anchor together still
changes the hash recorded here, so the copy outside the database detects it.

The export only reads the database. It refuses to write unsigned files.
Verification without application code: ``scripts/verify_anchor_standalone.py``.

Usage (from backend/):
    AUDIT_ANCHOR_KEY=... .venv/Scripts/python.exe scripts/export_signed_anchor.py \
        --out-dir ../external_anchors
    .venv/Scripts/python.exe scripts/export_signed_anchor.py --db-url URL --key KEY \
        --out-dir DIR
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

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

ANCHOR_FORMAT = "clm-audit-anchor/v1"
ALG_HMAC = "hmac-sha256"
ALG_ED25519 = "ed25519"


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def build_anchor_record(db_url: str, key_id: str = "anchor-1") -> dict:
    from sqlalchemy import create_engine, text

    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            head = conn.execute(
                text("SELECT sequence, entry_hash, timestamp FROM audit_log "
                     "ORDER BY sequence DESC LIMIT 1")
            ).first()
            if head is None:
                raise RuntimeError("the audit log is empty; nothing to anchor")
            count = int(conn.execute(text("SELECT count(*) FROM audit_log")).scalar() or 0)
            anchor = conn.execute(
                text("SELECT sequence, entry_hash FROM audit_anchors "
                     "ORDER BY sequence DESC, id DESC LIMIT 1")
            ).first()
    finally:
        engine.dispose()
    return {
        "format": ANCHOR_FORMAT,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "sequence": int(head[0]),
        "entry_hash": str(head[1]),
        "entry_count": count,
        "head_timestamp": head[2].isoformat() if head[2] else None,
        "anchor_sequence": int(anchor[0]) if anchor else None,
        "anchor_entry_hash": str(anchor[1]) if anchor else None,
        "key_id": key_id or "anchor-1",
    }


def sign_record(record: dict, key: str, algorithm: str = ALG_HMAC) -> dict:
    """Sign one anchor record.

    ``hmac-sha256`` uses a shared secret. ``ed25519`` uses a PEM private key so
    the signing key can stay with an external auditor; the server needs only
    the matching public key to verify the file.
    """
    signed = dict(record)
    signed["signature_algorithm"] = algorithm
    payload = canonical(signed).encode("utf-8")
    if algorithm == ALG_ED25519:
        import base64

        from cryptography.hazmat.primitives.serialization import load_pem_private_key

        private = load_pem_private_key(key.encode("utf-8"), password=None)
        signature = private.sign(payload)
        signed["signature"] = base64.b64encode(signature).decode("ascii")
    elif algorithm == ALG_HMAC:
        signed["signature"] = hmac.new(key.encode("utf-8"), payload,
                                       hashlib.sha256).hexdigest()
    else:
        raise ValueError(f"unsupported signature algorithm: {algorithm}")
    return signed


def default_db_url() -> str:
    env_url = os.getenv("DATABASE_URL")
    if env_url:
        return env_url.replace("postgresql+psycopg2://", "postgresql://")
    from app.core.config import settings

    return settings.DATABASE_URL.replace("postgresql+psycopg2://", "postgresql://")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-url", default=None, help="database URL (default: DATABASE_URL/settings)")
    parser.add_argument("--out-dir", default="storage/external_anchors",
                        help="folder outside the database to store the anchor file")
    parser.add_argument("--file", default=None, help="explicit output file path")
    parser.add_argument("--key", default=None,
                        help="anchor signing key (default: env AUDIT_ANCHOR_KEY)")
    parser.add_argument("--key-file", default=None, help="file that holds the anchor key")
    parser.add_argument("--chain-key", default=None,
                        help="chain key for the separation check (default: env AUDIT_HMAC_KEY)")
    parser.add_argument("--key-id", default="anchor-1")
    parser.add_argument("--algorithm", choices=[ALG_HMAC, ALG_ED25519],
                        default=ALG_HMAC,
                        help="hmac-sha256 (shared secret) or ed25519 (PEM private key held off-server)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    key = args.key
    if args.key_file:
        key = Path(args.key_file).read_text(encoding="utf-8").strip()
    if key is None:
        key = os.getenv("AUDIT_ANCHOR_KEY", "")
    if not key:
        print("error: no anchor key. Set AUDIT_ANCHOR_KEY or pass --key/--key-file.",
              file=sys.stderr)
        return 2
    chain_key = args.chain_key if args.chain_key is not None else os.getenv("AUDIT_HMAC_KEY", "")
    if args.algorithm == ALG_HMAC and chain_key and chain_key == key:
        print("error: the anchor key must be different from the audit chain key.",
              file=sys.stderr)
        return 2

    db_url = args.db_url or default_db_url()
    try:
        record = build_anchor_record(db_url, key_id=args.key_id)
    except Exception as exc:
        print(f"error: could not read the audit chain: {exc}", file=sys.stderr)
        return 2
    try:
        signed = sign_record(record, key, algorithm=args.algorithm)
    except Exception as exc:
        print(f"error: could not sign the anchor record: {exc}", file=sys.stderr)
        return 2

    if args.file:
        target = Path(args.file)
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = (Path(args.out_dir)
                  / f"audit_anchor_{stamp}_seq{record['sequence']}_n{record['entry_count']}.jsonl")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(signed, sort_keys=True, default=str) + "\n")
        handle.flush()
        os.fsync(handle.fileno())

    result = {
        "exported": True,
        "file": str(target),
        "file_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "record": {k: record[k] for k in (
            "format", "created_at", "sequence", "entry_hash", "entry_count",
            "anchor_sequence", "anchor_entry_hash", "key_id")},
        "signed": True,
        "signature_algorithm": args.algorithm,
        "note": "Keep this file outside the database host (another machine or WORM storage).",
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"wrote signed anchor: {target}")
        print(f"  sequence={record['sequence']} entry_count={record['entry_count']} "
              f"head={record['entry_hash'][:16]}...")
        print("Next: copy it off-site and run scripts/verify_anchor_standalone.py to check it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
