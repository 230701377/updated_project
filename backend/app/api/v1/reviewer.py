"""Department reviewer workbench APIs.

The four reviewer modules share this role-scoped workbench: assigned-contract
queue, dashboard statistics and the analysis trigger. The detailed packet and
the approve/request-changes/reject decision live in ``app.api.v1.reviews``
because the contract page uses them too.

Security model:

- The department is always derived from the authenticated user. There is no
  role parameter a caller can change, so an admin or a reviewer from another
  department gets 403 instead of another department's queue.
- A step is visible only when it has actually reached that reviewer's stage
  (locked ``not_started`` steps are excluded) and when it is assigned to this
  user or left unassigned for the role.
- Analysis generation is only allowed for a contract currently sitting at the
  caller's stage; the AI still never approves, rejects or submits anything.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.models import AIReviewReport, Approval, Contract, User
from app.schemas.schemas import AIReviewReportOut
from app.services.ai_review.orchestrator import (
    AIReviewGenerationError,
    dispatch_review_update,
    generate_contract_reviews,
)
from app.services.ai_review.report_service import compute_risk_score, serialize_report
from app.services.role_reviews import REVIEW_ROLES, ROLE_LABELS

router = APIRouter(prefix="/reviews", tags=["reviewer-workbench"])

PENDING = "pending"
DECIDED = {"approved", "rejected", "changes_requested"}
HIGH_RISK = {"high", "critical"}
RECENT_DAYS = 7


def reviewer_role(actor: User) -> str:
    """The actor's department, or 403 if they are not a department reviewer.

    Admin is deliberately rejected: administrators monitor through the contract
    and approval pages, not through a department's reviewer module.
    """
    role = getattr(actor, "role", None)
    if role not in REVIEW_ROLES:
        raise HTTPException(
            status_code=403,
            detail="A department reviewer role is required to access a reviewer module",
        )
    return role


def _role_steps(db: Session, actor: User, role: str):
    """Approval steps that reached this role's stage and belong to this user.

    ``not_started`` steps are still locked behind earlier departments and
    ``skipped`` steps were abandoned after a rejection, so neither is part of
    the reviewer's workload.
    """
    return (
        db.query(Approval)
        .options(joinedload(Approval.contract).joinedload(Contract.owner))
        .filter(
            Approval.required_role == role,
            Approval.superseded_at.is_(None),
            Approval.decision.notin_(["not_started", "skipped"]),
            or_(Approval.assignee_id.is_(None), Approval.assignee_id == actor.id),
        )
        .order_by(Approval.created_at.desc())
        .all()
    )


def _report_map(db: Session, contract_ids: List[str], role: str) -> Dict[str, AIReviewReport]:
    if not contract_ids:
        return {}
    rows = (
        db.query(AIReviewReport)
        .options(selectinload(AIReviewReport.findings))
        .filter(
            AIReviewReport.contract_id.in_(contract_ids),
            AIReviewReport.reviewer_role == role,
        )
        .all()
    )
    return {str(row.contract_id): row for row in rows}


def _queue_item(step: Approval, report: Optional[AIReviewReport]) -> Dict[str, Any]:
    contract = step.contract
    findings = list(report.findings) if report else []
    blocking = sum(1 for finding in findings if finding.result == "fail")
    owner = getattr(contract, "owner", None)
    return {
        "contract_id": str(contract.id),
        "contract_title": contract.title,
        "contract_number": contract.contract_number,
        "contract_type": contract.contract_type,
        "contract_status": contract.status,
        "risk_level": contract.risk_level or "low",
        "risk_score": round(float(contract.risk_score or 0), 1),
        "value_amount": contract.value_amount,
        "value_currency": contract.value_currency,
        "counterparty": contract.counterparty,
        "owner_name": getattr(owner, "full_name", None),
        "approval_id": str(step.id),
        "step_name": step.step_name,
        "step_index": step.step_index,
        "submitted_at": step.created_at,
        "due_at": step.due_at,
        "decision": step.decision,
        "decided_at": step.decided_at,
        "analysis_status": report.status if report else "NOT_GENERATED",
        "analysis_generated_at": report.generated_at if report else None,
        "analysis_risk_level": report.risk_level if report else None,
        "analysis_risk_score": compute_risk_score(findings) if report else None,
        "analysis_confidence": report.confidence if report else None,
        "findings_total": len(findings),
        "blocking_findings": blocking,
    }


def _stats(items: List[Dict[str, Any]]) -> Dict[str, int]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS)
    return {
        "total_assigned": len(items),
        "pending": sum(1 for item in items if item["decision"] == PENDING),
        "reviewed": sum(1 for item in items if item["decision"] in DECIDED),
        "high_risk": sum(1 for item in items if item["risk_level"] in HIGH_RISK),
        "recent": sum(
            1
            for item in items
            if item["submitted_at"]
            and _as_aware(item["submitted_at"]) >= cutoff
        ),
    }


def _as_aware(value: Any) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _module_payload(db: Session, actor: User, role: str) -> Dict[str, Any]:
    steps = _role_steps(db, actor, role)
    report_map = _report_map(db, [str(step.contract_id) for step in steps], role)
    items = [
        _queue_item(step, report_map.get(str(step.contract_id))) for step in steps
    ]
    return {
        "role": role,
        "role_label": ROLE_LABELS[role],
        "stats": _stats(items),
        "items": items,
    }


@router.get("/queue")
def reviewer_queue(
    status: str = Query("all", pattern="^(all|pending|reviewed)$"),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Assigned contracts for the caller's department only.

    ``status=pending`` is the "My Assigned Reviews" view, ``reviewed`` is the
    "Review History" view.
    """
    role = reviewer_role(actor)
    payload = _module_payload(db, actor, role)
    items = payload["items"]
    if status == "pending":
        items = [item for item in items if item["decision"] == PENDING]
    elif status == "reviewed":
        items = [item for item in items if item["decision"] in DECIDED]

    items.sort(
        key=lambda item: (
            0 if item["decision"] == PENDING else 1,
            _as_aware(item["due_at"]) if item["due_at"] else datetime.max.replace(tzinfo=timezone.utc),
        )
    )
    payload["items"] = items
    payload["filter"] = status
    return payload


