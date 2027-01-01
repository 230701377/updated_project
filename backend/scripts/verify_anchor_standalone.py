"""Standalone verifier for signed external audit anchor files (Task F6).

No application code and no application imports. Only the Python standard
library and, when comparing with the database, ``psycopg2``.

Checks:
1. each line is a valid ``clm-audit-anchor/v1`` record;
2. the signature matches: HMAC-SHA256 with the anchor key, or Ed25519 with
   the anchor public key (the private key can stay off the server);
3. the sequence never goes backwards;
4. optional database comparison (``--database-url``):
   - the entry at the anchored sequence still exists and keeps the anchored hash
     (a rewrite of history fails here);
   - the live entry count is not smaller than the anchored count (a removed tail
     fails here);
   - a live chain longer than the anchor is reported as valid but stale
     (normal: entries were appended after the last export);
   - with ``--chain-key`` the whole chain hash is recomputed and checked.

Exit codes: 0 valid, 1 invalid, 2 could not run.

Usage:
    python scripts/verify_anchor_standalone.py --file anchor.jsonl \
        --key "$AUDIT_ANCHOR_KEY" [--database-url postgresql://...]
    python scripts/verify_anchor_standalone.py --file anchor.jsonl \
        --public-key-file anchor_public.pem [--database-url postgresql://...]
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
from datetime import timezone
from pathlib import Path

FORMAT = "clm-audit-anchor/v1"
ZERO_HASH = "0" * 64
ALG_HMAC = "hmac-sha256"
ALG_ED25519 = "ed25519"


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _digest(blob: str, key: str) -> str:
    if key:
        return hmac.new(key.encode("utf-8"), blob.encode("utf-8"), hashlib.sha256).hexdigest()
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _load_ed25519_public_key(value: str):
    """Accept a PEM public key or a base64/hex raw 32-byte public key."""
    import base64

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.serialization import load_pem_public_key

    if "BEGIN PUBLIC KEY" in value:
        return load_pem_public_key(value.encode("utf-8"))
    raw = value.strip()
    try:
        data = bytes.fromhex(raw) if len(raw) == 64 else base64.b64decode(raw)
    except Exception as exc:
        raise ValueError(f"invalid Ed25519 public key: {exc}")
    return Ed25519PublicKey.from_public_bytes(data)


def _verify_ed25519(blob: str, signature: str, public_key: str) -> bool:
    import base64

    try:
        key = _load_ed25519_public_key(public_key)
        key.verify(base64.b64decode(signature), blob.encode("utf-8"))
        return True
    except Exception:
        return False


def verify_anchor_file(path, key: str, database_url: str | None = None,
                       chain_key: str | None = None,
                       public_key: str | None = None) -> dict:
    target = Path(path)
    problems: list[str] = []
    if not target.exists():
        return {"valid": False, "records": 0, "problems": ["anchor file not found"]}
    if not key and not public_key:
        return {"valid": False, "records": 0, "problems": ["no anchor key supplied"]}

    records = []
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
            if record.get("format") != FORMAT:
                problems.append(f"line {number}: wrong format {record.get('format')!r}")
            provided = record.pop("signature", None)
            algorithm = record.get("signature_algorithm", ALG_HMAC)
            if not provided:
                problems.append(f"line {number}: missing signature")
            elif algorithm == ALG_ED25519:
                verify_with = public_key or (key if "BEGIN PUBLIC KEY" in (key or "") else None)
                if not verify_with:
                    problems.append(f"line {number}: ed25519 record needs a public key (--public-key)")
                elif not _verify_ed25519(canonical(record), provided, verify_with):
                    problems.append(f"line {number}: signature does not match the anchor public key")
            elif algorithm == ALG_HMAC:
                if not key:
                    problems.append(f"line {number}: hmac record needs the anchor key")
                else:
                    expected = _digest(canonical(record), key)
                    if not hmac.compare_digest(expected, provided):
                        problems.append(f"line {number}: signature does not match the anchor key")
            else:
                problems.append(f"line {number}: unsupported signature algorithm {algorithm!r}")
            for field in ("sequence", "entry_hash", "entry_count", "created_at"):
                if record.get(field) in (None, ""):
                    problems.append(f"line {number}: missing field {field}")
            if records and int(record.get("sequence", 0)) < int(records[-1].get("sequence", 0)):
                problems.append(f"line {number}: sequence goes backwards")
            records.append(record)

    if not records:
        problems.append("anchor file has no records")
        return {"valid": False, "records": 0, "problems": problems}

    matched = records[-1]
    result = {
        "valid": not problems,
        "records": len(records),
        "head": {k: matched.get(k) for k in (
            "sequence", "entry_hash", "entry_count", "created_at", "key_id")},
        "problems": problems,
    } if not problems else {
        "valid": False,
        "records": len(records),
        "head": {k: matched.get(k) for k in (
            "sequence", "entry_hash", "entry_count", "created_at", "key_id")},
        "problems": problems,
    }

    if database_url and not problems:
        try:
            import psycopg2
            import psycopg2.extras
        except ImportError as exc:
            raise SystemExit(f"psycopg2 is required for --database-url: {exc}")
        conn = psycopg2.connect(database_url)
        try:
            conn.set_session(readonly=True, autocommit=True)
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT count(*) AS n FROM audit_log")
                live_count = int(cur.fetchone()["n"])
                anchored_seq = int(matched["sequence"])
                cur.execute(
                    "SELECT sequence, entry_hash FROM audit_log WHERE sequence = %s",
                    (anchored_seq,),
                )
                row = cur.fetchone()
                if row is None:
                    problems.append(
                        f"anchored entry {anchored_seq} is missing: history was truncated or rewritten")
                elif str(row["entry_hash"]) != str(matched["entry_hash"]):
                    problems.append(
                        f"anchored hash does not match entry {anchored_seq}: history was rewritten")
                anchored_count = int(matched["entry_count"])
                if live_count < anchored_count:
                    problems.append(
                        f"entry count mismatch: anchor says {anchored_count}, live chain has "
                        f"{live_count} (a tail was removed)")
                elif live_count > anchored_count:
                    result["stale"] = True
                    result["stale_note"] = (
                        f"{live_count - anchored_count} entries appended after this anchor "
                        "(normal between exports)")
                result["live_entry_count"] = live_count

                if chain_key is not None:
                    cur.execute(
                        "SELECT sequence, timestamp, actor_id::text AS actor_id, actor_email, "
                        "action, resource_type, resource_id, payload, previous_hash, entry_hash "
                        "FROM audit_log ORDER BY sequence ASC"
                    )
                    rows = cur.fetchall()
                    previous = ZERO_HASH
                    expected_seq = 1
                    for r in rows:
                        ts = r["timestamp"].astimezone(timezone.utc).isoformat()
                        blob = "|".join([
                            str(int(r["sequence"])), ts,
                            str(r["actor_id"] or ""), str(r["actor_email"] or ""),
                            str(r["action"]), str(r["resource_type"] or ""),
                            str(r["resource_id"] or ""),
                            canonical(r["payload"] if r["payload"] is not None else {}),
                            previous,
                        ])
                        digest = _digest(blob, chain_key)
                        if int(r["sequence"]) != expected_seq:
                            problems.append(
                                f"sequence gap: found {r['sequence']}, expected {expected_seq}")
                            break
                        if str(r["previous_hash"]) != previous:
                            problems.append(
                                f"entry {r['sequence']}: previous_hash does not match the previous entry")
                        if digest != str(r["entry_hash"]):
                            problems.append(f"entry {r['sequence']}: entry_hash does not recompute")
                        previous = str(r["entry_hash"])
                        expected_seq += 1
                    else:
                        result["chain_recomputed"] = len(rows)
        finally:
            conn.close()

    result["valid"] = not problems
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True, help="signed anchor file (JSON lines)")
    parser.add_argument("--key", default=None, help="anchor HMAC key")
    parser.add_argument("--key-file", default=None, help="file that holds the HMAC key")
    parser.add_argument("--public-key", default=None,
                        help="Ed25519 public key (PEM, base64 or hex) for ed25519 records")
    parser.add_argument("--public-key-file", default=None,
                        help="file that holds the Ed25519 public key")
    parser.add_argument("--database-url", default=None,
                        help="optional PostgreSQL URL to compare against the live chain")
    parser.add_argument("--chain-key", default=None,
                        help="optional chain key to recompute every audit entry hash")
    parser.add_argument("--chain-key-file", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    key = args.key
    if args.key_file:
        key = Path(args.key_file).read_text(encoding="utf-8").strip()
    public_key = args.public_key
    if args.public_key_file:
        public_key = Path(args.public_key_file).read_text(encoding="utf-8").strip()
    chain_key = args.chain_key
    if args.chain_key_file:
        chain_key = Path(args.chain_key_file).read_text(encoding="utf-8").strip()

    try:
        result = verify_anchor_file(args.file, key or "", args.database_url, chain_key,
                                    public_key=public_key)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print("anchor verification:", "VALID" if result["valid"] else "INVALID")
        print("  records:", result["records"])
        if result.get("head"):
            print("  anchored sequence:", result["head"].get("sequence"),
                  "entry_count:", result["head"].get("entry_count"))
        if result.get("stale"):
            print("  note:", result.get("stale_note"))
        for problem in result.get("problems") or []:
            print("  problem:", problem)
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
