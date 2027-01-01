from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import select, func

from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.models import (
    User, AuditLog, AuditAnchor, Approval, ApprovalDecision, Contract,
    Obligation, RiskFinding,
)
from app.schemas.schemas import (
    AuditOut, AuditVerifyResult, AnalyticsOverview,
    RiskDistribution, ContractByType, BottleneckStep, ApprovalTimelinePoint,
)
from app.services.audit.chain import chain_head, verify_anchor, verify_chain
from app.services.audit.external_anchor import (
    export_bundle,
    is_configured as anchor_key_configured,
)

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=List[AuditOut])
def list_audit(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
    skip: int = 0,
    limit: int = 100,
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    action: Optional[str] = None,
):
    if actor.role not in {"admin", "legal", "compliance_security", "executive"}:
        raise HTTPException(status_code=403, detail="Not authorized")
    q = db.query(AuditLog).order_by(AuditLog.sequence.desc())
    if resource_type:
        q = q.filter(AuditLog.resource_type == resource_type)
    if resource_id:
        q = q.filter(AuditLog.resource_id == resource_id)
    if action:
        q = q.filter(AuditLog.action == action)
    return q.offset(skip).limit(limit).all()


class AnchorRequest(BaseModel):
    note: Optional[str] = None


@router.get("/verify", response_model=AuditVerifyResult)
def verify(db: Session = Depends(get_db),
            actor: User = Depends(get_current_user)):
    if actor.role not in {"admin", "compliance_security", "executive", "legal"}:
        raise HTTPException(status_code=403, detail="Not authorized")
    res = verify_chain(db)
    anchor = verify_anchor(db)
    res.update({
        "anchored": anchor.get("anchored"),
        "anchor_matches": anchor.get("anchor_matches"),
        "anchored_sequence": anchor.get("anchored_sequence"),
        "anchored_at": anchor.get("anchored_at"),
    })
    if anchor.get("anchor_matches") is False:
        res["valid"] = False
        res["message"] = anchor["message"]
    return AuditVerifyResult(**res)


@router.post("/anchor")
def publish_anchor(payload: AnchorRequest = None,
                   db: Session = Depends(get_db),
                   actor: User = Depends(get_current_user)):
    """Publish the current chain head so later rewrites become visible."""
    if actor.role not in {"admin", "compliance_security", "executive"}:
        raise HTTPException(status_code=403, detail="Not authorized")
    head = chain_head(db)
    if head is None:
        return {"anchored": False, "message": "The audit log is empty."}
    row = AuditAnchor(
        sequence=head.sequence,
        entry_hash=head.entry_hash,
        actor_email=actor.email,
        note=payload.note if payload else None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "anchored": True,
        "id": row.id,
        "sequence": row.sequence,
        "entry_hash": row.entry_hash,
        "created_at": row.created_at,
    }


@router.get("/anchors")
def list_anchors(db: Session = Depends(get_db),
                 actor: User = Depends(get_current_user)):
    if actor.role not in {"admin", "compliance_security", "executive", "legal"}:
        raise HTTPException(status_code=403, detail="Not authorized")
    rows = db.query(AuditAnchor).order_by(AuditAnchor.sequence.desc()).limit(50).all()
    return [
        {
            "id": row.id,
            "sequence": row.sequence,
            "entry_hash": row.entry_hash,
            "actor_email": row.actor_email,
            "note": row.note,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.get("/export")
def export_audit_bundle(db: Session = Depends(get_db),
                        actor: User = Depends(get_current_user)):
    """Signed export an external auditor can verify without this application.

    The bundle is signed with the separate anchoring key when one is set. It is
    read-only: nothing is written to the audit tables.
    """
    if actor.role not in {"admin", "compliance_security", "executive", "legal"}:
        raise HTTPException(status_code=403, detail="Not authorized")
    bundle = export_bundle(db, include_entries=True)
    bundle["anchor_key_configured"] = anchor_key_configured()
    return bundle


@router.get("/contract/{contract_id}")
def contract_trail(contract_id: str, db: Session = Depends(get_db),
                    actor: User = Depends(get_current_user)):
    if actor.role not in {"admin", "legal", "compliance_security", "executive", "manager"}:
        raise HTTPException(status_code=403, detail="Not authorized")
    rows = db.query(AuditLog).filter(
        AuditLog.resource_id == contract_id
    ).order_by(AuditLog.sequence.asc()).all()
    return rows
