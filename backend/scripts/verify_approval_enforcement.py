"""Attempt every illegal approval transition with raw SQL and record the result.

This bypasses the API, the ORM and the workflow engine on purpose: the paper
claims database enforcement, so the database must be the thing that refuses.

What it does
------------
1. Reads the live trigger definition (``pg_get_triggerdef``) and the function
   source, so the report shows what is actually installed, not what a migration
   file says.
2. Creates one probe contract with three approval steps (step 0 pending, steps
   1 and 2 not_started), inside a transaction that is rolled back.
3. Runs each attempt in a SAVEPOINT, so a rejected statement never aborts the
   probe.
4. Writes ``results/task-1.1-trigger/enforcement.json`` and a README with the
   attempt -> outcome table.

Run from backend/ with the real database reachable:

    .venv/Scripts/python.exe scripts/verify_approval_enforcement.py
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg2
from psycopg2.extras import RealDictCursor

from app.core.config import settings

BACKEND_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = BACKEND_ROOT.parent / "results" / "task-1.1-trigger"
DSN = settings.DATABASE_URL.replace("+psycopg2", "").replace("postgresql+psycopg2", "postgresql")


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex[:10]
    contract_id = str(uuid.uuid4())
    workflow_id = str(uuid.uuid4())
    created_steps: dict[int, str] = {}

    conn = psycopg2.connect(DSN)
    conn.autocommit = False
    attempts: list[dict] = []
    trigger_def = None
    function_src = None

    try:
        # Three real decider rows: migration 0015 requires decided_by on a final
        # decision, and separation of duties allows one decision per person per
        # contract. The probe must satisfy that like the application does.
        probe_roles = {"a": "legal", "b": "manager", "c": "finance"}
        probe_users = {name: str(uuid.uuid4()) for name in probe_roles}
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            for name, user_id in probe_users.items():
                cur.execute(
                    "INSERT INTO users (id, email, full_name, hashed_password, role, is_active, "
                    "created_at, updated_at) VALUES (%s,%s,'Trigger probe user','x',%s,true,now(),now())",
                    (user_id, f"trigger-probe-{run_id}-{name}@example.invalid", probe_roles[name]),
                )
            cur.execute(
                "SELECT pg_get_triggerdef(oid) AS def, tgname, tgenabled "
                "FROM pg_trigger WHERE tgname = 'trg_enforce_approval_transition'"
            )
            row = cur.fetchone()
            trigger_def = row["def"] if row else None
            cur.execute(
                "SELECT pg_get_functiondef('enforce_approval_transition()'::regprocedure) AS src"
            )
            function_src = cur.fetchone()["src"]

            # Probe fixtures. These comply with the trigger, so they set up the
            # illegal attempts that follow.
            cur.execute(
                "INSERT INTO contracts (id, title, contract_number, contract_type, status, "
                "lifecycle_status, analysis_status, approval_status, risk_level, created_at, updated_at) "
                "VALUES (%s, %s, %s, 'service', 'pending_approval', 'in_approval', 'completed', "
                "'pending', 'low', now(), now())",
                (contract_id, f"Trigger probe {run_id}", f"TRG-{run_id}"),
            )
            cur.execute(
                "INSERT INTO approval_workflows (id, name, definition, is_default, is_active, created_at, updated_at) "
                "VALUES (%s, %s, %s, false, true, now(), now())",
                (workflow_id, f"Trigger probe flow {run_id}",
                 json.dumps({"steps": [{"name": "S0", "role": "legal"},
                                       {"name": "S1", "role": "manager"},
                                       {"name": "S2", "role": "finance"}]})),
            )
            for index, decision in enumerate(("pending", "not_started", "not_started")):
                step_id = str(uuid.uuid4())
                created_steps[index] = step_id
                cur.execute(
                    "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
                    "required_role, decision, sla_hours, due_at, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,48, now(), now())",
                    (step_id, contract_id, workflow_id, index, f"S{index}",
                     ("legal", "manager", "finance")[index], decision),
                )

        def attempt(key: str, label: str, expected: str, sql: str, params=()) -> None:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SAVEPOINT probe")
                try:
                    cur.execute(sql, params)
                    cur.execute("RELEASE SAVEPOINT probe")
                    outcome, error = "allowed", None
                except Exception as exc:  # noqa: BLE001 - the error text is the evidence
                    cur.execute("ROLLBACK TO SAVEPOINT probe")
                    outcome, error = "blocked", str(exc).splitlines()[0].strip()
            attempts.append({
                "id": key,
                "attempt": label,
                "expected": expected,
                "outcome": outcome,
                "error": error,
                "pass": outcome == expected,
            })

        step0, step1, step2 = created_steps[0], created_steps[1], created_steps[2]

        attempt(
            "I1",
            "INSERT step 1 as active (decision = pending)",
            "blocked",
            "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
            "required_role, decision, sla_hours, due_at, created_at) "
            "VALUES (%s,%s,%s,1,'Injected','manager','pending',48, now(), now())",
            (str(uuid.uuid4()), contract_id, workflow_id),
        )
        attempt(
            "I2",
            "INSERT step 3 already approved (fabricated history)",
            "blocked",
            "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
            "required_role, decision, sla_hours, due_at, decided_at, created_at) "
            "VALUES (%s,%s,%s,3,'Injected','finance','approved',48, now(), now(), now())",
            (str(uuid.uuid4()), contract_id, workflow_id),
        )
        attempt(
            "U1",
            "Activate step 2 while step 0 is still pending",
            "blocked",
            "UPDATE approvals SET decision='pending' WHERE id=%s",
            (step2,),
        )
        attempt(
            "U2",
            "Approve step 1 while it is not_started",
            "blocked",
            "UPDATE approvals SET decision='approved', decided_at=now() WHERE id=%s",
            (step1,),
        )
        attempt(
            "U3",
            "Approve step 2 out of order (step 1 still not_started)",
            "blocked",
            "UPDATE approvals SET decision='approved', decided_at=now() WHERE id=%s",
            (step2,),
        )
        attempt(
            "U4",
            "Move step 1 to step_index 9 (rewrite position)",
            "blocked",
            "UPDATE approvals SET step_index=9 WHERE id=%s",
            (step1,),
        )
        attempt(
            "U5",
            "Move the step to another contract",
            "blocked",
            "UPDATE approvals SET contract_id=%s WHERE id=%s",
            (str(uuid.uuid4()), step1),
        )
        attempt(
            "L1",
            "Approve the active step 0 (pending -> approved) [legal]",
            "allowed",
            "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
            (probe_users["a"], step0),
        )
        attempt(
            "U6",
            "Re-open the approved step 0 (approved -> pending)",
            "blocked",
            "UPDATE approvals SET decision='pending' WHERE id=%s",
            (step0,),
        )
        attempt(
            "U7",
            "Change the approved step 0 to changes_requested",
            "blocked",
            "UPDATE approvals SET decision='changes_requested' WHERE id=%s",
            (step0,),
        )
        attempt(
            "L2",
            "Activate step 1 after step 0 is approved [legal -> manager]",
            "allowed",
            "UPDATE approvals SET decision='pending' WHERE id=%s",
            (step1,),
        )
        attempt(
            "U8",
            "Activate step 2 while step 1 is only pending, not approved",
            "blocked",
            "UPDATE approvals SET decision='pending' WHERE id=%s",
            (step2,),
        )
        attempt(
            "U12",
            "Same person decides a second step of the contract (separation of duties)",
            "blocked",
            "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
            (probe_users["a"], step1),
        )
        attempt(
            "U13",
            "Decide a manager step as a legal user (role checked in the database)",
            "blocked",
            "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
            (probe_users["c"], step1),
        )
        attempt(
            "L3",
            "Approve step 1 (pending -> approved) [manager]",
            "allowed",
            "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
            (probe_users["b"], step1),
        )
        attempt(
            "D1",
            "DELETE a not_started step",
            "blocked",
            f"DELETE FROM approvals WHERE id='{step2}'",
        )
        attempt(
            "U9",
            "Approve step 2 normally first, so it is pending and legal (setup for G2)",
            "allowed",
            "UPDATE approvals SET decision='pending' WHERE id=%s",
            (step2,),
        )
        attempt(
            "U10",
            "Reject step 1 after it was approved",
            "blocked",
            "UPDATE approvals SET decision='rejected' WHERE id=%s",
            (step1,),
        )
        attempt(
            "G1",
            "DELETE an approved step (blocked by the delete guard)",
            "blocked",
            f"DELETE FROM approvals WHERE id='{step1}'",
        )
        attempt(
            "G2",
            "Approve step 2 after the blocked delete (step 1 is still present) [finance]",
            "allowed",
            "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
            (probe_users["c"], step2),
        )
        attempt(
            "U11",
            "Set comments only on a decided step (must stay possible)",
            "allowed",
            "UPDATE approvals SET comments='note added after decision' WHERE id=%s",
            (step0,),
        )
    finally:
        conn.rollback()
        conn.close()

    total = len(attempts)
    passed = sum(1 for a in attempts if a["pass"])
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": DSN.rsplit("@", 1)[-1],
        "trigger_definition": trigger_def,
        "function_source": function_src,
        "probe": {"contract_id": contract_id, "workflow_id": workflow_id,
                  "steps": len(created_steps), "run_id": run_id},
        "attempts": attempts,
        "summary": {"total": total, "matching_expectation": passed, "mismatches": total - passed},
        "note": "Every statement ran on PostgreSQL with raw psycopg2, no ORM and no API. "
                "The probe rows were rolled back.",
    }
    (OUT_DIR / "enforcement.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "# Task 1.1 - database enforcement of approval transitions",
        "",
        f"Command: `.venv/Scripts/python.exe scripts/verify_approval_enforcement.py`  ",
        f"Database: `{report['database']}`  ",
        f"Generated: {report['generated_at']}  ",
        f"Raw output: `results/task-1.1-trigger/enforcement.json`",
        "",
        "## Installed trigger",
        "",
        "```sql",
        trigger_def or "TRIGGER NOT FOUND",
        "```",
        "",
        "## Attempts (raw SQL, no ORM, no API)",
        "",
        "| ID | Attempt | Expected | Actual | Error returned |",
        "|----|---------|----------|--------|----------------|",
    ]
    for a in attempts:
        error = (a["error"] or "-").replace("|", "\\|")
        lines.append(f"| {a['id']} | {a['attempt']} | {a['expected']} | {a['outcome']} | {error} |")
    lines += [
        "",
        f"**{passed} of {total} attempts matched the expectation.**",
        "",
        "## How to reproduce",
        "",
        "1. `docker compose up -d db`",
        "2. `cd backend && .venv/Scripts/python.exe scripts/verify_approval_enforcement.py`",
        "",
        "The probe contract, workflow and steps are created in one transaction and rolled back,",
        "so no reported data changes.",
    ]
    (OUT_DIR / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    for a in attempts:
        mark = "PASS" if a["pass"] else "MISMATCH"
        print(f"{mark:9} {a['id']:4} {a['attempt'][:70]:72} {a['outcome']}")
    print(f"\ntrigger: {trigger_def}")
    print(f"result: {passed}/{total} matched -> {OUT_DIR / 'enforcement.json'}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
