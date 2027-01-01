"""Tests for the independent audit verifier.

The point of these tests is that the verifier *disagrees* with a tampered chain
and with a wrong anchor. They also check that the verifier reproduces the
application's hash for the same rows, which is the one thing a second
implementation can get wrong.
"""
import hashlib
import hmac
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND_ROOT / "scripts" / "verify_audit_standalone.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("verify_audit_standalone", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _entries(count=3):
    from app.services.audit.chain import _hash_entry

    stamp = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    previous = "0" * 64
    rows = []
    for sequence in range(1, count + 1):
        payload = {"n": sequence}
        digest = _hash_entry(sequence, stamp, "user-1", "user@example.com", "test.action",
                             "contract", f"c{sequence}", payload, previous)
        rows.append({
            "sequence": sequence,
            "timestamp": stamp.isoformat(),
            "actor_id": "user-1",
            "actor_email": "user@example.com",
            "action": "test.action",
            "resource_type": "contract",
            "resource_id": f"c{sequence}",
            "payload": payload,
            "previous_hash": previous,
            "entry_hash": digest,
        })
        previous = digest
    return rows


def test_intact_chain_is_valid():
    module = _load_module()
    rows = _entries()
    result = module.verify_entries(rows, None)
    assert result["valid"] is True
    assert result["checked"] == 3


def test_payload_tampering_is_detected():
    module = _load_module()
    rows = _entries()
    rows[1]["payload"] = {"n": 2, "injected": True}
    result = module.verify_entries(rows, None)
    assert result["valid"] is False
    assert any("entry 2" in problem for problem in result["problems"])


def test_deleted_entry_is_detected_as_a_gap():
    module = _load_module()
    rows = _entries()
    del rows[1]
    result = module.verify_entries(rows, None)
    assert result["valid"] is False
    assert any("gap" in problem for problem in result["problems"])


def test_anchor_mismatch_is_detected():
    module = _load_module()
    rows = _entries()
    result = module.verify_entries(
        rows, None, anchor={"sequence": 1, "entry_hash": "f" * 64}
    )
    assert result["valid"] is False
    assert any("rewritten" in problem for problem in result["problems"])


def test_truncation_against_an_anchor_count_is_detected():
    module = _load_module()
    rows = _entries()
    result = module.verify_entries(rows[:2], None, expected_count=3)
    assert result["valid"] is False
    assert any("count mismatch" in problem for problem in result["problems"])


def test_keyed_chain_verifies_with_the_key_and_fails_without_it():
    module = _load_module()
    key = "chain-key"
    rows = _entries()
    # Recompute the chain with a key.
    blob_rows = []
    previous = "0" * 64
    for row in rows:
        blob = "|".join([
            str(row["sequence"]), module.iso_utc(row["timestamp"]), row["actor_id"],
            row["actor_email"], row["action"], row["resource_type"],
            row["resource_id"], module.canonical(row["payload"]), previous,
        ]).encode("utf-8")
        digest = hmac.new(key.encode(), blob, hashlib.sha256).hexdigest()
        blob_rows.append({**row, "previous_hash": previous, "entry_hash": digest})
        previous = digest
    assert module.verify_entries(blob_rows, key)["valid"] is True
    assert module.verify_entries(blob_rows, None)["valid"] is False


def test_bundle_signature_binds_head_count_and_anchor():
    module = _load_module()
    rows = _entries()
    anchor = {"sequence": 3, "entry_hash": rows[-1]["entry_hash"]}
    payload = {
        "format": "clm-audit-bundle/v1",
        "sequence": 3,
        "entry_hash": rows[-1]["entry_hash"],
        "entry_count": 3,
        "anchor_sequence": 3,
        "anchor_entry_hash": anchor["entry_hash"],
    }
    key = "anchor-key"
    signature = hmac.new(key.encode(), module.canonical(payload).encode(),
                         hashlib.sha256).hexdigest()
    bundle = {
        "format": "clm-audit-bundle/v1",
        "signed": True,
        "signature": {"algorithm": "hmac-sha256", "key_id": "anchor-1",
                      "payload": payload, "signature": signature},
        "chain": {"entry_count": 3, "head": {"sequence": 3,
                                             "entry_hash": rows[-1]["entry_hash"]},
                  "anchor": anchor},
        "entries": rows,
    }
    assert module.verify_bundle(bundle, None, key)["valid"] is True
    assert module.verify_bundle(bundle, None, "wrong-key")["valid"] is False

    # Truncating the entries and the head is caught by the anchor, which still
    # points at entry 3 even though the exported chain stops at entry 2.
    truncated = json.loads(json.dumps(bundle))
    truncated["entries"] = rows[:2]
    truncated["chain"]["entry_count"] = 2
    truncated["chain"]["head"] = {"sequence": 2, "entry_hash": rows[1]["entry_hash"]}
    result = module.verify_bundle(truncated, None, key)
    assert result["valid"] is False
    assert any("anchor" in problem for problem in result["problems"])

    # Re-signing with a lower count is what an attacker would try next. A
    # bundle whose signature payload no longer matches its own content is
    # detected because the anchored hash is part of the payload.
    tampered = json.loads(json.dumps(bundle))
    tampered["signature"]["payload"]["entry_count"] = 2
    assert module.verify_bundle(tampered, None, key)["valid"] is False
