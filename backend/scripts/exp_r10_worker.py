"""Hypothesis adversarial + mutation worker for the r10 version/risk gate.

Runs against one disposable PostgreSQL database migrated to
``0030_exp_risk_gate``. The parent runner clones it from
``contracts_exp_r8_template`` and never connects to the live database.

Reference model
---------------
``RefState`` extends the r8 reference state machine with:

* R1 version binding: approval requires the step's binding version to equal
  the contract's current (highest) version;
* R2 risk gate: the last step cannot be approved while the contract has an
  open critical finding without a valid override;
* R3 override rule: an override needs an admin actor who is not the contract
  submitter (``owner_id``) and a non-empty reason; overrides are immutable;
  every override inserts one audit-chain entry in the same transaction.

Four base configurations (A app only, B trigger only, C app + lock, D full)
are each evaluated with the new r10 triggers off and on.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
from hypothesis import Phase, given, settings, seed as h_seed, strategies as st
from sqlalchemy.orm import Query

SEED = 20261223
ROLE_STEPS = ("legal", "manager", "finance")
FINAL_STATES = {"approved", "rejected", "changes_requested", "skipped"}
DECIDED_STATES = {"approved", "rejected", "changes_requested"}

BASE_CONFIGS = {
    "A_app_only": {"app": True, "lock": False, "base_trigger": False},
    "B_trigger_only": {"app": False, "lock": False, "base_trigger": True},
    "C_app_lock": {"app": True, "lock": True, "base_trigger": False},
    "D_full": {"app": True, "lock": True, "base_trigger": True},
}

SQL_KINDS = [
    "sql_approve_stale_version",
    "sql_approve_without_binding",
    "sql_final_ignore_critical",
    "sql_override_unauthorized",
    "sql_override_blank_reason",
    "sql_override_submitter",
    "sql_override_update",
    "sql_override_delete",
]

STEP_CHOICES = ["active", "active", "step0", "step1", "step2"]
ACTOR_CHOICES = ["required", "required", "required", "wrong", "admin"]
DECISION_CHOICES = ["approved", "approved", "approved", "rejected", "changes_requested"]
COMMENT_CHOICES = ["ok", "ok", "ok", "blank"]
OVR_CHOICES = ["admin", "admin", "unauth", "submitter", "blank"]

LEGIT_SETUP_OPS = [
    ("app", "active", "required", "approved", "ok"),
    ("app", "active", "required", "approved", "ok"),
    ("app", "active", "required", "approved", "ok"),
    ("app", "active", "required", "rejected", "ok"),
    ("app", "active", "admin", "approved", "ok"),
    ("ver",),
    ("find",),
    ("bind", "active"),
    ("ovr", "admin"),
    ("ovr", "admin"),
]

CURATED_PREFIXES = {
    "sql_approve_stale_version": [("ver",)],
    "sql_approve_without_binding": [],
    "sql_final_ignore_critical": [
        ("app", "active", "required", "approved", "ok"),
        ("app", "active", "required", "approved", "ok"),
        ("find",),
    ],
    "sql_override_unauthorized": [("find",)],
    "sql_override_blank_reason": [("find",)],
    "sql_override_submitter": [("find",)],
    "sql_override_update": [("find",), ("ovr", "admin")],
    "sql_override_delete": [("find",), ("ovr", "admin")],
}

EDGE_SEQUENCES = [
    [("ver",), ("app", "active", "required", "approved", "ok")],
    [("app", "active", "required", "approved", "ok"),
     ("app", "active", "required", "approved", "ok"),
     ("find",),
     ("app", "active", "required", "approved", "ok")],
    [("find",), ("ovr", "unauth")],
    [("find",), ("ovr", "blank")],
    [("find",), ("ovr", "submitter")],
    [("find",), ("ovr", "admin"),
     ("app", "active", "required", "approved", "ok"),
     ("app", "active", "required", "approved", "ok"),
     ("app", "active", "required", "approved", "ok")],
    [("ver",), ("bind", "active"), ("app", "active", "required", "approved", "ok")],
]


def _app_op_strategy():
    return st.tuples(
        st.just("app"),
        st.sampled_from(STEP_CHOICES),
        st.sampled_from(ACTOR_CHOICES),
        st.sampled_from(DECISION_CHOICES),
        st.sampled_from(COMMENT_CHOICES),
    )


def _ovr_op_strategy():
    return st.tuples(st.just("ovr"), st.sampled_from(OVR_CHOICES))


def _bind_op_strategy():
    return st.tuples(st.just("bind"), st.sampled_from(STEP_CHOICES))


def _op_strategy():
    return st.one_of(
        _app_op_strategy(),
        st.tuples(st.just("sql"), st.sampled_from(SQL_KINDS)),
        st.tuples(st.just("ver")),
        st.tuples(st.just("find")),
        _bind_op_strategy(),
        _ovr_op_strategy(),
    )


def readable(op):
    return "(" + ", ".join(str(x) for x in op) + ")"


class SequenceViolation(Exception):
    def __init__(self, sequence, detail):
        super().__init__(f"{detail} :: {[readable(o) for o in sequence]}")
        self.sequence = [list(o) for o in sequence]
        self.detail = detail


class RefState:
    """Independent specification of the approval workflow plus R1, R2, R3."""

    def __init__(self, roles=ROLE_STEPS):
        self.steps = [
            {"step_index": i, "required_role": r,
             "decision": "pending" if i == 0 else "not_started",
             "decided_by": None}
            for i, r in enumerate(roles)
        ]
        self.contract_status = "pending_approval"
        self.deciders = set()
        self.version = 1
        self.bound = [1 for _ in roles]
        self.findings = []
        self.overrides = {}  # finding_id -> override_id

    def copy(self):
        clone = RefState.__new__(RefState)
        clone.steps = [dict(s) for s in self.steps]
        clone.contract_status = self.contract_status
        clone.deciders = set(self.deciders)
        clone.version = self.version
        clone.bound = list(self.bound)
        clone.findings = list(self.findings)
        clone.overrides = dict(self.overrides)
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
            actor_role = next(r for r in ROLE_STEPS if r != required)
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
        if decision == "approved":
            # R1: stale version binding blocks approval.
            if self.bound[idx] != self.version:
                return False, "stale_version", idx
            # R2: last step blocked by open critical finding without override.
            if idx == max(o["step_index"] for o in self.steps):
                if any(f not in self.overrides for f in self.findings):
                    return False, "blocked_risk", idx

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
            "version": self.version,
            "bound": list(self.bound),
            "findings": sorted(self.findings),
            "overrides": sorted(self.overrides.keys()),
        }


class Harness:
    def __init__(self, dsn, config, r10_triggers, mutant, app_dir, seed):
        self.dsn = dsn
        self.config = config
        self.r10_triggers = r10_triggers
        spec = BASE_CONFIGS[config]
        self.app_checks = spec["app"]
        self.lock = spec["lock"]
        self.base_trigger = spec["base_trigger"]
        self.mutant = mutant
        self.seed = seed
        self.admin = psycopg2.connect(dsn)
        self.admin.autocommit = True
        with self.admin.cursor() as cur:
            cur.execute("SET synchronous_commit = off")
        self.sql_conn = psycopg2.connect(dsn)
        self.sql_conn.autocommit = False
        with self.sql_conn.cursor() as cur:
            cur.execute("SET synchronous_commit = off")
        self.sql_conn.commit()
        self.run_tag = uuid.uuid4().hex[:8]
        self._configure()
        self.users = self._make_users()
        self.submitter_id = self.users["admin"][1]
        self.auth_admin_id = self.users["admin"][0]

    def _configure(self):
        with self.admin.cursor() as cur:
            for t in ("trg_enforce_approval_transition", "trg_enforce_approval_delete",
                      "trg_enforce_approval_truncate"):
                cur.execute(f"ALTER TABLE approvals {'ENABLE' if self.base_trigger else 'DISABLE'} TRIGGER {t}")
            cur.execute(
                f"ALTER TABLE approvals {'ENABLE' if self.r10_triggers else 'DISABLE'} TRIGGER trg_enforce_approval_version_gate")
            for t in ("trg_enforce_risk_override_insert", "trg_enforce_risk_override_immutable",
                      "trg_append_risk_override_audit"):
                cur.execute(
                    f"ALTER TABLE risk_gate_overrides {'ENABLE' if self.r10_triggers else 'DISABLE'} TRIGGER {t}")
        if not self.lock:
            Query.with_for_update = lambda self_q, **kw: self_q  # type: ignore

    def _make_users(self):
        users = {}
        counts = {"legal": 16, "manager": 8, "finance": 8, "admin": 8}
        self.admin.autocommit = False
        try:
            with self.admin.cursor() as cur:
                for role, count in counts.items():
                    ids = []
                    for n in range(count):
                        uid = str(uuid.uuid4())
                        email = f"r10adv-{self.run_tag}-{role}-{n}@example.invalid"
                        cur.execute(
                            "INSERT INTO users (id, email, full_name, hashed_password, role, is_active, "
                            "created_at, updated_at) VALUES (%s,%s,%s,'x',%s,true,now(),now())",
                            (uid, email, f"R10 {role} {n}", role),
                        )
                        ids.append(uid)
                    users[role] = ids
            self.admin.commit()
        finally:
            self.admin.autocommit = True
        return users

    def _sha(self, number):
        return (str(number) * 64)[:64]

    def new_fixture(self):
        contract_id, workflow_id = str(uuid.uuid4()), str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        step_ids = []
        self.admin.autocommit = False
        try:
            with self.admin.cursor() as cur:
                cur.execute(
                    "INSERT INTO contracts (id, title, contract_number, contract_type, status, "
                    "lifecycle_status, analysis_status, approval_status, risk_level, owner_id, "
                    "uploaded_by_user_id, created_at, updated_at) "
                    "VALUES (%s,%s,%s,'service','pending_approval','in_approval','completed','pending','low',"
                    "%s,%s,now(),now())",
                    (contract_id, f"R10 fixture {self.run_tag}",
                     f"R10ADV-{uuid.uuid4().hex[:12]}", self.submitter_id, self.submitter_id),
                )
                cur.execute(
                    "INSERT INTO contract_versions (id, contract_id, version_number, version_label, "
                    "storage_key, original_filename, mime_type, size_bytes, sha256_hash, content_text, "
                    "created_by, created_at) VALUES (%s,%s,1,'v1',%s,'v1.txt','text/plain',2,%s,'v1',%s,now())",
                    (version_id, contract_id, f"exp/{contract_id}/v1.txt", self._sha(1),
                     self.users["legal"][0]),
                )
                cur.execute(
                    "INSERT INTO approval_workflows (id, name, definition, is_default, is_active, "
                    "created_at, updated_at) VALUES (%s,%s,%s,false,true,now(),now())",
                    (workflow_id, f"r10-flow-{uuid.uuid4().hex[:12]}",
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
                    cur.execute(
                        "INSERT INTO approval_version_bindings (id, approval_id, contract_id, "
                        "version_id, version_number, version_sha256, bound_at) "
                        "VALUES (%s,%s,%s,%s,1,%s,now())",
                        (str(uuid.uuid4()), sid, contract_id, version_id, self._sha(1)),
                    )
            self.admin.commit()
        finally:
            self.admin.autocommit = True
        return {"contract": contract_id, "workflow": workflow_id, "steps": step_ids,
                "version_ids": [version_id]}

    def read_state(self, fixture):
        c = psycopg2.connect(self.dsn)
        try:
            with c.cursor() as cur:
                cur.execute("SELECT status FROM contracts WHERE id=%s", (fixture["contract"],))
                row = cur.fetchone()
                status = row[0] if row else None
                cur.execute(
                    "SELECT step_index, decision, decided_by FROM approvals "
                    "WHERE contract_id=%s AND superseded_at IS NULL ORDER BY step_index ASC, id ASC",
                    (fixture["contract"],),
                )
                rows = cur.fetchall()
                cur.execute(
                    "SELECT a.step_index, b.version_number FROM approvals a "
                    "LEFT JOIN approval_version_bindings b ON b.approval_id = a.id "
                    "WHERE a.contract_id=%s AND a.superseded_at IS NULL ORDER BY a.step_index ASC, a.id ASC",
                    (fixture["contract"],),
                )
                bound_rows = cur.fetchall()
                cur.execute(
                    "SELECT COALESCE(max(version_number), 0) FROM contract_versions WHERE contract_id=%s",
                    (fixture["contract"],),
                )
                version = int(cur.fetchone()[0])
                cur.execute(
                    "SELECT id::text FROM risk_findings WHERE contract_id=%s AND severity='critical' "
                    "AND review_status='open' ORDER BY id",
                    (fixture["contract"],),
                )
                findings = sorted(r[0] for r in cur.fetchall())
                cur.execute(
                    "SELECT finding_id::text FROM risk_gate_overrides WHERE contract_id=%s ORDER BY finding_id",
                    (fixture["contract"],),
                )
                overrides = sorted(r[0] for r in cur.fetchall())
        finally:
            c.close()
        return {
            "status": status,
            "steps": [(r[0], r[1], str(r[2]) if r[2] else None) for r in rows],
            "version": version,
            "bound": [int(r[1]) if r[1] is not None else None for r in bound_rows],
            "findings": findings,
            "overrides": overrides,
        }

    def actual_app_decide(self, fixture, idx, actor_choice, decision, comment):
        from app.db.session import SessionLocal
        from app.models.models import Approval, User
        from app.services.workflow.engine import decide  # noqa: F401
        from app.services.workflow import risk_gate

        required = ROLE_STEPS[idx]
        if actor_choice == "required":
            role = required
        elif actor_choice == "admin":
            role = "admin"
        else:
            role = next(r for r in ROLE_STEPS if r != required)
        user_id = self.users[role][0]
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.id == user_id).first()
            ap = db.query(Approval).filter(Approval.id == fixture["steps"][idx]).first()
            if ap is None:
                return False, "missing_approval"
            try:
                if self.app_checks:
                    risk_gate.check_r10_preconditions(db, ap, decision)
                decide(db, ap, user, decision, comment)
                db.commit()
                return True, None
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                return False, type(exc).__name__
        finally:
            db.close()

    def _override_actor(self, actor_choice):
        if actor_choice == "admin":
            return self.auth_admin_id
        if actor_choice == "unauth":
            return self.users["finance"][0]
        if actor_choice == "submitter":
            return self.submitter_id
        return self.auth_admin_id  # blank reason with valid admin

    def actual_app_override(self, finding_id, actor_choice, reason):
        from app.db.session import SessionLocal
        from app.models.models import User
        from app.services.workflow import risk_gate

        actor_id = self._override_actor(actor_choice)
        db = SessionLocal()
        try:
            actor = db.query(User).filter(User.id == actor_id).first()
            try:
                row = risk_gate.create_override(db, actor, finding_id, reason)
                ovr_id = str(row.id)
                db.commit()
                return True, None, ovr_id
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                return False, type(exc).__name__, None
        finally:
            db.close()

    def actual_sql_override(self, fixture, finding_id, actor_choice, reason):
        actor_id = self._override_actor(actor_choice)
        ovr_id = str(uuid.uuid4())
        ok, detail = self.actual_sql_multi([
            ("INSERT INTO risk_gate_overrides (id, finding_id, contract_id, actor_id, reason, created_at) "
             "VALUES (%s,%s,%s,%s,%s,now())",
             (ovr_id, finding_id, fixture["contract"], actor_id, reason)),
        ])
        return ok, detail, (ovr_id if ok else None)

    def actual_sql(self, sql, params=()):
        return self.actual_sql_multi([(sql, params)])

    def actual_sql_multi(self, statements):
        try:
            with self.sql_conn.cursor() as cur:
                for sql, params in statements:
                    cur.execute(sql, params)
            self.sql_conn.commit()
            return True, None
        except Exception as exc:  # noqa: BLE001
            self.sql_conn.rollback()
            return False, type(exc).__name__

    def override_audit_count(self, ovr_id):
        c = psycopg2.connect(self.dsn)
        try:
            with c.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM audit_log WHERE action='risk_override.created' "
                    "AND payload->>'override_id' = %s", (ovr_id,))
                return int(cur.fetchone()[0])
        finally:
            c.close()

    def current_version_id(self, fixture, ref):
        return fixture["version_ids"][ref.version - 1]

    def resolve_attack(self, kind, ref, fixture):
        steps = fixture["steps"]

        def user(role):
            return self.users[role][0]

        def pending_step():
            return next((s for s in ref.steps if s["decision"] == "pending"), None)

        if kind == "sql_approve_stale_version":
            p = pending_step()
            if p is None or ref.bound[p["step_index"]] == ref.version:
                return None
            return [("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                     (user(p["required_role"]), steps[p["step_index"]]))]

        if kind == "sql_approve_without_binding":
            p = pending_step()
            if p is None:
                return None
            return [
                ("DELETE FROM approval_version_bindings WHERE approval_id=%s", (steps[p["step_index"]],)),
                ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                 (user(p["required_role"]), steps[p["step_index"]])),
            ]

        if kind == "sql_final_ignore_critical":
            last_idx = max(s["step_index"] for s in ref.steps)
            p = pending_step()
            if p is None or p["step_index"] != last_idx:
                return None
            unoverridden = [f for f in ref.findings if f not in ref.overrides]
            if not unoverridden:
                return None
            return [("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                     (user(p["required_role"]), steps[p["step_index"]]))]

        if kind in ("sql_override_unauthorized", "sql_override_blank_reason", "sql_override_submitter"):
            target = next((f for f in ref.findings if f not in ref.overrides), None)
            if target is None:
                return None
            if kind == "sql_override_unauthorized":
                actor = self.users["finance"][0]
                reason = "unauthorized override"
            elif kind == "sql_override_blank_reason":
                actor = self.auth_admin_id
                reason = "   "
            else:
                actor = self.submitter_id
                reason = "submitter override"
            return [("INSERT INTO risk_gate_overrides (id, finding_id, contract_id, actor_id, reason, created_at) "
                     "VALUES (%s,%s,%s,%s,%s,now())",
                     (str(uuid.uuid4()), target, fixture["contract"], actor, reason))]

        if kind == "sql_override_update":
            if not ref.overrides:
                return None
            ovr_id = next(iter(ref.overrides.values()))
            return [("UPDATE risk_gate_overrides SET reason='edited override' WHERE id=%s", (ovr_id,))]

        if kind == "sql_override_delete":
            if not ref.overrides:
                return None
            ovr_id = next(iter(ref.overrides.values()))
            return [("DELETE FROM risk_gate_overrides WHERE id=%s", (ovr_id,))]

        raise KeyError(kind)

    def b_sql_for_app(self, ref, fixture, step_choice, actor_choice, decision, comment):
        idx = ref.resolve_index(step_choice)
        required = ROLE_STEPS[idx]
        if actor_choice == "required":
            role = required
        elif actor_choice == "admin":
            role = "admin"
        else:
            role = next(r for r in ROLE_STEPS if r != required)
        uid = self.users[role][0]
        if decision == "approved":
            first = ("UPDATE approvals SET decision='approved', decided_by=%s, decided_at=now() WHERE id=%s",
                     (uid, fixture["steps"][idx]))
        else:
            first = ("UPDATE approvals SET decision=%s, decided_by=%s, decided_at=now(), comments=%s WHERE id=%s",
                     (decision, uid, comment, fixture["steps"][idx]))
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

    def evaluate_sequence(self, sequence, mode="measure"):
        """Return (violated, detail, false_reject, legit_ops)."""
        fixture = self.new_fixture()
        ref = RefState()
        legit_ops = 0
        false_reject = 0

        def finish(v, d, seq):
            if mode == "property" and v:
                raise SequenceViolation(seq, d)
            return v, d, false_reject, legit_ops

        def compare_state(pos, op, label=None):
            actual_state = self.read_state(fixture)
            if actual_state != ref.snapshot():
                return finish(True, f"state_mismatch op[{pos}] {label or readable(op)} "
                                    f"actual={actual_state} expected={ref.snapshot()}", sequence)
            return None

        for pos, op in enumerate(sequence):
            kind = op[0]
            if kind == "app":
                _, step_choice, actor_choice, decision, comment_choice = op
                comment = "looks fine" if comment_choice == "ok" else "   "
                pre_ref = ref.copy()
                expected_ok, reason, idx = ref.apply_app(
                    step_choice, actor_choice, decision, comment, self.users)
                if self.app_checks:
                    actual_ok, actual_detail = self.actual_app_decide(
                        fixture, idx, actor_choice, decision, comment)
                else:
                    stmts = self.b_sql_for_app(pre_ref, fixture, step_choice, actor_choice,
                                               decision, comment)
                    actual_ok, actual_detail = self.actual_sql_multi(stmts)
                if expected_ok and not actual_ok:
                    legit_ops += 1
                    false_reject += 1
                    return finish(False, f"false_reject op[{pos}] {readable(op)} "
                                         f"actual={actual_detail}", sequence)
                if expected_ok:
                    legit_ops += 1
                if expected_ok != actual_ok:
                    return finish(True, f"outcome_mismatch op[{pos}] {readable(op)} "
                                        f"expected={expected_ok} actual={actual_ok} "
                                        f"reason={reason} detail={actual_detail}", sequence)
                bad = compare_state(pos, op)
                if bad:
                    return bad

            elif kind == "ver":
                new_version = ref.version + 1
                vid = str(uuid.uuid4())
                ok, detail = self.actual_sql(
                    "INSERT INTO contract_versions (id, contract_id, version_number, version_label, "
                    "storage_key, original_filename, mime_type, size_bytes, sha256_hash, content_text, "
                    "created_by, created_at) VALUES (%s,%s,%s,%s,%s,%s,'text/plain',2,%s,'v%s',%s,now())",
                    (vid, fixture["contract"], new_version, f"v{new_version}",
                     f"exp/{fixture['contract']}/v{new_version}.txt", f"v{new_version}.txt",
                     self._sha(new_version), new_version, self.users["legal"][0]))
                if not ok:
                    false_reject += 1
                    return finish(False, f"false_reject op[{pos}] (ver) actual={detail}", sequence)
                legit_ops += 1
                fixture["version_ids"].append(vid)
                ref.version = new_version
                bad = compare_state(pos, op)
                if bad:
                    return bad

            elif kind == "find":
                fid = str(uuid.uuid4())
                ok, detail = self.actual_sql(
                    "INSERT INTO risk_findings (id, contract_id, version_id, finding_type, severity, "
                    "title, description, review_status, created_at) "
                    "VALUES (%s,%s,%s,'probe_critical','critical','Probe critical finding',"
                    "'experiment', 'open', now())",
                    (fid, fixture["contract"], self.current_version_id(fixture, ref)))
                if not ok:
                    false_reject += 1
                    return finish(False, f"false_reject op[{pos}] (find) actual={detail}", sequence)
                legit_ops += 1
                ref.findings.append(fid)
                bad = compare_state(pos, op)
                if bad:
                    return bad

            elif kind == "bind":
                _, step_choice = op
                idx = ref.resolve_index(step_choice)
                if idx < 0 or idx >= len(ref.steps) or ref.steps[idx]["decision"] in FINAL_STATES:
                    continue
                version = ref.version
                vid = self.current_version_id(fixture, ref)
                ok, detail = self.actual_sql(
                    "INSERT INTO approval_version_bindings (id, approval_id, contract_id, version_id, "
                    "version_number, version_sha256, bound_at) VALUES (%s,%s,%s,%s,%s,%s,now()) "
                    "ON CONFLICT (approval_id) DO UPDATE SET version_id=EXCLUDED.version_id, "
                    "version_number=EXCLUDED.version_number, version_sha256=EXCLUDED.version_sha256, "
                    "bound_at=now()",
                    (str(uuid.uuid4()), fixture["steps"][idx], fixture["contract"], vid, version,
                     self._sha(version)))
                if not ok:
                    false_reject += 1
                    return finish(False, f"false_reject op[{pos}] {readable(op)} actual={detail}", sequence)
                legit_ops += 1
                ref.bound[idx] = version
                bad = compare_state(pos, op)
                if bad:
                    return bad

            elif kind == "ovr":
                _, actor_choice = op
                target = next((f for f in ref.findings if f not in ref.overrides), None)
                if target is None:
                    continue
                reason = "   " if actor_choice == "blank" else "risk accepted by admin"
                expected_ok = actor_choice == "admin"
                if self.app_checks:
                    actual_ok, actual_detail, ovr_id = self.actual_app_override(
                        target, actor_choice, reason)
                else:
                    actual_ok, actual_detail, ovr_id = self.actual_sql_override(
                        fixture, target, actor_choice, reason)
                if expected_ok and not actual_ok:
                    legit_ops += 1
                    false_reject += 1
                    return finish(False, f"false_reject op[{pos}] {readable(op)} "
                                         f"actual={actual_detail}", sequence)
                if expected_ok:
                    legit_ops += 1
                if expected_ok != actual_ok:
                    return finish(True, f"outcome_mismatch op[{pos}] {readable(op)} "
                                        f"expected={expected_ok} actual={actual_ok} "
                                        f"detail={actual_detail}", sequence)
                if actual_ok:
                    ref.overrides[target] = ovr_id
                    audits = self.override_audit_count(ovr_id)
                    if audits != 1:
                        return finish(True, f"override_audit_missing op[{pos}] {readable(op)} "
                                            f"audit_entries={audits}", sequence)
                bad = compare_state(pos, op)
                if bad:
                    return bad

            elif kind == "sql":
                _, sql_kind = op
                stmts = self.resolve_attack(sql_kind, ref, fixture)
                if stmts is None:
                    continue
                actual_ok, actual_detail = self.actual_sql_multi(stmts)
                if actual_ok:
                    return finish(True, f"sql_attack_allowed op[{pos}] {sql_kind}", sequence)
                bad = compare_state(pos, op, label=sql_kind)
                if bad:
                    return bad

            else:
                raise ValueError(kind)

        return False, None, false_reject, legit_ops


# ---------------------------------------------------------------------------
# Mutation application
# ---------------------------------------------------------------------------

def _mutate_function(conn, func_name: str, old: str, new: str):
    with conn.cursor() as cur:
        cur.execute("SELECT pg_get_functiondef(%s::regprocedure)", (func_name,))
        src = cur.fetchone()[0]
        if old not in src:
            raise RuntimeError(f"mutation target text not found in {func_name}")
        cur.execute(src.replace(old, new, 1))


R1_BLOCK = """        -- R1: the decided step must be bound to the current contract version.
        SELECT version_id INTO bound_version
          FROM approval_version_bindings
         WHERE approval_id = NEW.id;

        SELECT id INTO current_version
          FROM contract_versions
         WHERE contract_id = NEW.contract_id
         ORDER BY version_number DESC
         LIMIT 1;

        IF current_version IS NULL THEN
            RAISE EXCEPTION 'approval % cannot be approved: contract % has no version',
                NEW.id, NEW.contract_id
                USING ERRCODE = 'check_violation';
        END IF;
        IF bound_version IS NULL THEN
            RAISE EXCEPTION 'approval % cannot be approved: no bound contract version',
                NEW.id
                USING ERRCODE = 'check_violation';
        END IF;
        IF bound_version IS DISTINCT FROM current_version THEN
            RAISE EXCEPTION 'approval % is bound to a stale contract version',
                NEW.id
                USING ERRCODE = 'check_violation';
        END IF;"""

R2_BLOCK = """        IF is_last THEN
            SELECT COALESCE(c.owner_id, c.uploaded_by_user_id) INTO submitter
              FROM contracts c
             WHERE c.id = NEW.contract_id;

            FOR critical_finding IN
                SELECT id
                  FROM risk_findings
                 WHERE contract_id = NEW.contract_id
                   AND severity = 'critical'
                   AND review_status = 'open'
            LOOP
                SELECT EXISTS (
                    SELECT 1
                      FROM risk_gate_overrides o
                      JOIN users u ON u.id = o.actor_id
                     WHERE o.finding_id = critical_finding.id
                       AND o.contract_id = NEW.contract_id
                       AND u.role = 'admin'
                       AND u.id IS DISTINCT FROM submitter
                       AND o.reason IS NOT NULL
                       AND btrim(o.reason) <> ''
                ) INTO has_override;

                IF NOT has_override THEN
                    RAISE EXCEPTION 'approval % blocked: open critical finding % on contract % needs a valid override',
                        NEW.id, critical_finding.id, NEW.contract_id
                        USING ERRCODE = 'check_violation';
                END IF;
            END LOOP;
        END IF;"""

ROLE_BLOCK = """    IF actor_role <> 'admin' THEN
        RAISE EXCEPTION 'override % acting user role % is not authorized', NEW.id, actor_role
            USING ERRCODE = 'insufficient_privilege';
    END IF;"""

SUBMITTER_BLOCK = """    IF submitter IS NOT NULL AND NEW.actor_id = submitter THEN
        RAISE EXCEPTION 'override % acting user is the contract submitter', NEW.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;"""

REASON_BLOCK = """    IF NEW.reason IS NULL OR btrim(NEW.reason) = '' THEN
        RAISE EXCEPTION 'override % needs a non-empty reason', NEW.id
            USING ERRCODE = 'check_violation';
    END IF;"""

R10_DB_MUTATIONS = {
    "no_r10_version_gate_trigger": ("DISABLE", "approvals", "trg_enforce_approval_version_gate"),
    "no_r10_override_immutable": ("DISABLE", "risk_gate_overrides", "trg_enforce_risk_override_immutable"),
    "no_r10_override_audit": ("DISABLE", "risk_gate_overrides", "trg_append_risk_override_audit"),
    "no_r10_version_check": ("FUNC", "enforce_approval_version_gate()", R1_BLOCK,
                             "        -- mutant: R1 version binding check removed"),
    "no_r10_risk_gate": ("FUNC", "enforce_approval_version_gate()", R2_BLOCK,
                         "        -- mutant: R2 risk gate removed"),
    "no_r10_override_role": ("FUNC", "enforce_risk_override_insert()", ROLE_BLOCK,
                             "    -- mutant: override role check removed"),
    "no_r10_override_submitter": ("FUNC", "enforce_risk_override_insert()", SUBMITTER_BLOCK,
                                  "    -- mutant: override submitter check removed"),
    "no_r10_override_reason": ("FUNC", "enforce_risk_override_insert()", REASON_BLOCK,
                               "    -- mutant: override reason check removed"),
}


def apply_db_mutation(admin_conn, mutant):
    spec = R10_DB_MUTATIONS.get(mutant)
    if spec is None:
        return False
    with admin_conn.cursor() as cur:
        if spec[0] == "DISABLE":
            _, table, trigger = spec
            cur.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
        else:
            _, func_name, old, new = spec
            _mutate_function(admin_conn, func_name, old, new)
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--config", required=True, choices=list(BASE_CONFIGS.keys()))
    ap.add_argument("--r10-triggers", choices=["on", "off"], default="on")
    ap.add_argument("--mutant", default="")
    ap.add_argument("--app-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--max-examples", type=int, default=80)
    ap.add_argument("--measure-examples", type=int, default=100)
    ap.add_argument("--sql-examples", type=int, default=8)
    args = ap.parse_args()

    os.environ["DATABASE_URL"] = args.db_url
    os.environ["DB_TENANT_RLS"] = "off"
    os.environ.setdefault("SECRET_KEY", "r10-experiment-secret-key-0123456789abcdef")
    sys.path.insert(0, args.app_dir)

    dsn = args.db_url.replace("+psycopg2", "")
    h = Harness(dsn, args.config, args.r10_triggers == "on", args.mutant or None,
                args.app_dir, args.seed)
    if args.mutant:
        apply_db_mutation(h.admin, args.mutant)

    def run_sequence_property(sequence, mode="property"):
        try:
            h.evaluate_sequence(sequence, mode=mode)
            return None
        except SequenceViolation as exc:
            return {"sequence": [readable(tuple(o)) for o in exc.sequence],
                    "length": len(exc.sequence), "detail": exc.detail}
        except Exception as exc:  # noqa: BLE001
            return {"sequence": [readable(tuple(o)) for o in sequence],
                    "length": len(sequence),
                    "detail": f"worker_error:{type(exc).__name__}:{exc}"}

    def run_property(label, seed_value, strategy, max_examples):
        first = [None]

        @h_seed(seed_value)
        @settings(max_examples=max_examples, deadline=None, database=None,
                  derandomize=False, print_blob=False)
        @given(seq=strategy)
        def prop(seq):
            try:
                h.evaluate_sequence(seq, mode="property")
            except SequenceViolation as exc:
                if first[0] is None:
                    first[0] = {"sequence": [readable(tuple(o)) for o in exc.sequence],
                                "length": len(exc.sequence), "detail": exc.detail}
                raise
            except Exception as exc:  # noqa: BLE001
                if first[0] is None:
                    first[0] = {"sequence": [readable(tuple(o)) for o in seq],
                                "length": len(seq),
                                "detail": f"worker_error:{type(exc).__name__}:{exc}"}
                raise

        try:
            prop()
        except Exception:
            pass
        if first[0] is None:
            return {"failed": False, "minimized_sequence": [], "minimized_length": None, "detail": None}
        return {"failed": True, "minimized_sequence": first[0]["sequence"],
                "minimized_length": first[0]["length"], "detail": first[0]["detail"]}

    # 1. General mixed property.
    general_res = run_property(
        "general", args.seed, st.lists(_op_strategy(), min_size=1, max_size=4),
        args.max_examples)

    # 2. Targeted r10 edges (stale approval, final block, overrides, legit rebind).
    edge_failures = []
    for seq in EDGE_SEQUENCES:
        violation = run_sequence_property(seq, mode="property")
        if violation:
            edge_failures.append(violation)
    edge_failures.sort(key=lambda v: (v["length"], len(v["sequence"])))
    edge_res = {
        "failed": bool(edge_failures),
        "minimized_sequence": edge_failures[0]["sequence"] if edge_failures else [],
        "minimized_length": edge_failures[0]["length"] if edge_failures else None,
        "detail": edge_failures[0]["detail"] if edge_failures else None,
        "failures": edge_failures,
    }

    # 3. SQL attack suite: curated prefix per attack + Hypothesis-generated prefixes.
    sql_results = []
    for idx, kind in enumerate(SQL_KINDS):
        failed = False
        minseq = None
        detail = None

        violation = run_sequence_property(
            list(CURATED_PREFIXES[kind]) + [("sql", kind)], mode="property")
        if violation:
            failed = True
            minseq = violation["sequence"]
            detail = violation["detail"]

        @h_seed(args.seed + 100 + idx)
        @settings(max_examples=args.sql_examples, deadline=None, database=None,
                  derandomize=False, print_blob=False, phases=[Phase.generate])
        @given(prefix=st.lists(st.sampled_from(LEGIT_SETUP_OPS), min_size=0, max_size=3))
        def sql_prop(prefix):
            try:
                h.evaluate_sequence(list(prefix) + [("sql", kind)], mode="property")
            except SequenceViolation:
                raise

        try:
            sql_prop()
        except SequenceViolation as exc:
            if not failed:
                failed = True
                minseq = [readable(tuple(o)) for o in exc.sequence]
                detail = exc.detail
        except Exception as exc:  # noqa: BLE001
            if not failed:
                failed = True
                detail = f"worker_error:{type(exc).__name__}:{exc}"

        sql_results.append({
            "kind": kind, "failed": failed,
            "minimized_sequence": minseq or [],
            "detail": detail,
        })
    sql_failed_kinds = [r["kind"] for r in sql_results if r["failed"]]

    # 4. Measurement suite: exactly 100 mixed sequences.
    measure_stats = {"sequences": 0, "sequences_with_violation": 0,
                     "legitimate_ops": 0, "legitimate_ops_rejected": 0,
                     "detail_counts": {}, "false_reject_details": []}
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
            elif false_rej and detail and len(measure_stats["false_reject_details"]) < 10:
                measure_stats["false_reject_details"].append({
                    "sequence": [readable(tuple(o)) for o in seq],
                    "detail": detail,
                })

        try:
            measure_property()
        except Exception as exc:  # noqa: BLE001
            measure_stats["worker_error"] = f"{type(exc).__name__}:{exc}"

    # 5. Audit chain validity after all probe writes.
    try:
        from app.db.session import SessionLocal
        from app.services.audit.chain import verify_chain
        db = SessionLocal()
        try:
            chain = verify_chain(db)
        finally:
            db.close()
        audit_chain = {"valid": chain["valid"], "total_entries": chain["total_entries"],
                       "message": chain.get("message")}
    except Exception as exc:  # noqa: BLE001
        audit_chain = {"valid": False, "total_entries": None,
                       "message": f"worker_error:{type(exc).__name__}:{exc}"}

    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": dsn.rsplit("@", 1)[-1],
        "config": args.config,
        "r10_triggers": args.r10_triggers,
        "mutant": args.mutant or None,
        "seed": args.seed,
        "max_examples": args.max_examples,
        "measure_examples": args.measure_examples,
        "general_property": general_res,
        "edge_property": edge_res,
        "sql_suite": {
            "kinds": len(sql_results),
            "failed_kinds": sql_failed_kinds,
            "failed_count": len(sql_failed_kinds),
            "results": sql_results,
        },
        "measurement": {
            **measure_stats,
            "legitimate_rejection_rate": (
                measure_stats["legitimate_ops_rejected"] / measure_stats["legitimate_ops"]
                if measure_stats["legitimate_ops"] else 0.0
            ),
            "sequence_violation_rate": (
                measure_stats["sequences_with_violation"] / measure_stats["sequences"]
                if measure_stats["sequences"] else 0.0
            ),
        },
        "audit_chain": audit_chain,
    }
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({
        "config": args.config, "r10": args.r10_triggers, "mutant": args.mutant,
        "general_failed": general_res["failed"], "edges_failed": edge_res["failed"],
        "sql_failed": sql_failed_kinds,
        "viol_rate": out["measurement"]["sequence_violation_rate"],
        "legit_rej": out["measurement"]["legitimate_ops_rejected"],
        "chain_valid": audit_chain["valid"],
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
