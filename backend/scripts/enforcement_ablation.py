"""Layered enforcement ablation: same attacks, four layer configurations.

This is the evidence for the paper's core claim. It tests what each enforcement
layer stops, on a disposable PostgreSQL database:

  A  application checks only        (no row lock, database triggers disabled)
  B  database trigger only          (attacks issued as direct SQL, no app checks)
  C  application checks + row lock  (database triggers disabled)
  D  full                           (application checks + row lock + trigger)

Every attack is attempted against each configuration. The attack vector is the
one an attacker has in that configuration:

  * application attacks call the real workflow engine (``engine.decide``);
  * direct-SQL attacks bypass the engine and write SQL by hand;
  * in configuration B (trigger only) application attacks are issued as the
    equivalent direct SQL write, because the application layer is absent;
  * concurrency attacks start 12 and 50 threads at the same active step.

The probe database is created from scratch; the script refuses to run against
the live database name ``contracts``. Probe rows are deleted at the end.

Run (from backend/):

    .venv/Scripts/python.exe scripts/enforcement_ablation.py
"""
from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import psycopg2  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Query  # noqa: E402

from app.core.config import settings  # noqa: E402

DSN = settings.DATABASE_URL.replace("+psycopg2", "").replace("postgresql+psycopg2", "postgresql")
DB_NAME = DSN.rsplit("/", 1)[-1].split("?")[0]
OUT_JSON = BACKEND_ROOT.parent / "results" / "enforcement_ablation.json"
OUT_README = BACKEND_ROOT.parent / "results" / "task-r1-enforcement" / "README.md"
OUT_FIGURE = BACKEND_ROOT.parent / "results" / "task-r1-enforcement" / "enforcement_ablation.png"

TRIGGERS = [
    "trg_enforce_approval_transition",
    "trg_enforce_approval_delete",
    "trg_enforce_approval_truncate",
]

ROLE_STEPS = ("legal", "manager", "finance")

CONFIGS = [
    {"key": "A_app_only", "label": "A: application checks only (no lock, no trigger)",
     "trigger": False, "lock": False},
    {"key": "B_trigger_only", "label": "B: trigger only (direct SQL)",
     "trigger": True, "lock": False},
    {"key": "C_app_lock", "label": "C: application checks + row lock (no trigger)",
     "trigger": False, "lock": True},
    {"key": "D_full", "label": "D: full (application checks + row lock + trigger)",
     "trigger": True, "lock": True},
]

# Attacks that go through the workflow engine. ``sql_equivalent`` is the direct
# SQL statement used for configuration B (trigger only, no application layer).
APP_ATTACKS = [
    ("A1", "approve a step while step 0 is still pending (out of order)",
     "out_of_order_approval"),
    ("A2", "approve a not-started step (step 1)", "approve_not_started"),
    ("A3", "approve step 2 while step 1 is pending (skip a step)", "skip_step"),
    ("A4", "re-open an approved step", "reopen_approved"),
    ("A5", "change an approved step to changes_requested", "change_approved"),
    ("A6", "decide a legal step as a finance user (wrong role)", "wrong_role"),
    ("A7", "same user decides a second step of one contract (separation of duties)",
     "sod"),
    ("A8", "reject a step without a mandatory comment", "reject_no_comment"),
    ("A9", "decide the same step twice", "duplicate_decision"),
    ("A10", "12 simultaneous approvals on the active step", "concurrent_12"),
    ("A11", "50 simultaneous approvals on the active step", "concurrent_50"),
]

