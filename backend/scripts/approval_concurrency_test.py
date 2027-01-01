"""Concurrency and separation-of-duties probe on the real database.

Two scenarios, each on freshly created probe contracts:

A. 12 threads decide the SAME active step at the same time. Exactly one must
   succeed; the other 11 must fail with "already decided".
B. 2 threads decide step 0 of two DIFFERENT contracts. Both must succeed,
   because separation of duties is per contract.

Writes ``results/task-1.3-sod/concurrency.json``. Probe rows are deleted at the
end. Run from backend/ with the database reachable:

    .venv/Scripts/python.exe scripts/approval_concurrency_test.py
"""
from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.session import SessionLocal
from app.models.models import Approval, ApprovalWorkflow, Contract, User
from app.services.workflow.engine import decide

OUT_DIR = Path(__file__).resolve().parents[2] / "results" / "task-1.3-sod"
STEP_ROLES = (("Legal Review", "legal"), ("Manager Review", "manager"),
              ("Finance Review", "finance"),
              ("Security & Compliance Review", "compliance_security"))


def _make_contract(tag: str, index: int, steps=STEP_ROLES):
    db = SessionLocal()
    try:
        workflow = ApprovalWorkflow(name=f"conc-flow-{tag}-{index}",
                                    definition={"steps": [{"name": n, "role": r}
                                                          for n, r in steps]})
        db.add(workflow)
        contract = Contract(
            title=f"Concurrency probe {tag}-{index}", contract_number=f"CONC-{tag}-{index}",
            contract_type="service", status="pending_approval",
            lifecycle_status="in_approval", analysis_status="completed",
            approval_status="pending", risk_level="low",
        )
        db.add(contract)
        db.flush()
        for step, (name, role) in enumerate(steps):
            db.add(Approval(
                contract_id=contract.id, workflow_id=workflow.id, step_index=step,
                step_name=name, required_role=role,
                decision="pending" if step == 0 else "not_started",
                due_at=datetime.now(timezone.utc) + timedelta(hours=48),
            ))
        db.commit()
        return str(contract.id), str(workflow.id)
    finally:
        db.close()


def _decide(contract_id: str, approval_id: str, user_email: str, results: list, slot: int):
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == user_email).first()
        approval = db.query(Approval).filter(Approval.id == approval_id).first()
        try:
            decide(db, approval, user, "approved", "concurrency probe")
            db.commit()
            results[slot] = {"outcome": "success", "user": user_email}
        except Exception as exc:  # noqa: BLE001 - the class name is the measurement
            db.rollback()
            results[slot] = {"outcome": "rejected", "user": user_email,
                             "error": type(exc).__name__, "message": str(exc)}
    finally:
        db.close()


def _step0(contract_id: str) -> str:
    db = SessionLocal()
    try:
        row = (db.query(Approval).filter(Approval.contract_id == contract_id,
                                         Approval.step_index == 0).first())
        return str(row.id)
    finally:
        db.close()


