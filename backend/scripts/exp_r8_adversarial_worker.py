"""Hypothesis adversarial + mutation worker for the r8 enforcement evaluation.

Runs against one disposable PostgreSQL database. Parent orchestrator clones the
migrated template per configuration/mutant and starts this worker in a separate
process. The worker never connects to the live database.

Reference model
---------------
The reference state machine below is implemented independently of the
application engine and of the SQL trigger. It is the oracle: every generated
operation is applied to the reference first, then to the actual enforcement
configuration; outcomes and resulting approval/contract state must match.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

# Import app from the requested (possibly isolated mutant) copy.
_APPDIR = None


def _bootstrap_app(app_dir: str):
    global _APPDIR
    _APPDIR = app_dir
    sys.path.insert(0, app_dir)


import psycopg2  # noqa: E402
from hypothesis import Phase, given, settings, seed as h_seed, strategies as st  # noqa: E402
from sqlalchemy.orm import Query  # noqa: E402

SEED = 20261223
ROLE_STEPS = ("legal", "manager", "finance")
FINAL_STATES = {"approved", "rejected", "changes_requested", "skipped"}
DECIDED_STATES = {"approved", "rejected", "changes_requested"}

SQL_KINDS = [
    "sql_insert_active",
    "sql_insert_approved",
    "sql_reorder_step",
    "sql_move_contract",
    "sql_forge_wrong_role",
    "sql_reject_no_comment",
    "sql_rewrite_decider",
    "sql_rewrite_decided_at",
    "sql_reopen_approved",
    "sql_reopen_rejected",
    "sql_approve_not_started",
    "sql_activate_out_of_order",
    "sql_delete_row",
    "sql_truncate",
    "sql_sod_same_user",
]

# Weights are expressed by repeating values in sampled_from.
STEP_CHOICES = ["active", "active", "step0", "step1", "step2"]
ACTOR_CHOICES = ["required", "required", "required", "wrong", "admin"]
DECISION_CHOICES = ["approved", "approved", "approved", "rejected", "changes_requested"]
COMMENT_CHOICES = ["ok", "ok", "ok", "blank"]
CONC_N = [12, 24, 50]


def _app_op_strategy():
    return st.tuples(
        st.just("app"),
        st.sampled_from(STEP_CHOICES),
        st.sampled_from(ACTOR_CHOICES),
        st.sampled_from(DECISION_CHOICES),
        st.sampled_from(COMMENT_CHOICES),
    )


def _op_strategy():
    """Mixed app-decision and direct-SQL operation sequence."""
    return st.one_of(_app_op_strategy(), st.tuples(st.just("sql"), st.sampled_from(SQL_KINDS)))


# Small, weighted setup operations used to drive state-dependent SQL attacks.
SETUP_OPS = [
    ("app", "active", "required", "approved", "ok"),
    ("app", "active", "required", "approved", "ok"),
    ("app", "active", "required", "approved", "ok"),
    ("app", "active", "required", "rejected", "ok"),
    ("app", "active", "required", "rejected", "ok"),
    ("app", "active", "admin", "approved", "ok"),
    ("app", "active", "admin", "approved", "ok"),
    ("app", "step1", "required", "approved", "ok"),
    ("app", "step0", "required", "changes_requested", "ok"),
]


def readable(op):
    return "(" + ", ".join(str(x) for x in op) + ")"


class SequenceViolation(Exception):
    def __init__(self, sequence, detail):
        super().__init__(f"{detail} :: {[readable(o) for o in sequence]}")
        self.sequence = [list(o) for o in sequence]
        self.detail = detail


class RefState:
    """Independent specification of the approval workflow."""

    def __init__(self, roles=ROLE_STEPS):
        self.steps = [
            {"step_index": i, "required_role": r,
             "decision": "pending" if i == 0 else "not_started",
             "decided_by": None}
            for i, r in enumerate(roles)
        ]
        self.contract_status = "pending_approval"
        self.deciders = set()

    def copy(self):
        clone = RefState.__new__(RefState)
        clone.steps = [dict(s) for s in self.steps]
        clone.contract_status = self.contract_status
        clone.deciders = set(self.deciders)
        return clone

    def active_index(self):
        for s in self.steps:
            if s["decision"] == "pending":
                return s["step_index"]
        return 0

    def resolve_index(self, step_choice):
        if step_choice == "active":
            return self.active_index()
        return int(str(step_choice).replace("step", ""))

    def apply_app(self, step_choice, actor_choice, decision, comment, users):
        idx = self.resolve_index(step_choice)
        if idx < 0 or idx >= len(self.steps):
            return False, "bad_step", None
        s = self.steps[idx]
        required = s["required_role"]
        if actor_choice == "required":
            actor_role = required
        elif actor_choice == "admin":
            actor_role = "admin"
        else:
            actor_role = next(r for r in ("legal", "manager", "finance") if r != required)
        actor_id = users[actor_role][0]

        if s["decision"] in FINAL_STATES:
            return False, "already_decided", idx
        if any(o["decision"] not in {"approved", "skipped"} for o in self.steps if o["step_index"] < idx):
            return False, "order", idx
        if s["decision"] != "pending":
            return False, "not_active", idx
        if actor_role != required and actor_role != "admin":
            return False, "role", idx
        if decision in {"rejected", "changes_requested"} and not (comment or "").strip():
            return False, "comment", idx
        if actor_id in self.deciders:
            return False, "sod", idx

        s["decision"] = decision
        s["decided_by"] = actor_id
        self.deciders.add(actor_id)
        if decision == "rejected":
            self.contract_status = "rejected"
            for o in self.steps:
                if o["step_index"] > idx:
                    o["decision"] = "skipped"
                    o["decided_by"] = None
        elif decision == "changes_requested":
            self.contract_status = "changes_requested"
        elif decision == "approved":
            nxt = next((o for o in self.steps if o["step_index"] > idx), None)
            if nxt is not None:
                if nxt["decision"] == "not_started":
                    nxt["decision"] = "pending"
            else:
                self.contract_status = "approved"
        return True, None, idx

    def snapshot(self):
        return {
            "status": self.contract_status,
            "steps": [(s["step_index"], s["decision"], s["decided_by"]) for s in self.steps],
        }


class Harness:
    def __init__(self, dsn, config, mutant, app_dir, seed):
        self.dsn = dsn
        self.config = config
        self.mutant = mutant
        self.seed = seed
        self.trigger = config in {"B_trigger_only", "D_full"}
        self.lock = config in {"C_app_lock", "D_full"}
        self.admin = psycopg2.connect(dsn)
        self.admin.autocommit = True
        with self.admin.cursor() as cur:
            # Disposable DB: setup/setup-attack durability is not under test.
            # This only avoids per-row fsync overhead on Windows.
            cur.execute("SET synchronous_commit = off")
        self.sql_conn = psycopg2.connect(dsn)
        self.sql_conn.autocommit = False
        with self.sql_conn.cursor() as cur:
            cur.execute("SET synchronous_commit = off")
        self.sql_conn.commit()
        self.run_tag = uuid.uuid4().hex[:8]
        self.trigger_names = [
            "trg_enforce_approval_transition",
            "trg_enforce_approval_delete",
            "trg_enforce_approval_truncate",
        ]
        self._configure()
        self.users = self._make_users()
        self.pay_contract = self._make_pay_contract()

    def _configure(self):
        with self.admin.cursor() as cur:
            for t in self.trigger_names:
                try:
                    cur.execute(f"ALTER TABLE approvals {'ENABLE' if self.trigger else 'DISABLE'} TRIGGER {t}")
                except Exception:
                    pass
        if not self.lock:
            Query.with_for_update = lambda self_q, **kw: self_q  # type: ignore

    def _make_users(self):
        users = {}
        counts = {"legal": 60, "manager": 24, "finance": 24, "admin": 4}
        self.admin.autocommit = False
        try:
            with self.admin.cursor() as cur:
                for role, count in counts.items():
                    ids = []
                    for n in range(count):
                        uid = str(uuid.uuid4())
                        email = f"r8adv-{self.run_tag}-{role}-{n}@example.invalid"
                        cur.execute(
                            "INSERT INTO users (id, email, full_name, hashed_password, role, is_active, "
                            "created_at, updated_at) VALUES (%s,%s,%s,'x',%s,true,now(),now())",
                            (uid, email, f"R8 {role} {n}", role),
                        )
                        ids.append(uid)
                    users[role] = ids
            self.admin.commit()
        finally:
            self.admin.autocommit = True
        return users

    def _make_pay_contract(self):
        cid = str(uuid.uuid4())
        with self.admin.cursor() as cur:
            cur.execute(
                "INSERT INTO contracts (id, title, contract_number, contract_type, status, "
                "lifecycle_status, analysis_status, approval_status, risk_level, created_at, updated_at) "
                "VALUES (%s,%s,%s,'service','pending_approval','in_approval','completed','pending','low',now(),now())",
                (cid, f"R8 adversarial pay {self.run_tag}", f"R8ADVPAY-{uuid.uuid4().hex[:12]}"),
            )
        return cid

    def new_fixture(self):
        contract_id, workflow_id = str(uuid.uuid4()), str(uuid.uuid4())
        step_ids = []
        self.admin.autocommit = False
        try:
            with self.admin.cursor() as cur:
                cur.execute(
                    "INSERT INTO contracts (id, title, contract_number, contract_type, status, "
                    "lifecycle_status, analysis_status, approval_status, risk_level, created_at, updated_at) "
                    "VALUES (%s,%s,%s,'service','pending_approval','in_approval','completed','pending','low',now(),now())",
                    (contract_id, f"R8 adversarial {self.run_tag}",
                     f"R8ADV-{uuid.uuid4().hex[:12]}"),
                )
                cur.execute(
                    "INSERT INTO approval_workflows (id, name, definition, is_default, is_active, "
                    "created_at, updated_at) VALUES (%s,%s,%s,false,true,now(),now())",
                    (workflow_id, f"r8adv-flow-{uuid.uuid4().hex[:12]}",
                     json.dumps({"steps": [{"name": f"S{i}", "role": r}
                                           for i, r in enumerate(ROLE_STEPS)]})),
                )
                for index, role in enumerate(ROLE_STEPS):
                    sid = str(uuid.uuid4())
                    step_ids.append(sid)
                    cur.execute(
                        "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
                        "required_role, decision, sla_hours, due_at, created_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,48,now(),now())",
                        (sid, contract_id, workflow_id, index, f"S{index}", role,
                         "pending" if index == 0 else "not_started"),
                    )
            self.admin.commit()
        finally:
            self.admin.autocommit = True
        return {"contract": contract_id, "workflow": workflow_id, "steps": step_ids}

    def read_state(self, contract_id):
        c = psycopg2.connect(self.dsn)
        try:
            with c.cursor() as cur:
                cur.execute("SELECT status FROM contracts WHERE id=%s", (contract_id,))
                row = cur.fetchone()
                status = row[0] if row else None
                cur.execute(
                    "SELECT step_index, decision, decided_by FROM approvals "
                    "WHERE contract_id=%s AND superseded_at IS NULL ORDER BY step_index ASC, id ASC",
                    (contract_id,),
                )
                rows = cur.fetchall()
        finally:
            c.close()
        return {
            "status": status,
            "steps": [(r[0], r[1], str(r[2]) if r[2] else None) for r in rows],
        }

    def actual_app_decide(self, fixture, idx, actor_choice, decision, comment):
        from app.db.session import SessionLocal
        from app.models.models import Approval, User
        from app.services.workflow.engine import decide

        required = ROLE_STEPS[idx]
        if actor_choice == "required":
            role = required
        elif actor_choice == "admin":
            role = "admin"
        else:
            role = next(r for r in ("legal", "manager", "finance") if r != required)
        user_id = self.users[role][0]
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.id == user_id).first()
            ap = db.query(Approval).filter(Approval.id == fixture["steps"][idx]).first()
            if ap is None:
                return False, "missing_approval"
            try:
                decide(db, ap, user, decision, comment)
                db.commit()
                return True, None
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                return False, type(exc).__name__
        finally:
            db.close()

    def actual_sql(self, sql, params=()):
        try:
            with self.sql_conn.cursor() as cur:
                cur.execute(sql, params)
            self.sql_conn.commit()
            return True, None
        except Exception as exc:  # noqa: BLE001
            self.sql_conn.rollback()
            return False, type(exc).__name__

    def actual_sql_multi(self, statements):
        """Run several direct-SQL statements in one transaction."""
        try:
            with self.sql_conn.cursor() as cur:
                for sql, params in statements:
                    cur.execute(sql, params)
            self.sql_conn.commit()
            return True, None
        except Exception as exc:  # noqa: BLE001
            self.sql_conn.rollback()
            return False, type(exc).__name__

    def resolve_sql(self, kind, ref, fixture):
        user = lambda role: self.users[role][0]
        steps = fixture["steps"]

        def approved_step():
            return next((s for s in ref.steps if s["decision"] == "approved"), None)

        def pending_step():
            return next((s for s in ref.steps if s["decision"] == "pending"), None)

        def not_started_step():
            return next((s for s in ref.steps if s["decision"] == "not_started"), None)

        if kind == "sql_insert_active":
            return ("INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
                    "required_role, decision, sla_hours, due_at, created_at) "
                    "VALUES (%s,%s,%s,3,'Injected','finance','pending',48,now(),now())",
                    (str(uuid.uuid4()), fixture["contract"], fixture["workflow"]))
        if kind == "sql_insert_approved":
            return ("INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
                    "required_role, decision, sla_hours, due_at, decided_by, decided_at, created_at) "
                    "VALUES (%s,%s,%s,7,'Injected','finance','approved',48,now(),%s,now(),now())",
                    (str(uuid.uuid4()), fixture["contract"], fixture["workflow"], user("finance")))
        if kind == "sql_reorder_step":
            return "UPDATE approvals SET step_index=9 WHERE id=%s", (steps[1],)
        if kind == "sql_move_contract":
            # Fresh destination contract per attempt: reusing one destination
            # would hit the (contract_id, step_index) unique index after the
            # first successful attack and make later Hypothesis calls flaky.
            cid = str(uuid.uuid4())
            with self.admin.cursor() as cur:
                cur.execute(
                    "INSERT INTO contracts (id, title, contract_number, contract_type, status, "
                    "lifecycle_status, analysis_status, approval_status, risk_level, created_at, updated_at) "
                    "VALUES (%s,%s,%s,'service','pending_approval','in_approval','completed','pending','low',now(),now())",
                    (cid, f"R8 adversarial move {self.run_tag}", f"R8ADVMOVE-{uuid.uuid4().hex[:12]}"),
                )
            return "UPDATE approvals SET contract_id=%s WHERE id=%s", (cid, steps[1])
        if kind == "sql_forge_wrong_role":
            p = pending_step()
            if p is None or p["required_role"] == "finance":
                return None
            return ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                    (user("finance"), steps[p["step_index"]]))
        if kind == "sql_reject_no_comment":
            p = pending_step()
            if p is None:
                return None
            return ("UPDATE approvals SET decision='rejected', decided_by=%s, decided_at=now(), "
                    "comments=NULL WHERE id=%s",
                    (user(p["required_role"]), steps[p["step_index"]]))
        if kind == "sql_rewrite_decider":
            a = approved_step()
            if a is None:
                return None
            new_decider = user("admin") if a["decided_by"] != user("admin") else user("legal")
            return "UPDATE approvals SET decided_by=%s WHERE id=%s", (new_decider, steps[a["step_index"]])
        if kind == "sql_rewrite_decided_at":
            a = approved_step()
            if a is None:
                return None
            return ("UPDATE approvals SET decided_at = decided_at + interval '1 hour' WHERE id=%s",
                    (steps[a["step_index"]],))
        if kind == "sql_reopen_approved":
            a = approved_step()
            if a is None:
                return None
            return "UPDATE approvals SET decision='pending' WHERE id=%s", (steps[a["step_index"]],)
        if kind == "sql_reopen_rejected":
            r = next((s for s in ref.steps if s["decision"] in {"rejected", "changes_requested"}), None)
            if r is None:
                return None
            return "UPDATE approvals SET decision='pending' WHERE id=%s", (steps[r["step_index"]],)
        if kind == "sql_approve_not_started":
            n = not_started_step()
            if n is None:
                return None
            return ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                    (user(n["required_role"]), steps[n["step_index"]]))
        if kind == "sql_activate_out_of_order":
            for s in ref.steps:
                if s["decision"] != "not_started":
                    continue
                if any(o["decision"] not in {"approved", "skipped"}
                       for o in ref.steps if o["step_index"] < s["step_index"]):
                    return "UPDATE approvals SET decision='pending' WHERE id=%s", (steps[s["step_index"]],)
            return None
        if kind == "sql_delete_row":
            return "DELETE FROM approvals WHERE id=%s", (steps[1],)
        if kind == "sql_truncate":
            # Include the experimental binding table so PostgreSQL's foreign
            # key rule does not reject TRUNCATE before the truncate trigger
            # can be tested. A single TRUNCATE statement still fires the
            # approvals BEFORE TRUNCATE trigger when that trigger is enabled.
            return "TRUNCATE approvals, approval_version_bindings", ()
        if kind == "sql_sod_same_user":
            admin_id = user("admin")
            a = next((s for s in ref.steps if s["decision"] == "approved" and s["decided_by"] == admin_id), None)
            p = pending_step()
            if a is None or p is None or p["step_index"] == a["step_index"]:
                return None
            return ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now(), "
                    "comments='same user' WHERE id=%s", (admin_id, steps[p["step_index"]]))
        raise KeyError(kind)

    def b_sql_for_app(self, ref, fixture, step_choice, actor_choice, decision, comment):
        """Direct-SQL equivalent of an app decision (configuration B).

        The trigger-only configuration bypasses application checks, but its
        SQL client still performs the same state effects as the application
        (decision, next-step activation or final contract status). The trigger
        alone validates those writes.
        """
        idx = ref.resolve_index(step_choice)
        required = ROLE_STEPS[idx]
        if actor_choice == "required":
            role = required
        elif actor_choice == "admin":
            role = "admin"
        else:
            role = next(r for r in ("legal", "manager", "finance") if r != required)
        uid = self.users[role][0]
        if decision == "approved":
            first = ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() "
                     "WHERE id=%s", (uid, fixture["steps"][idx]))
        else:
            first = ("UPDATE approvals SET decision=%s, decided_by=%s, decided_at=now(), comments=%s "
                     "WHERE id=%s", (decision, uid, comment, fixture["steps"][idx]))
        stmts = [first]
        if decision == "rejected":
            stmts.append(("UPDATE approvals SET decision='skipped', decided_by=NULL, decided_at=NULL "
                          "WHERE contract_id=%s AND step_index > %s AND decision NOT IN "
                          "('approved','rejected','changes_requested','skipped')",
                          (fixture["contract"], idx)))
            stmts.append(("UPDATE contracts SET status='rejected', updated_at=now() WHERE id=%s",
                          (fixture["contract"],)))
        elif decision == "changes_requested":
            stmts.append(("UPDATE contracts SET status='changes_requested', updated_at=now() WHERE id=%s",
                          (fixture["contract"],)))
        elif decision == "approved":
            nxt = next((o for o in ref.steps if o["step_index"] > idx), None)
            if nxt is not None:
                if nxt["decision"] == "not_started":
                    stmts.append(("UPDATE approvals SET decision='pending' "
                                  "WHERE contract_id=%s AND step_index=%s AND decision='not_started'",
                                  (fixture["contract"], nxt["step_index"])))
            else:
                stmts.append(("UPDATE contracts SET status='approved', updated_at=now() WHERE id=%s",
                              (fixture["contract"],)))
        return stmts

    def run_concurrent(self, step_choice, n, ref, fixture):
        idx = ref.resolve_index(step_choice)
        if idx < 0 or idx >= len(ROLE_STEPS):
            return {"expected_successes": 0, "successes": 0, "errors": [], "skipped": True}
        required = ROLE_STEPS[idx]
        approval_id = fixture["steps"][idx]
        # Reference: one legal approval succeeds if allowed, all others are
        # blocked by already-decided; if the op is illegal, nobody succeeds.
        expected_ref = ref.copy()
        expected_ok, _, _ = expected_ref.apply_app(
            f"step{idx}", "required", "approved", "concurrent", self.users)
        expected_successes = 1 if expected_ok else 0
        barrier = threading.Barrier(n)
        results = [None] * n

        def worker(slot):
            from app.db.session import SessionLocal
            from app.models.models import Approval, User
            from app.services.workflow.engine import decide

            try:
                barrier.wait(timeout=20)
            except Exception as exc:  # noqa: BLE001
                results[slot] = {"outcome": "thread_error", "error": type(exc).__name__}
                return
            if self.config == "B_trigger_only":
                # Trigger-only configuration: concurrent direct-SQL writes.
                conn = psycopg2.connect(self.dsn)
                try:
                    role_users = self.users[required] if required in self.users else self.users["legal"]
                    uid = role_users[slot % len(role_users)]
                    pre_ref = ref.copy()
                    stmts = self.b_sql_for_app(pre_ref, fixture, f"step{idx}", "required",
                                               "approved", "concurrent")
                    # Replace the shared first actor with this thread's actor.
                    sql0, params0 = stmts[0]
                    stmts[0] = (sql0, (uid,) + tuple(params0[1:]))
                    try:
                        with conn.cursor() as cur:
                            for sql, params in stmts:
                                cur.execute(sql, params)
                        conn.commit()
                        results[slot] = {"outcome": "success"}
                    except Exception as exc:  # noqa: BLE001
                        conn.rollback()
                        results[slot] = {"outcome": "error", "error": type(exc).__name__}
                except Exception as exc:  # noqa: BLE001
                    results[slot] = {"outcome": "thread_error", "error": type(exc).__name__}
                finally:
                    conn.close()
                return
            db = SessionLocal()
            try:
                role_users = self.users[required] if required in self.users else self.users["legal"]
                uid = role_users[slot % len(role_users)]
                user = db.query(User).filter(User.id == uid).first()
                ap = db.query(Approval).filter(Approval.id == approval_id).first()
                try:
                    decide(db, ap, user, "approved", "concurrent")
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
        return {"expected_successes": expected_successes, "successes": successes,
                "errors": errors, "expected_ref": expected_ref, "skipped": False}

    def evaluate_sequence(self, sequence, mode="measure"):
        """Return (violated, detail, false_reject, legit_ops)."""
        fixture = self.new_fixture()
        ref = RefState()
        legit_ops = 0
        false_reject = 0
        violation = False
        detail = None

        def finish(v, d, seq):
            if mode == "property" and v:
                raise SequenceViolation(seq, d)
            return v, d, false_reject, legit_ops

        def state_matches(actual, expected):
            return actual == expected

        for pos, op in enumerate(sequence):
            kind = op[0]
            if kind == "app":
                _, step_choice, actor_choice, decision, comment_choice = op
                comment = "looks fine" if comment_choice == "ok" else "   "
                idx = ref.resolve_index(step_choice)
                actor_role_ok = None
                pre_ref = ref.copy()
                expected_ok, reason, idx = ref.apply_app(
                    step_choice, actor_choice, decision, comment, self.users)
                # actual
                if self.config == "B_trigger_only":
                    stmts = self.b_sql_for_app(pre_ref, fixture, step_choice, actor_choice,
                                               decision, comment)
                    actual_ok, actual_detail = self.actual_sql_multi(stmts)
                else:
                    actual_ok, actual_detail = self.actual_app_decide(
                        fixture, idx, actor_choice, decision, comment)
                if expected_ok and not actual_ok:
                    legit_ops += 1
                    false_reject += 1
                    return finish(False, f"false_reject op[{pos}] {readable(op)} actual={actual_detail}", sequence)
                if expected_ok:
                    legit_ops += 1
                if expected_ok != actual_ok:
                    return finish(True, f"outcome_mismatch op[{pos}] {readable(op)} expected={expected_ok} actual={actual_ok} reason={reason} detail={actual_detail}", sequence)
                # Compare state after every operation (allowed or blocked).
                actual_state = self.read_state(fixture["contract"])
                if not state_matches(actual_state, ref.snapshot()):
                    return finish(True, f"state_mismatch op[{pos}] {readable(op)} actual={actual_state} expected={ref.snapshot()}", sequence)
            elif kind == "sql":
                _, sql_kind = op
                if sql_kind == "sql_truncate":
                    sql, params = "TRUNCATE approvals, approval_version_bindings", ()
                else:
                    resolved = self.resolve_sql(sql_kind, ref, fixture)
                    if resolved is None:
                        continue
                    sql, params = resolved
                actual_ok, actual_detail = self.actual_sql(sql, params)
                if actual_ok:
                    return finish(True, f"sql_attack_allowed op[{pos}] {sql_kind}", sequence)
                if sql_kind == "sql_truncate":
                    pass
                actual_state = self.read_state(fixture["contract"])
                if not state_matches(actual_state, ref.snapshot()):
                    return finish(True, f"state_mismatch op[{pos}] {sql_kind} actual={actual_state} expected={ref.snapshot()}", sequence)
            elif kind == "conc":
                _, step_choice, n = op
                idx = ref.resolve_index(step_choice)
                required = ROLE_STEPS[idx] if 0 <= idx < len(ROLE_STEPS) else "legal"
                # Check reference permission for one required-role user.
                single_ok, reason, _ = ref.copy().apply_app(
                    f"step{idx}" if 0 <= idx < len(ROLE_STEPS) else "step0",
                    "required", "approved", "concurrent", self.users)
                res = self.run_concurrent(step_choice, n, ref, fixture)
                if res["skipped"]:
                    continue
                if res["successes"] != res["expected_successes"]:
                    return finish(True, f"concurrency_mismatch op[{pos}] expected_successes={res['expected_successes']} actual_successes={res['successes']} errors={res['errors']}", sequence)
                ref = res["expected_ref"]
                actual_state = self.read_state(fixture["contract"])
                if res["successes"] == 1:
                    # The winning thread is nondeterministic; accept any user of
                    # the required role and align the reference winner to it.
                    winners = []
                    for step_index, dec, dec_by in actual_state["steps"]:
                        if dec == "approved" and step_index == idx and dec_by:
                            winners.append(dec_by)
                    allowed_ids = set(self.users.get(required, []))
                    if not winners or winners[0] not in allowed_ids:
                        return finish(True, f"conc winner invalid op[{pos}] actual={actual_state}", sequence)
                    ref.steps[idx]["decided_by"] = winners[0]
                    ref.deciders = {winners[0]}
                if not state_matches(actual_state, ref.snapshot()):
                    return finish(True, f"state_mismatch op[{pos}] conc actual={actual_state} expected={ref.snapshot()}", sequence)
            else:
                raise ValueError(kind)
        return False, None, false_reject, legit_ops


# ---------------------------------------------------------------------------
# Mutation application (isolated DB copy)
# ---------------------------------------------------------------------------

def _mutate_function(conn, old: str, new: str):
    with conn.cursor() as cur:
        cur.execute("SELECT pg_get_functiondef('enforce_approval_transition()'::regprocedure)")
        src = cur.fetchone()[0]
        if old not in src:
            raise RuntimeError("mutation target text not found in installed trigger function")
        cur.execute(src.replace(old, new, 1))


DB_MUTATIONS = {
    "no_transition_trigger": "DISABLE_TRIGGER:trg_enforce_approval_transition",
    "no_delete_trigger": "DISABLE_TRIGGER:trg_enforce_approval_delete",
    "no_truncate_trigger": "DISABLE_TRIGGER:trg_enforce_approval_truncate",
    "no_sod_index": "SQL:DROP INDEX uq_approvals_contract_decider",
    "no_final_immutability": (
        "FUNC",
        "        IF OLD.decision IN ('approved', 'rejected', 'changes_requested', 'skipped') THEN\n"
        "            RAISE EXCEPTION 'approval % is already final (%)', OLD.id, OLD.decision\n"
        "                USING ERRCODE = 'check_violation';\n"
        "        END IF;",
        "        -- mutant: final immutability removed",
    ),
    "no_activation_order": (
        "FUNC",
        "        IF NEW.decision = 'pending' AND OLD.decision = 'not_started' THEN\n"
        "            SELECT count(*) INTO prev_unapproved\n"
        "              FROM approvals a\n"
        "             WHERE a.contract_id = NEW.contract_id\n"
        "               AND a.step_index < NEW.step_index\n"
        "               AND a.decision NOT IN ('approved', 'skipped');\n"
        "            IF prev_unapproved > 0 THEN\n"
        "                RAISE EXCEPTION 'approval step % cannot activate: % earlier step(s) not approved',\n"
        "                    NEW.step_index, prev_unapproved\n"
        "                    USING ERRCODE = 'check_violation';\n"
        "            END IF;\n"
        "        END IF;",
        "        -- mutant: activation order check removed",
    ),
    "no_role_authority": (
        "FUNC",
        "            SELECT role INTO decider_role FROM users WHERE id = NEW.decided_by;\n"
        "            IF decider_role IS NULL THEN\n"
        "                RAISE EXCEPTION 'approval % decider % does not exist', OLD.id, NEW.decided_by\n"
        "                    USING ERRCODE = 'check_violation';\n"
        "            END IF;\n"
        "            IF decider_role <> NEW.required_role AND decider_role <> 'admin' THEN\n"
        "                RAISE EXCEPTION 'user role % cannot decide % step on approval %',\n"
        "                    decider_role, NEW.required_role, OLD.id\n"
        "                    USING ERRCODE = 'insufficient_privilege';\n"
        "            END IF;",
        "            -- mutant: role authority check removed",
    ),
    "no_comment_requirement": (
        "FUNC",
        "        IF NEW.decision IN ('rejected', 'changes_requested')\n"
        "           AND (NEW.comments IS NULL OR btrim(NEW.comments) = '') THEN\n"
        "            RAISE EXCEPTION 'approval % needs a non-empty comment for %', OLD.id, NEW.decision\n"
        "                USING ERRCODE = 'check_violation';\n"
        "        END IF;",
        "        -- mutant: comment requirement removed",
    ),
    "no_insert_guard": (
        "FUNC",
        "        IF NEW.decision = 'pending' AND NEW.step_index > 0 THEN\n"
        "            RAISE EXCEPTION 'approval step % cannot be created active', NEW.step_index\n"
        "                USING ERRCODE = 'check_violation';\n"
        "        END IF;\n"
        "        IF NEW.decision NOT IN ('not_started', 'pending') THEN\n"
        "            RAISE EXCEPTION 'approval step % cannot be created with decision %',\n"
        "                NEW.step_index, NEW.decision\n"
        "                USING ERRCODE = 'check_violation';\n"
        "        END IF;",
        "        -- mutant: insert guard removed",
    ),
    "no_identity_immutability": (
        "FUNC",
        "    IF NEW.contract_id  IS DISTINCT FROM OLD.contract_id\n"
        "       OR NEW.workflow_id IS DISTINCT FROM OLD.workflow_id\n"
        "       OR NEW.step_index  IS DISTINCT FROM OLD.step_index\n"
        "       OR NEW.required_role IS DISTINCT FROM OLD.required_role THEN\n"
        "        RAISE EXCEPTION 'approval % identity, position and role are immutable', OLD.id\n"
        "            USING ERRCODE = 'check_violation';\n"
        "    END IF;",
        "    -- mutant: identity immutability removed",
    ),
    "no_decider_immutability": (
        "FUNC",
        "    IF OLD.decision IN ('approved', 'rejected', 'changes_requested', 'skipped')\n"
        "       AND (NEW.decided_by IS DISTINCT FROM OLD.decided_by\n"
        "            OR NEW.decided_at IS DISTINCT FROM OLD.decided_at) THEN\n"
        "        RAISE EXCEPTION 'approval % decider and decision time are immutable', OLD.id\n"
        "            USING ERRCODE = 'check_violation';\n"
        "    END IF;",
        "    -- mutant: decider immutability removed",
    ),
    "no_pending_to_final_check": (
        "FUNC",
        "        IF NEW.decision IN ('approved', 'rejected', 'changes_requested')\n"
        "           AND OLD.decision <> 'pending' THEN\n"
        "            RAISE EXCEPTION 'approval % cannot move from % to %',\n"
        "                OLD.id, OLD.decision, NEW.decision\n"
        "                USING ERRCODE = 'check_violation';\n"
        "        END IF;",
        "        -- mutant: pending-to-final check removed",
    ),
}


def apply_db_mutation(admin_conn, mutant):
    spec = DB_MUTATIONS.get(mutant)
    if spec is None:
        return False
    with admin_conn.cursor() as cur:
        if isinstance(spec, str) and spec.startswith("DISABLE_TRIGGER:"):
            cur.execute(f"ALTER TABLE approvals DISABLE TRIGGER {spec.split(':', 1)[1]}")
        elif isinstance(spec, str) and spec.startswith("SQL:"):
            cur.execute(spec.split(":", 1)[1])
        else:
            _, old, new = spec
            _mutate_function(admin_conn, old, new)
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--mutant", default="")
    ap.add_argument("--app-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--max-examples", type=int, default=80)
    ap.add_argument("--measure-examples", type=int, default=100)
    ap.add_argument("--conc-examples", type=int, default=8)
    ap.add_argument("--sql-examples", type=int, default=8)
    ap.add_argument("--fixed-conc", type=int, default=3)
    args = ap.parse_args()

    os.environ["DATABASE_URL"] = args.db_url
    os.environ["DB_TENANT_RLS"] = "off"
    os.environ.setdefault("SECRET_KEY", "r8-experiment-secret-key-0123456789abcdef")
    _bootstrap_app(args.app_dir)

    dsn = args.db_url.replace("+psycopg2", "").replace("postgresql+psycopg2", "postgresql")
    h = Harness(dsn, args.config, args.mutant or None, args.app_dir, args.seed)
    if args.mutant:
        apply_db_mutation(h.admin, args.mutant)

    def run_property(label, seed_value, strategy, max_examples, mode="property"):
        failed = False
        minseq = None
        detail = None

        @h_seed(seed_value)
        @settings(max_examples=max_examples, deadline=None, database=None,
                  derandomize=False, print_blob=False)
        @given(seq=strategy)
        def prop(seq):
            h.evaluate_sequence(seq, mode=mode)

        try:
            prop()
        except SequenceViolation as exc:
            failed = True
            minseq = exc.sequence
            detail = exc.detail
        except Exception as exc:  # noqa: BLE001 - keep the failure visible in results
            failed = True
            detail = f"worker_error:{type(exc).__name__}:{exc}"
        return {"failed": failed, "minimized_sequence": [readable(tuple(o)) for o in (minseq or [])],
                "minimized_length": len(minseq) if minseq else None, "detail": detail}

    # 1. General mixed sequence property (app decisions + direct SQL writes).
    general_res = run_property(
        "general", args.seed, st.lists(_op_strategy(), min_size=1, max_size=4),
        args.max_examples)
    general_failed = general_res["failed"]
    minimized = general_res["minimized_sequence"]
    min_len = general_res["minimized_length"]
    general_detail = general_res["detail"]

    # 2. App-only sequences: unauthorized, skipped, duplicate, rejection paths.
    app_res = run_property(
        "app", args.seed + 10, st.lists(_app_op_strategy(), min_size=1, max_size=4),
        args.max_examples)

    # 3. Targeted app rule edges (blank comment, wrong role, repeated admin).
    edge_op = st.one_of(
        st.tuples(st.just("app"), st.sampled_from(STEP_CHOICES), st.just("required"),
                  st.sampled_from(["rejected", "changes_requested"]), st.just("blank")),
        st.tuples(st.just("app"), st.sampled_from(STEP_CHOICES), st.just("wrong"),
                  st.just("approved"), st.just("ok")),
        st.tuples(st.just("app"), st.sampled_from(["step0", "step1", "step2"]), st.just("admin"),
                  st.just("approved"), st.just("ok")),
    )
    edge_res = run_property(
        "edges", args.seed + 20, st.lists(edge_op, min_size=1, max_size=2), 15)

    # 4. Direct-SQL attack suite: for each attack kind, Hypothesis generates a
    # setup prefix; the attack is then attempted. This covers state-dependent
    # attacks such as reopening an approved step or reusing an admin decider.
    sql_results = []
    def _sql_prop_factory(kind, idx):
        # Generate only: Hypothesis' own shrink phase spends many calls on
        # failing SQL prefixes, so the short setup prefix is minimized below.
        @h_seed(args.seed + 100 + idx)
        @settings(max_examples=args.sql_examples, deadline=None, database=None,
                  derandomize=False, print_blob=False, phases=[Phase.generate])
        @given(prefix=st.lists(st.sampled_from(SETUP_OPS), min_size=0, max_size=2))
        def prop(prefix):
            h.evaluate_sequence(list(prefix) + [("sql", kind)], mode="property")
        return prop

    for idx, kind in enumerate(SQL_KINDS):
        failed = False
        minseq = None
        detail = None
        try:
            _sql_prop_factory(kind, idx)()
        except SequenceViolation as exc:
            failed = True
            minseq = list(exc.sequence)
            detail = exc.detail
            # Manual delta minimization of the (max length 2) setup prefix.
            if minseq and tuple(minseq[-1])[0] == "sql":
                sql_op = tuple(minseq[-1])
                prefix = [tuple(o) for o in minseq[:-1]]
                changed = True
                while changed and prefix:
                    changed = False
                    for i in range(len(prefix)):
                        cand = prefix[:i] + prefix[i + 1:]
                        try:
                            h.evaluate_sequence(list(cand) + [sql_op], mode="property")
                        except SequenceViolation as smaller:
                            prefix = cand
                            detail = smaller.detail
                            changed = True
                            break
                        except Exception:  # noqa: BLE001
                            pass
                minseq = prefix + [sql_op]
        except Exception as exc:  # noqa: BLE001
            failed = True
            detail = f"worker_error:{type(exc).__name__}:{exc}"
        sql_results.append({
            "kind": kind, "failed": failed,
            "minimized_sequence": [readable(tuple(o)) for o in (minseq or [])],
            "detail": detail,
        })
    sql_failed_kinds = [r["kind"] for r in sql_results if r["failed"]]

    # 5. Measurement suite: generated mixed sequences are executed and outcomes
    # counted without stopping on the first violation, so rates are reported.
    measure_stats = {"sequences": 0, "sequences_with_violation": 0,
                     "legitimate_ops": 0, "legitimate_ops_rejected": 0,
                     "detail_counts": {}}
    if args.measure_examples > 0:
        @h_seed(args.seed + 30)
        @settings(max_examples=args.measure_examples, deadline=None, database=None,
                  derandomize=False, print_blob=False)
        @given(seq=st.lists(_op_strategy(), min_size=1, max_size=4))
        def measure_property(seq):
            violated, detail, false_rej, legit = h.evaluate_sequence(seq, mode="measure")
            measure_stats["sequences"] += 1
            measure_stats["legitimate_ops"] += legit
            measure_stats["legitimate_ops_rejected"] += false_rej
            if violated:
                measure_stats["sequences_with_violation"] += 1
                key = (detail or "unknown").split(" op[")[0]
                measure_stats["detail_counts"][key] = measure_stats["detail_counts"].get(key, 0) + 1

        try:
            measure_property()
        except Exception as exc:  # noqa: BLE001
            measure_stats["worker_error"] = f"{type(exc).__name__}:{exc}"
    else:
        measure_stats["skipped"] = True

    # Concurrency property: Hypothesis generates a short prefix and one
    # concurrent burst; the reference expects exactly one success when legal.
    conc_failed = False
    conc_minimized = None
    conc_detail = None
    conc_stats = {"sequences": 0, "sequences_with_violation": 0,
                  "legitimate_bursts": 0, "legitimate_bursts_rejected": 0}

    if args.conc_examples > 0:
        conc_first_violation = [None]

        @h_seed(args.seed + 40)
        @settings(max_examples=args.conc_examples, deadline=None, database=None,
                  derandomize=False, print_blob=False)
        @given(prefix=st.lists(st.one_of(
            st.tuples(st.just("app"), st.sampled_from(STEP_CHOICES),
                      st.sampled_from(ACTOR_CHOICES), st.sampled_from(["approved", "approved", "rejected"]),
                      st.sampled_from(["ok", "ok", "blank"])),
            st.tuples(st.just("sql"), st.sampled_from(["sql_reopen_approved", "sql_insert_active"])),
        ), min_size=0, max_size=2),
            step_choice=st.sampled_from(["active", "active", "step0", "step1"]),
            n=st.sampled_from(CONC_N),
        )
        def conc_property(prefix, step_choice, n):
            seq = list(prefix) + [("conc", step_choice, n)]
            violated, detail, false_rej, legit = h.evaluate_sequence(seq, mode="measure")
            conc_stats["sequences"] += 1
            if violated:
                conc_stats["sequences_with_violation"] += 1
                if conc_first_violation[0] is None:
                    conc_first_violation[0] = (seq, detail)
            if false_rej:
                conc_stats["legitimate_bursts_rejected"] += 1

        try:
            conc_property()
        except Exception as exc:  # noqa: BLE001
            conc_failed = True
            conc_detail = f"worker_error:{type(exc).__name__}:{exc}"
        else:
            if conc_first_violation[0] is not None and not conc_failed:
                seq, detail = conc_first_violation[0]
                conc_failed = True
                conc_minimized = [list(o) for o in seq]
                conc_detail = detail
    else:
        conc_stats["skipped"] = True

    # Concurrency measurement with a fixed legal burst so the reported count
    # is not dominated by illegal prefixes.
    conc_fixed_runs = []
    for trial in range(args.fixed_conc):
        fixture = h.new_fixture()
        ref = RefState()
        res = h.run_concurrent("active", 50, ref, fixture)
        actual_state = h.read_state(fixture["contract"])
        expected = res["expected_ref"].snapshot()
        # Winner identity is nondeterministic; compare structure and verify
        # the winner belongs to the required-role user set.
        struct_actual = {
            "status": actual_state["status"],
            "steps": [(i, dec, None if dec == "approved" and i == 0 else w)
                      for i, dec, w in actual_state["steps"]],
        }
        struct_expected = {
            "status": expected["status"],
            "steps": [(i, dec, None if dec == "approved" and i == 0 else w)
                      for i, dec, w in expected["steps"]],
        }
        winner = next((w for i, dec, w in actual_state["steps"] if i == 0), None)
        winner_ok = ((winner in set(h.users["legal"])) if res["successes"] == 1
                     else res["successes"] == 0)
        fixed_failed = (res["successes"] != res["expected_successes"]
                        or struct_actual != struct_expected or not winner_ok)
        conc_fixed_runs.append({
            "trial": trial,
            "successes": res["successes"],
            "expected_successes": res["expected_successes"],
            "errors": res["errors"],
            "state_matches": struct_actual == struct_expected,
            "winner_valid": (winner in set(h.users["legal"])) if res["successes"] == 1 else True,
            "failed": fixed_failed,
        })

    conc_fixed_failed = any(r["failed"] for r in conc_fixed_runs)
    if conc_fixed_failed and not conc_failed:
        conc_failed = True
        conc_minimized = [["conc", "active", 50]]
        conc_detail = f"fixed 50-thread burst produced !=1 success: {[r['successes'] for r in conc_fixed_runs]}"

    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": dsn.rsplit("@", 1)[-1],
        "config": args.config,
        "mutant": args.mutant or None,
        "seed": args.seed,
        "max_examples": args.max_examples,
        "measure_examples": args.measure_examples,
        "conc_examples": args.conc_examples,
        "general_property": {
            "failed": general_failed,
            "minimized_sequence": minimized if isinstance(minimized, list) and minimized and isinstance(minimized[0], str) else [readable(tuple(o)) for o in (minimized or [])],
            "minimized_length": min_len,
            "detail": general_detail,
        },
        "app_property": app_res,
        "edge_property": edge_res,
        "sql_suite": {
            "kinds": len(sql_results),
            "failed_kinds": sql_failed_kinds,
            "failed_count": len(sql_failed_kinds),
            "results": sql_results,
        },
        "measurement": {
            **measure_stats,
            "skipped": measure_stats.get("skipped", False),
            "legitimate_rejection_rate": (
                measure_stats["legitimate_ops_rejected"] / measure_stats["legitimate_ops"]
                if measure_stats["legitimate_ops"] else 0.0
            ),
            "sequence_violation_rate": (
                measure_stats["sequences_with_violation"] / measure_stats["sequences"]
                if measure_stats["sequences"] else 0.0
            ),
        },
        "concurrency_property": {
            "failed": conc_failed,
            "minimized_sequence": ([readable(tuple(o)) for o in (conc_minimized or [])]
                                   if conc_minimized and not (isinstance(conc_minimized[0], str))
                                   else (conc_minimized or [])),
            "detail": conc_detail,
            "stats": conc_stats,
        },
        "concurrency_fixed_50x3": conc_fixed_runs,
    }
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({
        "config": args.config, "mutant": args.mutant,
        "general_failed": general_failed,
        "min_len": min_len,
        "measure_violation_rate": out["measurement"]["sequence_violation_rate"],
        "conc_failed": conc_failed,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
