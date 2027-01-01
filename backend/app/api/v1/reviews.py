"""Role-specific review packets and reviewer decisions.

GET  /reviews/{contract_id}/{role}  -> generated packet + saved review state
POST /reviews/{contract_id}/{role}  -> record the reviewer's decision

The packet is derived from the analysis already persisted for the latest
version. Recording a decision also completes the contract's active approval
step for that role when one exists, so the reviewer does not have to make the
same decision twice. Admin may record on behalf of a role; executives may
read every packet but cannot submit.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from app.db.session import get_db
from app.api.deps import get_current_user
from app.core.rbac import can_view_contract
from app.models.models import (
    Approval,
    Clause,
    Contract,
    ContractRoleReview,
    ContractVersion,
    Obligation,
    RiskFinding,
    User,
)
from app.schemas.schemas import ReviewPacketOut, RoleReviewSubmit
from app.services.audit.chain import append as audit_append
from app.services.role_reviews import (
    REVIEW_ROLES,
    REVIEW_VIEW_ROLES,
    ROLE_LABELS,
    build_packet,
)
from app.services.workflow.engine import WorkflowError, decide

router = APIRouter(prefix="/reviews", tags=["reviews"])

ROLE_LABELS_OUT = ROLE_LABELS


def _load_context(db: Session, contract_id: str) -> Tuple[Contract, Optional[ContractVersion], List[Clause], List[RiskFinding], List[Obligation]]:
    contract = (
        db.query(Contract)
        .options(selectinload(Contract.approvals))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")

    version = (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == contract_id)
        .order_by(ContractVersion.version_number.desc())
        .first()
    )

    clauses: List[Clause] = []
    risks: List[RiskFinding] = []
    if version:
        clauses = (
            db.query(Clause)
            .filter(Clause.version_id == version.id)
            .order_by(Clause.page_number.asc(), Clause.created_at.asc())
            .all()
        )
        risks = (
            db.query(RiskFinding)
            .filter(RiskFinding.version_id == version.id)
            .order_by(RiskFinding.score_total.desc())
            .all()
        )

    obligations = (
        db.query(Obligation)
        .filter(Obligation.contract_id == contract_id)
        .order_by(Obligation.priority.desc())
        .all()
    )
    return contract, version, clauses, risks, obligations


def _review_state(db: Session, contract_id: str, role: str) -> Optional[Dict[str, Any]]:
    row = (
        db.query(ContractRoleReview)
        .filter(ContractRoleReview.contract_id == contract_id, ContractRoleReview.role == role)
        .first()
    )
    if not row:
        return None

    reviewer_name = None
    reviewer_role = None
    if row.reviewer_id:
        reviewer = db.query(User).filter(User.id == row.reviewer_id).first()
        if reviewer:
            reviewer_name = reviewer.full_name
            reviewer_role = reviewer.role

    return {
        "decision": row.decision,
        "comments": row.comments,
        "reviewer_name": reviewer_name,
        "reviewer_role": reviewer_role,
        "updated_at": row.updated_at,
        "checklist": row.checklist or [],
    }


def _approval_step(contract: Contract, role: str) -> Optional[Dict[str, Any]]:
    steps = sorted(getattr(contract, "approvals", []) or [], key=lambda a: a.step_index)
    step = next((a for a in steps if a.required_role == role), None)
    if not step:
        return None
    return {
        "id": str(step.id),
        "step_name": step.step_name,
        "decision": step.decision,
        "due_at": step.due_at,
        "decided_at": step.decided_at,
        "comments": step.comments,
    }


def _build_response(
    db: Session,
    contract: Contract,
    role: str,
    clauses: List[Clause],
    risks: List[RiskFinding],
    obligations: List[Obligation],
    actor: User,
    approval_applied: bool = False,
    approval_note: Optional[str] = None,
) -> Dict[str, Any]:
    analysis_ready = bool(clauses)
    packet = build_packet(contract, role, clauses, risks, obligations, analysis_ready)
    packet["review"] = _review_state(db, str(contract.id), role)
    packet["approval_step"] = _approval_step(contract, role)
    packet["can_submit"] = (
        actor.role == "admin"
        or (actor.role in REVIEW_ROLES and actor.role == role)
    )
    packet["is_own_role"] = actor.role == role
    packet["approval_applied"] = approval_applied
    packet["approval_note"] = approval_note
    return packet


def _require_packet_access(actor: User, contract: Contract) -> None:
    if actor.role not in REVIEW_VIEW_ROLES and actor.role != "admin":
        raise HTTPException(status_code=403, detail="Reviewer access required")
    if not can_view_contract(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized to view this contract")


def _clean_checklist(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        check_id = str(item.get("id") or "").strip()[:80]
        if not check_id:
            continue
        cleaned.append(
            {
                "id": check_id,
                "acknowledged": bool(item.get("acknowledged")),
                "note": str(item.get("note") or "")[:1000],
            }
        )
        if len(cleaned) >= 50:
            break
    return cleaned


@router.get("/{contract_id}/{role}", response_model=ReviewPacketOut)
def get_review_packet(
    contract_id: str,
    role: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    if role not in ROLE_LABELS_OUT:
        raise HTTPException(status_code=400, detail=f"Unknown review role: {role}")

    contract, _version, clauses, risks, obligations = _load_context(db, contract_id)
    _require_packet_access(actor, contract)
    return _build_response(db, contract, role, clauses, risks, obligations, actor)


@router.post("/{contract_id}/{role}", response_model=ReviewPacketOut)
def submit_role_review(
    contract_id: str,
    role: str,
    payload: RoleReviewSubmit,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    if role not in ROLE_LABELS_OUT:
        raise HTTPException(status_code=400, detail=f"Unknown review role: {role}")
    if actor.role != "admin" and actor.role != role:
        raise HTTPException(
            status_code=403,
            detail=f"Only a {ROLE_LABELS_OUT[role]} reviewer or an administrator may record this review",
        )
    if actor.role not in REVIEW_ROLES and actor.role != "admin":
        raise HTTPException(status_code=403, detail="Reviewer access required")

    if payload.decision not in {"approved", "changes_requested", "rejected"}:
        raise HTTPException(
            status_code=400,
            detail="Decision must be approved, changes_requested or rejected",
        )

    comments = (payload.comments or "").strip()
    if payload.decision in {"changes_requested", "rejected"} and not comments:
        raise HTTPException(
            status_code=400,
            detail="A reason or comment is required for a change request or rejection",
        )

    contract, _version, clauses, risks, obligations = _load_context(db, contract_id)
    _require_packet_access(actor, contract)

    # Snapshot the packet summary as it stood when the decision was made.
    snapshot = build_packet(
        contract, role, clauses, risks, obligations, bool(clauses)
    )["summary"]

    checklist = _clean_checklist(payload.checklist)

    row = (
        db.query(ContractRoleReview)
        .filter(
            ContractRoleReview.contract_id == contract_id,
            ContractRoleReview.role == role,
        )
        .first()
    )
    if not row:
        row = ContractRoleReview(contract_id=contract_id, role=role)
        db.add(row)
    row.reviewer_id = actor.id
    row.decision = payload.decision
    row.comments = comments or None
    row.checklist = checklist
    row.summary = snapshot
    row.updated_at = datetime.now(timezone.utc)
    db.flush()

    approval_applied = False
    approval_note: Optional[str] = None
    active_step = next(
        (
            a
            for a in getattr(contract, "approvals", []) or []
            if a.required_role == role and a.decision == "pending"
        ),
        None,
    )

    if active_step is not None:
        from app.services.workflow.risk_gate import (
            check_r10_preconditions, StaleApprovalVersionError, BlockingRiskError,
        )
        try:
            if payload.decision == "approved" and active_step.decision == "pending":
                check_r10_preconditions(db, active_step, payload.decision)
            decide(db, active_step, actor, payload.decision, comments)
            approval_applied = True
        except (WorkflowError, StaleApprovalVersionError, BlockingRiskError) as exc:
            approval_note = str(exc)

    audit_append(
        db,
        actor=actor,
        action="review.record",
        resource_type="contract",
        resource_id=str(contract.id),
        payload={
            "role": role,
            "decision": payload.decision,
            "comments": comments[:500],
            "checklist_acknowledged": sum(1 for item in checklist if item["acknowledged"]),
            "readiness_score": snapshot.get("readiness_score"),
            "approval_applied": approval_applied,
        },
    )
    if approval_applied and active_step is not None:
        audit_append(
            db,
            actor=actor,
            action=f"approval.{payload.decision}",
            resource_type="approval",
            resource_id=str(active_step.id),
            payload={
                "decision": payload.decision,
                "comments": comments,
                "contract_id": str(contract.id),
                "source": "role_review",
            },
        )
    db.commit()

    # Re-load so the response reflects approval-driven status changes.
    contract, _version, clauses, risks, obligations = _load_context(db, contract_id)

    try:
        from app.api.v1.contracts import _enrich_contract_out
        from app.api.v1.websockets import dispatch_global_event

        enriched = _enrich_contract_out(contract).model_dump(mode="json")
        dispatch_global_event(
            {
                "event": "contract_updated",
                "table": "contracts",
                "type": "UPDATE",
                "data": enriched,
                "contract_id": str(contract.id),
            }
        )
        if approval_applied and active_step is not None:
            dispatch_global_event(
                {
                    "event": "approval_updated",
                    "table": "approvals",
                    "type": "UPDATE",
                    "contract_id": str(contract.id),
                    "approval_id": str(active_step.id),
                    "decision": payload.decision,
                    "contract": enriched,
                }
            )
    except Exception:
        # Realtime delivery must never fail the recorded decision.
        pass

    return _build_response(
        db,
        contract,
        role,
        clauses,
        risks,
        obligations,
        actor,
        approval_applied=approval_applied,
        approval_note=approval_note,
    )
