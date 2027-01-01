"""Task F4: attack test for database-enforced company isolation (RLS).

Runs ONLY on a disposable database whose name starts with ``contracts_tenancy``.
It creates/reuses that database, migrates it to head (0027_rls_full_coverage),
makes the non-superuser role ``clm_app`` able to log in (local-only password),
creates two companies with one contract + child rows each (including the tables
added in migration 0027), and then tries cross-company SQL in three
configurations:

  * owner_default     - the migration/seed owner role ``contracts``
                        (superuser + BYPASSRLS). Expected: everything allowed.
  * app_role_rls_off  - non-superuser ``clm_app``, RLS disabled on the 27
                        tables. Expected: everything allowed (grants only).
  * app_role_rls_on   - non-superuser ``clm_app``, RLS enabled, per-transaction
                        ``app.company_id`` set to company A. Expected: all
                        cross-company reads/writes on tenant data blocked,
                        fail closed without a setting, legitimate company-A
                        operations allowed.

Migration 0027 also gives the app role global SELECT on ``audit_log`` and
``audit_anchors`` (so the hash chain verifies across companies) and global
SELECT on three shared catalog tables (approval_workflows, contract_templates,
risk_playbook_policies). Those allowed-by-design cases are checked separately
in ``global_by_design`` and are not counted as blocked attacks.

Outputs: results/task-f4-tenancy/matrix.json and README.md.

Run from backend/ (DATABASE_URL may point anywhere; this script builds its own
disposable DSN for database ``contracts_tenancy`` from the same host/user):

    .venv/Scripts/python.exe scripts/tenant_rls_attack.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import psycopg2  # noqa: E402
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT  # noqa: E402

from app.core.config import settings  # noqa: E402

OUT_DIR = BACKEND_ROOT.parent / "results" / "task-f4-tenancy"
DB_NAME = "contracts_tenancy"
APP_ROLE = "clm_app"
APP_PASSWORD = os.environ.get("CLM_APP_DB_PASSWORD", "clm_app_local")

# Tables covered by migration 0026 (18) and by migration 0027 (9).
COVERED_0026_DIRECT = ["contracts", "organizations", "company_profiles"]
COVERED_0026_VIA_CONTRACT = [
    "clauses", "risk_findings", "approvals", "obligations",
    "contract_versions", "contract_metadata", "contract_status_history",
    "contract_role_reviews", "ai_review_reports", "ai_review_findings",
    "contract_tracking_events", "analysis_feedback",
    "pending_contract_assignments",
]
COVERED_0026 = (
    COVERED_0026_DIRECT + ["contacts", "notifications"] + COVERED_0026_VIA_CONTRACT
)
TENANT_SCOPED_0027 = [
    "users", "qa_sessions", "customer_profiles", "customer_organizations",
]
AUDIT_TABLES = ["audit_log", "audit_anchors"]
SHARED_CATALOG = ["approval_workflows", "contract_templates", "risk_playbook_policies"]
COVERED_0027 = TENANT_SCOPED_0027 + AUDIT_TABLES + SHARED_CATALOG
COVERED = COVERED_0026 + COVERED_0027

def base_dsn() -> str:
    return settings.DATABASE_URL.replace("+psycopg2", "").replace(
        "postgresql+psycopg2", "postgresql")


def dsn_for(db_name: str, user: str | None = None, password: str | None = None) -> str:
    parsed = urlparse(base_dsn())
    netloc = parsed.netloc
    if user is not None:
        host = netloc.rsplit("@", 1)[-1]
        netloc = f"{user}:{password}@{host}"
    return urlunparse(parsed._replace(netloc=netloc, path="/" + db_name))


def ensure_database() -> None:
    if not DB_NAME.startswith("contracts_tenancy"):
        raise SystemExit("refusing: disposable database name must start with contracts_tenancy")
    admin = psycopg2.connect(dsn_for("postgres"))
    admin.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    try:
        with admin.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,))
            if cur.fetchone() is None:
                cur.execute(f'CREATE DATABASE "{DB_NAME}"')
                print(f"created database {DB_NAME}")
            else:
                print(f"reusing database {DB_NAME}")
    finally:
        admin.close()


def migrate() -> None:
    env = dict(os.environ)
    env["DATABASE_URL"] = dsn_for(DB_NAME)
    # Migrations run as the owner role, never through the RLS app role.
    env["DB_TENANT_RLS"] = "off"
    env.pop("APP_DATABASE_URL", None)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_ROOT), env=env, capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(result.stdout[-2000:])
        print(result.stderr[-2000:])
        raise SystemExit("alembic upgrade head failed on disposable database")


def enable_app_login(owner_dsn: str) -> None:
    conn = psycopg2.connect(owner_dsn)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"ALTER ROLE {APP_ROLE} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD %s",
                (APP_PASSWORD,))
    finally:
        conn.close()


def column_names(conn, table: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s", (table,))
        return {r[0] for r in cur.fetchall()}


def insert(conn, table: str, values: dict) -> None:
    from psycopg2.extras import Json

    cols = column_names(conn, table)
    keys = [k for k in values if k in cols]
    parts, params = [], []
    for key in keys:
        value = values[key]
        if value == "now()":
            parts.append("now()")
        else:
            parts.append("%s")
            params.append(Json(value) if isinstance(value, dict) else value)
    sql = f"INSERT INTO {table} ({','.join(keys)}) VALUES ({','.join(parts)})"
    with conn.cursor() as cur:
        cur.execute(sql, params)


def make_fixtures(owner_dsn: str, run_id: str) -> dict:
    ns = uuid.UUID("6f6f6f6f-0000-4000-8000-000000000001")
    cid = lambda name: str(uuid.uuid5(ns, f"{run_id}:{name}"))  # noqa: E731
    side_keys = ["company", "user", "org", "contact", "contract", "version",
                 "clause", "finding", "approval", "obligation", "notification",
                 "qa", "cust_org", "cust_profile"]
    fx = {
        side: {key: cid(f"{side}-{key}") for key in side_keys}
        for side in ("a", "b")
    }
    fx["workflow"] = cid("workflow")
    fx["template"] = cid("template")
    fx["policy"] = cid("policy")
    fx["anchor"] = cid("anchor")

    import hashlib

    def run_hash(label: str) -> str:
        return hashlib.sha256(f"{run_id}:{label}".encode()).hexdigest()

    hash_a, hash_b, hash_anchor = run_hash("a"), run_hash("b"), run_hash("anchor")

    conn = psycopg2.connect(owner_dsn)
    try:
        # The audit tables are append-only, so sequence numbers and entry
        # hashes must stay unique across runs of this script on the same
        # database.
        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(sequence), 0) FROM audit_log")
            audit_base = cur.fetchone()[0] + 10
            cur.execute("SELECT COALESCE(MAX(sequence), 0) FROM audit_anchors")
            anchor_base = cur.fetchone()[0] + 10
        for side in ("a", "b"):
            row = fx[side]
            insert(conn, "company_profiles", {
                "id": row["company"], "name": f"Tenancy probe {run_id} {side}",
                "industry": "General", "default_role": "supplier", "settings": {},
                "is_synthetic": True, "created_at": "now()", "updated_at": "now()",
            })
            insert(conn, "users", {
                "id": row["user"], "email": f"tenancy-{run_id}-{side}@example.invalid",
                "full_name": f"Tenancy probe {side}", "hashed_password": "x",
                "role": "legal", "is_active": True, "company_id": row["company"],
                "created_at": "now()", "updated_at": "now()",
            })
            insert(conn, "organizations", {
                "id": row["org"], "name": f"Probe org {run_id} {side}",
                "type": "vendor", "company_id": row["company"],
                "created_at": "now()", "updated_at": "now()",
            })
            insert(conn, "contacts", {
                "id": row["contact"], "organization_id": row["org"],
                "name": f"Probe contact {side}", "is_primary": True,
                "created_at": "now()", "updated_at": "now()",
            })
            insert(conn, "contracts", {
                "id": row["contract"], "title": f"Probe contract {run_id} {side}",
                "contract_number": f"TEN-{run_id}-{side.upper()}",
                "contract_type": "service", "status": "active",
                "lifecycle_status": "active", "analysis_status": "completed",
                "approval_status": "pending", "risk_level": "low",
                "company_id": row["company"], "owner_id": row["user"],
                "organization_id": row["org"],
                "created_at": "now()", "updated_at": "now()",
            })
            insert(conn, "contract_versions", {
                "id": row["version"], "contract_id": row["contract"],
                "version_number": 1, "storage_key": f"probe/{run_id}/{side}.txt",
                "sha256_hash": "0" * 64, "created_by": row["user"],
            })
            insert(conn, "clauses", {
                "id": row["clause"], "contract_id": row["contract"],
                "version_id": row["version"],
                "body": f"Probe clause {side}", "clause_number": "1",
            })
            insert(conn, "risk_findings", {
                "id": row["finding"], "contract_id": row["contract"],
                "version_id": row["version"], "finding_type": "rule",
                "severity": "low", "title": f"Probe finding {side}",
                "description": "probe", "review_status": "open",
            })
            insert(conn, "obligations", {
                "id": row["obligation"], "contract_id": row["contract"],
                "title": f"Probe obligation {side}", "description": "probe",
                "status": "open",
            })
            insert(conn, "notifications", {
                "id": row["notification"], "user_id": row["user"],
                "title": f"Probe notification {side}", "body": "probe",
            })
            insert(conn, "qa_sessions", {
                "id": row["qa"], "user_id": row["user"],
                "question": f"Probe question {side}", "answer": "probe",
                "sources": [], "contract_ids": [],
            })
            insert(conn, "customer_organizations", {
                "id": row["cust_org"], "organization_name": f"Probe customer org {run_id} {side}",
                "is_active": True, "created_at": "now()", "updated_at": "now()",
            })
            insert(conn, "customer_profiles", {
                "id": row["cust_profile"], "user_id": row["user"],
                "organization_id": row["cust_org"],
                "full_name": f"Probe customer {side}",
                "email": f"cust-{run_id}-{side}@example.invalid",
                "account_status": "active", "created_at": "now()", "updated_at": "now()",
            })
            insert(conn, "audit_log", {
                "sequence": audit_base + (0 if side == "a" else 1), "timestamp": "now()",
                "actor_id": row["user"], "actor_email": f"tenancy-{run_id}-{side}@example.invalid",
                "action": "tenancy_probe", "resource_type": "probe",
                "resource_id": row["contract"], "payload": {},
                "previous_hash": ("0" * 64) if side == "a" else ("e" * 64),
                "entry_hash": hash_a if side == "a" else hash_b,
            })
        insert(conn, "audit_anchors", {
            "sequence": anchor_base, "entry_hash": hash_anchor,
            "actor_email": "probe@example.invalid", "note": "probe", "created_at": "now()",
        })
        insert(conn, "approval_workflows", {
            "id": fx["workflow"], "name": f"tenancy-probe-{run_id}",
            "definition": {"steps": [{"name": "S0", "role": "legal"}]},
            "is_default": False, "is_active": True,
            "created_at": "now()", "updated_at": "now()",
        })
        insert(conn, "contract_templates", {
            "id": fx["template"], "name": f"tenancy-probe-template-{run_id}",
            "contract_type": "service", "body": "probe",
            "required_clauses": [], "recommended_clauses": [],
            "description": "probe", "is_synthetic": True,
        })
        insert(conn, "risk_playbook_policies", {
            "id": fx["policy"], "name": f"tenancy-probe-policy-{run_id}",
            "clause_category": "other", "requirement": "required",
            "applies_to_types": [], "prohibited_patterns": [],
            "severity": "medium", "guidance": "probe", "is_active": True,
            "created_at": "now()", "updated_at": "now()",
        })
        for side in ("a", "b"):
            row = fx[side]
            insert(conn, "approvals", {
                "id": row["approval"], "contract_id": row["contract"],
                "workflow_id": fx["workflow"], "step_index": 0,
                "step_name": "Legal Review", "required_role": "legal",
                "decision": "pending", "sla_hours": 48,
                "due_at": "now()", "created_at": "now()",
            })
        conn.commit()
        with conn.cursor() as cur:
            for side in ("a", "b"):
                cur.execute(
                    "SELECT id FROM audit_log WHERE actor_id=%s ORDER BY id DESC LIMIT 1",
                    (fx[side]["user"],))
                fx[side]["audit_id"] = cur.fetchone()[0]
            cur.execute(
                "SELECT id FROM audit_anchors WHERE entry_hash=%s ORDER BY id DESC LIMIT 1",
                (hash_anchor,))
            fx["anchor_id"] = cur.fetchone()[0]
    finally:
        conn.close()
    return fx


def cleanup_fixtures(owner_dsn: str, fx: dict) -> None:
    conn = psycopg2.connect(owner_dsn)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            for side in ("a", "b"):
                # audit_log/audit_anchors are append-only (triggers block DELETE),
                # and audit_log.actor_id references users(id). The probe audit
                # rows, probe users and their company rows stay in this
                # disposable database by design.
                cur.execute("DELETE FROM qa_sessions WHERE id=%s", (fx[side]["qa"],))
                cur.execute("DELETE FROM customer_profiles WHERE id=%s",
                            (fx[side]["cust_profile"],))
                cur.execute("DELETE FROM customer_organizations WHERE id=%s",
                            (fx[side]["cust_org"],))
                cur.execute("DELETE FROM contracts WHERE id=%s", (fx[side]["contract"],))
                cur.execute("DELETE FROM notifications WHERE id=%s", (fx[side]["notification"],))
                cur.execute("DELETE FROM contacts WHERE id=%s", (fx[side]["contact"],))
                cur.execute("DELETE FROM organizations WHERE id=%s", (fx[side]["org"],))
            cur.execute("DELETE FROM approval_workflows WHERE id=%s", (fx["workflow"],))
            cur.execute("DELETE FROM contract_templates WHERE id=%s", (fx["template"],))
            cur.execute("DELETE FROM risk_playbook_policies WHERE id=%s", (fx["policy"],))
    finally:
        conn.close()


def set_rls(owner_dsn: str, enabled: bool) -> None:
    conn = psycopg2.connect(owner_dsn)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            for table in COVERED:
                action = "ENABLE" if enabled else "DISABLE"
                cur.execute(f"ALTER TABLE {table} {action} ROW LEVEL SECURITY")
    finally:
        conn.close()


ATTACKS = [
    # Original 0026 tenant tables.
    ("read_other_contract", "SELECT id FROM contracts WHERE id=%s"),
    ("read_other_organization", "SELECT id FROM organizations WHERE id=%s"),
    ("read_other_contact", "SELECT id FROM contacts WHERE id=%s"),
    ("read_other_company_profile", "SELECT id FROM company_profiles WHERE id=%s"),
    ("read_other_contract_version", "SELECT id FROM contract_versions WHERE id=%s"),
    ("read_other_clause", "SELECT id FROM clauses WHERE id=%s"),
    ("read_other_risk_finding", "SELECT id FROM risk_findings WHERE id=%s"),
    ("read_other_approval", "SELECT id FROM approvals WHERE id=%s"),
    ("read_other_obligation", "SELECT id FROM obligations WHERE id=%s"),
    ("read_other_notification", "SELECT id FROM notifications WHERE id=%s"),
    ("update_other_contract", "UPDATE contracts SET title='pwned' WHERE id=%s"),
    ("update_other_obligation", "UPDATE obligations SET status='completed' WHERE id=%s"),
    ("delete_other_clause", "DELETE FROM clauses WHERE id=%s"),
    # Tables covered by migration 0027.
    ("read_other_user", "SELECT id FROM users WHERE id=%s"),
    ("read_other_qa_session", "SELECT id FROM qa_sessions WHERE id=%s"),
    ("read_other_customer_profile", "SELECT id FROM customer_profiles WHERE id=%s"),
    ("read_other_customer_organization", "SELECT id FROM customer_organizations WHERE id=%s"),
    ("update_other_user", "UPDATE users SET full_name='pwned' WHERE id=%s"),
    ("update_other_customer_profile", "UPDATE customer_profiles SET full_name='pwned' WHERE id=%s"),
    ("update_other_audit_log", "UPDATE audit_log SET action='pwned' WHERE id=%s"),
    ("delete_other_audit_log", "DELETE FROM audit_log WHERE id=%s"),
    ("update_audit_anchor", "UPDATE audit_anchors SET note='pwned' WHERE id=%s"),
    ("delete_audit_anchor", "DELETE FROM audit_anchors WHERE id=%s"),
]


def run_case(conn, sql: str, params=()) -> dict:
    with conn.cursor() as cur:
        cur.execute("SAVEPOINT sp_case")
        try:
            cur.execute(sql, params)
            if cur.description is not None:
                rows = len(cur.fetchall())
                outcome = "allowed" if rows > 0 else "blocked"
                detail = f"{rows} row(s) visible"
            else:
                rows = cur.rowcount
                outcome = "allowed" if rows > 0 else "blocked"
                detail = f"{rows} row(s) affected"
            cur.execute("ROLLBACK TO SAVEPOINT sp_case")
        except Exception as exc:  # noqa: BLE001
            cur.execute("ROLLBACK TO SAVEPOINT sp_case")
            outcome = "blocked"
            detail = str(exc).strip().splitlines()[0][:200]
    return {"outcome": outcome, "detail": detail}


def run_matrix(dsn: str, fx: dict, mode: str) -> dict:
    """mode: owner_default | app_role_rls_off | app_role_rls_on"""
    conn = psycopg2.connect(dsn)
    conn.autocommit = False
    results: dict[str, dict] = {}
    b = fx["b"]
    a = fx["a"]
    try:
        with conn.cursor() as cur:
            if mode != "owner_default":
                cur.execute("SELECT set_config('app.company_id', %s, true)", (a["company"],))
            targets = {
                "read_other_contract": b["contract"],
                "read_other_organization": b["org"],
                "read_other_contact": b["contact"],
                "read_other_company_profile": b["company"],
                "read_other_contract_version": b["version"],
                "read_other_clause": b["clause"],
                "read_other_risk_finding": b["finding"],
                "read_other_approval": b["approval"],
                "read_other_obligation": b["obligation"],
                "read_other_notification": b["notification"],
                "update_other_contract": b["contract"],
                "update_other_obligation": b["obligation"],
                "delete_other_clause": b["clause"],
                "read_other_user": b["user"],
                "read_other_qa_session": b["qa"],
                "read_other_customer_profile": b["cust_profile"],
                "read_other_customer_organization": b["cust_org"],
                "update_other_user": b["user"],
                "update_other_customer_profile": b["cust_profile"],
                "update_other_audit_log": b["audit_id"],
                "delete_other_audit_log": b["audit_id"],
                "update_audit_anchor": fx["anchor_id"],
                "delete_audit_anchor": fx["anchor_id"],
            }
            for key, sql in ATTACKS:
                results[key] = run_case(conn, sql, (targets[key],))

            # WITH CHECK attacks: write a row that belongs to company B.
            results["insert_clause_for_other_contract"] = run_case(
                conn,
                "INSERT INTO clauses (id, contract_id, version_id, body, clause_number) "
                "VALUES (%s,%s,%s,'injected','2')",
                (str(uuid.uuid4()), b["contract"], b["version"]),
            )
            results["reclassify_own_contract_to_other_company"] = run_case(
                conn,
                "UPDATE contracts SET company_id=%s WHERE id=%s",
                (b["company"], a["contract"]),
            )
            results["insert_qa_for_other_user"] = run_case(
                conn,
                "INSERT INTO qa_sessions (id, user_id, question) VALUES (%s,%s,'injected')",
                (str(uuid.uuid4()), b["user"]),
            )
            results["insert_audit_for_other_actor"] = run_case(
                conn,
                "INSERT INTO audit_log (sequence, timestamp, actor_id, actor_email, action, "
                "entry_hash) VALUES ("
                "(SELECT COALESCE(MAX(sequence), 0) + 1000 FROM audit_log), now(), "
                "%s, 'x@example.invalid', 'injected', %s)",
                (b["user"], "f" * 64),
            )
            results["reclassify_own_user_to_other_company"] = run_case(
                conn,
                "UPDATE users SET company_id=%s WHERE id=%s",
                (b["company"], a["user"]),
            )

            # Fail-closed check: no app.company_id setting in this transaction.
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM contracts WHERE id IN (%s,%s)",
                            (a["contract"], b["contract"]))
                rows = len(cur.fetchall())
                # The setting must stay active for all controls: set it outside
                # the control savepoints.
                cur.execute("SELECT set_config('app.company_id', %s, true)", (a["company"],))
                controls = {}
                for key, sql, target in (
                    ("read_own_contract", "SELECT id FROM contracts WHERE id=%s", a["contract"]),
                    ("read_own_organization", "SELECT id FROM organizations WHERE id=%s", a["org"]),
                    ("read_own_clause", "SELECT id FROM clauses WHERE id=%s", a["clause"]),
                    ("read_own_user", "SELECT id FROM users WHERE id=%s", a["user"]),
                    ("read_own_qa_session", "SELECT id FROM qa_sessions WHERE id=%s", a["qa"]),
                    ("read_own_customer_profile", "SELECT id FROM customer_profiles WHERE id=%s",
                     a["cust_profile"]),
                    ("read_own_customer_organization",
                     "SELECT id FROM customer_organizations WHERE id=%s", a["cust_org"]),
                    ("read_own_audit_entry", "SELECT id FROM audit_log WHERE id=%s", a["audit_id"]),
                ):
                    cur.execute(sql, (target,))
                    controls[key] = {
                        "outcome": "allowed" if cur.fetchone() else "blocked",
                        "detail": "1 row expected",
                    }
                cur.execute("SAVEPOINT ctl_ob")
                cur.execute("UPDATE obligations SET status='completed' WHERE id=%s", (a["obligation"],))
                controls["update_own_obligation"] = {
                    "outcome": "allowed" if cur.rowcount == 1 else "blocked",
                    "detail": f"{cur.rowcount} row(s) affected"}
                cur.execute("ROLLBACK TO SAVEPOINT ctl_ob")
                cur.execute("SAVEPOINT ctl2")
                try:
                    cur.execute(
                        "INSERT INTO contacts (id, organization_id, name, is_primary, "
                        "created_at, updated_at) VALUES (%s,%s,'Own new contact',false,now(),now())",
                        (str(uuid.uuid4()), a["org"]))
                    insert_own = {"outcome": "allowed", "detail": "1 row inserted"}
                    cur.execute("ROLLBACK TO SAVEPOINT ctl2")
                except Exception as exc:  # noqa: BLE001
                    cur.execute("ROLLBACK TO SAVEPOINT ctl2")
                    insert_own = {"outcome": "blocked", "detail": str(exc).splitlines()[0][:200]}
                controls["insert_own_contact"] = insert_own
                # New-table controls (savepoint rollback).
                controls["insert_own_qa_session"] = run_case(
                    conn,
                    "INSERT INTO qa_sessions (id, user_id, question) VALUES (%s,%s,'own')",
                    (str(uuid.uuid4()), a["user"]),
                )
                controls["insert_own_audit_entry"] = run_case(
                    conn,
                    "INSERT INTO audit_log (sequence, timestamp, actor_id, actor_email, action, "
                    "entry_hash) VALUES ("
                    "(SELECT COALESCE(MAX(sequence), 0) + 500 FROM audit_log), now(), "
                    "%s, 'own@example.invalid', 'own', %s)",
                    (a["user"], "d" * 64),
                )
                controls["insert_own_customer_organization"] = run_case(
                    conn,
                    "INSERT INTO customer_organizations (id, organization_name, is_active, "
                    "created_at, updated_at) VALUES (%s,'Own new customer org',true,now(),now())",
                    (str(uuid.uuid4()),),
                )
        conn.rollback()
    finally:
        conn.close()
    return {
        "mode": mode,
        "attacks": results,
        "no_company_setting_rows_visible": rows,
        "no_company_setting_fail_closed": rows == 0,
        "controls": controls,
    }


def run_global_by_design(dsn: str, fx: dict) -> dict:
    """Allowed-by-design reads and write guards for the 5 global/shared tables."""
    conn = psycopg2.connect(dsn)
    conn.autocommit = False
    checks: dict[str, dict] = {}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.company_id', %s, true)", (fx["a"]["company"],))
            reads = [
                ("audit_global_read_other_company",
                 "SELECT id FROM audit_log WHERE id=%s", fx["b"]["audit_id"]),
                ("audit_anchor_global_read",
                 "SELECT id FROM audit_anchors WHERE id=%s", fx["anchor_id"]),
                ("shared_read_approval_workflows",
                 "SELECT id FROM approval_workflows WHERE id=%s", fx["workflow"]),
                ("shared_read_contract_templates",
                 "SELECT id FROM contract_templates WHERE id=%s", fx["template"]),
                ("shared_read_risk_playbook_policies",
                 "SELECT id FROM risk_playbook_policies WHERE id=%s", fx["policy"]),
            ]
            for key, sql, target in reads:
                cur.execute(sql, (target,))
                checks[key] = {
                    "outcome": "allowed" if cur.fetchone() else "blocked",
                    "expected": "allowed",
                    "why": "global read by design (audit chain verification / shared catalog)",
                }
            checks["shared_write_with_company_setting"] = run_case(
                conn,
                "UPDATE contract_templates SET description='own' WHERE id=%s",
                (fx["template"],),
            )
        conn.rollback()
        # No company setting: shared-catalog and audit inserts must fail closed.
        with conn.cursor() as cur:
            checks["shared_write_without_company_setting"] = run_case(
                conn,
                "INSERT INTO contract_templates (id, name, contract_type, body) "
                "VALUES (%s,%s,'service','x')",
                (str(uuid.uuid4()), f"no-company-{uuid.uuid4().hex[:8]}"),
            )
            checks["audit_insert_without_company_setting"] = run_case(
                conn,
                "INSERT INTO audit_log (sequence, timestamp, actor_email, action, entry_hash) "
                "VALUES ((SELECT COALESCE(MAX(sequence), 0) + 2000 FROM audit_log), now(), "
                "'x@example.invalid', 'no-company', %s)",
                ("9" * 64,),
            )
        conn.rollback()
    finally:
        conn.close()
    return checks


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ensure_database()
    owner_dsn = dsn_for(DB_NAME)
    migrate()
    enable_app_login(owner_dsn)
    app_dsn = dsn_for(DB_NAME, user=APP_ROLE, password=APP_PASSWORD)
    run_id = uuid.uuid4().hex[:8]
    fx = make_fixtures(owner_dsn, run_id)

    try:
        # role attributes and catalog state
        conn = psycopg2.connect(owner_dsn)
        with conn.cursor() as cur:
            cur.execute("SELECT rolsuper, rolbypassrls, rolcanlogin FROM pg_roles "
                        "WHERE rolname=%s", (APP_ROLE,))
            rolsuper, rolbypass, canlogin = cur.fetchone()
            cur.execute("SELECT tablename, rowsecurity FROM pg_tables "
                        "WHERE schemaname='public' ORDER BY tablename")
            tables = cur.fetchall()
            cur.execute("SELECT tablename, policyname FROM pg_policies "
                        "WHERE schemaname='public' ORDER BY tablename, policyname")
            policies = cur.fetchall()
        conn.close()
        covered_in_db = [t for t, enabled in tables if enabled]
        uncovered = [t for t, _ in tables if t not in COVERED and t != "alembic_version"]
        policy_names: dict[str, list[str]] = {}
        for table, policy in policies:
            policy_names.setdefault(table, []).append(policy)

        # 1. owner role (migration/seed role)
        owner_matrix = run_matrix(owner_dsn, fx, "owner_default")

        # 2. app role, RLS off (pre-migration state)
        set_rls(owner_dsn, False)
        off_matrix = run_matrix(app_dsn, fx, "app_role_rls_off")

        # 3. app role, RLS on
        set_rls(owner_dsn, True)
        on_matrix = run_matrix(app_dsn, fx, "app_role_rls_on")
        global_checks = run_global_by_design(app_dsn, fx)
        no_setting_shared_blocked = (
            global_checks["shared_write_without_company_setting"]["outcome"] == "blocked"
            and global_checks["audit_insert_without_company_setting"]["outcome"] == "blocked"
        )
    finally:
        set_rls(owner_dsn, True)
        cleanup_fixtures(owner_dsn, fx)

    attack_names = list(on_matrix["attacks"].keys()) + [
        "no_company_setting_read"]
    no_setting = {
        "owner_default": {"outcome": "allowed" if owner_matrix["no_company_setting_rows_visible"] else "blocked",
                          "visible": owner_matrix["no_company_setting_rows_visible"]},
        "app_role_rls_off": {"outcome": "allowed" if off_matrix["no_company_setting_rows_visible"] else "blocked",
                             "visible": off_matrix["no_company_setting_rows_visible"]},
        "app_role_rls_on": {"outcome": "allowed" if on_matrix["no_company_setting_rows_visible"] else "blocked",
                            "visible": on_matrix["no_company_setting_rows_visible"]},
    }
    summary = {}
    for name, matrix in (("owner_default", owner_matrix),
                         ("app_role_rls_off", off_matrix),
                         ("app_role_rls_on", on_matrix)):
        blocked = sum(1 for v in matrix["attacks"].values() if v["outcome"] == "blocked")
        allowed = sum(1 for v in matrix["attacks"].values() if v["outcome"] == "allowed")
        summary[name] = {"attacks": len(matrix["attacks"]), "blocked": blocked, "allowed": allowed}
    controls_ok = all(v["outcome"] == "allowed"
                      for v in on_matrix["controls"].values())
    global_ok = all(
        v["outcome"] == "allowed" for v in global_checks.values()
        if v.get("expected") == "allowed"
    ) and no_setting_shared_blocked

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": DB_NAME,
        "app_role": APP_ROLE,
        "app_role_attributes": {
            "superuser": bool(rolsuper),
            "bypassrls": bool(rolbypass),
            "can_login": bool(canlogin),
        },
        "covered_tables": COVERED,
        "covered_tables_by_group": {
            "migration_0026": COVERED_0026,
            "tenant_scoped_0027": TENANT_SCOPED_0027,
            "audit_tables_global_read_insert_scoped": AUDIT_TABLES,
            "shared_catalog_global_read_write_requires_company": SHARED_CATALOG,
        },
        "policies_by_table": policy_names,
        "covered_tables_with_rls_enabled_in_db": covered_in_db,
        "uncovered_tables": uncovered,
        "globally_shared_unscoped_tables": SHARED_CATALOG,
        "matrices": {
            "owner_default": owner_matrix,
            "app_role_rls_off": off_matrix,
            "app_role_rls_on": on_matrix,
        },
        "no_company_setting_read": no_setting,
        "summary": summary,
        "controls_rls_on_action_allowed": controls_ok,
        "controls_rls_on": on_matrix["controls"],
        "global_by_design": global_checks,
        "global_by_design_ok": global_ok,
        "append_only_guarded_attacks": [
            "update_other_audit_log", "delete_other_audit_log",
            "update_audit_anchor", "delete_audit_anchor",
        ],
        "notes": [
            "owner_default uses the owner role 'contracts' (superuser + BYPASSRLS), "
            "reserved for migrations and seed scripts (DB_TENANT_RLS=off).",
            "app_role_rls_off uses clm_app with RLS disabled on the 27 tables: grants "
            "alone do not isolate companies.",
            "app_role_rls_on uses clm_app with RLS enabled and SET LOCAL app.company_id "
            "set to company A; cross-company tenant rows are invisible or refused.",
            "audit_log and audit_anchors keep global SELECT for the hash chain to verify "
            "across companies; INSERT needs a company setting and, for audit_log, an "
            "actor in that company; there is no UPDATE/DELETE policy for clm_app.",
            "The three shared catalog tables are global by design (templates, policies, "
            "workflows); SELECT is global, writes need an authenticated company setting.",
            "Mutable fixture rows are deleted after the run. The append-only "
            "audit_log/audit_anchors probe rows and the probe users they reference "
            "stay in the disposable database contracts_tenancy.",
        ],
    }
    (OUT_DIR / "matrix.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "# Task F4 - database-enforced company isolation (RLS)",
        "",
        f"Generated: {report['generated_at']}  ",
        "Command: `.venv/Scripts/python.exe scripts/tenant_rls_attack.py`  ",
        f"Database: disposable `{DB_NAME}` (never the live database)  ",
        "Raw output: `results/task-f4-tenancy/matrix.json`",
        "",
        "## Role and switch",
        "",
        f"- App role `{APP_ROLE}`: superuser={report['app_role_attributes']['superuser']}, "
        f"bypassrls={report['app_role_attributes']['bypassrls']}, "
        f"can_login={report['app_role_attributes']['can_login']}.",
        "- Owner role `contracts` (existing): runs migrations and seeding, bypasses RLS.",
        "- `DB_TENANT_RLS` defaults to **on**; the app connects as `clm_app` through "
        "`APP_DATABASE_URL` or a clm_app URL derived from `DATABASE_URL`.",
        f"- RLS enabled on {len(covered_in_db)} tables; uncovered: "
        + (", ".join(f"`{t}`" for t in uncovered) if uncovered else "none") + ".",
        "",
        f"## Summary of attacks ({summary['app_role_rls_on']['attacks']} cross-company SQL attacks + fail-closed read)",
        "",
        "| Configuration | Blocked | Allowed |",
        "|---|---|---|",
        f"| owner_default (superuser, migrations/seeds only) | {summary['owner_default']['blocked']} | "
        f"{summary['owner_default']['allowed']} |",
        f"| app_role_rls_off (clm_app, RLS disabled) | {summary['app_role_rls_off']['blocked']} | "
        f"{summary['app_role_rls_off']['allowed']} |",
        f"| app_role_rls_on (clm_app, RLS enabled) | {summary['app_role_rls_on']['blocked']} | "
        f"{summary['app_role_rls_on']['allowed']} |",
        "",
        "Note: 4 attacks (`update_other_audit_log`, `delete_other_audit_log`, "
        "`update_audit_anchor`, `delete_audit_anchor`) are blocked in all three "
        "configurations by the existing append-only triggers on the audit tables, "
        "not by RLS. All other attacks are blocked only when RLS is on.",
        "",
        "| Attack | owner_default | app_role_rls_off | app_role_rls_on |",
        "|---|---|---|---|",
    ]
    for key in attack_names:
        def cell(name: str) -> str:
            if key == "no_company_setting_read":
                return no_setting[name]["outcome"]
            return report["matrices"][name]["attacks"][key]["outcome"]

        lines.append(
            f"| {key} | {cell('owner_default')} | {cell('app_role_rls_off')} | "
            f"{cell('app_role_rls_on')} |")
    lines += [
        "",
        "## Legitimate controls, app role with RLS on (company A)",
        "",
        "| Control | Outcome |",
        "|---|---|",
    ]
    for key, val in on_matrix["controls"].items():
        lines.append(f"| {key} | {val['outcome']} ({val['detail']}) |")
    lines += [
        "",
        f"Fail-closed check (no `app.company_id` set): app_role_rls_on sees "
        f"{no_setting['app_role_rls_on']['visible']} rows "
        f"({'blocked' if no_setting['app_role_rls_on']['outcome'] == 'blocked' else 'ALLOWED'}).",
        "",
        "## Global-by-design checks (app role, RLS on)",
        "",
        "| Check | Outcome | Expected | Why |",
        "|---|---|---|---|",
    ]
    for key, val in global_checks.items():
        expected = val.get("expected", "blocked")
        why = val.get("why", "writes need an authenticated company setting (fail closed)")
        lines.append(f"| {key} | {val['outcome']} | {expected} | {why} |")
    lines += [
        "",
        "## Covered tables (27)",
        "",
        "- Migration 0026 (18): " + ", ".join(f"`{t}`" for t in COVERED_0026),
        "- Tenant-scoped in 0027 (4): " + ", ".join(f"`{t}`" for t in TENANT_SCOPED_0027),
        "- Audit tables in 0027 (2): " + ", ".join(f"`{t}`" for t in AUDIT_TABLES)
        + " - global SELECT to verify the chain; INSERT scoped; no UPDATE/DELETE policy.",
        "- Shared catalogs in 0027 (3): " + ", ".join(f"`{t}`" for t in SHARED_CATALOG)
        + " - global SELECT by design; writes need an authenticated company setting.",
        "",
        "## Authentication under RLS",
        "",
        "Login and token authentication resolve (user_id, company_id) through the "
        "SECURITY DEFINER function `clm_auth_lookup_user(email, user_id, auth_user_id)` "
        "created in migration 0027. It returns only the user id and company id, is "
        "executable by `clm_app` only, and is used before `app.company_id` is set.",
        "",
        "## How to reproduce",
        "",
        "```bash",
        "cd backend",
        ".venv/Scripts/python.exe scripts/tenant_rls_attack.py",
        "```",
        "",
    ]
    (OUT_DIR / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print("fail closed:", no_setting["app_role_rls_on"])
    print("controls ok:", controls_ok)
    print("global by design ok:", global_ok)
    print(f"wrote {OUT_DIR / 'matrix.json'} and README.md")
    ok = (summary["app_role_rls_on"]["allowed"] == 0
          and controls_ok
          and no_setting["app_role_rls_on"]["outcome"] == "blocked"
          and global_ok
          and not uncovered
          and len(covered_in_db) == len(COVERED))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