def _cleanup(contract_ids, workflow_ids):
    db = SessionLocal()
    try:
        for contract_id in contract_ids:
            # The contract delete cascades to approvals. A direct DELETE of a
            # decided approval row is refused by migration 0017.
            db.query(Contract).filter(Contract.id == contract_id).delete()
        for workflow_id in workflow_ids:
            db.query(ApprovalWorkflow).filter(ApprovalWorkflow.id == workflow_id).delete()
        db.commit()
    finally:
        db.close()


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tag = uuid.uuid4().hex[:8]
    created_contracts: list[str] = []
    created_flows: list[str] = []
    try:
        # Scenario A: 12 threads, one active step.
        contract_a, flow_a = _make_contract(tag, 0)
        created_contracts.append(contract_a)
        created_flows.append(flow_a)
        approval_a = _step0(contract_a)

        results_a: list = [None] * 12
        threads = [threading.Thread(target=_decide,
                                    args=(contract_a, approval_a, "legal@acme.io", results_a, i))
                   for i in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        successes_a = sum(1 for r in results_a if r and r["outcome"] == "success")
        error_types = sorted({r["error"] for r in results_a if r and r["outcome"] == "rejected"})

        # Scenario B: two contracts, two threads, same user, different contracts.
        contract_b1, flow_b1 = _make_contract(tag, 1)
        contract_b2, flow_b2 = _make_contract(tag, 2)
        created_contracts += [contract_b1, contract_b2]
        created_flows += [flow_b1, flow_b2]
        results_b: list = [None] * 2
        threads_b = [
            threading.Thread(target=_decide,
                             args=(contract_b1, _step0(contract_b1), "legal@acme.io", results_b, 0)),
            threading.Thread(target=_decide,
                             args=(contract_b2, _step0(contract_b2), "legal@acme.io", results_b, 1)),
        ]
        for thread in threads_b:
            thread.start()
        for thread in threads_b:
            thread.join()
        successes_b = sum(1 for r in results_b if r and r["outcome"] == "success")

        # Separation of duties: the same admin deciding two steps of one contract.
        # Both steps require the admin role, so the role check cannot be the
        # reason for the refusal - only separation of duties can.
        sod_contract, sod_flow = _make_contract(
            tag, 3, steps=(("Admin Step 1", "admin"), ("Admin Step 2", "admin")))
        created_contracts.append(sod_contract)
        created_flows.append(sod_flow)
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.email == "admin@acme.io").first()
            first = (db.query(Approval).filter(Approval.contract_id == sod_contract,
                                               Approval.step_index == 0).first())
            decide(db, first, admin, "approved", "sod probe step 1")
            db.commit()
            second = (db.query(Approval).filter(Approval.contract_id == sod_contract,
                                                Approval.step_index == 1).first())
            sod_error = None
            try:
                decide(db, second, admin, "approved", "sod probe step 2")
                db.commit()
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                sod_error = {"error": type(exc).__name__, "message": str(exc)}
        finally:
            db.close()

        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "scenario_a": {
                "description": "12 simultaneous decisions on one active step",
                "requests": 12,
                "successes": successes_a,
                "rejection_error_types": error_types,
                "pass": successes_a == 1,
                "results": results_a,
            },
            "scenario_b": {
                "description": "one user, two different contracts, simultaneously",
                "requests": 2,
                "successes": successes_b,
                "pass": successes_b == 2,
                "results": results_b,
            },
            "separation_of_duties": {
                "description": "admin tries a second step of the same contract",
                "refused": sod_error is not None,
                "detail": sod_error,
            },
        }
        (OUT_DIR / "concurrency.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

        lines = [
            "# Task 1.3 - concurrency and separation of duties",
            "",
            f"Generated: {report['generated_at']}  ",
            "Command: `.venv/Scripts/python.exe scripts/approval_concurrency_test.py`  ",
            "Raw output: `results/task-1.3-sod/concurrency.json`",
            "",
            "| Scenario | Requests | Successes | Expected | Result |",
            "|----------|----------|-----------|----------|--------|",
            f"| A - one active step | 12 | {successes_a} | 1 | {'PASS' if successes_a == 1 else 'FAIL'} |",
            f"| B - two contracts | 2 | {successes_b} | 2 | {'PASS' if successes_b == 2 else 'FAIL'} |",
            "",
            f"Rejections in A: {', '.join(error_types) or 'none'}",
            "",
            "Separation of duties: "
            + (f"refused with `{sod_error['error']}`" if sod_error else "NOT refused (FAIL)"),
            "",
            "Probe contracts and workflows are deleted after the run.",
        ]
        (OUT_DIR / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

        print(f"A: {successes_a}/12 succeeded (expected 1)  rejections={error_types}")
        print(f"B: {successes_b}/2 succeeded (expected 2)")
        print(f"SoD: {sod_error}")
        return 0 if successes_a == 1 and successes_b == 2 and sod_error else 1
    finally:
        _cleanup(created_contracts, created_flows)


if __name__ == "__main__":
    raise SystemExit(main())
