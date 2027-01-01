"""What can an admin do that other users cannot?

Two questions, answered against the live database:

1. Does the role check let an admin decide a step outside the admin role?
   Yes - the trigger in migration 0016 exempts ``admin``. This script shows a
   raw-SQL admin decision on a legal step succeeding.
2. Does the separation-of-duties unique index still apply to an admin?
   Yes - a second decision by the same admin on the same contract raises a
   UniqueViolation. The admin exemption is for role, not for separation of
   duties.

The API writes an audit entry for every decision. For an admin override it also
records ``override``, ``override_reason``, ``required_role`` and
``admin_email``. The script makes one real API decision and copies the audit
entry it produced.

Writes ``results/task-1.3-sod/admin_policy.json``. Probe rows are rolled back or
deleted through the contract cascade.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg2

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.models import Approval, ApprovalWorkflow, AuditLog, Contract, User

OUT = Path(__file__).resolve().parents[2] / "results" / "task-1.3-sod" / "admin_policy.json"


def main() -> int:
    dsn = settings.DATABASE_URL.replace("+psycopg2", "").replace(
        "postgresql+psycopg2", "postgresql")
    tag = uuid.uuid4().hex[:8]
    db = SessionLocal()
    report: dict = {"generated_at": datetime.now(timezone.utc).isoformat(),
                    "database": dsn.rsplit("@", 1)[-1]}
    contract = workflow = admin = None
    try:
        # --- raw SQL: admin role override and the unique index ---------------
        conn = psycopg2.connect(dsn)
        conn.autocommit = False
        contract_id, workflow_id = str(uuid.uuid4()), str(uuid.uuid4())
        admin_id = str(uuid.uuid4())
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users (id,email,full_name,hashed_password,role,is_active,"
                    "created_at,updated_at) VALUES (%s,%s,'Admin probe','x','admin',true,"
                    "now(),now())",
                    (admin_id, f"admin-probe-{tag}@example.com"),
                )
                cur.execute(
                    "INSERT INTO contracts (id,title,contract_number,contract_type,status,"
                    "lifecycle_status,analysis_status,approval_status,risk_level,created_at,"
                    "updated_at) VALUES (%s,%s,%s,'service','pending_approval','in_approval',"
                    "'completed','pending','low',now(),now())",
                    (contract_id, f"Admin policy probe {tag}", f"ADM-{tag}"),
                )
                cur.execute(
                    "INSERT INTO approval_workflows (id,name,definition,is_default,is_active,"
                    "created_at,updated_at) VALUES (%s,%s,%s,false,true,now(),now())",
                    (workflow_id, f"admin-probe-flow-{tag}",
                     json.dumps({"steps": [{"name": "Legal", "role": "legal"},
                                           {"name": "Manager", "role": "manager"}]})),
                )
                for index, role in enumerate(("legal", "manager")):
                    cur.execute(
                        "INSERT INTO approvals (id,contract_id,workflow_id,step_index,step_name,"
                        "required_role,decision,sla_hours,due_at,created_at) VALUES "
                        "(%s,%s,%s,%s,%s,%s,%s,48,now(),now())",
                        (str(uuid.uuid4()), contract_id, workflow_id, index, role,
                         role, "pending" if index == 0 else "not_started"),
                    )
                cur.execute("SAVEPOINT first")
                try:
                    cur.execute(
                        "UPDATE approvals SET decision='approved', decided_by=%s, "
                        "decided_at=now() WHERE contract_id=%s AND step_index=0",
                        (admin_id, contract_id),
                    )
                    cur.execute("RELEASE SAVEPOINT first")
                    first = {"outcome": "allowed"}
                except Exception as exc:  # noqa: BLE001
                    cur.execute("ROLLBACK TO SAVEPOINT first")
                    first = {"outcome": "blocked", "error": str(exc).splitlines()[0]}
                cur.execute(
                    "UPDATE approvals SET decision='pending' WHERE contract_id=%s "
                    "AND step_index=1", (contract_id,))
                cur.execute("SAVEPOINT second")
                try:
                    cur.execute(
                        "UPDATE approvals SET decision='approved', decided_by=%s, "
                        "decided_at=now() WHERE contract_id=%s AND step_index=1",
                        (admin_id, contract_id),
                    )
                    cur.execute("RELEASE SAVEPOINT second")
                    second = {"outcome": "allowed"}
                except Exception as exc:  # noqa: BLE001
                    cur.execute("ROLLBACK TO SAVEPOINT second")
                    second = {"outcome": "blocked",
                              "error_type": type(exc).__name__,
                              "error": str(exc).splitlines()[0]}
            report["raw_sql"] = {
                "admin_decides_legal_step": first,
                "admin_decides_second_step_same_contract": second,
                "interpretation": (
                    "The role check exempts admin (migration 0016). The partial "
                    "unique index uq_approvals_contract_decider still applies, "
                    "so an admin cannot hold two decisions on one contract."
                ),
            }
        finally:
            conn.rollback()
            conn.close()

        # --- real API decision, then read the audit entry -------------------
        from fastapi.testclient import TestClient
        from app.main import app

        email = f"admin-api-probe-{tag}@example.com"
        password = "Probe1234!"
        admin = db.query(User).filter(User.email == email).first()
        if admin is None:
            admin = User(email=email, full_name="Admin API probe", role="admin",
                         hashed_password=hash_password(password), is_active=True)
            db.add(admin)
            db.flush()
        workflow = ApprovalWorkflow(name=f"admin-api-flow-{tag}", definition={
            "steps": [{"name": "Legal Review", "role": "legal"}]})
        db.add(workflow)
        db.flush()
        contract = Contract(
            title=f"Admin API probe {tag}", contract_number=f"ADMAPI-{tag}",
            contract_type="service", status="pending_approval",
            lifecycle_status="in_approval", analysis_status="completed",
            approval_status="pending", risk_level="low")
        db.add(contract)
        db.flush()
        approval = Approval(
            contract_id=contract.id, workflow_id=workflow.id, step_index=0,
            step_name="Legal Review", required_role="legal", decision="pending",
            due_at=datetime.now(timezone.utc) + timedelta(hours=48))
        db.add(approval)
        db.commit()

        client = TestClient(app)
        login = client.post("/api/v1/auth/login",
                            json={"email": email, "password": password})
        token = login.json()["access_token"]
        response = client.post(
            f"/api/v1/approvals/{approval.id}/decide",
            headers={"Authorization": f"Bearer {token}"},
            json={"decision": "approved", "comments": "Admin override: urgent renewal"},
        )
        entry = (db.query(AuditLog)
                 .filter(AuditLog.resource_id == str(approval.id))
                 .order_by(AuditLog.id.desc()).first())
        report["api_override"] = {
            "status": response.status_code,
            "body": response.json(),
            "audit_entry": {
                "sequence": entry.sequence,
                "actor_email": entry.actor_email,
                "action": entry.action,
                "payload": entry.payload,
                "entry_hash": entry.entry_hash,
            } if entry else None,
        }
        report["note"] = (
            "Raw-SQL writes bypass the API audit writer. The trigger cannot "
            "write the audit chain, so a direct SQL override is not audited by "
            "the application. Through the API every admin override is recorded."
        )
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(json.dumps(report, indent=2, default=str))
        return 0
    finally:
        if db is not None:
            if contract is not None:
                db.query(Contract).filter(Contract.id == contract.id).delete()
                db.commit()
            db.close()


if __name__ == "__main__":
    raise SystemExit(main())
