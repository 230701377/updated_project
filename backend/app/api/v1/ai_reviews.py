"""AI review report APIs.

GET list/one, generate, finding review actions, report comment and
mark-reviewed. All final approve/request-changes/reject actions remain in
/api/v1/approvals/{id}/decide, so AI review state can never become an approval
decision.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_user
from app.core.rbac import can_view_contract, can_view_role_review
from app.db.session import get_db
from app.models.models import AIReviewFinding, AIReviewReport, Contract, User
from app.schemas.schemas import (
    AIReviewCommentIn,
    AIReviewFindingUpdate,
    AIReviewListOut,
    AIReviewMarkReviewedIn,
    AIReviewReportOut,
)
from app.services.ai_review.orchestrator import (
    AIReviewGenerationError,
    dispatch_review_update,
    generate_contract_reviews,
)
from app.services.ai_review.report_service import (
    add_report_comment,
    mark_report_reviewed,
    serialize_report,
    update_finding,
)
from app.services.audit.chain import append as audit_append
from app.services.role_reviews import REVIEW_ROLES

router = APIRouter(prefix="/ai-review", tags=["ai-review"])

ROLE_ORDER = {role: index for index, role in enumerate(REVIEW_ROLES)}


def _load_contract(db: Session, contract_id: str) -> Contract:
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    return contract


def _require_view(actor: User, contract: Contract) -> None:
    if not can_view_contract(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized to view this contract")


def _require_action(actor: User, role: str) -> None:
    if actor.role != "admin" and actor.role != role:
        raise HTTPException(
            status_code=403,
            detail=f"Only the {role} reviewer or an administrator may update this report",
        )


def _require_report_read(actor: User, role: str) -> None:
    if not can_view_role_review(actor, role):
        raise HTTPException(
            status_code=403,
            detail="You may only access your own role's AI review report",
        )


def _visible_reports(db: Session, contract_id: str, actor: User) -> List[AIReviewReport]:
    reports = _reports(db, contract_id)
    if actor.role == "admin":
        return reports
    return [report for report in reports if can_view_role_review(actor, report.reviewer_role)]


def _reports(db: Session, contract_id: str) -> List[AIReviewReport]:
    reports = (
        db.query(AIReviewReport)
        .options(selectinload(AIReviewReport.findings))
        .filter(AIReviewReport.contract_id == contract_id)
        .all()
    )
    reports.sort(key=lambda r: ROLE_ORDER.get(r.reviewer_role, 99))
    return reports


def _report_or_404(db: Session, contract_id: str, role: str) -> AIReviewReport:
    if role not in REVIEW_ROLES:
        raise HTTPException(status_code=400, detail=f"Unknown review role: {role}")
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
        raise HTTPException(status_code=404, detail="AI review report has not been generated")
    return report


def _list_payload(db: Session, contract_id: str, actor: User) -> dict:
    return {
        "contract_id": contract_id,
        "reports": [serialize_report(db, report) for report in _visible_reports(db, contract_id, actor)],
    }


@router.post("/{contract_id}/generate", response_model=AIReviewListOut)
def generate_reviews(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    contract = _load_contract(db, contract_id)
    _require_view(actor, contract)
    allowed = actor.role == "admin" or (
        actor.role == "contract_user" and contract.owner_id == actor.id
    )
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail="Only the contract owner or an administrator may generate AI review reports",
        )

    try:
        generate_contract_reviews(db, contract, actor=actor)
    except AIReviewGenerationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        db.rollback()
        try:
            audit_append(
                db,
                actor=actor,
                action="ai_review.failed",
                resource_type="contract",
                resource_id=str(contract.id),
                payload={"error": str(exc)[:500]},
            )
            db.commit()
        except Exception:
            db.rollback()
        raise HTTPException(status_code=500, detail="AI review generation failed")

    audit_append(
        db,
        actor=actor,
        action="ai_review.generate",
        resource_type="contract",
        resource_id=str(contract.id),
        payload={"roles": REVIEW_ROLES},
        commit=False,
    )
    db.commit()
    dispatch_review_update(str(contract.id))
    return _list_payload(db, contract_id, actor)


@router.get("/{contract_id}", response_model=AIReviewListOut)
def list_reviews(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    contract = _load_contract(db, contract_id)
    _require_view(actor, contract)
    return _list_payload(db, contract_id, actor)


@router.get("/{contract_id}/{role}", response_model=AIReviewReportOut)
def get_review(
    contract_id: str,
    role: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    contract = _load_contract(db, contract_id)
    _require_view(actor, contract)
    _require_report_read(actor, role)
    report = _report_or_404(db, contract_id, role)
    return serialize_report(db, report)


@router.put("/{contract_id}/{role}/findings/{finding_id}", response_model=AIReviewReportOut)
def review_finding(
    contract_id: str,
    role: str,
    finding_id: str,
    payload: AIReviewFindingUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    contract = _load_contract(db, contract_id)
    _require_view(actor, contract)
    _require_action(actor, role)
    report = _report_or_404(db, contract_id, role)

    finding = (
        db.query(AIReviewFinding)
        .filter(
            AIReviewFinding.id == finding_id,
            AIReviewFinding.report_id == report.id,
            AIReviewFinding.contract_id == contract_id,
        )
        .first()
    )
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found")

    try:
        update_finding(
            db,
            report,
            finding,
            payload.human_review_status,
            payload.reviewer_comment,
            payload.corrected_text,
            actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    db.commit()
    dispatch_review_update(contract_id, role)
    return serialize_report(db, report)


@router.post("/{contract_id}/{role}/comments", response_model=AIReviewReportOut)
def add_comment(
    contract_id: str,
    role: str,
    payload: AIReviewCommentIn,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    contract = _load_contract(db, contract_id)
    _require_view(actor, contract)
    _require_action(actor, role)
    report = _report_or_404(db, contract_id, role)
    try:
        add_report_comment(db, report, payload.comment, actor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    dispatch_review_update(contract_id, role)
    return serialize_report(db, report)


@router.post("/{contract_id}/{role}/mark-reviewed", response_model=AIReviewReportOut)
def mark_reviewed(
    contract_id: str,
    role: str,
    payload: Optional[AIReviewMarkReviewedIn] = None,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    contract = _load_contract(db, contract_id)
    _require_view(actor, contract)
    _require_action(actor, role)
    report = _report_or_404(db, contract_id, role)
    mark_report_reviewed(db, report, payload.comment if payload else None, actor)
    db.commit()
    dispatch_review_update(contract_id, role)
    return serialize_report(db, report)
