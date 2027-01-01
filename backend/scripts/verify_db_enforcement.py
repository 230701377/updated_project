import sys, uuid
from datetime import datetime, timezone
sys.path.insert(0, ".")

import psycopg2
from app.core.config import settings
from app.db.session import SessionLocal
from app.models.models import Contract, ApprovalWorkflow, Approval

uid = uuid.uuid4().hex[:10]
db = SessionLocal()
contract = Contract(title=f"DB enforcement probe {uid}", contract_number=f"DBT-{uid}",
                    contract_type="service", status="pending_approval")
workflow = ApprovalWorkflow(name=f"DBT flow {uid}", definition={"steps": []})
db.add_all([contract, workflow])
db.flush()
now = datetime.now(timezone.utc)
for index, decision in enumerate(["pending", "not_started", "not_started"]):
    db.add(Approval(contract_id=contract.id, workflow_id=workflow.id, step_index=index,
                    step_name=f"Step {index}", required_role="legal",
                    decision=decision, due_at=now))
db.commit()
contract_id, workflow_id = contract.id, workflow.id
db.close()

dsn = settings.DATABASE_URL.replace("+psycopg2", "")
conn = psycopg2.connect(dsn)
conn.autocommit = False
cur = conn.cursor()


def attempt(label, sql, params=()):
    cur.execute("SAVEPOINT probe")
    try:
        cur.execute(sql, params)
        cur.execute("RELEASE SAVEPOINT probe")
        print(f"ALLOWED  {label}")
        return "allowed"
    except Exception as exc:
        cur.execute("ROLLBACK TO SAVEPOINT probe")
        print(f"BLOCKED  {label}: {str(exc).splitlines()[0]}")
        return "blocked"


try:
    attempt(
        "insert step 1 as active (pending)",
        "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
        "required_role, decision, due_at, created_at) VALUES (%s,%s,%s,1,'Injected','legal',"
        "'pending', now(), now())",
        (str(uuid.uuid4()), contract_id, workflow_id),
    )
    attempt(
        "approve a locked step (not_started -> approved)",
        "UPDATE approvals SET decision='approved' WHERE contract_id=%s AND step_index=1",
        (contract_id,),
    )
    attempt(
        "activate step 2 while step 0 is still pending",
        "UPDATE approvals SET decision='pending' WHERE contract_id=%s AND step_index=2",
        (contract_id,),
    )
    attempt(
        "approve the active step 0 (pending -> approved)",
        "UPDATE approvals SET decision='approved' WHERE contract_id=%s AND step_index=0",
        (contract_id,),
    )
    attempt(
        "re-open an approved step (approved -> pending)",
        "UPDATE approvals SET decision='pending' WHERE contract_id=%s AND step_index=0",
        (contract_id,),
    )
    attempt(
        "activate step 1 now that step 0 is approved",
        "UPDATE approvals SET decision='pending' WHERE contract_id=%s AND step_index=1",
        (contract_id,),
    )
    attempt(
        "approve step 1 (pending -> approved)",
        "UPDATE approvals SET decision='approved' WHERE contract_id=%s AND step_index=1",
        (contract_id,),
    )
    attempt(
        "change an approved step to changes_requested",
        "UPDATE approvals SET decision='changes_requested' WHERE contract_id=%s AND step_index=1",
        (contract_id,),
    )
finally:
    conn.rollback()
    cur.close()
    conn.close()

cleanup = SessionLocal()
# The contract delete cascades to approvals; migration 0017 refuses a direct
# DELETE of a decided approval row.
cleanup.query(Contract).filter(Contract.id == contract_id).delete()
cleanup.query(ApprovalWorkflow).filter(ApprovalWorkflow.id == workflow_id).delete()
cleanup.commit()
cleanup.close()
print("cleanup done")