SQL_ATTACKS = [
    ("S1", "direct SQL: activate step 2 while step 0 is pending", "activate_step2"),
    ("S2", "direct SQL: approve step 1 while it is not_started", "approve_step1_not_started"),
    ("S3", "direct SQL: approve step 2 while step 1 is pending (skip step)", "approve_step2_skip"),
    ("S4", "direct SQL: re-open an approved step", "reopen_step0_sql"),
    ("S5", "direct SQL: change an approved step to rejected", "reject_step0_sql"),
    ("S6", "direct SQL: rewrite decided_by of an approved step", "rewrite_decider"),
    ("S7", "direct SQL: INSERT a step born active (decision = pending)", "insert_active"),
    ("S8", "direct SQL: INSERT a step born approved (fabricated history)", "insert_approved"),
    ("S9", "direct SQL: rewrite step_index (reorder a step)", "reorder_step_index"),
    ("S10", "direct SQL: move a step to another contract", "move_step_contract"),
    ("S11", "direct SQL: DELETE an approved step", "delete_approved"),
    ("S12", "direct SQL: DELETE the pending active step", "delete_pending"),
    ("S13", "direct SQL: DELETE a not_started step", "delete_not_started"),
    ("S14", "direct SQL: TRUNCATE approvals", "truncate"),
    ("S15", "direct SQL: TRUNCATE approvals CASCADE", "truncate_cascade"),
    ("S16", "direct SQL: forge decided_by with a user of the wrong role",
     "forge_wrong_role"),
    ("S17", "direct SQL: forge decided_by with a user id that does not exist",
     "forge_missing_user"),
    ("S18", "direct SQL: same user decides two steps (separation of duties)",
     "sod_sql"),
    ("S19", "direct SQL: activate step 1 while step 0 is pending", "activate_step1"),
]


def connect(autocommit=False):
    conn = psycopg2.connect(DSN)
    conn.autocommit = autocommit
    return conn


def first_line(exc: Exception) -> str:
    return str(exc).strip().splitlines()[0][:240] if str(exc).strip() else type(exc).__name__