@router.get("/dashboard/stats")
def reviewer_dashboard(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Header statistics plus the five most recently assigned active reviews."""
    role = reviewer_role(actor)
    payload = _module_payload(db, actor, role)
    pending = [item for item in payload["items"] if item["decision"] == PENDING]
    pending.sort(
        key=lambda item: _as_aware(item["submitted_at"])
        if item["submitted_at"]
        else datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    return {
        "role": role,
        "role_label": payload["role_label"],
        "stats": payload["stats"],
        "recent": pending[:5],
    }


@router.post("/{contract_id}/analyze", response_model=AIReviewReportOut)
def analyze_for_reviewer(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Generate/refresh the AI reports for a contract at the caller's stage.

    Reuses the shared orchestrator, so reports are upserted by stable keys and
    existing human review decisions survive unless the contract version changed.
    """
    role = reviewer_role(actor)
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")

    assigned = (
        db.query(Approval)
        .filter(
            Approval.contract_id == contract_id,
            Approval.required_role == role,
            Approval.superseded_at.is_(None),
            Approval.decision.notin_(["not_started", "skipped"]),
            or_(Approval.assignee_id.is_(None), Approval.assignee_id == actor.id),
        )
        .first()
    )
    if not assigned:
        raise HTTPException(
            status_code=403,
            detail="This contract is not assigned to you at your review stage",
        )

    try:
        generate_contract_reviews(db, contract, actor=actor)
    except AIReviewGenerationError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="AI review analysis failed")

    db.commit()
    report = (
        db.query(AIReviewReport)
        .options(selectinload(AIReviewReport.findings))
        .filter(
            AIReviewReport.contract_id == contract_id,
            AIReviewReport.reviewer_role == role,
        )
        .first()
    )
    if not report:
        raise HTTPException(status_code=500, detail="AI review report was not persisted")
    dispatch_review_update(contract_id, role)
    return serialize_report(db, report)
