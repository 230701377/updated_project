"""Reconcile the three screens that report "fully approved" contracts.

Dashboard counts ``contracts.status == 'approved'``. The Approvals screen shows
contracts whose approval rows are all final. Live Tracking used to count
``progress.percent >= 100``, which never happened for an approved contract
because execution and activation milestones stayed in the denominator.

This script reads the live database and prints all three numbers, plus the
percentage the old formula would have produced, so the bug and the fix are
visible side by side.

    .venv/Scripts/python.exe scripts/reconcile_tracking_counts.py
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.session import SessionLocal
from app.models.models import Approval, Contract
from app.services.tracking import build_timeline, tracking_summary

OUT_DIR = Path(__file__).resolve().parents[2] / "results" / "task-1.2-tracking"


def old_percent(milestones, status):
    """The denominator before the fix: every stage except the renewal tail."""
    at_tail = status in {"renewal_pending", "renewed", "expired", "terminated"}
    counted = [m for m in milestones
               if at_tail or m["key"] not in {"renewal_pending", "expired"}]
    completed = sum(1 for m in counted if m["status"] == "completed")
    return int(round(completed / len(counted) * 100)) if counted else 0


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    db = SessionLocal()
    try:
        contracts = (db.query(Contract)
                     .filter(Contract.status.notin_(["archived", "deleted", "renewed", "expired", "terminated"]))
                     .order_by(Contract.updated_at.desc()).all())
        rows = []
        for contract in contracts:
            timeline = build_timeline(db, contract)
            summary = tracking_summary(db, contract)
            approvals = (db.query(Approval)
                         .filter(Approval.contract_id == contract.id)
                         .order_by(Approval.step_index.asc()).all())
            chain_complete = bool(approvals) and all(
                a.decision in {"approved", "skipped"} for a in approvals)
            rows.append({
                "contract_id": str(contract.id),
                "title": contract.title,
                "status": contract.status,
                "approval_status": contract.approval_status,
                "approval_rows": len(approvals),
                "decisions": [a.decision for a in approvals],
                "chain_complete": chain_complete,
                "old_percent": old_percent(timeline["milestones"], contract.status),
                "new_percent": summary["progress"]["percent"],
                "new_is_complete": summary["progress"]["is_complete"],
                "milestones_completed": summary["progress"]["completed"],
                "milestones_total": summary["progress"]["total"],
            })
    finally:
        db.close()

    dashboard_approved = sum(1 for r in rows if r["status"] == "approved")
    approvals_complete = sum(1 for r in rows if r["chain_complete"])
    old_tracking = sum(1 for r in rows if r["old_percent"] >= 100)
    new_tracking = sum(1 for r in rows if r["new_is_complete"])

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": "contracts not closed (archived/deleted/renewed/expired/terminated excluded)",
        "dashboard_approved": dashboard_approved,
        "approvals_chain_complete": approvals_complete,
        "tracking_old_formula_fully_approved": old_tracking,
        "tracking_new_formula_fully_approved": new_tracking,
        "disagreements_new": [
            r for r in rows
            if (r["status"] == "approved") != r["new_is_complete"]
        ],
        "rows": rows,
    }
    (OUT_DIR / "reconciliation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "# Task 1.2 - Live Tracking vs Dashboard vs Approvals",
        "",
        f"Generated: {report['generated_at']}  ",
        "Command: `.venv/Scripts/python.exe scripts/reconcile_tracking_counts.py`  ",
        "Raw output: `results/task-1.2-tracking/reconciliation.json`",
        "",
        "| Screen | Definition | Count |",
        "|--------|------------|-------|",
        f"| Dashboard (`/analytics/overview`) | contracts.status = approved | {dashboard_approved} |",
        f"| Approvals | every approval row approved or skipped | {approvals_complete} |",
        f"| Live Tracking, before the fix | progress.percent >= 100 (old denominator) | {old_tracking} |",
        f"| Live Tracking, after the fix | progress.is_complete (reached stages only) | {new_tracking} |",
        "",
        "## Per-contract evidence",
        "",
        "| Contract | status | decisions | old % | new % | complete |",
        "|----------|--------|-----------|-------|-------|----------|",
    ]
    for r in rows:
        lines.append(
            f"| {r['title'][:45]} | {r['status']} | {'/'.join(d[:4] for d in r['decisions']) or '-'} | "
            f"{r['old_percent']} | {r['new_percent']} | {r['new_is_complete']} |")
    (OUT_DIR / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"dashboard_approved={dashboard_approved} approvals_complete={approvals_complete} "
          f"tracking_old={old_tracking} tracking_new={new_tracking}")
    print(f"wrote {OUT_DIR / 'reconciliation.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
