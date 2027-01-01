"""Serialization and human-review actions for AI review reports.

Important boundary: these actions change AI report/finding review state only.
They never touch Approval rows or contract status; final approval stays in the
existing approvals API.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.models import AIReviewFinding, AIReviewReport, Notification, User
from app.services.audit.chain import append as audit_append
from app.services.role_reviews import ROLE_LABELS

RESULT_ORDER = {"fail": 0, "warning": 1, "not_evaluated": 2, "pass": 3}
VALID_FINDING_STATUSES = {"ACCEPTED", "CORRECTED", "ESCALATED", "REVIEWED"}

ACTION_NAMES = {
    "ACCEPTED": "ai_review.finding.accepted",
    "CORRECTED": "ai_review.finding.corrected",
    "ESCALATED": "ai_review.finding.escalated",
    "REVIEWED": "ai_review.finding.reviewed",
}


RESULT_WEIGHT = {"fail": 1.0, "warning": 0.6, "not_evaluated": 0.35, "pass": 0.05}
SEVERITY_FACTOR = {"critical": 1.0, "high": 0.9, "medium": 0.7, "low": 0.5}


def compute_risk_score(findings: Sequence[Any]) -> float:
    """Department risk score (0-100, higher is riskier) from persisted findings.

    Deterministic and evidence-linked: it only summarises findings that were
    actually stored, so the score cannot imply issues that were not reported.
    """
    if not findings:
        return 0.0
    total = 0.0
    for finding in findings:
        result = getattr(finding, "result", "warning")
        severity = str(getattr(finding, "severity", "medium") or "medium").lower()
        total += RESULT_WEIGHT.get(result, 0.6) * SEVERITY_FACTOR.get(severity, 0.7)
    return round(100.0 * total / len(findings), 1)


def _user_name(db: Session, user_id: Any) -> Optional[str]:
    if not user_id:
        return None
    user = db.query(User).filter(User.id == user_id).first()
    return user.full_name if user else None


def serialize_finding(db: Session, finding: AIReviewFinding) -> Dict[str, Any]:
    return {
        "id": str(finding.id),
        "report_id": str(finding.report_id),
        "contract_id": str(finding.contract_id),
        "finding_key": finding.finding_key,
        "finding_type": finding.finding_type,
        "clause_name": finding.clause_name,
        "severity": finding.severity,
        "result": finding.result,
        "description": finding.description,
        "evidence_text": finding.evidence_text,
        "page_number": finding.page_number,
        "confidence": finding.confidence,
        "recommendation": finding.recommendation,
        "human_review_status": finding.human_review_status,
        "reviewer_comment": finding.reviewer_comment,
        "corrected_text": finding.corrected_text,
        "reviewed_by_name": _user_name(db, finding.reviewed_by),
        "reviewed_at": finding.reviewed_at,
    }


def serialize_report(db: Session, report: AIReviewReport) -> Dict[str, Any]:
    findings = sorted(
        report.findings,
        key=lambda f: (RESULT_ORDER.get(f.result, 4), -float(f.confidence or 0)),
    )
    stats = {"pass": 0, "warning": 0, "fail": 0, "not_evaluated": 0}
    for finding in findings:
        if finding.result in stats:
            stats[finding.result] += 1

    contract = getattr(report, "contract", None)
    return {
        "id": str(report.id),
        "contract_id": str(report.contract_id),
        "contract_title": getattr(contract, "title", None),
        "contract_number": getattr(contract, "contract_number", None),
        "version_id": str(report.version_id) if report.version_id else None,
        "reviewer_role": report.reviewer_role,
        "role_label": ROLE_LABELS.get(report.reviewer_role, report.reviewer_role),
        "overall_assessment": report.overall_assessment,
        "risk_level": report.risk_level,
        "summary": report.summary,
        "status": report.status,
        "confidence": report.confidence,
        "risk_score": compute_risk_score(findings),
        "model": report.model,
        "generated_at": report.generated_at,
        "updated_at": report.updated_at,
        "reviewed_by_name": _user_name(db, report.reviewed_by),
        "reviewed_at": report.reviewed_at,
        "reviewer_comment": report.reviewer_comment,
        "stats": stats,
        "findings": [serialize_finding(db, finding) for finding in findings],
    }


def update_finding(
    db: Session,
    report: AIReviewReport,
    finding: AIReviewFinding,
    status: str,
    reviewer_comment: Optional[str],
    corrected_text: Optional[str],
    actor: User,
) -> AIReviewFinding:
    status = (status or "").upper()
    if status not in VALID_FINDING_STATUSES:
        raise ValueError(
            "Status must be one of ACCEPTED, CORRECTED, ESCALATED or REVIEWED"
        )

    comment = (reviewer_comment or "").strip()
    correction = (corrected_text or "").strip()
    if status in {"CORRECTED", "ESCALATED"} and not (comment or correction):
        raise ValueError(
            f"A comment or corrected text is required to mark a finding {status.lower()}"
        )

    finding.human_review_status = status
    if comment:
        finding.reviewer_comment = comment[:4000]
    if correction:
        finding.corrected_text = correction[:8000]
    finding.reviewed_by = actor.id
    finding.reviewed_at = datetime.now(timezone.utc)

    if status == "CORRECTED":
        report.status = "CORRECTED"
        report.reviewed_by = actor.id
        report.reviewed_at = finding.reviewed_at
    elif status == "ESCALATED":
        report.status = "ESCALATED"
        report.reviewed_by = actor.id
        report.reviewed_at = finding.reviewed_at
        contract = getattr(report, "contract", None)
        if contract is not None and contract.owner_id:
            db.add(
                Notification(
                    user_id=contract.owner_id,
                    title=f"AI review escalated: {contract.title}",
                    body=(
                        f"{ROLE_LABELS.get(report.reviewer_role, report.reviewer_role)} "
                        f"escalated a finding: {finding.clause_name or finding.finding_type}."
                    ),
                    level="warning",
                    link=f"/contracts/{contract.id}",
                )
            )

    audit_append(
        db,
        actor=actor,
        action=ACTION_NAMES[status],
        resource_type="ai_review_finding",
        resource_id=str(finding.id),
        payload={
            "contract_id": str(report.contract_id),
            "role": report.reviewer_role,
            "finding_key": finding.finding_key,
            "status": status,
            "comment": comment[:500],
            "has_correction": bool(correction),
        },
        commit=False,
    )
    db.flush()
    return finding


def add_report_comment(
    db: Session, report: AIReviewReport, comment: str, actor: User
) -> AIReviewReport:
    text = (comment or "").strip()
    if not text:
        raise ValueError("A comment is required")
    report.reviewer_comment = text[:4000]
    report.reviewed_by = actor.id
    report.reviewed_at = datetime.now(timezone.utc)
    audit_append(
        db,
        actor=actor,
        action="ai_review.comment",
        resource_type="ai_review_report",
        resource_id=str(report.id),
        payload={
            "contract_id": str(report.contract_id),
            "role": report.reviewer_role,
            "comment": text[:500],
        },
        commit=False,
    )
    db.flush()
    return report


def mark_report_reviewed(
    db: Session, report: AIReviewReport, comment: Optional[str], actor: User
) -> AIReviewReport:
    report.status = "REVIEWED"
    report.reviewed_by = actor.id
    report.reviewed_at = datetime.now(timezone.utc)
    if comment and comment.strip():
        report.reviewer_comment = comment.strip()[:4000]
    audit_append(
        db,
        actor=actor,
        action="ai_review.mark_reviewed",
        resource_type="ai_review_report",
        resource_id=str(report.id),
        payload={
            "contract_id": str(report.contract_id),
            "role": report.reviewer_role,
            "comment": (comment or "")[:500],
        },
        commit=False,
    )
    db.flush()
    return report
