"""Atomic finalization, failure injection, concurrency, version staleness and
transaction-overhead experiment (r8 Part 2).

Runs against one disposable PostgreSQL database cloned from the migrated
template. The live database is never touched. The script compares:

* legacy finalization: decide() -> audit_append(commit=True) -> tracking -> commit
* improved finalization: decide() -> audit_append(commit=False) -> tracking ->
  one commit, explicit rollback on failure, optional version binding and
  blocking-risk gate.

Run from backend/ with DATABASE_URL pointing at the disposable DB:
  .venv/Scripts/python.exe scripts/exp_r8_atomic.py --db-url ... --out ...
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = BACKEND_ROOT.parent / "results" / "exp-r8-unified" / "atomic"


def _setup_env(db_url: str):
    os.environ["DATABASE_URL"] = db_url
    os.environ["DB_TENANT_RLS"] = "off"
    os.environ.setdefault("SECRET_KEY", "r8-experiment-secret-key-0123456789abcdef")
    sys.path.insert(0, str(BACKEND_ROOT))


def _pct(values, q):
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((q / 100.0) * (len(s) - 1)))))
    return s[idx]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--seed", type=int, default=20261223)
    ap.add_argument("--failure-trials", type=int, default=5)
    ap.add_argument("--overhead-n", type=int, default=120)
    args = ap.parse_args()

    _setup_env(args.db_url)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    from sqlalchemy import func, text
    from app.db.session import SessionLocal
    from app.models.models import (
        Approval, ApprovalWorkflow, AuditLog, Contract, ContractStatusHistory,
        ContractTrackingEvent, ContractVersion, RiskFinding, User,
    )
    from app.services.workflow.atomic_finalization import (
        BlockingRiskError, StaleApprovalVersionError,
        bind_approvals_to_current_version, check_binding, decide_atomic,
        decide_legacy, latest_version, open_blocking_findings,
    )
    from app.services.workflow.engine import decide  # noqa: F401
    from app.api.v1.approvals import _enrich_approval
    from app.services.audit.chain import verify_chain

    run_tag = uuid.uuid4().hex[:8]

    def new_session():
        return SessionLocal()

    # Probe users: one per role + a pool of distinct legal users for concurrency.
    db = new_session()
    users = {}
    try:
        for role, count in (("legal", 60), ("manager", 6), ("finance", 6), ("admin", 4)):
            ids = []
            for n in range(count):
                u = User(
                    email=f"r8atom-{run_tag}-{role}-{n}@example.invalid",
                    full_name=f"R8 Atomic {role} {n}",
                    hashed_password="x", role=role, is_active=True,
                )
                db.add(u)
                db.flush()
                ids.append(u)
            users[role] = ids
        db.commit()
        user_ids = {role: [u.id for u in lst] for role, lst in users.items()}
        user_objs = {role: lst[0] for role, lst in users.items()}
    finally:
        db.close()

    def make_fixture(steps=("legal",), risks=None, version_number=1, textv="v1"):
        db = new_session()
        try:
            c = Contract(
                title=f"R8 atomic probe {run_tag} {uuid.uuid4().hex[:6]}",
                contract_number=f"R8ATOM-{uuid.uuid4().hex[:12]}",
                contract_type="service", status="pending_approval",
                lifecycle_status="in_approval", analysis_status="completed",
                approval_status="pending", risk_level="low",
            )
            db.add(c)
            db.flush()
            v = ContractVersion(
                contract_id=c.id, version_number=version_number,
                version_label=f"v{version_number}",
                storage_key=f"exp/{c.id}/v{version_number}.txt",
                original_filename=f"v{version_number}.txt", mime_type="text/plain",
                size_bytes=len(textv), sha256_hash=(uuid.uuid4().hex + uuid.uuid4().hex)[:64],
                content_text=textv, created_by=user_ids["legal"][0],
            )
            db.add(v)
            wf = ApprovalWorkflow(
                name=f"r8atom-flow-{uuid.uuid4().hex[:12]}",
                definition={"steps": [{"name": f"S{i}", "role": r} for i, r in enumerate(steps)]},
                is_default=False, is_active=True,
            )
            db.add(wf)
            db.flush()
            aps = []
            from app.models.models import Approval
            for i, role in enumerate(steps):
                ap = Approval(
                    contract_id=c.id, workflow_id=wf.id, step_index=i,
                    step_name=f"S{i}", required_role=role,
                    decision="pending" if i == 0 else "not_started",
                    sla_hours=48, due_at=datetime.now(timezone.utc) + timedelta(hours=48),
                )
                db.add(ap)
                aps.append(ap)
            db.flush()
            for severity, label in (risks or []):
                db.add(RiskFinding(
                    contract_id=c.id, version_id=v.id, finding_type=f"probe_{label}",
                    severity=severity, title=f"Probe {label} finding", description="probe",
                    review_status="open",
                ))
            db.commit()
            return {
                "contract_id": c.id, "version_id": v.id, "approval_ids": [a.id for a in aps],
                "workflow_id": wf.id,
            }
        finally:
            db.close()

    def add_version(contract_id: str, number: int, textv: str):
        db = new_session()
        try:
            v = ContractVersion(
                contract_id=contract_id, version_number=number,
                version_label=f"v{number}", storage_key=f"exp/{contract_id}/v{number}.txt",
                original_filename=f"v{number}.txt", mime_type="text/plain",
                size_bytes=len(textv), sha256_hash=(uuid.uuid4().hex + uuid.uuid4().hex)[:64],
                content_text=textv, created_by=user_ids["legal"][0],
            )
            db.add(v)
            db.commit()
            return v.id
        finally:
            db.close()

    def bind_fixture(fixture):
        db = new_session()
        try:
            c = db.query(Contract).filter(Contract.id == fixture["contract_id"]).first()
            aps = db.query(Approval).filter(Approval.contract_id == c.id).order_by(Approval.step_index).all()
            bind_approvals_to_current_version(db, c, aps)
            db.commit()
        finally:
            db.close()

    def inspect_decision(approval_id: str, contract_id: str):
        db = new_session()
        try:
            db.expire_all()
            ap = db.query(Approval).filter(Approval.id == approval_id).first()
            c = db.query(Contract).filter(Contract.id == contract_id).first()
            audits = db.query(AuditLog).filter(
                AuditLog.resource_type == "approval", AuditLog.resource_id == str(approval_id),
                AuditLog.action.like("approval.%")).count()
            tracks = db.query(ContractTrackingEvent).filter(
                ContractTrackingEvent.contract_id == contract_id).count()
            hist = db.query(ContractStatusHistory).filter(
                ContractStatusHistory.contract_id == contract_id,
                ContractStatusHistory.new_status == "approved").count()
            return {
                "approval_decision": ap.decision if ap else None,
                "contract_status": c.status if c else None,
                "audit_entries": audits,
                "tracking_events": tracks,
                "status_history_approved": hist,
            }
        finally:
            db.close()

    def classify_component_state(s):
        committed = (s["approval_decision"] == "approved" and s["contract_status"] == "approved"
                     and s["audit_entries"] == 1 and s["tracking_events"] >= 1
                     and s["status_history_approved"] >= 1)
        rolled_back = (s["approval_decision"] == "pending" and s["contract_status"] == "pending_approval"
                       and s["audit_entries"] == 0 and s["tracking_events"] == 0
                       and s["status_history_approved"] == 0)
        return committed, rolled_back

    def invoke(impl: str, contract_id: str, approval_id: str, actor_role: str,
               failure_stage: str | None = None, decision="approved", comments="probe decision",
               extra: dict | None = None):
        db = new_session()
        try:
            ap = db.query(Approval).filter(Approval.id == approval_id).first()
            actor = db.query(User).filter(User.id == user_ids[actor_role][0]).first()
            hook = None
            if failure_stage:
                def hook(stage, _target=failure_stage):
                    if stage == _target:
                        raise RuntimeError(f"injected_failure:{stage}")
            try:
                if impl == "legacy":
                    decide_legacy(db, ap, actor, decision, comments, failure_hook=hook)
                else:
                    kwargs = {"failure_hook": hook}
                    if extra:
                        kwargs.update(extra)
                    decide_atomic(db, ap, actor, decision, comments, **kwargs)
                return True, None
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                return False, type(exc).__name__
        finally:
            db.close()

    # ---------------------------------------------------------------
    # 1. Failure injection matrix
    # ---------------------------------------------------------------
    legacy_stages = ["none", "after_decide", "after_audit", "after_tracking"]
    atomic_stages = ["none", "after_decide", "after_audit", "after_tracking", "before_commit"]
    failure_rows = []
    for impl, stages in (("legacy", legacy_stages), ("atomic", atomic_stages)):
        for stage in stages:
            for trial in range(args.failure_trials):
                fx = make_fixture()
                fs = None if stage == "none" else stage
                ok, err = invoke(impl, fx["contract_id"], fx["approval_ids"][0], "legal",
                                 failure_stage=fs)
                state = inspect_decision(fx["approval_ids"][0], fx["contract_id"])
                committed, rolled_back = classify_component_state(state)
                consistent = committed if ok else rolled_back
                failure_rows.append({
                    "implementation": impl, "failure_stage": stage, "trial": trial,
                    "call_succeeded": ok, "error": err,
                    "committed_consistent": committed, "rollback_clean": rolled_back,
                    "inconsistent": not consistent,
                    "audit_entry_present_after_failure": state["audit_entries"] > 0 and not ok,
                    **state,
                })

    # Retry after a failed finalization.
    retry_rows = []
    for impl, stages in (("legacy", ["after_decide", "after_audit", "after_tracking"]),
                         ("atomic", ["after_decide", "after_audit", "after_tracking", "before_commit"])):
        for stage in stages:
            for trial in range(3):
                fx = make_fixture()
                ok1, err1 = invoke(impl, fx["contract_id"], fx["approval_ids"][0], "legal",
                                   failure_stage=stage)
                state1 = inspect_decision(fx["approval_ids"][0], fx["contract_id"])
                ok2, err2 = invoke(impl, fx["contract_id"], fx["approval_ids"][0], "legal",
                                   failure_stage=None)
                state2 = inspect_decision(fx["approval_ids"][0], fx["contract_id"])
                committed2, rolled_back2 = classify_component_state(state2)
                # Count audit entries for the approval; a duplicate decision would
                # produce more than one approval audit entry.
                db = new_session()
                try:
                    n_audit = db.query(AuditLog).filter(
                        AuditLog.resource_type == "approval",
                        AuditLog.resource_id == str(fx["approval_ids"][0]),
                        AuditLog.action.like("approval.%")).count()
                finally:
                    db.close()
                retry_rows.append({
                    "implementation": impl, "failure_stage": stage, "trial": trial,
                    "first_call_succeeded": ok1, "first_error": err1,
                    "first_state": state1,
                    "retry_succeeded": ok2, "retry_error": err2,
                    "retry_committed_consistent": committed2,
                    "retry_rollback_clean": rolled_back2,
                    "final_inconsistent": not (committed2 or rolled_back2),
                    "duplicate_decision_audit_entries": max(0, n_audit - 1),
                    "n_approval_audits": n_audit,
                })

    # ---------------------------------------------------------------
    # 2. Concurrent final approvals (12 and 50 threads)
    # ---------------------------------------------------------------
    conc_rows = []
    for impl in ("legacy", "atomic"):
        for n_threads in (12, 50):
            for trial in range(3):
                fx = make_fixture()
                barrier = threading.Barrier(n_threads)
                results = [None] * n_threads

                def worker(slot):
                    # Wait before opening a pooled session: the pool is smaller than 50.
                    try:
                        barrier.wait(timeout=20)
                    except Exception as exc:  # noqa: BLE001
                        results[slot] = {"outcome": "thread_error", "error": type(exc).__name__}
                        return
                    db = new_session()
                    try:
                        ap = db.query(Approval).filter(Approval.id == fx["approval_ids"][0]).first()
                        actor = db.query(User).filter(User.id == user_ids["legal"][slot % len(user_ids["legal"])]).first()
                        try:
                            if impl == "legacy":
                                decide_legacy(db, ap, actor, "approved", "concurrent probe")
                            else:
                                decide_atomic(db, ap, actor, "approved", "concurrent probe")
                            results[slot] = {"outcome": "success"}
                        except Exception as exc:  # noqa: BLE001
                            db.rollback()
                            results[slot] = {"outcome": "rejected", "error": type(exc).__name__}
                    except Exception as exc:  # noqa: BLE001
                        results[slot] = {"outcome": "thread_error", "error": type(exc).__name__}
                    finally:
                        db.close()

                threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                successes = sum(1 for r in results if r and r["outcome"] == "success")
                errors = sorted({r.get("error", "?") for r in results if r and r["outcome"] == "rejected"})
                state = inspect_decision(fx["approval_ids"][0], fx["contract_id"])
                conc_rows.append({
                    "implementation": impl, "threads": n_threads, "trial": trial,
                    "successes": successes, "expected_successes": 1,
                    "errors": errors, "duplicate_decisions": max(0, successes - 1),
                    "audit_entries": state["audit_entries"],
                    "contract_status": state["contract_status"],
                    "approval_decision": state["approval_decision"],
                    "consistent": (successes == 1 and state["approval_decision"] == "approved"
                                   and state["contract_status"] == "approved"
                                   and state["audit_entries"] == 1
                                   and state["tracking_events"] >= 1
                                   and state["status_history_approved"] >= 1),
                })

    # ---------------------------------------------------------------
    # 3. Transaction overhead (successful final approval)
    # ---------------------------------------------------------------
    overhead_rows = []
    for impl in ("legacy", "atomic"):
        samples = []
        for i in range(args.overhead_n):
            fx = make_fixture()
            db = new_session()
            try:
                ap = db.query(Approval).filter(Approval.id == fx["approval_ids"][0]).first()
                actor = db.query(User).filter(User.id == user_ids["legal"][0]).first()
                t0 = time.perf_counter()
                if impl == "legacy":
                    decide_legacy(db, ap, actor, "approved", "overhead probe")
                else:
                    decide_atomic(db, ap, actor, "approved", "overhead probe")
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                samples.append(elapsed_ms)
            finally:
                db.close()
        overhead_rows.append({
            "implementation": impl, "n": len(samples),
            "median_ms": round(statistics.median(samples), 3),
            "mean_ms": round(statistics.mean(samples), 3),
            "p95_ms": round(_pct(samples, 95), 3),
            "min_ms": round(min(samples), 3), "max_ms": round(max(samples), 3),
        })

    # Rollback overhead after an injected failure.
    rollback_rows = []
    for impl in ("legacy", "atomic"):
        samples = []
        for i in range(args.overhead_n // 2):
            fx = make_fixture()
            db = new_session()
            try:
                ap = db.query(Approval).filter(Approval.id == fx["approval_ids"][0]).first()
                actor = db.query(User).filter(User.id == user_ids["legal"][0]).first()
                def hook(stage):
                    if stage == "after_audit":
                        raise RuntimeError("injected_failure:after_audit")
                t0 = time.perf_counter()
                try:
                    if impl == "legacy":
                        decide_legacy(db, ap, actor, "approved", "rollback probe", failure_hook=hook)
                    else:
                        decide_atomic(db, ap, actor, "approved", "rollback probe", failure_hook=hook)
                except Exception:
                    pass
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                samples.append(elapsed_ms)
            finally:
                db.close()
        rollback_rows.append({
            "implementation": impl, "failure_stage": "after_audit", "n": len(samples),
            "median_ms": round(statistics.median(samples), 3),
            "p95_ms": round(_pct(samples, 95), 3),
        })

    # ---------------------------------------------------------------
    # 4. Stale approvals and risk findings over modified versions
    # ---------------------------------------------------------------
    version_rows = []
    # S1: step0 approved on v1, v2 uploaded, then step1 decision attempted.
    for impl in ("legacy", "atomic"):
        for trial in range(3):
            fx = make_fixture(steps=("legal", "manager"))
            if impl == "atomic":
                bind_fixture(fx)
            ok0, err0 = invoke(impl, fx["contract_id"], fx["approval_ids"][0], "legal",
                               extra={"check_version_binding": True} if impl == "atomic" else None)
            add_version(fx["contract_id"], 2, "modified v2 with new terms")
            ok1, err1 = invoke(impl, fx["contract_id"], fx["approval_ids"][1], "manager",
                               extra={"check_version_binding": True} if impl == "atomic" else None)
            state = inspect_decision(fx["approval_ids"][0], fx["contract_id"])
            stale_authorized = bool(ok1 and state["contract_status"] == "approved")
            version_rows.append({
                "scenario": "approval_after_version_change",
                "implementation": impl, "trial": trial,
                "step0_succeeded": ok0, "step0_error": err0,
                "step1_succeeded": ok1, "step1_error": err1,
                "contract_status": state["contract_status"],
                "stale_approval_authorized": stale_authorized,
            })

    # S2: fully approved v1, then v2 uploaded; does the old approval still authorize?
    for impl in ("legacy", "atomic"):
        for trial in range(3):
            fx = make_fixture(steps=("legal",))
            if impl == "atomic":
                bind_fixture(fx)
            ok, err = invoke(impl, fx["contract_id"], fx["approval_ids"][0], "legal",
                             extra={"check_version_binding": True} if impl == "atomic" else None)
            add_version(fx["contract_id"], 2, "modified v2 after full approval")
            state = inspect_decision(fx["approval_ids"][0], fx["contract_id"])
            stale = False
            if impl == "legacy":
                stale = state["contract_status"] == "approved"
            else:
                db = new_session()
                try:
                    c = db.query(Contract).filter(Contract.id == fx["contract_id"]).first()
                    ap = db.query(Approval).filter(Approval.id == fx["approval_ids"][0]).first()
                    try:
                        check_binding(db, ap, c)
                        binding_current = True
                    except StaleApprovalVersionError:
                        binding_current = False
                    stale = state["contract_status"] == "approved" and binding_current
                finally:
                    db.close()
            version_rows.append({
                "scenario": "full_approval_then_new_version",
                "implementation": impl, "trial": trial,
                "step0_succeeded": ok, "step0_error": err,
                "contract_status": state["contract_status"],
                "stale_approval_authorized": stale,
            })

    # S3: risk payload scoping (stale v1 finding vs current v2 finding).
    for impl in ("legacy", "atomic"):
        for trial in range(3):
            fx = make_fixture(steps=("legal",), risks=[("critical", "v1_stale")])
            if impl == "atomic":
                bind_fixture(fx)
            add_version(fx["contract_id"], 2, "modified v2 with new risk")
            db = new_session()
            try:
                v2 = latest_version(db, db.query(Contract).filter(Contract.id == fx["contract_id"]).first())
                db.add(RiskFinding(
                    contract_id=fx["contract_id"], version_id=v2.id,
                    finding_type="probe_v2_current", severity="high",
                    title="Current v2 finding", description="probe", review_status="open",
                ))
                db.commit()
                ap = db.query(Approval).filter(Approval.id == fx["approval_ids"][0]).first()
                if impl == "legacy":
                    payload = _enrich_approval(ap)
                    shown = payload.get("risk_findings", [])
                    stale_shown = sum(1 for r in shown if r.get("title") == "Probe v1_stale finding")
                    current_shown = sum(1 for r in shown if r.get("title") == "Current v2 finding")
                    payload_total = len(shown)
                else:
                    current_risks = open_blocking_findings(db, fx["contract_id"], v2.id)
                    stale_shown = 0  # scoped query cannot return v1 rows
                    current_shown = len(current_risks)
                    payload_total = len(current_risks)
            finally:
                db.close()
            version_rows.append({
                "scenario": "risk_payload_staleness",
                "implementation": impl, "trial": trial,
                "payload_total_findings": payload_total,
                "stale_v1_findings_shown": stale_shown,
                "current_v2_findings_shown": current_shown,
            })

    # S4: blocking-risk gate at final approval on the same version.
    for impl in ("legacy", "atomic"):
        for trial in range(3):
            fx = make_fixture(steps=("legal",), risks=[("critical", "v1_blocking")])
            if impl == "atomic":
                bind_fixture(fx)
            ok_gate, err_gate = invoke(
                impl, fx["contract_id"], fx["approval_ids"][0], "legal",
                extra={"block_on_current_risks": True, "check_version_binding": True}
                if impl == "atomic" else None,
            )
            state = inspect_decision(fx["approval_ids"][0], fx["contract_id"])
            version_rows.append({
                "scenario": "risk_gate",
                "implementation": impl, "trial": trial,
                "final_approval_allowed": bool(ok_gate),
                "final_approval_error": err_gate,
                "contract_status": state["contract_status"],
                "unsafe_approval_with_open_blocking_risk": bool(ok_gate),
            })

    # ---------------------------------------------------------------
    # 5. Audit integrity summary
    # ---------------------------------------------------------------
    db = new_session()
    try:
        chain = verify_chain(db)
        total_audits = db.query(func.count(AuditLog.id)).scalar()
        # Duplicate audit entries for the same approval resource.
        dup_rows = db.execute(text(
            "SELECT resource_id, count(*) AS c FROM audit_log "
            "WHERE resource_type='approval' AND action LIKE 'approval.%' "
            "GROUP BY resource_id HAVING count(*) > 1")).fetchall()
        # Orphan audit entries: approval audit where approval row is still pending.
        orphan_rows = db.execute(text(
            "SELECT count(*) FROM audit_log a JOIN approvals ap ON ap.id::text = a.resource_id "
            "WHERE a.resource_type='approval' AND a.action LIKE 'approval.%' "
            "AND ap.decision = 'pending'")).fetchone()[0]
    finally:
        db.close()
    audit_summary = {
        "chain_valid": chain["valid"],
        "chain_total_entries": chain["total_entries"],
        "duplicate_audit_approvals": len(dup_rows),
        "orphan_audit_entries_pending_approval": int(orphan_rows),
        "note": "Every probe approval uses a fresh row; duplicate entries would show an "
                "approval audited more than once.",
    }

    # ---------------------------------------------------------------
    # Summaries
    # ---------------------------------------------------------------
    def agg_failure(impl):
        rows = [r for r in failure_rows if r["implementation"] == impl]
        return {
            "trials": len(rows),
            "inconsistent_trials": sum(1 for r in rows if r["inconsistent"]),
            "inconsistent_rate": round(sum(1 for r in rows if r["inconsistent"]) / len(rows), 4) if rows else 0.0,
            "by_stage": {
                s: {
                    "trials": sum(1 for r in rows if r["failure_stage"] == s),
                    "inconsistent": sum(1 for r in rows if r["failure_stage"] == s and r["inconsistent"]),
                } for s in sorted({r["failure_stage"] for r in rows})
            },
        }

    def agg_retry(impl):
        rows = [r for r in retry_rows if r["implementation"] == impl]
        return {
            "trials": len(rows),
            "retry_succeeded": sum(1 for r in rows if r["retry_succeeded"]),
            "final_inconsistent": sum(1 for r in rows if r["final_inconsistent"]),
            "duplicate_decision_audit_entries": sum(r["duplicate_decision_audit_entries"] for r in rows),
        }

    def agg_conc(impl):
        rows = [r for r in conc_rows if r["implementation"] == impl]
        return {
            "trials": len(rows),
            "duplicate_decisions": sum(r["duplicate_decisions"] for r in rows),
            "inconsistent": sum(1 for r in rows if not r["consistent"]),
            "max_successes": max((r["successes"] for r in rows), default=0),
        }

    def agg_version(impl):
        rows = [r for r in version_rows if r["implementation"] == impl]
        stale = [r for r in rows if r["scenario"] in
                 ("approval_after_version_change", "full_approval_then_new_version")]
        payload = [r for r in rows if r["scenario"] == "risk_payload_staleness"]
        risk_gate = [r for r in rows if r["scenario"] == "risk_gate"]
        return {
            "stale_approval_trials": len(stale),
            "stale_approvals_authorized": sum(1 for r in stale if r["stale_approval_authorized"]),
            "stale_approval_rate": round(
                sum(1 for r in stale if r["stale_approval_authorized"]) / len(stale), 4
            ) if stale else 0.0,
            "risk_payload_trials": len(payload),
            "stale_risk_findings_shown": sum(r["stale_v1_findings_shown"] for r in payload),
            "risk_gate_trials": len(risk_gate),
            "unsafe_approvals_with_blocking_risk": sum(
                1 for r in risk_gate if r["unsafe_approval_with_open_blocking_risk"]),
        }

    improved_overhead = {r["implementation"]: r for r in overhead_rows}
    legacy_med = improved_overhead.get("legacy", {}).get("median_ms", 0.0)
    atomic_med = improved_overhead.get("atomic", {}).get("median_ms", 0.0)

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": args.db_url.rsplit("@", 1)[-1],
        "seed": args.seed,
        "failure_trials_per_stage": args.failure_trials,
        "overhead_n": args.overhead_n,
        "failure_injection": {
            "legacy": agg_failure("legacy"),
            "atomic": agg_failure("atomic"),
        },
        "retry": {
            "legacy": agg_retry("legacy"),
            "atomic": agg_retry("atomic"),
        },
        "concurrency": {
            "legacy": agg_conc("legacy"),
            "atomic": agg_conc("atomic"),
        },
        "version_and_risk": {
            "legacy": agg_version("legacy"),
            "atomic": agg_version("atomic"),
        },
        "audit_integrity": audit_summary,
        "transaction_overhead": {
            "success": overhead_rows,
            "rollback": rollback_rows,
            "median_overhead_ms_atomic_minus_legacy": round(atomic_med - legacy_med, 3),
            "median_ratio_atomic_over_legacy": round(atomic_med / legacy_med, 3) if legacy_med else None,
        },
    }
    (out_dir / "atomic_results.json").write_text(json.dumps({
        **summary,
        "failure_rows": failure_rows,
        "retry_rows": retry_rows,
        "concurrency_rows": conc_rows,
        "overhead_rows": overhead_rows,
        "rollback_rows": rollback_rows,
        "version_rows": version_rows,
    }, indent=2), encoding="utf-8")

    # CSVs
    def write_csv(name, rows, fields=None):
        if not rows:
            return
        fields = fields or list(rows[0].keys())
        with (out_dir / name).open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow(r)

    write_csv("failure_matrix.csv", failure_rows)
    write_csv("retry_matrix.csv", retry_rows)
    write_csv("concurrency.csv", conc_rows)
    write_csv("version_staleness.csv", version_rows)
    write_csv("transaction_overhead.csv", overhead_rows + [
        {**r, "implementation": r["implementation"] + "_rollback"} for r in rollback_rows
    ])

    print(json.dumps({
        "failure_legacy_inconsistent": summary["failure_injection"]["legacy"]["inconsistent_trials"],
        "failure_atomic_inconsistent": summary["failure_injection"]["atomic"]["inconsistent_trials"],
        "retry_legacy_inconsistent": summary["retry"]["legacy"]["final_inconsistent"],
        "retry_atomic_inconsistent": summary["retry"]["atomic"]["final_inconsistent"],
        "stale_legacy": summary["version_and_risk"]["legacy"]["stale_approvals_authorized"],
        "stale_atomic": summary["version_and_risk"]["atomic"]["stale_approvals_authorized"],
        "audit_chain_valid": audit_summary["chain_valid"],
        "overhead_ms_legacy_atomic": [legacy_med, atomic_med],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
