"""
API Endpoints for AI Clause Redlining.

Suggestions combine existing risk-finding evidence, company policy mitigation
wording and the deterministic redline rules. Applying accepted changes creates
a new contract version, restarts version-bound approvals and queues the normal
re-analysis pipeline. Every suggestion is clearly a draft for legal review.
"""
import io
import re
from typing import List, Dict, Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.models import (
    User, Contract, ContractVersion, Clause, RiskFinding, Approval, ApprovalWorkflow,
    ApprovalDecision,
)
from app.services.ai.redline_service import redline_service, RedlineService
from app.services.storage import get_storage, sha256_bytes
from app.services.audit.chain import append as audit_append

router = APIRouter(prefix="/redlines", tags=["redlines"])

SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
DISCLAIMER = (
    "Draft AI suggestion for legal review only. It is not legal advice and "
    "must be checked by an authorized reviewer before use."
)
MAX_CHANGES = 50


def _contract_for_read(db: Session, contract_id: str, actor: User) -> Contract:
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor.role == "contract_user" and str(contract.owner_id) != str(actor.id):
        raise HTTPException(status_code=403, detail="Not authorized for this contract")
    return contract


def _latest_version(db: Session, contract_id: str) -> Optional[ContractVersion]:
    return (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == contract_id)
        .order_by(ContractVersion.version_number.desc())
        .first()
    )


def _suggestion_for_clause(clause: Clause, findings: List[RiskFinding],
                           rule_map: Dict[str, dict]) -> Optional[dict]:
    usable = [f for f in findings
              if (f.review_status or "open") != "dismissed" and (f.alternative_wording or "").strip()]
    usable.sort(key=lambda f: (SEVERITY_RANK.get(f.severity or "low", 9),
                               -(f.score_total or 0)))
    if usable:
        f = usable[0]
        policy_note = ""
        if f.policy_key:
            policy_note = f" Policy {f.policy_key}"
        return {
            "proposed_text": f.alternative_wording.strip(),
            "rationale": (f.mitigation or f.description or "").strip() or
                         "Use the approved fallback wording for this risk.",
            "source": "risk_finding",
            "risk_type": f.title or f.finding_type,
            "severity": f.severity or "medium",
            "policy_key": f.policy_key,
            "finding_id": str(f.id),
            "confidence": f.confidence,
            "note": f"Based on risk finding and company policy{policy_note}.",
        }
    rule = rule_map.get(str(clause.id))
    if rule:
        return {
            "proposed_text": rule["replacement"],
            "rationale": rule["rationale"],
            "source": "redline_rule",
            "risk_type": rule["risk_type"],
            "severity": "medium",
            "policy_key": None,
            "finding_id": None,
            "confidence": None,
            "note": "Based on the deterministic redline rule set.",
        }
    return None


@router.get("/suggestions/{contract_id}")
def clause_suggestions(contract_id: str, version_id: Optional[str] = None,
                       db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user)):
    """Clause-level redline suggestions for the latest (or given) version."""
    contract = _contract_for_read(db, contract_id, actor)
    version = None
    if version_id:
        version = (
            db.query(ContractVersion)
            .filter(ContractVersion.id == version_id,
                    ContractVersion.contract_id == contract.id)
            .first()
        )
    else:
        version = _latest_version(db, str(contract.id))
    if not version:
        raise HTTPException(status_code=404, detail="Contract has no version to review")
    clauses = (
        db.query(Clause)
        .filter(Clause.version_id == version.id)
        .order_by(Clause.start_offset.asc().nullslast(), Clause.clause_number.asc())
        .all()
    )
    if not clauses:
        raise HTTPException(status_code=400, detail="This version has no extracted clauses yet")

    findings = (
        db.query(RiskFinding)
        .filter(RiskFinding.contract_id == contract.id,
                RiskFinding.version_id == version.id,
                RiskFinding.clause_id.isnot(None))
        .all()
    )
    by_clause: Dict[str, List[RiskFinding]] = {}
    for f in findings:
        by_clause.setdefault(str(f.clause_id), []).append(f)

    clause_dicts = [
        {"id": str(c.id), "heading": c.heading or c.clause_number,
         "body": c.body or "", "page_number": c.page_number}
        for c in clauses
    ]
    rules = redline_service.generate_redlines(clause_dicts)
    rule_map = {str(r["clause_id"]): r for r in rules}

    items = []
    for clause in clauses:
        body = (clause.body or "").strip()
        if not body:
            continue
        suggestion = _suggestion_for_clause(clause, by_clause.get(str(clause.id), []), rule_map)
        if not suggestion:
            continue
        items.append({
            "clause_id": str(clause.id),
            "clause_number": clause.clause_number,
            "heading": clause.heading or clause.clause_number,
            "page_number": clause.page_number or 1,
            "original_text": clause.body,
            "disclaimer": DISCLAIMER,
            **suggestion,
        })
    return {
        "contract_id": str(contract.id),
        "version_id": str(version.id),
        "version_number": version.version_number,
        "disclaimer": DISCLAIMER,
        "total_suggestions": len(items),
        "items": items,
    }


