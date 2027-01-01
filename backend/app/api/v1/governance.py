"""Governance API: playbook policy, compliance scan, risk review and feedback.

Everything here is operational functionality, not reporting:

* the playbook is edited here and immediately changes what ``analyze_clauses``
  flags (the detectors read the same table);
* ``/contracts/{id}/compliance`` runs the full document analysis on the current
  clauses and returns missing clauses, cross-clause conflicts and playbook
  breaches alongside the stored findings;
* ``/risks/{id}/review`` records a human confirm/dismiss/correct decision;
* ``/feedback/...`` stores corrections and exports them as training data.

Classification confidence and risk severity are separate fields throughout; no
endpoint derives one from the other.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.models import (
    AnalysisFeedback,
    Clause,
    Contract,
    ContractVersion,
    RiskFinding,
    RiskPlaybookPolicy,
    User,
)
from app.services.ai.clauses import CATEGORIES
from app.services.ai.conflicts import detect_conflicts
from app.services.ai.finding_store import analyze_clauses, persist_findings
from app.services.ai.missing_clauses import detect_missing_clauses, normalize_type
from app.services.ai.playbook import (
    PROHIBITED_TERMS,
    RECOMMENDED,
    REQUIRED,
    ensure_default_policies,
    evaluate_policies,
    list_policies,
    required_requirements,
)
from app.services import company_policy, company_scope, risk_playbook
from app.services.audit.chain import append as audit_append

router = APIRouter(prefix="/governance", tags=["governance"])

REVIEWER_ROLES = {"admin", "legal", "manager", "finance", "compliance_security", "executive"}
POLICY_ROLES = {"admin", "legal"}
VALID_SEVERITIES = {"low", "medium", "high", "critical"}
# Phase 1 adds accepted/escalated. confirmed/corrected stay valid for old callers.
VALID_REVIEW_STATES = {"open", "accepted", "dismissed", "escalated", "confirmed", "corrected"}


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class PolicyIn(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    clause_category: str = Field(min_length=2, max_length=80)
    requirement: str = "required"
    applies_to_types: List[str] = []
    prohibited_patterns: List[str] = []
    severity: str = "medium"
    guidance: Optional[str] = None
    is_active: bool = True


class PolicyPatch(BaseModel):
    name: Optional[str] = None
    clause_category: Optional[str] = None
    requirement: Optional[str] = None
    applies_to_types: Optional[List[str]] = None
    prohibited_patterns: Optional[List[str]] = None
    severity: Optional[str] = None
    guidance: Optional[str] = None
    is_active: Optional[bool] = None


class ClauseCorrection(BaseModel):
    category: str
    comment: Optional[str] = None


class RiskCorrection(BaseModel):
    review_status: str = "confirmed"
    severity: Optional[str] = None
    finding_type: Optional[str] = None
    comment: Optional[str] = None


class RiskOverrideIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _require_role(actor: User, roles: set) -> None:
    if actor.role not in roles:
        raise HTTPException(status_code=403, detail=f"Requires one of roles: {sorted(roles)}")


def _policy_dict(policy: RiskPlaybookPolicy) -> Dict[str, Any]:
    return {
        "id": str(policy.id),
        "name": policy.name,
        "clause_category": policy.clause_category,
        "requirement": policy.requirement,
        "applies_to_types": policy.applies_to_types or [],
        "prohibited_patterns": policy.prohibited_patterns or [],
        "severity": policy.severity,
        "guidance": policy.guidance,
        "is_active": policy.is_active,
        "updated_at": policy.updated_at.isoformat() if policy.updated_at else None,
        # Read-only mitigation content from the versioned playbook file.
        **risk_playbook.playbook_file_fields(policy.name),
    }


def _finding_dict(finding: RiskFinding) -> Dict[str, Any]:
    """Finding response with three separate blocks: model prediction,
    company policy violation, and suggested mitigation."""
    return risk_playbook.finding_blocks(finding)


def _latest_version(db: Session, contract: Contract) -> Optional[ContractVersion]:
    return (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == contract.id)
        .order_by(ContractVersion.version_number.desc())
        .first()
    )


def _contract_or_404(db: Session, contract_id: str, actor: Optional[User] = None) -> Contract:
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor is not None:
        company_scope.ensure_same_company(actor, contract)
    return contract


def _clause_dicts(clauses: List[Clause]) -> List[Dict[str, Any]]:
    return [
        {
            "id": str(c.id),
            "clause_number": c.clause_number,
            "heading": c.heading,
            "body": c.body,
            "category": c.category,
            "confidence": c.confidence,
            "page_number": c.page_number,
        }
        for c in clauses
    ]


# ---------------------------------------------------------------------------
# Playbook
# ---------------------------------------------------------------------------

@router.get("/playbook")
def get_playbook(
    active_only: bool = Query(True),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    ensure_default_policies(db)
    db.commit()
    return {
        "policies": [_policy_dict(p) for p in list_policies(db, active_only=active_only)],
        "requirements_by_type": {
            key: required_requirements(db, key)
            for key in ("nda", "msa", "sow", "vendor", "service", "license", "lease", "employment")
        },
        "requirement_types": [REQUIRED, RECOMMENDED, PROHIBITED_TERMS],
        "playbook_version": risk_playbook.load_playbook().get("version"),
        "wording_disclaimer": risk_playbook.WORDING_DISCLAIMER,
        "company_roles": list(risk_playbook.COMPANY_ROLES),
    }


@router.post("/playbook", status_code=201)
def create_policy(
    payload: PolicyIn,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_role(actor, POLICY_ROLES)
    if payload.requirement not in {REQUIRED, RECOMMENDED, PROHIBITED_TERMS}:
        raise HTTPException(status_code=400, detail="Unknown requirement type")
    if payload.severity not in VALID_SEVERITIES:
        raise HTTPException(status_code=400, detail="Unknown severity")
    if db.query(RiskPlaybookPolicy).filter(RiskPlaybookPolicy.name == payload.name).first():
        raise HTTPException(status_code=409, detail="A policy with that name already exists")
    policy = RiskPlaybookPolicy(**payload.model_dump())
    db.add(policy)
    db.flush()
    audit_append(db, actor=actor, action="playbook.create", resource_type="playbook_policy",
                 resource_id=str(policy.id), payload={"name": policy.name})
    db.commit()
    db.refresh(policy)
    return _policy_dict(policy)


@router.patch("/playbook/{policy_id}")
def update_policy(
    policy_id: str,
    payload: PolicyPatch,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_role(actor, POLICY_ROLES)
    policy = db.query(RiskPlaybookPolicy).filter(RiskPlaybookPolicy.id == policy_id).first()
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found")
    changes = payload.model_dump(exclude_none=True)
    if "requirement" in changes and changes["requirement"] not in {REQUIRED, RECOMMENDED, PROHIBITED_TERMS}:
        raise HTTPException(status_code=400, detail="Unknown requirement type")
    if "severity" in changes and changes["severity"] not in VALID_SEVERITIES:
        raise HTTPException(status_code=400, detail="Unknown severity")
    for key, value in changes.items():
        setattr(policy, key, value)
    audit_append(db, actor=actor, action="playbook.update", resource_type="playbook_policy",
                 resource_id=str(policy.id), payload=changes)
    db.commit()
    db.refresh(policy)
    return _policy_dict(policy)


# ---------------------------------------------------------------------------
# Compliance scan
# ---------------------------------------------------------------------------

@router.get("/contracts/{contract_id}/compliance")
def compliance_report(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Current compliance picture for a contract, recomputed from its clauses."""
    contract = _contract_or_404(db, contract_id, actor)
    company_role, policy_settings = company_scope.contract_policy_context(db, contract)
    version = _latest_version(db, contract)
    if not version:
        return {
            "contract_id": contract_id,
            "contract_type": contract.contract_type,
            "version_id": None,
            "status": "no_version",
            "missing_clauses": [],
            "conflicts": [],
            "playbook_violations": [],
            "findings": [],
            "requirements": required_requirements(db, contract.contract_type),
            "company_role": company_role,
            "viewpoint": company_role or "neutral",
        }

    clauses = db.query(Clause).filter(Clause.version_id == version.id).all()
    clause_dicts = _clause_dicts(clauses)
    ensure_default_policies(db)

    requirements = required_requirements(db, contract.contract_type)
    missing = detect_missing_clauses(clause_dicts, contract.contract_type, requirements or None)
    conflicts = detect_conflicts(clause_dicts)
    violations = [
        hit for hit in evaluate_policies(
            db, contract.contract_type, clause_dicts,
            company_role=company_role, settings=policy_settings,
        )
        if hit.finding_type.startswith("playbook:")
    ]

    stored = (
        db.query(RiskFinding)
        .filter(RiskFinding.version_id == version.id)
        .order_by(RiskFinding.score_total.desc())
        .all()
    )
    open_findings = [f for f in stored if f.review_status == "open"]
    blocking = [f for f in open_findings if f.severity in {"critical", "high"}]

    gate_overrides = _gate_overrides(db, contract.id)

    return {
        "contract_id": contract_id,
        "contract_type": contract.contract_type,
        "normalized_contract_type": normalize_type(contract.contract_type),
        "company_role": company_role,
        "viewpoint": company_role or "neutral",
        "version_id": str(version.id),
        "status": "blocked" if blocking else ("review" if open_findings else "clear"),
        "requirements": requirements,
        "missing_clauses": [
            {
                "category": hit.finding_type.split(":", 1)[1],
                "severity": hit.severity,
                "title": hit.title,
                "description": hit.description,
                "recommendation": hit.recommendation,
            }
            for hit in missing
        ],
        "conflicts": [
            {
                "finding_type": hit.finding_type,
                "severity": hit.severity,
                "title": hit.title,
                "description": hit.description,
                "evidence": hit.evidence,
                "recommendation": hit.recommendation,
                "page": hit.source_page,
            }
            for hit in conflicts
        ],
        "playbook_violations": [
            {
                "finding_type": hit.finding_type,
                "severity": hit.severity,
                "title": hit.title,
                "description": hit.description,
                "recommendation": hit.recommendation,
                "page": hit.source_page,
                "viewpoint": hit.viewpoint_role,
                "policy_key": hit.policy_key,
            }
            for hit in violations
        ],
        "findings": [
            {**_finding_dict(f), "gate_override": gate_overrides.get(str(f.id))}
            for f in stored
        ],
        "counts": {
            "open": len(open_findings),
            "blocking": len(blocking),
            "by_severity": {
                sev: sum(1 for f in open_findings if f.severity == sev)
                for sev in ("critical", "high", "medium", "low")
            },
        },
    }