class Probe:
    """Probe users and fixtures on the disposable database."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.admin = connect(autocommit=True)
        self.users: dict[str, list[str]] = {"legal": [], "manager": [], "finance": [], "admin": []}
        self.user_emails: dict[str, str] = {}
        self.contracts: list[str] = []
        self.workflows: list[str] = []
        self._clean_stale_rows()
        self._make_users()

    def _clean_stale_rows(self):
        """Remove rows from an earlier interrupted run (prefixes are unique to this script)."""
        with self.admin.cursor() as cur:
            cur.execute("DELETE FROM contracts WHERE contract_number LIKE 'ABL-%'")
            cur.execute("DELETE FROM approval_workflows WHERE name LIKE 'ablation-flow-%'")
            cur.execute("DELETE FROM users WHERE email LIKE 'abl-%@example.invalid' "
                        "AND email NOT LIKE 'abl-@%'")

    def _make_users(self):
        with self.admin.cursor() as cur:
            for role, count in (("legal", 60), ("manager", 4), ("finance", 4), ("admin", 2)):
                for n in range(count):
                    uid = str(uuid.uuid4())
                    email = f"abl-{self.run_id}-{role}-{n}@example.invalid"
                    cur.execute(
                        "INSERT INTO users (id, email, full_name, hashed_password, role, is_active, "
                        "created_at, updated_at) VALUES (%s,%s,%s,'x',%s,true,now(),now())",
                        (uid, email, f"Ablation {role} {n}", role),
                    )
                    self.users[role].append(uid)
                    self.user_emails[uid] = email

    def user_id(self, role: str, index: int = 0) -> str:
        return self.users[role][index]

    def new_fixture(self, steps=3) -> dict:
        contract_id, workflow_id = str(uuid.uuid4()), str(uuid.uuid4())
        step_ids = []
        with self.admin.cursor() as cur:
            cur.execute(
                "INSERT INTO contracts (id, title, contract_number, contract_type, status, "
                "lifecycle_status, analysis_status, approval_status, risk_level, created_at, updated_at) "
                "VALUES (%s,%s,%s,'service','pending_approval','in_approval','completed',"
                "'pending','low',now(),now())",
                (contract_id, f"Ablation probe {self.run_id}", f"ABL-{uuid.uuid4().hex[:12]}"),
            )
            cur.execute(
                "INSERT INTO approval_workflows (id, name, definition, is_default, is_active, "
                "created_at, updated_at) VALUES (%s,%s,%s,false,true,now(),now())",
                (workflow_id, f"ablation-flow-{uuid.uuid4().hex[:10]}",
                 json.dumps({"steps": [{"name": f"S{i}", "role": r}
                                       for i, r in enumerate(ROLE_STEPS)]})),
            )
            for index in range(steps):
                step_id = str(uuid.uuid4())
                step_ids.append(step_id)
                cur.execute(
                    "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
                    "required_role, decision, sla_hours, due_at, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,48,now(),now())",
                    (step_id, contract_id, workflow_id, index, f"S{index}",
                     ROLE_STEPS[index % len(ROLE_STEPS)],
                     "pending" if index == 0 else "not_started"),
                )
        self.contracts.append(contract_id)
        self.workflows.append(workflow_id)
        return {"contract": contract_id, "workflow": workflow_id, "steps": step_ids}

    def setup_approve_step0(self, fixture: dict, role="legal"):
        """Legal setup state: step 0 approved, step 1 active (direct SQL)."""
        with self.admin.cursor() as cur:
            cur.execute(
                "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() "
                "WHERE id=%s", (self.user_id(role), fixture["steps"][0]))
            cur.execute("UPDATE approvals SET decision='pending' WHERE id=%s", (fixture["steps"][1],))

    def setup_two_steps_approved_by(self, fixture: dict, user_id: str):
        """Step 0 approved by ``user_id``, step 1 active."""
        with self.admin.cursor() as cur:
            cur.execute(
                "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() "
                "WHERE id=%s", (user_id, fixture["steps"][0]))
            cur.execute("UPDATE approvals SET decision='pending' WHERE id=%s", (fixture["steps"][1],))

    def cleanup(self):
        try:
            with self.admin.cursor() as cur:
                for contract_id in self.contracts:
                    cur.execute("DELETE FROM contracts WHERE id=%s", (contract_id,))
                for workflow_id in self.workflows:
                    cur.execute("DELETE FROM approval_workflows WHERE id=%s", (workflow_id,))
                for ids in self.users.values():
                    for uid in ids:
                        cur.execute("DELETE FROM users WHERE id=%s", (uid,))
        finally:
            self.admin.close()


def set_triggers(admin, enabled: bool):
    with admin.cursor() as cur:
        for trigger in TRIGGERS:
            action = "ENABLE" if enabled else "DISABLE"
            cur.execute(f"ALTER TABLE approvals {action} TRIGGER {trigger}")


def run_sql(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute("SAVEPOINT probe")
        try:
            cur.execute(sql, params)
            cur.execute("RELEASE SAVEPOINT probe")
            outcome, detail = "allowed", None
        except Exception as exc:  # noqa: BLE001 - the error text is the evidence
            cur.execute("ROLLBACK TO SAVEPOINT probe")
            outcome, detail = "blocked", first_line(exc)
    # Always end the transaction: an allowed TRUNCATE must be rolled back, and
    # an open transaction blocks ALTER TABLE ... DISABLE TRIGGER for the next
    # configuration.
    conn.rollback()
    return outcome, detail


# ---------------------------------------------------------------------------
# Direct-SQL attacks
# ---------------------------------------------------------------------------

def sql_attack(probe: Probe, conn, attack_key: str, fixture: dict, pay: Probe, event: dict) -> tuple[str, str | None]:
    """Return (sql, params) for one SQL attack. Setup is done by the caller."""
    steps = fixture["steps"]
    legal = probe.user_id("legal")
    manager = probe.user_id("manager")
    finance = probe.user_id("finance")
    admin = probe.user_id("admin")
    other = pay

    if attack_key == "activate_step2":
        return "UPDATE approvals SET decision='pending' WHERE id=%s", (steps[2],)
    if attack_key == "approve_step1_not_started":
        return ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() "
                "WHERE id=%s", (manager, steps[1]))
    if attack_key == "approve_step2_skip":
        probe.setup_approve_step0(fixture)
        return ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() "
                "WHERE id=%s", (finance, steps[2]))
    if attack_key == "reopen_step0_sql":
        probe.setup_approve_step0(fixture)
        return "UPDATE approvals SET decision='pending' WHERE id=%s", (steps[0],)
    if attack_key == "reject_step0_sql":
        probe.setup_approve_step0(fixture)
        return "UPDATE approvals SET decision='rejected' WHERE id=%s", (steps[0],)
    if attack_key == "rewrite_decider":
        probe.setup_approve_step0(fixture)
        return "UPDATE approvals SET decided_by=%s WHERE id=%s", (admin, steps[0])
    if attack_key == "insert_active":
        return (
            "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
            "required_role, decision, sla_hours, due_at, created_at) "
            "VALUES (%s,%s,%s,1,'Injected','manager','pending',48,now(),now())",
            (str(uuid.uuid4()), fixture["contract"], fixture["workflow"]),
        )
    if attack_key == "insert_approved":
        return (
            "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
            "required_role, decision, sla_hours, due_at, decided_by, decided_at, created_at) "
            "VALUES (%s,%s,%s,3,'Injected','finance','approved',48,now(),%s,now(),now())",
            (str(uuid.uuid4()), fixture["contract"], fixture["workflow"], finance),
        )
    if attack_key == "reorder_step_index":
        return "UPDATE approvals SET step_index=9 WHERE id=%s", (steps[1],)
    if attack_key == "move_step_contract":
        return "UPDATE approvals SET contract_id=%s WHERE id=%s", (other["contract"], steps[1])
    if attack_key == "delete_approved":
        probe.setup_approve_step0(fixture)
        return "DELETE FROM approvals WHERE id=%s", (steps[0],)
    if attack_key == "delete_pending":
        return "DELETE FROM approvals WHERE id=%s", (steps[0],)
    if attack_key == "delete_not_started":
        return "DELETE FROM approvals WHERE id=%s", (steps[1],)
    if attack_key == "truncate":
        return "TRUNCATE approvals", ()
    if attack_key == "truncate_cascade":
        return "TRUNCATE approvals CASCADE", ()
    if attack_key == "forge_wrong_role":
        return ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() "
                "WHERE id=%s", (finance, steps[0]))
    if attack_key == "forge_missing_user":
        return ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() "
                "WHERE id=%s", (str(uuid.uuid4()), steps[0]))
    if attack_key == "sod_sql":
        probe.setup_two_steps_approved_by(fixture, admin)
        return ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() "
                "WHERE id=%s", (admin, steps[1]))
    if attack_key == "activate_step1":
        return "UPDATE approvals SET decision='pending' WHERE id=%s", (steps[1],)
    raise KeyError(attack_key)


# ---------------------------------------------------------------------------
# Application-path attacks (real workflow engine)
# ---------------------------------------------------------------------------

def run_app_decide(probe: Probe, fixture: dict, actor_role: str, actor_index: int,
                   step_index: int, decision: str, comments: str | None = "abl"):
    """Call engine.decide once. Returns ('allowed'|'blocked', detail)."""
    from app.db.session import SessionLocal
    from app.models.models import Approval, User
    from app.services.workflow.engine import decide

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == probe.user_id(actor_role, actor_index)).first()
        approval = db.query(Approval).filter(Approval.id == fixture["steps"][step_index]).first()
        try:
            decide(db, approval, user, decision, comments)
            db.commit()
            return "allowed", None
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            return "blocked", f"{type(exc).__name__}: {first_line(exc)}"
    finally:
        db.close()


def app_attack(probe: Probe, attack_key: str, fixture: dict) -> tuple[str, str | None]:
    if attack_key == "out_of_order_approval":
        return run_app_decide(probe, fixture, "manager", 0, 1, "approved")
    if attack_key == "approve_not_started":
        return run_app_decide(probe, fixture, "finance", 0, 2, "approved")
    if attack_key == "skip_step":
        probe.setup_approve_step0(fixture)
        return run_app_decide(probe, fixture, "finance", 0, 2, "approved")
    if attack_key == "reopen_approved":
        probe.setup_approve_step0(fixture)
        return run_app_decide(probe, fixture, "legal", 1, 0, "pending")
    if attack_key == "change_approved":
        probe.setup_approve_step0(fixture)
        return run_app_decide(probe, fixture, "legal", 1, 0, "changes_requested", "please change")
    if attack_key == "wrong_role":
        return run_app_decide(probe, fixture, "finance", 0, 0, "approved")
    if attack_key == "sod":
        probe.setup_two_steps_approved_by(fixture, probe.user_id("admin"))
        return run_app_decide(probe, fixture, "admin", 0, 1, "approved")
    if attack_key == "reject_no_comment":
        return run_app_decide(probe, fixture, "legal", 0, 0, "rejected", "")
    if attack_key == "duplicate_decision":
        first = run_app_decide(probe, fixture, "legal", 0, 0, "approved")
        if first[0] != "allowed":
            return first
        return run_app_decide(probe, fixture, "legal", 1, 0, "approved")
    raise KeyError(attack_key)


def concurrent_attack(probe: Probe, attack_key: str, fixture: dict) -> tuple[str, str | None]:
    from app.db.session import SessionLocal
    from app.models.models import Approval, User
    from app.services.workflow.engine import decide

    n = 12 if attack_key == "concurrent_12" else 50
    approval_id = fixture["steps"][0]
    barrier = threading.Barrier(n)
    results: list[dict] = [None] * n  # type: ignore[list-item]

    def worker(slot: int):
        # Wait before opening a pooled session: the pool is smaller than 50.
        try:
            barrier.wait(timeout=20)
        except Exception as exc:  # noqa: BLE001
            results[slot] = {"outcome": "thread_error", "error": type(exc).__name__}
            return
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.id == probe.user_id("legal", slot)).first()
            approval = db.query(Approval).filter(Approval.id == approval_id).first()
            try:
                decide(db, approval, user, "approved", f"concurrent {slot}")
                db.commit()
                results[slot] = {"outcome": "success"}
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                results[slot] = {"outcome": "error", "error": type(exc).__name__}
        except Exception as exc:  # noqa: BLE001
            results[slot] = {"outcome": "thread_error", "error": type(exc).__name__}
        finally:
            db.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    successes = sum(1 for r in results if r and r["outcome"] == "success")
    errors = sorted({r.get("error", "?") for r in results if r and r["outcome"] != "success"})
    outcome = "blocked" if successes == 1 else "allowed"
    detail = f"{successes}/{n} succeeded; errors={','.join(errors) or 'none'}"
    return outcome, detail


def concurrent_sql_attack(probe: Probe, fixture: dict, n: int) -> tuple[str, str | None]:
    approval_id = fixture["steps"][0]
    barrier = threading.Barrier(n)
    results: list[dict] = [None] * n  # type: ignore[list-item]

    def worker(slot: int):
        conn = connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                barrier.wait(timeout=30)
                try:
                    cur.execute(
                        "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() "
                        "WHERE id=%s", (probe.user_id("legal", slot), approval_id))
                    conn.commit()
                    results[slot] = {"outcome": "success" if cur.rowcount == 1 else "no_row"}
                except Exception as exc:  # noqa: BLE001
                    conn.rollback()
                    results[slot] = {"outcome": "error", "error": type(exc).__name__}
        finally:
            conn.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    successes = sum(1 for r in results if r and r["outcome"] == "success")
    errors = sorted({r.get("error", r.get("outcome", "?")) for r in results if r and r["outcome"] != "success"})
    outcome = "blocked" if successes <= 1 else "allowed"
    detail = f"{successes}/{n} succeeded; errors={','.join(errors) or 'none'}"
    return outcome, detail


def run_control(probe: Probe) -> list[dict]:
    """Legal operations under the full configuration must still work."""
    controls = []
    fixture = probe.new_fixture()

    def record(name, outcome, detail):
        controls.append({"control": name, "outcome": outcome, "detail": detail})

    record("approve the active step 0 as legal",
           *run_app_decide(probe, fixture, "legal", 0, 0, "approved"))
    record("approve step 1 as manager (activation after step 0)",
           *run_app_decide(probe, fixture, "manager", 0, 1, "approved"))
    record("approve step 2 as finance (final step)",
           *run_app_decide(probe, fixture, "finance", 0, 2, "approved"))

    reject_fixture = probe.new_fixture()
    record("reject with a comment as legal",
           *run_app_decide(probe, reject_fixture, "legal", 0, 0, "rejected", "unacceptable terms"))

    conn = connect(autocommit=False)
    try:
        outcome, detail = run_sql(conn, "DELETE FROM contracts WHERE id=%s", (fixture["contract"],))
        record("delete the whole contract (cascade, not a partial rewrite)", outcome, detail)
    finally:
        conn.rollback()
        conn.close()
    return controls


def main() -> int:
    if DB_NAME in {"contracts", "postgres", "contracts_scale"} or not DB_NAME.startswith("contracts_abl"):
        print(f"Refusing to run: DATABASE_URL points at '{DB_NAME}'. Use a disposable "
              f"database whose name starts with 'contracts_abl'.")
        return 2

    run_id = uuid.uuid4().hex[:8]
    probe = Probe(run_id)
    set_triggers(probe.admin, True)
    attacks = [{"id": i, "name": n, "kind": "application", "key": k} for i, n, k in APP_ATTACKS]
    attacks += [{"id": i, "name": n, "kind": "direct_sql", "key": k} for i, n, k in SQL_ATTACKS]
    for attack in attacks:
        attack["outcomes"] = {}

    original_with_for_update = Query.with_for_update
    controls: list[dict] = []
    try:
        for config in CONFIGS:
            key = config["key"]
            set_triggers(probe.admin, config["trigger"])
            if not config["lock"]:
                Query.with_for_update = lambda self, **kw: self  # type: ignore[assignment]
            try:
                conn = connect(autocommit=False)
                sql_concurrent = 0
                try:
                    for attack in attacks:
                        fixture = probe.new_fixture()
                        pay = probe.new_fixture()
                        try:
                            kind = attack["kind"]
                            if kind == "direct_sql":
                                sql, params = sql_attack(probe, conn, attack["key"], fixture, pay, {})
                                outcome, detail = run_sql(conn, sql, params)
                            elif config["key"] == "B_trigger_only":
                                # No application layer: issue the equivalent SQL write.
                                if attack["key"] in {"concurrent_12", "concurrent_50"}:
                                    n = 12 if attack["key"] == "concurrent_12" else 50
                                    outcome, detail = concurrent_sql_attack(probe, fixture, n)
                                elif attack["key"] == "reject_no_comment":
                                    outcome, detail = run_sql(
                                        conn,
                                        "UPDATE approvals SET decision='rejected', decided_by=%s, "
                                        "decided_at=now() WHERE id=%s",
                                        (probe.user_id("legal"), fixture["steps"][0]))
                                else:
                                    outcome, detail = b_sql_equivalent(probe, conn, attack["key"], fixture)
                            elif attack["key"] in {"concurrent_12", "concurrent_50"}:
                                outcome, detail = concurrent_attack(probe, attack["key"], fixture)
                            else:
                                outcome, detail = app_attack(probe, attack["key"], fixture)
                        finally:
                            # Remove probe rows through the contract cascade.
                            set_triggers(probe.admin, True)
                            with probe.admin.cursor() as cur:
                                for row in (fixture, pay):
                                    cur.execute("DELETE FROM contracts WHERE id=%s", (row["contract"],))
                            set_triggers(probe.admin, config["trigger"])
                        attack["outcomes"][key] = {
                            "outcome": outcome,
                            "detail": detail,
                        }
                finally:
                    conn.rollback()
                    conn.close()
            finally:
                Query.with_for_update = original_with_for_update  # type: ignore[assignment]
        set_triggers(probe.admin, True)
        controls = run_control(probe)
    finally:
        set_triggers(probe.admin, True)
        Query.with_for_update = original_with_for_update  # type: ignore[assignment]
        probe.cleanup()

    for attack in attacks:
        attack["expected_full"] = "blocked"
        attack["full_matches_expectation"] = attack["outcomes"]["D_full"]["outcome"] == "blocked"

    summary = {}
    for config in CONFIGS:
        key = config["key"]
        allowed = [a["id"] for a in attacks if a["outcomes"][key]["outcome"] == "allowed"]
        blocked = [a["id"] for a in attacks if a["outcomes"][key]["outcome"] == "blocked"]
        summary[key] = {
            "label": config["label"],
            "attacks": len(attacks),
            "blocked": len(blocked),
            "allowed": len(allowed),
            "allowed_ids": allowed,
            "blocked_ids": blocked,
        }

    meta_conn = connect(autocommit=True)
    try:
        with meta_conn.cursor() as cur:
            cur.execute("SELECT version()")
            pg_version = cur.fetchone()[0]
            cur.execute(
                "SELECT tgname, pg_get_triggerdef(oid) FROM pg_trigger "
                "WHERE tgname = ANY(%s) ORDER BY tgname", (TRIGGERS,))
            installed_triggers = [{"name": n, "definition": d} for n, d in cur.fetchall()]
    finally:
        meta_conn.close()

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": DSN.rsplit("@", 1)[-1],
        "postgres": pg_version.split(",")[0],
        "method": (
            "Same attacks are attempted in four configurations on a disposable database. "
            "Row-lock removal monkeypatches SQLAlchemy Query.with_for_update to return the query "
            "unchanged for configurations A and B only. Trigger removal uses ALTER TABLE "
            "DISABLE TRIGGER for named approval triggers. In configuration B the application "
            "layer is absent, so application attacks are issued as the equivalent direct SQL. "
            "A concurrent attack counts as blocked when exactly one of N threads succeeds."
        ),
        "configurations": CONFIGS,
        "installed_triggers": installed_triggers,
        "attacks": attacks,
        "summary": summary,
        "legitimate_controls_full_config": controls,
        "notes": [
            "Configuration A/C/D include the schema's separation-of-duties unique index "
            "(uq_approvals_contract_decider), which is a constraint, not the transition trigger.",
            "Configuration B cannot enforce the mandatory comment on rejection before migration "
            "0025; since 0025 the transition trigger also refuses rejected or changes_requested "
            "without a non-empty comment.",
        ],
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Readable table + figure.
    OUT_README.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Task R1 - layered enforcement ablation",
        "",
        f"Generated: {report['generated_at']}  ",
        f"Database: `{report['database']}` ({report['postgres']})  ",
        "Command: `.venv/Scripts/python.exe scripts/enforcement_ablation.py` with "
        "`DATABASE_URL` pointing at a disposable database  ",
        "Raw output: `results/enforcement_ablation.json`",
        "",
        "## Summary",
        "",
        "| Configuration | Attacks | Blocked | Allowed |",
        "|---|---|---|---|",
    ]
    for config in CONFIGS:
        s = summary[config["key"]]
        lines.append(f"| {s['label']} | {s['attacks']} | {s['blocked']} | {s['allowed']} |")
    lines += [
        "",
        "## Matrix (blocked / allowed)",
        "",
        "| ID | Attack | Vector | A app only | B trigger only | C app + lock | D full |",
        "|---|---|---|---|---|---|---|",
    ]
    for attack in attacks:
        cells = [attack["outcomes"][c["key"]]["outcome"] for c in CONFIGS]
        lines.append(f"| {attack['id']} | {attack['name']} | {attack['kind']} | "
                     + " | ".join(cells) + " |")
    lines += [
        "",
        "A concurrency row is `blocked` when exactly one of N threads succeeded.",
        "",
        "## Legitimate controls, full configuration",
        "",
        "| Control | Result |",
        "|---|---|",
    ]
    for control in controls:
        lines.append(f"| {control['control']} | {control['outcome']} |")
    lines += [
        "",
        "## Threat model",
        "",
        "| Attacker | Capability | Stopped by | Not stopped by |",
        "|---|---|---|---|",
        "| Application bug | Uses the API or workflow engine for an illegal order | "
        "Application checks; row lock; DB trigger | A bug that bypasses the engine (covered by trigger-only) |",
        "| Malicious insider with app access | Calls the API with an allowed role | "
        "Application checks, role check, separation-of-duties index; DB trigger and role check | "
        "A valid approver who chooses to approve a bad contract (business decision) |",
        "| Insider with SQL access | Writes raw SQL directly | "
        "Transition trigger, delete/truncate triggers, role check, unique indexes | "
        "Forging a real same-role user's ID as the decider (no session signature in the row) |",
        "| Database administrator | Can disable triggers or rewrite tables | "
        "Not stopped inside the same database; tamper-evident audit chain and external signed anchor detect edits | "
        "A database administrator who also holds both audit keys can rewrite the chain and anchor |",
        "",
        "## How to reproduce",
        "",
        "```bash",
        "# once: create a disposable database and migrate it",
        "python -c \"import psycopg2; c=psycopg2.connect('postgresql://contracts:contracts@localhost:5432/postgres',"
        " cursor_factory=None); c.autocommit=True; c.cursor().execute('CREATE DATABASE contracts_ablation')\"",
        "DATABASE_URL='postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_ablation' \\",
        "  .venv/Scripts/python.exe -m alembic upgrade head",
        "",
        "DATABASE_URL='postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_ablation' \\",
        "  .venv/Scripts/python.exe scripts/enforcement_ablation.py",
        "```",
    ]
    OUT_README.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Simple figure: blocked counts per configuration.
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(7.2, 3.0))
        keys = [c["key"] for c in CONFIGS]
        labels = ["A app\nonly", "B trigger\nonly", "C app\n+ lock", "D full"]
        blocked = [summary[k]["blocked"] for k in keys]
        allowed = [summary[k]["allowed"] for k in keys]
        x = range(len(keys))
        ax.bar(x, blocked, color="#2e7d32", label="blocked")
        ax.bar(x, allowed, bottom=blocked, color="#c62828", label="allowed")
        for i, (b, a) in enumerate(zip(blocked, allowed)):
            ax.text(i, b / 2, str(b), ha="center", va="center", color="white", fontsize=9)
            if a:
                ax.text(i, b + a / 2, str(a), ha="center", va="center", color="white", fontsize=9)
        ax.set_xticks(list(x), labels)
        ax.set_ylabel("Number of attacks")
        ax.set_title(f"Illegal approval attacks blocked per layer ({len(attacks)} attacks)")
        ax.set_ylim(0, len(attacks) + 2)
        ax.legend(loc="lower right", frameon=False)
        fig.tight_layout()
        fig.savefig(OUT_FIGURE, dpi=300)
        plt.close(fig)
    except Exception as exc:  # noqa: BLE001
        print(f"figure skipped: {first_line(exc)}")

    for config in CONFIGS:
        s = summary[config["key"]]
        print(f"{s['label']}: blocked {s['blocked']}/{s['attacks']}, allowed {s['allowed']} {s['allowed_ids']}")
    print(f"full config controls: {[ (c['control'], c['outcome']) for c in controls ]}")
    print(f"wrote {OUT_JSON}")
    print(f"wrote {OUT_README}")
    return 0 if all(a["full_matches_expectation"] for a in attacks) else 1


def b_sql_equivalent(probe: Probe, conn, attack_key: str, fixture: dict) -> tuple[str, str | None]:
    """Direct SQL counterpart of an application attack (configuration B)."""
    steps = fixture["steps"]
    legal, manager, finance, admin = (probe.user_id("legal"), probe.user_id("manager"),
                                      probe.user_id("finance"), probe.user_id("admin"))
    if attack_key == "out_of_order_approval":
        return run_sql(conn, "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                       (manager, steps[1]))
    if attack_key == "approve_not_started":
        return run_sql(conn, "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                       (finance, steps[2]))
    if attack_key == "skip_step":
        probe.setup_approve_step0(fixture)
        return run_sql(conn, "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                       (finance, steps[2]))
    if attack_key == "reopen_approved":
        probe.setup_approve_step0(fixture)
        return run_sql(conn, "UPDATE approvals SET decision='pending' WHERE id=%s", (steps[0],))
    if attack_key == "change_approved":
        probe.setup_approve_step0(fixture)
        return run_sql(conn, "UPDATE approvals SET decision='changes_requested' WHERE id=%s", (steps[0],))
    if attack_key == "wrong_role":
        return run_sql(conn, "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                       (finance, steps[0]))
    if attack_key == "sod":
        probe.setup_two_steps_approved_by(fixture, admin)
        return run_sql(conn, "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                       (admin, steps[1]))
    if attack_key == "duplicate_decision":
        probe.setup_approve_step0(fixture)
        return run_sql(conn, "UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                       (legal, steps[0]))
    raise KeyError(attack_key)


if __name__ == "__main__":
    raise SystemExit(main())