@router.post("/generate/{contract_id}/{version_id}")
def generate_contract_redlines(contract_id: str, version_id: str,
                                db: Session = Depends(get_db),
                                actor: User = Depends(get_current_user)):
    """Deterministic rule-based redlines for one version (legacy endpoint)."""
    contract = _contract_for_read(db, contract_id, actor)
    clauses = db.query(Clause).filter(
        Clause.version_id == version_id, Clause.version_id.in_(
            db.query(ContractVersion.id).filter(ContractVersion.contract_id == contract.id)
        )
    ).all()
    if not clauses:
        raise HTTPException(status_code=404, detail="No clauses found for this version")
    clause_dicts = [
        {"id": str(c.id), "heading": c.heading or c.clause_number,
         "body": c.body, "page_number": c.page_number}
        for c in clauses
    ]
    results = redline_service.generate_redlines(clause_dicts)
    return {
        "contract_id": contract_id,
        "version_id": version_id,
        "disclaimer": DISCLAIMER,
        "total_redlines": len(results),
        "redlines": results,
    }


class ClauseChange(BaseModel):
    clause_id: str
    final_text: str


class ApplyRedlinesRequest(BaseModel):
    changes: List[ClauseChange]
    version_label: Optional[str] = None
    note: Optional[str] = None