@router.post("/contracts/{contract_id}/rescan")
def rescan_contract(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Re-run every detector and persist the result for the latest version."""
    if actor.role not in {"admin", "legal", "compliance_security", "manager"}:
        raise HTTPException(
            status_code=403,
            detail="Risk rescan is restricted to admin, legal, compliance and manager roles",
        )
    contract = _contract_or_404(db, contract_id, actor)
    version = _latest_version(db, contract)
    if not version:
        raise HTTPException(status_code=400, detail="Contract has no version to analyse")
    clauses = db.query(Clause).filter(Clause.version_id == version.id).all()
    if not clauses:
        raise HTTPException(status_code=400, detail="Contract has no extracted clauses")

    company_role, policy_settings = company_scope.contract_policy_context(db, contract)
    clause_dicts = _clause_dicts(clauses)
    findings = analyze_clauses(
        db, contract.contract_type, clause_dicts,
        company_role=company_role, settings=policy_settings,
    )
    rows = persist_findings(db, contract, version, findings, clauses)

    from app.services.ai.risk import overall_risk_score
    score, level = overall_risk_score(findings)
    contract.risk_score = score
    contract.risk_level = level

    audit_append(db, actor=actor, action="contract.rescan", resource_type="contract",
                 resource_id=str(contract.id),
                 payload={"findings": len(rows), "company_role": company_role})
    db.commit()
    return {
        "contract_id": contract_id,
        "version_id": str(version.id),
        "findings": len(rows),
        "risk_score": score,
        "risk_level": level,
        "counts": {
            sev: sum(1 for f in rows if f.severity == sev)
            for sev in ("critical", "high", "medium", "low")
        },
    }


# ---------------------------------------------------------------------------
# Human review
# ---------------------------------------------------------------------------

def _gate_overrides(db: Session, contract_id) -> Dict[str, Dict[str, Any]]:
    from app.services.workflow.risk_gate import _table_exists

    if not _table_exists(db, "risk_gate_overrides"):
        return {}
    from app.models.experimental import RiskGateOverride

    rows = (
        db.query(RiskGateOverride)
        .filter(RiskGateOverride.contract_id == contract_id)
        .all()
    )
    return {
        str(row.finding_id): {
            "id": str(row.id),
            "actor_id": str(row.actor_id),
            "reason": row.reason,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    }


@router.post("/risks/{finding_id}/override")
def override_risk_finding(
    finding_id: str,
    payload: RiskOverrideIn,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Admin override for an open critical finding (risk gate R3).

    The override is append-only and names the acting admin, the finding and a
    reason. It is one audit-chain entry in the same transaction as the insert.
    The finding's own review status is not changed.
    """
    from sqlalchemy.exc import IntegrityError
    from app.services.workflow.risk_gate import create_override

    finding = db.query(RiskFinding).filter(RiskFinding.id == finding_id).first()
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found")
    contract = db.query(Contract).filter(Contract.id == finding.contract_id).first()
    if contract is not None:
        company_scope.ensure_same_company(actor, contract)
    if finding.severity != "critical" or finding.review_status != "open":
        raise HTTPException(
            status_code=400,
            detail="Only an open critical finding needs a gate override",
        )
    try:
        row = create_override(db, actor, finding_id, payload.reason)
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This finding already has an override")
    return {
        "id": str(row.id),
        "finding_id": str(row.finding_id),
        "contract_id": str(row.contract_id),
        "actor_id": str(row.actor_id),
        "reason": row.reason,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.post("/risks/{finding_id}/review")
def review_finding(
    finding_id: str,
    payload: RiskCorrection,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_role(actor, REVIEWER_ROLES)
    finding = db.query(RiskFinding).filter(RiskFinding.id == finding_id).first()
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found")
    finding_contract = db.query(Contract).filter(Contract.id == finding.contract_id).first()
    if finding_contract is not None:
        company_scope.ensure_same_company(actor, finding_contract)
    if payload.review_status not in VALID_REVIEW_STATES:
        raise HTTPException(status_code=400, detail=f"review_status must be one of {sorted(VALID_REVIEW_STATES)}")
    if payload.severity and payload.severity not in VALID_SEVERITIES:
        raise HTTPException(status_code=400, detail="Unknown severity")

    corrected = False
    if payload.severity and payload.severity != finding.severity:
        finding.original_severity = finding.original_severity or finding.severity
        finding.severity = payload.severity
        corrected = True
    if payload.finding_type and payload.finding_type != finding.finding_type:
        finding.original_finding_type = finding.original_finding_type or finding.finding_type
        finding.finding_type = payload.finding_type
        corrected = True

    previous_status = finding.review_status
    finding.review_status = "corrected" if corrected else payload.review_status
    finding.reviewer_comment = payload.comment
    finding.reviewed_by = actor.id
    finding.reviewed_at = datetime.now(timezone.utc)

    if corrected:
        db.add(
            AnalysisFeedback(
                contract_id=finding.contract_id,
                version_id=finding.version_id,
                clause_id=finding.clause_id,
                finding_id=finding.id,
                kind="risk_finding",
                model_value=finding.original_finding_type or finding.finding_type,
                model_confidence=finding.confidence,
                corrected_value=finding.finding_type,
                corrected_severity=finding.severity,
                comment=payload.comment,
                created_by=actor.id,
            )
        )

    # The review only updates this finding row. Contract text, contract
    # versions and clause bodies are never written here.
    audit_append(db, actor=actor, action="risk.review", resource_type="risk_finding",
                 resource_id=str(finding.id),
                 payload={
                     "old_status": previous_status,
                     "status": finding.review_status,
                     "severity": finding.severity,
                     "comment": payload.comment,
                 })
    db.commit()
    db.refresh(finding)
    return _finding_dict(finding)


@router.post("/clauses/{clause_id}/correct")
def correct_clause(
    clause_id: str,
    payload: ClauseCorrection,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Replace a clause's category with a human label and record the feedback."""
    _require_role(actor, REVIEWER_ROLES)
    if payload.category not in CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Unknown clause category '{payload.category}'")
    clause = db.query(Clause).filter(Clause.id == clause_id).first()
    if not clause:
        raise HTTPException(status_code=404, detail="Clause not found")

    model_value = clause.category
    model_confidence = clause.confidence
    clause.category = payload.category
    clause.classification_source = "human"
    clause.needs_review = False
    # A human label is certain by definition; the number is provenance, not a
    # risk score.
    clause.confidence = 1.0

    db.add(
        AnalysisFeedback(
            contract_id=clause.contract_id,
            version_id=clause.version_id,
            clause_id=clause.id,
            kind="clause_category",
            model_value=model_value,
            model_confidence=model_confidence,
            corrected_value=payload.category,
            comment=payload.comment,
            created_by=actor.id,
        )
    )
    audit_append(db, actor=actor, action="clause.correct", resource_type="clause",
                 resource_id=str(clause.id),
                 payload={"from": model_value, "to": payload.category})
    db.commit()
    return {
        "id": str(clause.id),
        "category": clause.category,
        "classification_source": clause.classification_source,
        "needs_review": clause.needs_review,
        "previous_category": model_value,
    }


@router.get("/feedback")
def list_feedback(
    kind: Optional[str] = None,
    limit: int = Query(200, le=1000),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_role(actor, POLICY_ROLES)
    query = db.query(AnalysisFeedback)
    if kind:
        query = query.filter(AnalysisFeedback.kind == kind)
    rows = query.order_by(AnalysisFeedback.created_at.desc()).limit(limit).all()
    return [
        {
            "id": str(row.id),
            "contract_id": str(row.contract_id),
            "clause_id": str(row.clause_id) if row.clause_id else None,
            "finding_id": str(row.finding_id) if row.finding_id else None,
            "kind": row.kind,
            "model_value": row.model_value,
            "model_confidence": row.model_confidence,
            "corrected_value": row.corrected_value,
            "corrected_severity": row.corrected_severity,
            "comment": row.comment,
            "used_in_training": row.used_in_training,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


@router.get("/feedback/export", response_class=PlainTextResponse)
def export_feedback(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Export corrections as JSONL training rows.

    Only corrections are exported; each row carries the model's original value
    so a retraining run can measure the correction it is learning from.
    """
    _require_role(actor, POLICY_ROLES)
    rows = (
        db.query(AnalysisFeedback)
        .filter(AnalysisFeedback.used_in_training == False)  # noqa: E712
        .order_by(AnalysisFeedback.created_at.asc())
        .all()
    )
    lines = []
    for row in rows:
        payload = {
            "kind": row.kind,
            "contract_id": str(row.contract_id),
            "clause_id": str(row.clause_id) if row.clause_id else None,
            "finding_id": str(row.finding_id) if row.finding_id else None,
            "model_value": row.model_value,
            "model_confidence": row.model_confidence,
            "corrected_value": row.corrected_value,
            "corrected_severity": row.corrected_severity,
            "comment": row.comment,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        lines.append(json.dumps(payload, ensure_ascii=False))
    return PlainTextResponse("\n".join(lines) + ("\n" if lines else ""), media_type="application/x-ndjson")
