"""r10 part 3b: latency of a final approval with the new checks on vs off.

Creates one disposable clone (contracts_exp_r10_latency_<id>) from
contracts_exp_r8_template, applies migration 0030_exp_risk_gate, and measures
a single-step final approval on a fresh contract per run:

* off: r10 triggers disabled, no r10 application pre-checks;
* on:  r10 triggers enabled, r10 application pre-checks called before the
       same single-transaction finalization.

One local run, n=120 per condition. The clone is dropped at the end.

Run from backend/:
  .venv/Scripts/python.exe scripts/exp_r10_latency.py
"""
from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
OUT_DIR = PROJECT_ROOT / "results" / "exp-r10-risk-gate"
TEMPLATE_DB = "contracts_exp_r8_template"
SEED = 20261223

import psycopg2  # noqa: E402

ADMIN_DSN = "postgresql://contracts:contracts@localhost:5432/postgres"


def _pct(values, q):
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((q / 100.0) * (len(s) - 1)))))
    return s[idx]


def admin_conn():
    c = psycopg2.connect(ADMIN_DSN)
    c.autocommit = True
    return c


def clone_and_migrate(db_name):
    c = admin_conn()
    try:
        with c.cursor() as cur:
            cur.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=%s and pid<>pg_backend_pid()", (db_name,))
            cur.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
            cur.execute(f'CREATE DATABASE "{db_name}" TEMPLATE "{TEMPLATE_DB}"')
    finally:
        c.close()
    url = f"postgresql+psycopg2://contracts:contracts@localhost:5432/{db_name}"
    env = os.environ.copy()
    env["DATABASE_URL"] = url
    env["DB_TENANT_RLS"] = "off"
    proc = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                          cwd=str(BACKEND_ROOT), env=env, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-1500:])
    return url


def drop_db(db_name):
    c = admin_conn()
    try:
        with c.cursor() as cur:
            cur.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=%s and pid<>pg_backend_pid()", (db_name,))
            cur.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
    finally:
        c.close()


