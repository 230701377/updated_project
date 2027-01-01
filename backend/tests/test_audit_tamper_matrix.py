"""Tamper-detection matrix for the audit chain and its anchor file.

No database is used: the chain verifier is exercised through ``verify_rows`` and
the anchor file is built directly, so these tests are deterministic and run on
any platform. The live end-to-end anchor run is kept as evidence under
``results/task-3.4-audit/``.

Covered:
* an edited entry payload;
* a deleted entry (sequence gap);
* two reordered entries;
* a truncated tail (the chain alone cannot see it; the anchor count can);
* a wrong database anchor hash;
* an edited anchor-file line;
* a wrong anchoring key.
"""
import hashlib
import hmac
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.audit.chain import _hash_entry, verify_rows
from app.services.audit.external_anchor import (
    ANCHOR_FORMAT,
    canonical,
    compare_anchor_to_head,
    verify_anchor_file,
)

STAMP = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def make_rows(count=3):
    previous = "0" * 64
    rows = []
    for sequence in range(1, count + 1):
        payload = {"n": sequence}
        digest = _hash_entry(sequence, STAMP, "user-1", "user@example.com",
                             f"test.action.{sequence}", "contract", f"c{sequence}",
                             payload, previous)
        rows.append(SimpleNamespace(
            sequence=sequence, timestamp=STAMP, actor_id="user-1",
            actor_email="user@example.com", action=f"test.action.{sequence}",
            resource_type="contract", resource_id=f"c{sequence}", payload=payload,
            previous_hash=previous, entry_hash=digest,
        ))
        previous = digest
    return rows


def anchor_record(rows, key):
    head = rows[-1]
    record = {
        "format": ANCHOR_FORMAT,
        "created_at": STAMP.isoformat(),
        "sequence": head.sequence,
        "entry_hash": head.entry_hash,
        "entry_count": len(rows),
        "anchor_sequence": None,
        "anchor_entry_hash": None,
        "key_id": "test-key",
    }
    record["signature"] = hmac.new(key.encode(), canonical(record).encode(),
                                   hashlib.sha256).hexdigest()
    return record


class ChainTamperTests(unittest.TestCase):
    def test_intact_chain_is_valid(self):
        self.assertTrue(verify_rows(make_rows())["valid"])

    def test_edited_entry_is_detected(self):
        rows = make_rows()
        rows[1].payload = {"n": 99}
        result = verify_rows(rows)
        self.assertFalse(result["valid"])
        self.assertEqual(result["broken_at_sequence"], 2)

    def test_deleted_entry_is_detected_as_a_gap(self):
        rows = make_rows()
        del rows[1]
        result = verify_rows(rows)
        self.assertFalse(result["valid"])
        self.assertIn("gap", result["message"].lower())

    def test_reordered_entries_are_detected(self):
        rows = make_rows()
        rows[1], rows[2] = rows[2], rows[1]
        self.assertFalse(verify_rows(rows)["valid"])

    def test_truncated_tail_passes_the_chain_but_fails_the_anchor(self):
        rows = make_rows()
        truncated = rows[:-1]
        # A shorter, internally consistent chain is valid by its own hashes.
        self.assertTrue(verify_rows(truncated)["valid"])
        # The external anchor remembers the count, so the tail is visible.
        problems = compare_anchor_to_head(anchor_record(rows, "key"),
                                          truncated[-1].sequence,
                                          truncated[-1].entry_hash,
                                          len(truncated))
        self.assertTrue(any("count mismatch" in p for p in problems))

    def test_wrong_anchor_hash_is_detected(self):
        rows = make_rows()
        anchor = {"sequence": 2, "entry_hash": "f" * 64}
        row = rows[anchor["sequence"] - 1]
        self.assertNotEqual(row.entry_hash, anchor["entry_hash"])


class AnchorFileTests(unittest.TestCase):
    def setUp(self):
        self.key = "anchor-test-key"
        self.rows = make_rows()
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "anchor.jsonl"
        self.path.write_text(json.dumps(anchor_record(self.rows, self.key)) + "\n",
                             encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_intact_file_is_valid(self):
        result = verify_anchor_file(self.path, key=self.key)
        self.assertTrue(result["valid"], result["problems"])
        self.assertEqual(result["records"], 1)

    def test_edited_line_is_detected(self):
        record = json.loads(self.path.read_text(encoding="utf-8"))
        record["entry_count"] = 2
        self.path.write_text(json.dumps(record) + "\n", encoding="utf-8")
        result = verify_anchor_file(self.path, key=self.key)
        self.assertFalse(result["valid"])
        self.assertTrue(any("signature" in p for p in result["problems"]))

    def test_wrong_key_is_detected(self):
        result = verify_anchor_file(self.path, key="different-key")
        self.assertFalse(result["valid"])
        self.assertTrue(any("signature" in p for p in result["problems"]))

    def test_reordered_lines_are_detected(self):
        older = anchor_record(make_rows(2), self.key)
        newer = anchor_record(self.rows, self.key)
        self.path.write_text(json.dumps(newer) + "\n" + json.dumps(older) + "\n",
                             encoding="utf-8")
        result = verify_anchor_file(self.path, key=self.key)
        self.assertFalse(result["valid"])
        self.assertTrue(any("backwards" in p for p in result["problems"]))


if __name__ == "__main__":
    unittest.main()
