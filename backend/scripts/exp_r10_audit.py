"""r10 part 3a: audit tamper matrix with override events.

Reuses the existing verifier code:

* application verifiers from ``app.services.audit.chain`` and
  ``app.services.audit.external_anchor``;
* standalone verifier from ``scripts/verify_audit_standalone.py``.

The synthetic 8-entry chain includes three ``risk_override.created`` events
with the same payload shape that migration 0030's audit trigger writes. Each
tamper case is checked by chain-only, chain + database anchor, and chain +
signed external anchor verifiers.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

from app.core.config import settings  # noqa: E402
from app.services.audit.chain import _hash_entry  # noqa: E402
import audit_tamper_matrix as matrix  # noqa: E402

OUT_DIR = BACKEND_ROOT.parent / "results" / "exp-r10-risk-gate"
CHAIN_KEY = matrix.CHAIN_KEY
ANCHOR_KEY = matrix.ANCHOR_KEY
BASE_TIME = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

OVERRIDE_ENTRIES = {2, 4, 6}


def make_chain():
    previous = "0" * 64
    rows = []
    for sequence in range(1, 9):
        stamp = BASE_TIME + timedelta(seconds=sequence)
        if sequence in OVERRIDE_ENTRIES:
            action = "risk_override.created"
            resource_type = "risk_finding"
            resource_id = f"finding-{sequence}"
            payload = {
                "actor_id": "admin-1",
                "contract_id": f"contract-{sequence}",
                "finding_id": f"finding-{sequence}",
                "override_id": f"override-{sequence}",
                "reason": "risk accepted by admin",
            }
        else:
            action = f"approval.approved"
            resource_type = "approval"
            resource_id = f"approval-{sequence}"
            payload = {"decision": "approved", "contract_id": f"contract-{sequence}"}
        digest = _hash_entry(sequence, stamp, "actor-1", "actor@example.invalid",
                             action, resource_type, resource_id, payload, previous)
        rows.append(SimpleNamespace(
            sequence=sequence, timestamp=stamp, actor_id="actor-1",
            actor_email="actor@example.invalid", action=action,
            resource_type=resource_type, resource_id=resource_id, payload=payload,
            previous_hash=previous, entry_hash=digest,
        ))
        previous = digest
    return rows


def rebuild_chain(rows, changed_sequence, new_payload):
    rebuilt = copy.deepcopy(rows)
    previous = rebuilt[changed_sequence - 2].entry_hash if changed_sequence > 1 else "0" * 64
    for index in range(changed_sequence - 1, len(rebuilt)):
        row = rebuilt[index]
        if index == changed_sequence - 1:
            row.payload = new_payload
        digest = _hash_entry(row.sequence, row.timestamp, row.actor_id, row.actor_email,
                             row.action, row.resource_type, row.resource_id,
                             row.payload, previous)
        row.previous_hash = previous
        row.entry_hash = digest
        previous = digest
    return rebuilt


def anchor_record(rows):
    head = rows[-1]
    record = {
        "format": matrix.ANCHOR_FORMAT,
        "created_at": BASE_TIME.isoformat(),
        "sequence": head.sequence,
        "entry_hash": head.entry_hash,
        "entry_count": len(rows),
        "anchor_sequence": head.sequence,
        "anchor_entry_hash": head.entry_hash,
        "key_id": "r10-matrix-anchor-1",
    }
    record["signature"] = matrix.hmac.new(ANCHOR_KEY.encode(),
                                          matrix.canonical(record).encode(),
                                          hashlib.sha256).hexdigest()
    return record


def build_cases():
    rows = make_chain()
    anchor = anchor_record(rows)
    db_anchor = {"sequence": rows[-1].sequence, "entry_hash": rows[-1].entry_hash}
    cases = []

    def add(name, case_rows, case_anchor, description):
        cases.append({"case": name, "description": description, "rows": case_rows,
                      "db_anchor": case_anchor, "ext_record": anchor, "ext_key": ANCHOR_KEY})

    add("intact_control", rows, dict(db_anchor), "No tampering; every verifier should pass.")

    modified = copy.deepcopy(rows)
    modified[1].payload = dict(modified[1].payload, reason="rewritten override reason")
    add("modify_override_event", modified, dict(db_anchor),
        "Entry 2 is a risk_override.created event; its payload (override reason) is edited.")

    deleted = copy.deepcopy(rows)
    del deleted[1]
    add("delete_override_event", deleted, dict(db_anchor),
        "Entry 2 (risk_override.created) is removed and later sequence numbers are kept.")

    reordered = copy.deepcopy(rows)
    reordered[1], reordered[3] = reordered[3], reordered[1]
    add("reorder_override_events", reordered, dict(db_anchor),
        "Entries 2 and 4 (both risk_override.created) are swapped.")

    truncated = copy.deepcopy(rows[:-1])
    add("truncate_override_tail", truncated, dict(db_anchor),
        "The last entry (entry 8, a risk_override.created event) is removed; "
        "the remaining chain is internally valid.")

    add("replace_anchor", copy.deepcopy(rows),
        {"sequence": rows[-1].sequence, "entry_hash": "f" * 64},
        "Database anchor hash is replaced; the chain including override events is untouched.")

    rewritten = rebuild_chain(rows, 2, dict(rows[1].payload, reason="rewritten override reason"))
    add("replace_chain_and_anchor", rewritten,
        {"sequence": rewritten[-1].sequence, "entry_hash": rewritten[-1].entry_hash},
        "Attacker with the chain key rewrites override entry 2, recomputes the chain "
        "and replaces the database anchor. The signed external anchor stays outside the DB.")
    return cases


VERIFIER_NAMES = [
    "internal_chain_only",
    "internal_db_anchor",
    "internal_external_anchor",
    "standalone_chain_only",
    "standalone_db_anchor",
    "standalone_external_anchor",
]
VERIFIERS = dict(matrix.VERIFIERS)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    original_key = settings.AUDIT_HMAC_KEY
    settings.AUDIT_HMAC_KEY = CHAIN_KEY
    try:
        cases = build_cases()
        results = []
        for case in cases:
            row = {"case": case["case"], "description": case["description"], "verifiers": {}}
            for name in VERIFIER_NAMES:
                detected, reason = VERIFIERS[name](
                    case["rows"], case["db_anchor"], case["ext_record"], case["ext_key"])
                row["verifiers"][name] = {"detected": bool(detected), "reason": reason}
            results.append(row)
    finally:
        settings.AUDIT_HMAC_KEY = original_key

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "chain_entries": 8,
        "override_event_entries": sorted(OVERRIDE_ENTRIES),
        "verifiers": VERIFIER_NAMES,
        "cases": results,
        "note": (
            "Override events use the same payload shape written by migration 0030's "
            "audit trigger. The signed external anchor is an HMAC-signed record kept "
            "outside the database. It covers the chain head and entry count, so a "
            "rewritten chain and database anchor are caught only by the external anchor. "
            "A chain-only verifier cannot detect a truncated tail even when the removed "
            "entry is an override event."
        ),
    }
    (OUT_DIR / "audit_matrix.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for row in results:
        flags = " ".join("det" if row["verifiers"][n]["detected"] else "-"
                         for n in VERIFIER_NAMES)
        print(f"{row['case']:28s} {flags}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
