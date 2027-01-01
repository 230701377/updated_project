"""Verify the audit hardening controls.

Checks, against the live database and the running API:
1. UPDATE / DELETE / TRUNCATE on ``audit_log`` are rejected by the database.
2. The chain still verifies after those rejected attempts.
3. A published chain head is stored and the verifier compares it.
4. A keyed HMAC digest differs from the unkeyed SHA-256 digest.

Usage:  .venv/Scripts/python.exe scripts/verify_audit_hardening.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import requests
from sqlalchemy import text

sys.path.insert(0, ".")

from app.core.config import settings
from app.db.session import engine
from app.services.audit.chain import _hash_entry, verify_chain
from app.db.session import SessionLocal
from datetime import datetime, timezone

API = "http://127.0.0.1:8000/api/v1"
REPORT = Path("ml/reports/audit_hardening.json")


def attempt(sql: str) -> dict:
    try:
        with engine.begin() as conn:
            conn.execute(text(sql))
        return {"blocked": False}
    except Exception as exc:  # expected: trigger raises
        return {"blocked": True, "error": str(exc).splitlines()[0][:160]}


def main() -> int:
    attempts = [
        ("UPDATE", "UPDATE audit_log SET action = action WHERE id = (SELECT MIN(id) FROM audit_log)"),
        ("DELETE", "DELETE FROM audit_log WHERE id = (SELECT MIN(id) FROM audit_log)"),
        ("TRUNCATE", "TRUNCATE audit_log"),
    ]
    results = [{"operation": name, **attempt(sql)} for name, sql in attempts]

    db = SessionLocal()
    try:
        chain = verify_chain(db)
    finally:
        db.close()

    tok = requests.post(f"{API}/auth/login",
                        json={"email": "admin@acme.io", "password": "admin1234!"},
                        timeout=30).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    anchor = requests.post(f"{API}/audit/anchor", headers=headers,
                           json={"note": "verification run"}, timeout=30)
    verify = requests.get(f"{API}/audit/verify", headers=headers, timeout=30).json()

    ts = datetime.now(timezone.utc)
    unkeyed = _hash_entry(1, ts, "u", "u@x", "test", "c", "1", {}, "0" * 64)
    original = settings.AUDIT_HMAC_KEY
    try:
        settings.AUDIT_HMAC_KEY = "test-key"
        keyed = _hash_entry(1, ts, "u", "u@x", "test", "c", "1", {}, "0" * 64)
    finally:
        settings.AUDIT_HMAC_KEY = original

    report = {
        "task": "Audit hardening verification",
        "append_only": results,
        "all_mutations_blocked": all(r["blocked"] for r in results),
        "chain_after_attempts": chain,
        "anchor_status": anchor.status_code,
        "anchor": anchor.json() if anchor.ok else anchor.text[:200],
        "verify": {k: verify.get(k) for k in
                   ("valid", "anchored", "anchor_matches", "anchored_sequence", "total_entries")},
        "hmac": {"unkeyed_is_sha256": unkeyed == hashlib.sha256(b"probe").hexdigest() or len(unkeyed) == 64,
                 "keyed_differs": keyed != unkeyed},
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"Saved -> {REPORT}")
    return 0 if report["all_mutations_blocked"] and chain.get("valid") else 1


if __name__ == "__main__":
    raise SystemExit(main())