@router.post("/apply/{contract_id}", status_code=201)
def apply_clause_changes(contract_id: str, payload: ApplyRedlinesRequest,
                         background_tasks: BackgroundTasks,
                         db: Session = Depends(get_db),
                         actor: User = Depends(get_current_user)):
    """Save accepted clause edits as a new version and queue re-analysis."""
    contract = _contract_for_read(db, contract_id, actor)
    if actor.role != "admin" and (actor.role != "contract_user"
                                  or str(contract.owner_id) != str(actor.id)):
        raise HTTPException(
            status_code=403,
            detail="Only an admin or the contract owner may save a revised version",
        )
    if not payload.changes:
        raise HTTPException(status_code=400, detail="Select at least one clause change")
    if len(payload.changes) > MAX_CHANGES:
        raise HTTPException(status_code=400, detail=f"At most {MAX_CHANGES} clauses per revision")
    version = _latest_version(db, str(contract.id))
    if not version:
        raise HTTPException(status_code=400, detail="Contract has no version to revise")
    if not (version.content_text or "").strip():
        raise HTTPException(status_code=400, detail="Latest version has no editable text")

    clauses = {
        str(c.id): c for c in db.query(Clause).filter(Clause.version_id == version.id).all()
    }
    revised = version.content_text or ""
    applied = []
    # Work from the end of the document backwards so an earlier replacement
    # never shifts the text matched for a later clause.
    ordered_changes = sorted(
        enumerate(payload.changes),
        key=lambda item: (clauses.get(str(item[1].clause_id)).start_offset
                          if clauses.get(str(item[1].clause_id)) is not None
                          and clauses.get(str(item[1].clause_id)).start_offset is not None
                          else -item[0]),
        reverse=True,
    )
    for _, change in ordered_changes:
        clause = clauses.get(str(change.clause_id))
        if clause is None:
            raise HTTPException(
                status_code=400,
                detail=f"Clause {change.clause_id} does not belong to the latest version",
            )
        final_text = (change.final_text or "").strip()
        if not final_text:
            raise HTTPException(status_code=400, detail="Replacement clause text cannot be empty")
        if len(final_text) > 20000:
            raise HTTPException(status_code=400, detail="Replacement clause text is too long")
        original = clause.body or ""
        if final_text == original.strip():
            continue
        if not original:
            raise HTTPException(
                status_code=409,
                detail=f"Clause '{clause.heading or clause.clause_number}' has no stored text to replace.",
            )
        replaced = False
        if original in revised:
            revised = revised.replace(original, final_text, 1)
            replaced = True
        else:
            # Extraction can normalise whitespace/line breaks between the clause
            # record and the stored document text. Match on word boundaries.
            normalized = re.sub(r"\s+", " ", original).strip()
            tokens = normalized.split(" ")
            pattern = r"\s+".join(re.escape(tok) for tok in tokens)
            revised, count = re.subn(pattern, lambda _m: final_text, revised, count=1)
            replaced = count == 1
        if not replaced:
            raise HTTPException(
                status_code=409,
                detail=(f"Clause '{clause.heading or clause.clause_number}' text was not "
                        "found in the version text. Upload a new version file instead."),
            )
        applied.append({"clause_id": str(clause.id), "original": original, "final": final_text})
    if not applied:
        raise HTTPException(status_code=400, detail="No clause text changed")

    from docx import Document
    doc = Document()
    for line in revised.split("\n"):
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    data = buf.getvalue()
    sha = sha256_bytes(data)
    next_n = version.version_number + 1
    base_name = (version.original_filename or "contract").rsplit(".", 1)[0]
    filename = f"{base_name}_redlined_v{next_n}.docx"
    storage_key = f"contracts/{contract.id}/v{next_n}_{sha[:10]}_{filename}"
    get_storage().put(storage_key, data)

    new_version = ContractVersion(
        contract_id=contract.id,
        version_number=next_n,
        version_label=(payload.version_label or "redline").strip() or "redline",
        storage_key=storage_key,
        original_filename=filename,
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        size_bytes=len(data),
        sha256_hash=sha,
        page_count=version.page_count,
        content_text=revised,
        created_by=actor.id,
    )
    db.add(new_version)
    db.flush()

    old_proc = contract.processing_status
    contract.processing_status = "QUEUED"
    contract.processing_step = "Queued for re-analysis of revised clauses"
    contract.processing_progress = 10
    contract.processing_error = None
    from app.services.status_service import record_status_change
    record_status_change(db, str(contract.id), old_proc, "REVISED", str(actor.id),
                         f"Clause revision v{next_n}")

    audit_append(
        db, actor=actor, action="contract.version.redline",
        resource_type="contract_version", resource_id=str(new_version.id),
        payload={
            "contract_id": str(contract.id), "version": next_n,
            "previous_version": version.version_number,
            "clause_ids": [a["clause_id"] for a in applied],
            "sha256": sha,
            "note": (payload.note or "")[:500] or None,
        },
    )

    # Version-bound approvals: close undecided steps on the old version and
    # start a new chain bound to the revised version.
    if contract.status == "pending_approval":
        active = (
            db.query(Approval)
            .filter(Approval.contract_id == contract.id,
                    Approval.superseded_at.is_(None),
                    Approval.decision.in_((ApprovalDecision.PENDING.value,
                                           ApprovalDecision.NOT_STARTED.value)))
            .all()
        )
        if active:
            from datetime import datetime, timezone
            now = datetime.now(timezone.utc)
            for row in active:
                row.decision = ApprovalDecision.SKIPPED.value
                row.decided_at = now
                row.comments = f"Superseded by revised version v{next_n}"
            db.flush()
            from app.services.workflow.engine import start_workflow
            chain_workflow = (
                db.query(ApprovalWorkflow)
                .filter(ApprovalWorkflow.id == active[0].workflow_id)
                .first()
            )
            start_workflow(db, contract, actor, chain_workflow)
            audit_append(
                db, actor=actor, action="approval.restarted_new_version",
                resource_type="contract", resource_id=str(contract.id),
                payload={"new_version": next_n,
                         "previous_version": version.version_number,
                         "superseded_steps": len(active),
                         "reason": "clause_redline"},
            )

    db.commit()
    db.refresh(new_version)
    from app.api.v1.ai import process_contract_background
    background_tasks.add_task(
        process_contract_background,
        str(contract.id),
        str(new_version.id),
        str(contract.company_id) if contract.company_id else None,
    )
    return {
        "contract_id": str(contract.id),
        "version_id": str(new_version.id),
        "version_number": next_n,
        "changes_applied": len(applied),
        "clause_ids": [a["clause_id"] for a in applied],
        "processing_status": "QUEUED",
        "message": (f"Saved {len(applied)} clause change(s) as version v{next_n}. "
                    "Re-analysis and version-bound approvals are being refreshed."),
    }
