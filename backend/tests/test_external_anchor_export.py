"""Tests for Task F6: signed external audit anchor export and standalone check.

Fast unit tests only (no database). The end-to-end tamper test against the
disposable demo database is scripts/anchor_tamper_test.py.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

import export_signed_anchor as exporter  # noqa: E402
import verify_anchor_standalone as verifier  # noqa: E402

KEY = "unit-test-anchor-key"
RECORD = {
    "format": "clm-audit-anchor/v1",
    "created_at": "2026-12-18T10:00:00+00:00",
    "sequence": 5,
    "entry_hash": "a" * 64,
    "entry_count": 5,
    "head_timestamp": "2026-12-18T09:59:00+00:00",
    "anchor_sequence": 5,
    "anchor_entry_hash": "a" * 64,
    "key_id": "anchor-1",
}


def write_lines(records):
    tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8")
    for record in records:
        tmp.write(json.dumps(record) + "\n")
    tmp.close()
    return Path(tmp.name)


class ExternalAnchorTests(unittest.TestCase):
    def test_signed_record_verifies(self):
        path = write_lines([exporter.sign_record(RECORD, KEY)])
        try:
            result = verifier.verify_anchor_file(path, KEY)
            self.assertTrue(result["valid"], result["problems"])
            self.assertEqual(result["records"], 1)
        finally:
            path.unlink()

    def test_edited_record_fails_signature(self):
        signed = exporter.sign_record(RECORD, KEY)
        signed["entry_count"] = 4
        path = write_lines([signed])
        try:
            result = verifier.verify_anchor_file(path, KEY)
            self.assertFalse(result["valid"])
            self.assertTrue(any("signature does not match" in p for p in result["problems"]))
        finally:
            path.unlink()

    def test_wrong_key_fails(self):
        path = write_lines([exporter.sign_record(RECORD, KEY)])
        try:
            result = verifier.verify_anchor_file(path, "other-key")
            self.assertFalse(result["valid"])
        finally:
            path.unlink()

    def test_missing_file_is_invalid(self):
        result = verifier.verify_anchor_file("/nonexistent/anchor.jsonl", KEY)
        self.assertFalse(result["valid"])

    def test_export_refuses_missing_key(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"AUDIT_ANCHOR_KEY": ""}, clear=False):
            code = exporter.main(["--db-url", "postgresql://invalid/none",
                                  "--out-dir", tmp])
            self.assertEqual(code, 2)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_export_refuses_key_equal_to_chain_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = exporter.main(["--db-url", "postgresql://invalid/none",
                                  "--out-dir", tmp, "--key", KEY,
                                  "--chain-key", KEY])
            self.assertEqual(code, 2)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_standalone_verifier_has_no_application_imports(self):
        source = (BACKEND / "scripts" / "verify_anchor_standalone.py").read_text(encoding="utf-8")
        self.assertNotIn("from app", source)
        self.assertNotIn("import app", source)
        self.assertNotIn("app.services", source)

    def test_export_sign_uses_anchor_key(self):
        signed = exporter.sign_record(RECORD, KEY)
        self.assertEqual(len(signed["signature"]), 64)
        self.assertNotIn("signature", RECORD)

    def _ed25519_keys(self):
        import base64

        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import (
            Encoding, NoEncryption, PrivateFormat, PublicFormat,
        )
        private = Ed25519PrivateKey.generate()
        private_pem = private.private_bytes(
            Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode("ascii")
        public_b64 = base64.b64encode(private.public_key().public_bytes(
            Encoding.Raw, PublicFormat.Raw)).decode("ascii")
        return private_pem, public_b64

    def test_ed25519_signed_record_verifies_with_public_key_only(self):
        private_pem, public_b64 = self._ed25519_keys()
        signed = exporter.sign_record(RECORD, private_pem,
                                      algorithm=exporter.ALG_ED25519)
        self.assertEqual(signed["signature_algorithm"], "ed25519")
        self.assertNotIn(private_pem, json.dumps(signed))
        path = write_lines([signed])
        try:
            result = verifier.verify_anchor_file(path, "", public_key=public_b64)
            self.assertTrue(result["valid"], result["problems"])
        finally:
            path.unlink()

    def test_ed25519_tamper_and_wrong_public_key_fail(self):
        private_pem, public_b64 = self._ed25519_keys()
        other_public = self._ed25519_keys()[1]
        signed = exporter.sign_record(RECORD, private_pem,
                                      algorithm=exporter.ALG_ED25519)
        tampered = dict(signed)
        tampered["entry_count"] = 4
        path = write_lines([tampered])
        try:
            self.assertFalse(verifier.verify_anchor_file(
                path, "", public_key=public_b64)["valid"])
            self.assertTrue(any("signature does not match" in p for p in
                                verifier.verify_anchor_file(path, "", public_key=public_b64)["problems"]))
        finally:
            path.unlink()
        path = write_lines([signed])
        try:
            self.assertFalse(verifier.verify_anchor_file(
                path, "", public_key=other_public)["valid"])
            self.assertTrue(verifier.verify_anchor_file(
                path, "", public_key=public_b64)["valid"])
        finally:
            path.unlink()

    def test_ed25519_cli_verifies_with_public_key_file(self):
        private_pem, public_b64 = self._ed25519_keys()
        signed = exporter.sign_record(RECORD, private_pem,
                                      algorithm=exporter.ALG_ED25519)
        path = write_lines([signed])
        key_path = Path(path).with_suffix(".pub")
        key_path.write_text(public_b64, encoding="utf-8")
        try:
            self.assertEqual(verifier.main(["--file", str(path),
                                            "--public-key-file", str(key_path)]), 0)
        finally:
            path.unlink()
            key_path.unlink()


if __name__ == "__main__":
    unittest.main()
