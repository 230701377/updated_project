"""Tamper-detection matrix for the audit chain: internal vs standalone verifier.

Seven tamper cases are applied to a synthetic 8-entry chain, in memory:

  1. modify one entry payload
  2. delete one entry
  3. insert a fabricated entry
  4. reorder two entries
  5. truncate the tail
  6. replace the database anchor only
  7. replace both the chain and the database anchor consistently
  (plus) wrong anchoring key for the signed external anchor file

Each case is checked by five verifiers:

  * internal, chain only                  app verify_rows
  * internal, chain + database anchor     app verify_rows + anchor compare
  * internal, chain + external anchor     app verify_rows + signed anchor file
  * standalone, chain + database anchor   independent verify_entries
  * standalone, chain + external anchor   independent verify_entries + count

The external anchor is a signed record (HMAC with a separate anchoring key)
kept outside the database. It is the only column that detects a database
administrator who rewrites the chain and the database anchor together.

Run from backend/:

    .venv/Scripts/python.exe scripts/audit_tamper_matrix.py
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

from app.core.config import settings  # noqa: E402
from app.services.audit.chain import _hash_entry, verify_rows  # noqa: E402
from app.services.audit.external_anchor import (  # noqa: E402
    ANCHOR_FORMAT,
    canonical,
    verify_anchor_file,
)
import verify_audit_standalone as standalone  # noqa: E402

OUT = BACKEND_ROOT.parent / "results" / "audit_tamper_matrix.json"
README = BACKEND_ROOT.parent / "results" / "task-r2-audit" / "README.md"

CHAIN_KEY = "matrix-chain-key-2026"
ANCHOR_KEY = "matrix-anchor-key-2026"
WRONG_ANCHOR_KEY = "wrong-anchor-key"
N_ROWS = 8
BASE_TIME = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def make_rows(count: int = N_ROWS, payload_override: dict | None = None):
    previous = "0" * 64
    rows = []
    for sequence in range(1, count + 1):
        payload = (payload_override or {}).get(sequence, {"n": sequence})
        stamp = BASE_TIME + timedelta(seconds=sequence)
        digest = _hash_entry(sequence, stamp, "user-1", "user@example.com",
                             f"test.action.{sequence}", "contract", f"c{sequence}",
                             payload, previous)
        rows.append(SimpleNamespace(
            sequence=sequence, timestamp=stamp, actor_id="user-1",
            actor_email="user@example.com", action=f"test.action.{sequence}",
            resource_type="contract", resource_id=f"c{sequence}", payload=payload,
            previous_hash=previous, entry_hash=digest,
        ))
        previous = digest
    return rows


def anchor_record(rows):
    head = rows[-1]
    record = {
        "format": ANCHOR_FORMAT,
        "created_at": BASE_TIME.isoformat(),
        "sequence": head.sequence,
        "entry_hash": head.entry_hash,
        "entry_count": len(rows),
        "anchor_sequence": head.sequence,
        "anchor_entry_hash": head.entry_hash,
        "key_id": "matrix-anchor-1",
    }
    record["signature"] = hmac.new(ANCHOR_KEY.encode(), canonical(record).encode(),
                                   hashlib.sha256).hexdigest()
    return record


def rows_as_dicts(rows) -> list[dict]:
    return [{
        "sequence": r.sequence,
        "timestamp": r.timestamp,
        "actor_id": r.actor_id,
        "actor_email": r.actor_email,
        "action": r.action,
        "resource_type": r.resource_type,
        "resource_id": r.resource_id,
        "payload": r.payload,
        "previous_hash": r.previous_hash,
        "entry_hash": r.entry_hash,
    } for r in rows]


def internal_chain_only(rows, db_anchor, ext_record, ext_key):
    result = verify_rows(rows)
    return (not result["valid"]), result.get("message", "chain valid")


def internal_db_anchor(rows, db_anchor, ext_record, ext_key):
    if not verify_rows(rows)["valid"]:
        return True, "chain hash/sequence check failed"
    seq = db_anchor["sequence"]
    if seq > len(rows):
        return True, f"database anchor points at {seq}, chain ends at {len(rows)}"
    if rows[seq - 1].entry_hash != db_anchor["entry_hash"]:
        return True, "database anchor hash does not match the entry"
    return False, "chain and database anchor match"


def internal_external_anchor(rows, db_anchor, ext_record, ext_key):
    if not verify_rows(rows)["valid"]:
        return True, "chain hash/sequence check failed"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "anchor.jsonl"
        path.write_text(json.dumps(ext_record) + "\n", encoding="utf-8")
        file_result = verify_anchor_file(path, key=ext_key)
    if not file_result["valid"]:
        return True, "; ".join(file_result["problems"])
    seq = int(ext_record["sequence"])
    if seq > len(rows):
        return True, f"external anchor points at {seq}, chain ends at {len(rows)}"
    if rows[seq - 1].entry_hash != ext_record["entry_hash"]:
        return True, "external anchor hash does not match the entry: history was rewritten"
    if len(rows) != int(ext_record["entry_count"]):
        return True, (f"entry count mismatch: anchor says {ext_record['entry_count']}, "
                      f"chain has {len(rows)}")
    return False, "chain, database anchor and signed external anchor match"


def standalone_chain_only(rows, db_anchor, ext_record, ext_key):
    result = standalone.verify_entries(rows_as_dicts(rows), CHAIN_KEY)
    return (not result["valid"]), "; ".join(result["problems"]) or "chain valid"


def standalone_db_anchor(rows, db_anchor, ext_record, ext_key):
    result = standalone.verify_entries(rows_as_dicts(rows), CHAIN_KEY, anchor=db_anchor)
    return (not result["valid"]), "; ".join(result["problems"]) or "chain and anchor match"


def standalone_external_anchor(rows, db_anchor, ext_record, ext_key):
    anchor = {"sequence": ext_record["sequence"], "entry_hash": ext_record["entry_hash"]}
    result = standalone.verify_entries(rows_as_dicts(rows), CHAIN_KEY, anchor=anchor,
                                       expected_count=ext_record["entry_count"])
    return (not result["valid"]), "; ".join(result["problems"]) or "chain and external anchor match"


VERIFIERS = [
    ("internal_chain_only", internal_chain_only),
    ("internal_db_anchor", internal_db_anchor),
    ("internal_external_anchor", internal_external_anchor),
    ("standalone_chain_only", standalone_chain_only),
    ("standalone_db_anchor", standalone_db_anchor),
    ("standalone_external_anchor", standalone_external_anchor),
]


def rebuild_chain(rows, changed_sequence: int, new_payload: dict):
    """Attacker has the chain key: rewrite one payload and recompute from there."""
    rebuilt = copy.deepcopy(rows)
    previous = rebuilt[changed_sequence - 2].entry_hash if changed_sequence > 1 else "0" * 64
    for index in range(changed_sequence - 1, len(rebuilt)):
        row = rebuilt[index]
        if index == changed_sequence - 1:
            row.payload = new_payload
        stamp = row.timestamp
        digest = _hash_entry(row.sequence, stamp, row.actor_id, row.actor_email,
                             row.action, row.resource_type, row.resource_id,
                             row.payload, previous)
        row.previous_hash = previous
        row.entry_hash = digest
        previous = digest
    return rebuilt


def build_cases():
    base_rows = make_rows()
    base_anchor = anchor_record(base_rows)
    db_anchor = {"sequence": base_rows[-1].sequence, "entry_hash": base_rows[-1].entry_hash}
    cases = []

    def add(name, rows, anchor, ext, ext_key=ANCHOR_KEY, description=""):
        cases.append({
            "case": name, "description": description,
            "rows": rows, "db_anchor": anchor, "ext_record": ext, "ext_key": ext_key,
        })

    add("intact_control", base_rows, dict(db_anchor), base_anchor,
        description="No tampering; every verifier should pass.")
    modified = copy.deepcopy(base_rows)
    modified[2].payload = {"n": 999}
    add("modify_entry", modified, dict(db_anchor), base_anchor,
        description="Payload of entry 3 is edited after hashing.")
    deleted = copy.deepcopy(base_rows)
    del deleted[3]
    add("delete_entry", deleted, dict(db_anchor), base_anchor,
        description="Entry 4 is removed from the table.")
    inserted = copy.deepcopy(base_rows)
    fabricated = copy.deepcopy(inserted[3])
    fabricated.payload = {"n": "fabricated"}
    fabricated.entry_hash = hashlib.sha256(b"fabricated").hexdigest()
    inserted.insert(3, fabricated)
    add("insert_entry", inserted, dict(db_anchor), base_anchor,
        description="A fabricated row is inserted between entries 3 and 4.")
    reordered = copy.deepcopy(base_rows)
    reordered[2], reordered[3] = reordered[3], reordered[2]
    add("reorder_entries", reordered, dict(db_anchor), base_anchor,
        description="Entries 3 and 4 are swapped.")
    truncated = copy.deepcopy(base_rows[:-2])
    add("truncate_tail", truncated, dict(db_anchor), base_anchor,
        description="The last two entries are removed; the remaining chain is internally valid.")
    wrong_anchor = {"sequence": base_rows[-1].sequence, "entry_hash": "f" * 64}
    add("replace_anchor", copy.deepcopy(base_rows), wrong_anchor, base_anchor,
        description="Database anchor hash is replaced; the chain itself is untouched.")
    rewritten = rebuild_chain(base_rows, 3, {"n": "rewritten"})
    rewritten_anchor = {
        "sequence": rewritten[-1].sequence, "entry_hash": rewritten[-1].entry_hash,
    }
    add("replace_chain_and_anchor", rewritten, rewritten_anchor, base_anchor,
        description="Attacker with the chain key rewrites entry 3, recomputes the chain and "
                    "replaces the database anchor consistently. The signed external anchor "
                    "file is kept outside the database.")
    add("wrong_anchor_key", copy.deepcopy(base_rows), dict(db_anchor), base_anchor,
        ext_key=WRONG_ANCHOR_KEY,
        description="The signed external anchor is checked with the wrong anchoring key.")
    return cases


def main() -> int:
    original_key = settings.AUDIT_HMAC_KEY
    settings.AUDIT_HMAC_KEY = CHAIN_KEY
    try:
        cases = build_cases()
        results = []
        for case in cases:
            row_result = {"case": case["case"], "description": case["description"], "verifiers": {}}
            for name, fn in VERIFIERS:
                detected, reason = fn(case["rows"], case["db_anchor"], case["ext_record"],
                                      case["ext_key"])
                row_result["verifiers"][name] = {"detected": bool(detected), "reason": reason}
            results.append(row_result)
    finally:
        settings.AUDIT_HMAC_KEY = original_key

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "chain_entries": N_ROWS,
        "keys": {
            "chain_key_fingerprint": hashlib.sha256(CHAIN_KEY.encode()).hexdigest()[:12],
            "anchor_key_fingerprint": hashlib.sha256(ANCHOR_KEY.encode()).hexdigest()[:12],
            "note": "Fixed test keys; never used for real audit data.",
        },
        "verifiers": [name for name, _ in VERIFIERS],
        "cases": results,
        "note": (
            "A chain-only verifier cannot detect a truncated tail or a consistent rewrite. "
            "The database anchor catches a truncated tail and an edited anchor, but an "
            "attacker who can rewrite the chain and the database anchor together needs the "
            "signed external anchor file. A database administrator who also holds the chain "
            "key and the anchor key can rewrite everything."
        ),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")

    columns = [name for name, _ in VERIFIERS]
    lines = [
        "# Task R2 - audit tamper matrix and overhead",
        "",
        f"Generated: {report['generated_at']}  ",
        "Command: `.venv/Scripts/python.exe scripts/audit_tamper_matrix.py`  ",
        "Raw output: `results/audit_tamper_matrix.json`",
        "",
        "## Tamper matrix (7 cases + control + wrong-key check)",
        "",
        "`det` = tampering detected by that verifier; `-` = not detected.",
        "",
        "| Case | " + " | ".join(columns) + " |",
        "|---|" + "---|" * len(columns),
    ]
    for row in results:
        cells = ["det" if row["verifiers"][c]["detected"] else "-" for c in columns]
        lines.append(f"| {row['case']} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "Verifier columns:",
        "",
        "- `internal_chain_only`: `verify_rows` in the application.",
        "- `internal_db_anchor`: `verify_rows` plus the `audit_anchors` row.",
        "- `internal_external_anchor`: `verify_rows` plus the signed anchor file.",
        "- `standalone_*`: `scripts/verify_audit_standalone.py` without application imports.",
        "",
        "## What each case detects",
        "",
    ]
    for row in results:
        reasons = "; ".join(
            f"{name}: {row['verifiers'][name]['reason']}"
            for name in columns if row["verifiers"][name]["detected"]
        )
        lines.append(f"- **{row['case']}** - {reasons or 'no verifier flagged this case'}")
    lines += [
        "",
        report["note"],
        "",
        "## Key custody",
        "",
        "The chain key and the anchor key are different secrets. The anchor file is copied "
        "off-site or to WORM storage after each run. A database administrator who holds "
        "both keys can rewrite history undetected inside this system; the external copy "
        "is what limits that.",
    ]
    README.parent.mkdir(parents=True, exist_ok=True)
    README.write_text("\n".join(lines) + "\n", encoding="utf-8")

    for row in results:
        flags = " ".join("det" if row["verifiers"][c]["detected"] else "-"
                         for c in columns)
        print(f"{row['case']:28s} {flags}")
    print(f"wrote {OUT}")
    print(f"wrote {README}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
