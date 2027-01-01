"""Generate the four role-specific AI review reports for a contract.

Reuses the shared clause/risk/obligation analysis and the deterministic role
packets. Reports and findings are upserted by stable keys so retries never
duplicate a report and do not wipe human review decisions unless the contract
version itself changed.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import (
    AIReviewFinding,
    AIReviewReport,
    Clause,
    Contract,
    ContractVersion,
    Notification,
    Obligation,
    RiskFinding,
    User,
)
from app.services.ai.llm import sanitize
from app.services.audit.chain import append as audit_append
from app.services.role_reviews import REVIEW_ROLES, build_packet

from .compliance_review import build_draft as compliance_draft
from .finance_review import build_draft as finance_draft
from .legal_review import build_draft as legal_draft
from .manager_review import build_draft as manager_draft

BUILDERS = {
    "legal": legal_draft,
    "manager": manager_draft,
    "finance": finance_draft,
    "compliance_security": compliance_draft,
}
MODEL_NAME = "clause-risk-hybrid-v1"


class AIReviewGenerationError(Exception):
    """Raised when a contract has no document version to review."""


def _latest_version(db: Session, contract_id: str) -> Optional[ContractVersion]:
    return (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == contract_id)
        .order_by(ContractVersion.version_number.desc())
        .first()
    )


def _maybe_llm_summary(role: str, draft: Dict[str, Any]) -> Optional[str]:
    """Optional 2-sentence summary using the already configured provider.

    Only structured findings are sent -- never raw contract text -- so the
    model cannot add facts beyond the evidence already extracted. Any failure
    falls back to the deterministic summary.
    """
    provider = (settings.LLM_PROVIDER or "").lower()
    use_azure = provider == "azure" or bool(
        settings.AZURE_OPENAI_KEY and settings.AZURE_OPENAI_ENDPOINT
    )
    use_openai = provider == "openai" and bool(settings.LLM_API_KEY)
    if not (use_azure or use_openai):
        return None

    payload = {
        "role": role,
        "assessment": draft["overall_assessment"],
        "findings": [
            {
                "check": f["clause_name"],
                "result": f["result"],
                "severity": f["severity"],
                "evidence": (f.get("evidence_text") or "")[:500],
                "recommendation": f.get("recommendation"),
            }
            for f in draft["findings"][:12]
        ],
    }
    messages = [
        {
            "role": "system",
            "content": (
                "You summarise structured contract review findings. Use ONLY the JSON "
                "provided. Do not add clauses, values, dates, laws or obligations. Never "
                "state that a contract is legally safe or compliant. Return two concise "
                "sentences suitable for a human reviewer."
            ),
        },
        {"role": "user", "content": json.dumps(payload, default=str)},
    ]

    try:
        if use_azure:
            from app.services.ai.llm import _azure_openai_chat

            text = _azure_openai_chat(messages, temperature=0.0)
        else:
            from app.services.ai.llm import _openai_chat

            text = _openai_chat(messages, settings.LLM_MODEL, temperature=0.0)
        clean = sanitize(text.strip(), max_len=1200)
        return clean or None
    except Exception:
        return None


def _upsert_report(
    db: Session,
    contract: Contract,
    version: ContractVersion,
    role: str,
    draft: Dict[str, Any],
) -> tuple[AIReviewReport, bool, bool]:
    report = (
        db.query(AIReviewReport)
        .filter(
            AIReviewReport.contract_id == contract.id,
            AIReviewReport.reviewer_role == role,
        )
        .first()
    )
    created = report is None
    version_changed = bool(report and str(report.version_id or "") != str(version.id))

    if report is None:
        report = AIReviewReport(
            contract_id=contract.id,
            reviewer_role=role,
            status="PENDING_REVIEW",
        )
        db.add(report)

    report.version_id = version.id
    report.overall_assessment = draft["overall_assessment"]
    report.risk_level = draft["risk_level"]
    report.summary = draft["summary"]
    report.confidence = draft["confidence"]
    report.model = MODEL_NAME
    report.generated_at = datetime.now(timezone.utc)

    if created or version_changed:
        report.status = "PENDING_REVIEW"
        report.reviewed_by = None
        report.reviewed_at = None
        report.reviewer_comment = None

    db.flush()
    return report, created, version_changed


def _upsert_findings(
    db: Session,
    report: AIReviewReport,
    contract: Contract,
    draft: Dict[str, Any],
    version_changed: bool,
) -> None:
    existing = {
        row.finding_key: row
        for row in db.query(AIReviewFinding)
        .filter(AIReviewFinding.report_id == report.id)
        .all()
    }

    if version_changed:
        for row in existing.values():
            row.human_review_status = "PENDING_REVIEW"
            row.reviewer_comment = None
            row.corrected_text = None
            row.reviewed_by = None
            row.reviewed_at = None

    new_keys = set()
    for item in draft["findings"]:
        key = item["finding_key"]
        new_keys.add(key)
        row = existing.get(key)
        if row is None:
            row = AIReviewFinding(
                report_id=report.id,
                contract_id=contract.id,
                finding_key=key,
                human_review_status="PENDING_REVIEW",
            )
            db.add(row)

        row.finding_type = item["finding_type"]
        row.clause_name = (item.get("clause_name") or "")[:500] or None
        row.severity = item["severity"]
        row.result = item["result"]
        row.description = item["description"]
        row.evidence_text = item.get("evidence_text")
        row.page_number = item.get("page_number")
        row.confidence = float(item.get("confidence") or 0.0)
        row.recommendation = item.get("recommendation")
        row.source_clause_id = item.get("source_clause_id")

    # Remove stale pending findings. Reviewed findings are retained so a human
    # decision is never silently discarded by a regeneration.
    for key, row in existing.items():
        if key not in new_keys and row.human_review_status == "PENDING_REVIEW":
            db.delete(row)

    db.flush()


def generate_contract_reviews(
    db: Session,
    contract: Contract,
    actor: Optional[User] = None,
    version: Optional[ContractVersion] = None,
) -> List[AIReviewReport]:
    """Generate (or refresh) the four reports for the latest version.

    The caller owns the transaction and must commit. No Approval row is read or
    written here, so this function cannot approve or reject a contract.
    """
    version = version or _latest_version(db, str(contract.id))
    if not version:
        raise AIReviewGenerationError(
            "This contract has no document version. Upload and analyze a document first."
        )

    audit_append(
        db,
        actor=actor,
        action="ai_review.started",
        resource_type="contract",
        resource_id=str(contract.id),
        payload={"contract_id": str(contract.id), "version_id": str(version.id)},
        commit=False,
    )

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
        .filter(Obligation.contract_id == contract.id)
        .order_by(Obligation.priority.desc())
        .all()
    )
    analysis_ready = bool(clauses)

    reports: List[AIReviewReport] = []
    created_any = False
    for role in REVIEW_ROLES:
        packet = build_packet(
            contract, role, clauses, risks, obligations, analysis_ready
        )
        draft = BUILDERS[role](contract, packet, version.change_summary)

        llm_summary = _maybe_llm_summary(role, draft)
        if llm_summary:
            draft["summary"] = llm_summary

        report, created, version_changed = _upsert_report(
            db, contract, version, role, draft
        )
        _upsert_findings(db, report, contract, draft, version_changed)
        created_any = created_any or created

        audit_append(
            db,
            actor=actor,
            action="ai_review.report.generated",
            resource_type="ai_review_report",
            resource_id=str(report.id),
            payload={
                "contract_id": str(contract.id),
                "role": role,
                "version_id": str(version.id),
                "risk_level": report.risk_level,
                "findings": len(draft["findings"]),
                "regenerated": not created,
                "version_changed": version_changed,
            },
            commit=False,
        )
        reports.append(report)

    if created_any and getattr(contract, "owner_id", None):
        db.add(
            Notification(
                user_id=contract.owner_id,
                title="AI review reports ready",
                body=(
                    f"Legal, Manager, Finance and Compliance AI review reports are "
                    f"ready for '{contract.title}'."
                ),
                level="info",
                link=f"/contracts/{contract.id}",
            )
        )

    audit_append(
        db,
        actor=actor,
        action="ai_review.completed",
        resource_type="contract",
        resource_id=str(contract.id),
        payload={
            "contract_id": str(contract.id),
            "version_id": str(version.id),
            "roles": [report.reviewer_role for report in reports],
        },
        commit=False,
    )

    db.flush()
    return reports


def dispatch_review_update(contract_id: str, role: Optional[str] = None) -> None:
    """Broadcast a refresh event after the caller has committed."""
    try:
        from app.api.v1.websockets import dispatch_global_event

        dispatch_global_event(
            {
                "event": "ai_review_updated",
                "table": "ai_review_reports",
                "type": "UPDATE",
                "contract_id": str(contract_id),
                "role": role,
            }
        )
    except Exception:
        # Realtime delivery must never fail report generation or review.
        pass