def main() -> int:
    ap = __import__("argparse").ArgumentParser()
    ap.add_argument("--n", type=int, default=120)
    args = ap.parse_args()

    run_id = uuid.uuid4().hex[:6]
    db_name = f"contracts_exp_r10_latency_{run_id}"
    url = clone_and_migrate(db_name)
    dsn = url.replace("postgresql+psycopg2://", "postgresql://")
    os.environ["DATABASE_URL"] = url
    os.environ["DB_TENANT_RLS"] = "off"
    os.environ.setdefault("SECRET_KEY", "r10-experiment-secret-key-0123456789abcdef")
    sys.path.insert(0, str(BACKEND_ROOT))

    try:
        from app.db.session import SessionLocal
        from app.models.models import (
            Approval, ApprovalWorkflow, Contract, ContractVersion, User,
        )
        from app.models.experimental import ApprovalVersionBinding
        from app.services.audit.chain import verify_chain
        from app.services.workflow.atomic_finalization import decide_atomic
        from app.services.workflow import risk_gate

        raw = psycopg2.connect(dsn)
        raw.autocommit = True
        with raw.cursor() as cur:
            cur.execute("SET synchronous_commit = off")
        raw.close()

        tag = uuid.uuid4().hex[:8]
        db = SessionLocal()
        try:
            users = {}
            for role in ("legal", "manager", "finance", "admin"):
                u = User(email=f"r10lat-{tag}-{role}@example.invalid",
                         full_name=f"R10 Latency {role}", hashed_password="x",
                         role=role, is_active=True)
                db.add(u)
                db.flush()
                users[role] = u
            db.commit()
            user_ids = {r: u.id for r, u in users.items()}
        finally:
            db.close()

        def set_r10_triggers(on: bool):
            c = psycopg2.connect(dsn)
            c.autocommit = True
            try:
                with c.cursor() as cur:
                    cur.execute(f"ALTER TABLE approvals {'ENABLE' if on else 'DISABLE'} TRIGGER trg_enforce_approval_version_gate")
                    for t in ("trg_enforce_risk_override_insert", "trg_enforce_risk_override_immutable",
                              "trg_append_risk_override_audit"):
                        cur.execute(f"ALTER TABLE risk_gate_overrides {'ENABLE' if on else 'DISABLE'} TRIGGER {t}")
            finally:
                c.close()

        def make_fixture():
            db = SessionLocal()
            try:
                c = Contract(
                    title=f"R10 latency probe {tag} {uuid.uuid4().hex[:6]}",
                    contract_number=f"R10LAT-{uuid.uuid4().hex[:12]}",
                    contract_type="service", status="pending_approval",
                    lifecycle_status="in_approval", analysis_status="completed",
                    approval_status="pending", risk_level="low",
                )
                db.add(c)
                db.flush()
                v = ContractVersion(
                    contract_id=c.id, version_number=1, version_label="v1",
                    storage_key=f"exp/{c.id}/v1.txt", original_filename="v1.txt",
                    mime_type="text/plain", size_bytes=2,
                    sha256_hash=(uuid.uuid4().hex + uuid.uuid4().hex)[:64],
                    content_text="v1", created_by=user_ids["legal"],
                )
                db.add(v)
                wf = ApprovalWorkflow(
                    name=f"r10lat-flow-{uuid.uuid4().hex[:12]}",
                    definition={"steps": [{"name": f"S{i}", "role": r}
                                          for i, r in enumerate(("legal", "manager", "finance"))]},
                    is_default=False, is_active=True,
                )
                db.add(wf)
                db.flush()
                aps = []
                for i, role in enumerate(("legal", "manager", "finance")):
                    ap = Approval(
                        contract_id=c.id, workflow_id=wf.id, step_index=i,
                        step_name=f"S{i}", required_role=role,
                        decision="pending" if i == 0 else "not_started",
                        sla_hours=48,
                        due_at=datetime.now(timezone.utc) + timedelta(hours=48),
                    )
                    db.add(ap)
                    db.flush()
                    db.add(ApprovalVersionBinding(
                        approval_id=ap.id, contract_id=c.id, version_id=v.id,
                        version_number=1, version_sha256=v.sha256_hash,
                    ))
                    aps.append(ap)
                db.commit()
                # Set up steps 0 and 1 as approved outside the measured call.
                # The final step (step 2) stays pending; bindings equal v1.
                final_id = aps[2].id
                for i, role in ((0, "legal"), (1, "manager")):
                    db.execute(
                        __import__("sqlalchemy").text(
                            "UPDATE approvals SET decision='approved', decided_by=:u, "
                            "decided_at=now(), comments='setup' WHERE id=:a"),
                        {"u": user_ids[role], "a": aps[i].id},
                    )
                    db.execute(
                        __import__("sqlalchemy").text(
                            "UPDATE approvals SET decision='pending' WHERE contract_id=:c AND step_index=:s"),
                        {"c": c.id, "s": i + 1},
                    )
                db.commit()
                return c.id, final_id
            finally:
                db.close()

        def run_one(checks_on: bool, contract_id, approval_id):
            db = SessionLocal()
            try:
                ap = db.query(Approval).filter(Approval.id == approval_id).first()
                actor = db.query(User).filter(User.id == user_ids["finance"]).first()
                t0 = time.perf_counter()
                if checks_on:
                    risk_gate.check_r10_preconditions(db, ap, "approved")
                decide_atomic(db, ap, actor, "approved", "latency probe")
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return elapsed_ms, None
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                return None, f"{type(exc).__name__}:{exc}"
            finally:
                db.close()

        results = {}
        samples = {"off": [], "on": []}
        errors = {"off": [], "on": []}
        for mode_on in (False, True):
            set_r10_triggers(mode_on)
            key = "on" if mode_on else "off"
            for i in range(args.n):
                cid, aid = make_fixture()
                elapsed, err = run_one(mode_on, cid, aid)
                if err:
                    errors[key].append(err)
                else:
                    samples[key].append(elapsed)
            results[key] = {
                "runs": len(samples[key]),
                "errors": len(errors[key]),
                "median_ms": round(statistics.median(samples[key]), 3) if samples[key] else None,
                "mean_ms": round(statistics.mean(samples[key]), 3) if samples[key] else None,
                "p95_ms": round(_pct(samples[key], 95), 3) if samples[key] else None,
                "min_ms": round(min(samples[key]), 3) if samples[key] else None,
                "max_ms": round(max(samples[key]), 3) if samples[key] else None,
                "samples_ms": [round(v, 3) for v in samples[key]],
            }

        # Audit chain validity.
        db = SessionLocal()
        try:
            chain = verify_chain(db)
        finally:
            db.close()

        off_med = results["off"]["median_ms"]
        on_med = results["on"]["median_ms"]
        summary = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "seed": SEED,
            "database": db_name,
            "n_per_condition": args.n,
            "condition": {
                "off": "r10 triggers disabled; no r10 application pre-checks",
                "on": "r10 triggers enabled; r10 application pre-checks called before decide_atomic",
            },
            "results": results,
            "added_latency_ms_median": round(on_med - off_med, 3) if off_med is not None and on_med is not None else None,
            "added_latency_ms_p95": (
                round(results["on"]["p95_ms"] - results["off"]["p95_ms"], 3)
                if results["on"]["p95_ms"] is not None and results["off"]["p95_ms"] is not None else None
            ),
            "audit_chain_valid": chain["valid"],
            "audit_chain_entries": chain["total_entries"],
            "errors": errors,
            "note": "One local run on one machine; no confidence interval.",
        }
        (OUT_DIR / "latency.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps({
            "off_median": off_med, "off_p95": results["off"]["p95_ms"],
            "on_median": on_med, "on_p95": results["on"]["p95_ms"],
            "added_median": summary["added_latency_ms_median"],
            "added_p95": summary["added_latency_ms_p95"],
            "errors": {k: len(v) for k, v in errors.items()},
            "chain_valid": chain["valid"],
        }, indent=2))
    finally:
        drop_db(db_name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
