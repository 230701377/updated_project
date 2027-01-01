"""r10 audit probe on a real disposable database.

Clones contracts_exp_r8_template, applies migration 0030, inserts one open
critical finding and one override by an authorized non-submitter admin through
direct SQL (so the database audit trigger writes the chain entry), then:

1. checks the override event exists in audit_log;
2. verifies the full chain with the application verifier (verify_chain);
3. exports a signed external anchor for the chain head (test key only) and
   verifies it with verify_anchor_file against the database;
4. confirms the anchor's entry count covers the override event sequence.

No real key is used. The clone is dropped at the end.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg2

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
OUT_DIR = PROJECT_ROOT / "results" / "exp-r10-risk-gate"
TEMPLATE_DB = "contracts_exp_r8_template"
ADMIN_DSN = "postgresql://contracts:contracts@localhost:5432/postgres"
TEST_ANCHOR_KEY = "r10-test-anchor-key-not-a-secret"


def _admin_conn():
    c = psycopg2.connect(ADMIN_DSN)
    c.autocommit = True
    return c


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex[:6]
    db_name = f"contracts_exp_r10_auditprobe_{run_id}"
    c = _admin_conn()
    try:
        with c.cursor() as cur:
            cur.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=%s and pid<>pg_backend_pid()", (db_name,))
            cur.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
            cur.execute(f'CREATE DATABASE "{db_name}" TEMPLATE "{TEMPLATE_DB}"')
    finally:
        c.close()
    result = {"database": db_name, "generated_at": datetime.now(timezone.utc).isoformat()}
    try:
        url = f"postgresql+psycopg2://contracts:contracts@localhost:5432/{db_name}"
        dsn = f"postgresql://contracts:contracts@localhost:5432/{db_name}"
        env = os.environ.copy()
        env["DATABASE_URL"] = url
        env["DB_TENANT_RLS"] = "off"
        proc = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                              cwd=str(BACKEND_ROOT), env=env, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr[-1200:])

        os.environ["DATABASE_URL"] = url
        os.environ["DB_TENANT_RLS"] = "off"
        os.environ.setdefault("SECRET_KEY", "r10-experiment-secret-key-0123456789abcdef")
        os.environ["AUDIT_HMAC_KEY"] = ""
        sys.path.insert(0, str(BACKEND_ROOT))

        conn = psycopg2.connect(dsn)
        conn.autocommit = True
        tag = uuid.uuid4().hex[:8]
        with conn.cursor() as cur:
            actor = str(uuid.uuid4())
            submitter = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO users (id, email, full_name, hashed_password, role, is_active, created_at, updated_at) "
                "VALUES (%s,%s,'R10 Audit admin','x','admin',true,now(),now()), "
                "(%s,%s,'R10 Audit submitter','x','admin',true,now(),now())",
                (actor, f"r10audit-{tag}-admin@example.invalid",
                 submitter, f"r10audit-{tag}-submitter@example.invalid"),
            )
            contract_id = str(uuid.uuid4())
            version_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO contracts (id, title, contract_number, contract_type, status, "
                "lifecycle_status, analysis_status, approval_status, risk_level, owner_id, "
                "uploaded_by_user_id, created_at, updated_at) "
                "VALUES (%s,%s,%s,'service','pending_approval','in_approval','completed','pending','low',"
                "%s,%s,now(),now())",
                (contract_id, f"R10 audit probe {tag}", f"R10AUD-{uuid.uuid4().hex[:10]}",
                 submitter, submitter),
            )
            cur.execute(
                "INSERT INTO contract_versions (id, contract_id, version_number, version_label, "
                "storage_key, original_filename, mime_type, size_bytes, sha256_hash, content_text, "
                "created_by, created_at) VALUES (%s,%s,1,'v1',%s,'v1.txt','text/plain',2,%s,'v1',%s,now())",
                (version_id, contract_id, f"exp/{contract_id}/v1.txt", "1" * 64, actor),
            )
            finding_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO risk_findings (id, contract_id, version_id, finding_type, severity, "
                "title, description, review_status, created_at) "
                "VALUES (%s,%s,%s,'probe_critical','critical','Probe critical finding','experiment','open',now())",
                (finding_id, contract_id, version_id),
            )
            override_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO risk_gate_overrides (id, finding_id, contract_id, actor_id, reason, created_at) "
                "VALUES (%s,%s,%s,%s,'risk accepted by admin',now())",
                (override_id, finding_id, contract_id, actor),
            )
            cur.execute(
                "SELECT sequence, action, resource_type, payload FROM audit_log "
                "WHERE action='risk_override.created' AND payload->>'override_id'=%s",
                (override_id,),
            )
            rows = cur.fetchall()
        conn.close()

        result["override_id"] = override_id
        result["override_audit_entries"] = len(rows)
        result["override_audit_sequence"] = int(rows[0][0]) if rows else None
        result["override_audit_payload_matches"] = bool(
            rows and rows[0][3].get("override_id") == override_id
            and rows[0][3].get("reason") == "risk accepted by admin"
        )

        from app.db.session import SessionLocal
        from app.services.audit.chain import verify_chain
        import verify_anchor_standalone as standalone_anchor
        from scripts.export_signed_anchor import build_anchor_record, sign_record

        db = SessionLocal()
        try:
            chain = verify_chain(db)
        finally:
            db.close()
        result["chain_valid"] = chain["valid"]
        result["chain_total_entries"] = chain["total_entries"]
        result["chain_message"] = chain.get("message")

        record = build_anchor_record(dsn, key_id="r10-probe-anchor")
        signed = sign_record(record, TEST_ANCHOR_KEY, algorithm="hmac-sha256")
        anchor_path = OUT_DIR / f"audit_probe_anchor_{run_id}.jsonl"
        anchor_path.write_text(json.dumps(signed, sort_keys=True, default=str) + "\n", encoding="utf-8")
        verify = standalone_anchor.verify_anchor_file(anchor_path, TEST_ANCHOR_KEY, database_url=dsn)
        result["anchor_file"] = str(anchor_path.relative_to(PROJECT_ROOT)).replace("\\", "/")
        result["anchor_valid"] = verify["valid"]
        result["anchor_sequence"] = verify.get("head", {}).get("sequence")
        result["anchor_entry_count"] = verify.get("head", {}).get("entry_count")
        result["anchor_covers_override_event"] = bool(
            rows and verify.get("head", {}).get("sequence") is not None
            and int(verify["head"]["sequence"]) >= int(rows[0][0])
            and verify.get("head", {}).get("entry_count") is not None
            and int(verify["head"]["entry_count"]) >= int(rows[0][0])
        )
        result["anchor_problems"] = verify.get("problems", [])
        result["note"] = (
            "Test HMAC key only; no real anchor key is generated or stored. "
            "The trigger-written override event is part of the verified chain and "
            "is below the signed anchor head and entry count."
        )
        (OUT_DIR / "audit_db_probe.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
    finally:
        c = _admin_conn()
        try:
            with c.cursor() as cur:
                cur.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=%s and pid<>pg_backend_pid()", (db_name,))
                cur.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
        finally:
            c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
