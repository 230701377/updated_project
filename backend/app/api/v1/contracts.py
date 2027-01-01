import io
import re
import secrets
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status, Query, BackgroundTasks, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import select, or_, and_, func

from app.db.session import get_db
from app.api.deps import get_current_user, require_role, client_ip
from app.core.rbac import can_view_contract, has_capability, can_own_contracts
from app.models.models import (
    User, Contract, ContractVersion, Clause, ContractMetadata, RiskFinding,
    ContractStatus, ApprovalWorkflow, Approval, ApprovalDecision, RiskLevel,
    Organization, Contact,
)
from app.schemas.schemas import (
    ContractCreate, ContractUpdate, ContractOut, VersionOut, ClauseOut,
    RiskOut, AnalysisOut, VersionDiffOut, ProcessingStatusOut, ApprovalStepSummary
)
from app.services.storage import get_storage, sha256_bytes, sha256_stream
from app.services.parser import parse_document, validate_upload, supported_upload_types
from app.services.ai.clauses import extract_clauses, classify_clauses_batch
from app.services.ai.embeddings import encode, fit_corpus
from app.services.ai.risk import detect_risks, overall_risk_score
from app.services.ai.llm import summarize_heuristic, extract_metadata_heuristic
from app.services.ai.compare import compare_versions
from app.services.ai.contract_classification_service import (
    apply_classification_to_contract,
    contract_classification_service,
)
from app.services.obligations import extract_obligations_from_clauses, compute_renewal_alerts
from app.services.audit.chain import append as audit_append
from app.services import company_policy, company_scope, filename_clues
from app.services.user_lookup import create_pending_assignment, resolve_contract_assignee
from app.services.tracking import record_event, notify as tracking_notify
from app.services.workflow.engine import start_workflow, select_workflow_for
from app.api.v1.websockets import dispatch_global_event

router = APIRouter(prefix="/contracts", tags=["contracts"])


def _gen_contract_number() -> str:
    return f"CT-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"


class FilenameClueRequest(BaseModel):
    """Read-only filename clue request (Phase 5). No file bytes are stored."""

    filename: str = Field(min_length=1, max_length=500)
    size_bytes: Optional[int] = Field(default=None, ge=0)
    selected_contract_type: Optional[str] = Field(default=None, max_length=60)
    selected_company: Optional[str] = Field(default=None, max_length=300)
    text_preview: Optional[str] = Field(default=None, max_length=20000)


@router.post("/filename-clue")
def filename_clue(
    payload: FilenameClueRequest,
    actor: User = Depends(get_current_user),
):
    """Compare filename hints with the user's choices. Never changes a choice."""
    if not has_capability(actor, "contract:create"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only Admin and Contract User can use the filename clue helper.",
        )
    try:
        validate_upload(
            payload.filename,
            payload.size_bytes if payload.size_bytes is not None else 1,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return filename_clues.compare_filename_clue(
        payload.filename,
        selected_contract_type=payload.selected_contract_type,
        selected_company=payload.selected_company,
        text_preview=payload.text_preview,
    )


def _enrich_contract_out(c: Contract) -> ContractOut:
    steps: List[ApprovalStepSummary] = []
    current_step = None
    if getattr(c, "approvals", None):
        sorted_apps = sorted(c.approvals, key=lambda a: a.step_index)
        for a in sorted_apps:
            steps.append(ApprovalStepSummary(
                id=str(a.id),
                step_index=a.step_index,
                step_name=a.step_name,
                required_role=a.required_role,
                decision=a.decision,
                sla_hours=a.sla_hours or 48,
                due_at=a.due_at,
                decided_at=a.decided_at,
            ))
            if a.decision == "pending" and not current_step:
                current_step = a.step_name

    if not current_step:
        if c.status == "approved":
            current_step = "Approved"
        elif c.status == "active":
            current_step = "Active"
        elif c.status == "rejected":
            current_step = "Rejected"
        elif c.status == "changes_requested":
            current_step = "Changes Requested"
        elif c.status == "draft":
            current_step = "Draft"
        elif c.status == "analysis_complete":
            current_step = "Ready for Review"
        elif c.status == "in_review":
            current_step = "In Review"
        elif c.status == "pending_approval":
            current_step = "Pending Approval"
        else:
            current_step = (c.status or "").replace("_", " ").title()

    c_out = ContractOut.model_validate(c)
    c_out.approval_steps = steps
    c_out.current_approval_step = current_step

    # Resolved owner identity so the UI can show who a contract belongs to
    # without a second lookup. The relationship is eager-loaded.
    owner = getattr(c, "owner", None)
    if owner is not None:
        c_out.owner_name = owner.full_name
        c_out.owner_email = owner.email
        c_out.owner_role = owner.role

    # CRM-lite link display names (Phase 4).
    org = getattr(c, "organization", None)
    if org is not None:
        c_out.organization_name = org.name
    contact = getattr(c, "primary_contact", None)
    if contact is not None:
        c_out.primary_contact_name = contact.name

    return c_out


def _user_can_view(user: User, contract: Contract) -> bool:
    # Delegates to the shared RBAC rule so contracts, AI, and analytics all
    # agree on who can read what.
    return can_view_contract(user, contract)


def _resolve_owner(db: Session, actor: User, requested_owner_id: Optional[str]) -> str:
    """Decide which user owns a contract being created or uploaded.

    Normally that is whoever is performing the action. An Admin may instead
    name another owner, which is how a contract gets provisioned on behalf of a
    Contract User so that user can later see, version and submit it.

    Only ADMIN and CONTRACT_USER may own a contract: reviewer roles read the
    whole book but hold no contracts of their own.
    """
    if not requested_owner_id or requested_owner_id == actor.id:
        return actor.id

    if actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an administrator may assign a contract to another user.",
        )

    owner = db.query(User).filter(User.id == requested_owner_id).first()
    if not owner:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The selected owner does not exist.",
        )
    if not owner.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{owner.email} is inactive and cannot own contracts.",
        )
    if not can_own_contracts(owner.role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Role '{owner.role}' cannot own contracts. "
                "Assign an Admin or a Contract User."
            ),
        )
    return owner.id


def _resolve_org_contact(
    db: Session, actor: User,
    organization_id: Optional[str], primary_contact_id: Optional[str],
):
    """Validate optional CRM-lite links for a contract (Phase 4).

    Both rows must belong to the actor's company (service-layer scope).
    A contact must belong to the organization. A contact given without an
    organization sets the organization to that contact's organization.
    """
    org_id = (str(organization_id).strip() if organization_id is not None else "") or None
    contact_id = (str(primary_contact_id).strip() if primary_contact_id is not None else "") or None
    org = None
    contact = None
    if org_id:
        org = db.query(Organization).filter(Organization.id == org_id).first()
        if org is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        company_scope.ensure_same_company(actor, org)
    if contact_id:
        contact = db.query(Contact).filter(Contact.id == contact_id).first()
        if contact is None:
            raise HTTPException(status_code=404, detail="Contact not found")
        contact_org = db.query(Organization).filter(Organization.id == contact.organization_id).first()
        if contact_org is None:
            raise HTTPException(status_code=400, detail="Contact has no organization")
        company_scope.ensure_same_company(actor, contact_org)
        if org is not None and str(contact.organization_id) != str(org.id):
            raise HTTPException(
                status_code=400,
                detail="Contact does not belong to the selected organization",
            )
        if org is None:
            org = contact_org
    return org, contact


@router.post("", response_model=ContractOut, status_code=status.HTTP_201_CREATED)
def create_contract(payload: ContractCreate, db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    if not has_capability(actor, "contract:create"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only Admin and Contract User can create contracts."
        )

    if payload.company_role is not None and not company_policy.validate_company_role(payload.company_role):
        raise HTTPException(
            status_code=400,
            detail=f"company_role must be one of {list(company_policy.COMPANY_ROLES)}",
        )
    actor_company = company_scope.get_actor_company(db, actor)
    contract_company_role = payload.company_role or actor_company.default_role
    linked_org, linked_contact = _resolve_org_contact(
        db, actor, payload.organization_id, payload.primary_contact_id
    )

    # The Contract User Name is an Admin-only annotation; reject anyone else
    # trying to set it rather than silently dropping it.
    contract_user_name = (payload.contract_user_name or "").strip() or None
    if contract_user_name and actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an administrator may set the Contract User Name.",
        )

    # Resolve the Admin-entered Contract User Email to the actual registered
    # account. Ownership becomes the resolved user id, never the name/email.
    clean_contract_user_email = (payload.contract_user_email or "").strip().lower() or None
    assigned_user = None
    pending_owner = False
    if clean_contract_user_email:
        if actor.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only an administrator may assign a contract to another user.",
            )
        assigned_user = resolve_contract_assignee(db, clean_contract_user_email)
        if assigned_user:
            contract_user_name = contract_user_name or assigned_user.full_name
        else:
            # The email has no registered account yet. Queue the assignment
            # instead of silently making the uploader the owner; the contract
            # stays unassigned until that person registers or signs in.
            pending_owner = True
    if assigned_user:
        owner_id_value = assigned_user.id
    elif pending_owner:
        owner_id_value = None
    else:
        owner_id_value = _resolve_owner(db, actor, payload.owner_id)

    # Check for Duplicate Contract Title or Counterparty in Repository
    from app.services.duplicate_service import duplicate_service
    dup_res = duplicate_service.detect_duplicates_in_db(
        db,
        new_title=payload.title,
        new_counterparty=payload.counterparty or "",
        threshold=0.90
    )

    if dup_res.get("has_duplicate") and dup_res.get("matches"):
        top = dup_res["matches"][0]
        raise HTTPException(
            status_code=400,
            detail=f"DUPLICATE CONTRACT BLOCKED: A contract titled '{top['matched_contract_name']}' ({top['matched_contract_number']}) already exists in repository."
        )

    contract = Contract(
        title=payload.title,
        contract_number=_gen_contract_number(),
        contract_type=payload.contract_type,
        contract_user_name=contract_user_name,
        contract_user_email=clean_contract_user_email,
        uploaded_by_user_id=actor.id,
        counterparty=payload.counterparty,
        department=payload.department,
        value_amount=payload.value_amount,
        value_currency=payload.value_currency or "USD",
        effective_date=payload.effective_date,
        expiration_date=payload.expiration_date,
        auto_renew=payload.auto_renew or False,
        renewal_notice_days=payload.renewal_notice_days or 60,
        description=payload.description,
        tags=payload.tags or [],
        template_id=payload.template_id,
        parent_contract_id=payload.parent_contract_id,
        organization_id=linked_org.id if linked_org is not None else None,
        primary_contact_id=linked_contact.id if linked_contact is not None else None,
        company_id=actor_company.id,
        company_role=contract_company_role,
        owner_id=owner_id_value,
        assigned_user_id=owner_id_value,
        status=ContractStatus.DRAFT.value,
        is_amendment=bool(payload.parent_contract_id),
    )
    db.add(contract)
    db.flush()
    if pending_owner:
        pending = create_pending_assignment(
            db, contract, clean_contract_user_email, contract_user_name
        )
        audit_append(db, actor=actor, action="contract.assignment_pending",
                     resource_type="contract", resource_id=str(contract.id),
                     payload={"contract_user_email": clean_contract_user_email,
                              "pending_assignment_id": str(pending.id) if pending else None})
    audit_append(db, actor=actor, action="contract.create", resource_type="contract",
                 resource_id=str(contract.id),
                 payload={"title": contract.title, "type": contract.contract_type,
                          "company_id": str(actor_company.id),
                          "company_role": contract.company_role,
                          "organization_id": str(linked_org.id) if linked_org is not None else None,
                          "primary_contact_id": str(linked_contact.id) if linked_contact is not None else None})
    record_event(
        db, contract, "contract_created", stage="uploaded",
        description=f"Contract '{contract.title}' created.",
        actor=actor, previous_status=None, new_status=contract.status,
        notify_assignee=bool(assigned_user and assigned_user.id != actor.id),
        notification_title=f"Contract assigned: {contract.title}",
    )
    db.commit()
    db.refresh(contract)
    enriched = _enrich_contract_out(contract)
    enriched.assignment_status = "pending" if pending_owner else "assigned"
    dispatch_global_event({
        "event": "contract_inserted",
        "table": "contracts",
        "type": "INSERT",
        "data": enriched.model_dump(mode="json"),
        "contract_id": str(contract.id),
    })
    return enriched


@router.post("/cleanup-duplicates")
def cleanup_duplicates(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    """
    Purges redundant duplicate contracts from repository.
    Destructive and irreversible, so admin-only.
    """
    if actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only Admin may purge duplicate contracts.",
        )
    from app.services.duplicate_service import duplicate_service
    res = duplicate_service.cleanup_duplicate_contracts_in_db(db)
    return res


@router.get("", response_model=List[ContractOut])
def list_contracts(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
    q: Optional[str] = None,
    status: Optional[str] = None,
    contract_type: Optional[str] = None,
    owner_id: Optional[str] = None,
    include_archived: bool = Query(False, description="Admins may include archived contracts"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    sort: str = Query("updated_desc"),
    response: Response = None,
):
    stmt = select(Contract)
    stmt = company_scope.scope_query(stmt, Contract, actor)
    if actor.role == "contract_user":
        stmt = stmt.where(or_(Contract.owner_id == actor.id,
                              Contract.assigned_user_id == actor.id))
    # Archived contracts drop out of normal views but remain retrievable
    # individually, so approval/audit history is never orphaned.
    if not include_archived:
        stmt = stmt.where(Contract.status != ContractStatus.ARCHIVED.value)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(
            Contract.title.ilike(like),
            Contract.counterparty.ilike(like),
            Contract.contract_number.ilike(like),
        ))
    from datetime import datetime, timezone, timedelta as _td
    now = datetime.now(timezone.utc)
    if status:
        if status == "processing":
            stmt = stmt.where(or_(Contract.status.in_(["processing", "queued"]),
                                   Contract.processing_status.in_(["PROCESSING", "QUEUED"])))
        elif status == "ready_for_review":
            stmt = stmt.where(Contract.status.in_(["analysis_complete", "in_review"]))
        elif status == "high_risk":
            stmt = stmt.where(Contract.risk_level.in_(["high", "critical"]))
        elif status == "expiring_soon":
            stmt = stmt.where(Contract.expiration_date.isnot(None),
                              Contract.expiration_date >= now,
                              Contract.expiration_date <= now + _td(days=30))
        elif status == "expired":
            stmt = stmt.where(Contract.expiration_date.isnot(None),
                              Contract.expiration_date < now)
        else:
            stmt = stmt.where(Contract.status == status)
    if contract_type:
        stmt = stmt.where(Contract.contract_type == contract_type)
    if owner_id:
        stmt = stmt.where(Contract.owner_id == owner_id)
    skip_val = getattr(skip, "default", skip) if hasattr(skip, "default") else skip
    limit_val = getattr(limit, "default", limit) if hasattr(limit, "default") else limit
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar() or 0
    sort_key = (sort or "updated_desc").lower()
    order_map = {
        "updated_desc": (Contract.updated_at.desc(),),
        "updated_asc": (Contract.updated_at.asc(),),
        "title_asc": (Contract.title.asc(),),
        "title_desc": (Contract.title.desc(),),
        "value_desc": (Contract.value_amount.desc().nullslast(),),
        "value_asc": (Contract.value_amount.asc().nullslast(),),
        "expiration_asc": (Contract.expiration_date.asc().nullslast(),),
        "risk_desc": (Contract.risk_score.desc().nullslast(),),
    }
    order_by = order_map.get(sort_key, order_map["updated_desc"])
    stmt = (stmt.options(selectinload(Contract.approvals))
            .order_by(*order_by, Contract.id.asc())
            .offset(skip_val).limit(limit_val))
    contracts = db.execute(stmt).scalars().all()
    if response is not None:
        response.headers["X-Total-Count"] = str(total)
        response.headers["Access-Control-Expose-Headers"] = "X-Total-Count"
    return [_enrich_contract_out(c) for c in contracts]


@router.get("/{contract_id}", response_model=ContractOut)
def get_contract(contract_id: str, db: Session = Depends(get_db),
                  actor: User = Depends(get_current_user)):
    c = db.query(Contract).options(selectinload(Contract.approvals)).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    company_scope.ensure_same_company(actor, c)
    if not _user_can_view(actor, c):
        raise HTTPException(status_code=403, detail="Not authorized to view this contract")
    return _enrich_contract_out(c)


@router.patch("/{contract_id}", response_model=ContractOut)
def update_contract(contract_id: str, payload: ContractUpdate, db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    c = db.query(Contract).options(selectinload(Contract.approvals)).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    company_scope.ensure_same_company(actor, c)
    if actor.role not in {"admin", "legal"} and c.owner_id != actor.id:
        raise HTTPException(status_code=403, detail="Only owner, legal, or admin may edit")
    data = payload.model_dump(exclude_unset=True)
    if "company_role" in data:
        if data["company_role"] is not None and not company_policy.validate_company_role(data["company_role"]):
            raise HTTPException(
                status_code=400,
                detail=f"company_role must be one of {list(company_policy.COMPANY_ROLES)}",
            )

    # Phase 4: optional CRM-lite links with same-company validation.
    old_link = (
        str(c.organization_id) if c.organization_id else None,
        str(c.primary_contact_id) if c.primary_contact_id else None,
    )
    if "organization_id" in data or "primary_contact_id" in data:
        org_explicit = "organization_id" in data
        contact_explicit = "primary_contact_id" in data
        requested_org = data.pop("organization_id") if org_explicit else c.organization_id
        requested_contact = data.pop("primary_contact_id") if contact_explicit else c.primary_contact_id
        # Changing the organization without naming a contact drops the old
        # contact only when it does not belong to the new organization.
        if org_explicit and not contact_explicit and requested_contact:
            old_contact = db.query(Contact).filter(Contact.id == requested_contact).first()
            new_org_id = str(requested_org) if requested_org else None
            if old_contact is not None and new_org_id and str(old_contact.organization_id) != new_org_id:
                requested_contact = None
        linked_org, linked_contact = _resolve_org_contact(
            db, actor, requested_org, requested_contact
        )
        data["organization_id"] = str(linked_org.id) if linked_org is not None else None
        data["primary_contact_id"] = str(linked_contact.id) if linked_contact is not None else None

    # The Contract User Name is Admin-entered only.
    if data.get("contract_user_name") and actor.role != "admin":
        raise HTTPException(
            status_code=403,
            detail="Only an administrator may change the Contract User Name.",
        )

    # Reassignment by email is Admin-only and resolves to the registered
    # account on the server. It overrides a raw owner_id when both are sent.
    new_contract_user_email = data.pop("contract_user_email", None)
    if new_contract_user_email:
        if actor.role != "admin":
            raise HTTPException(
                status_code=403,
                detail="Only an administrator may assign a contract to another user.",
            )
        assignee = resolve_contract_assignee(db, new_contract_user_email)
        previous_owner_id = c.owner_id
        data.pop("owner_id", None)
        c.contract_user_email = str(new_contract_user_email).strip().lower()
        if assignee:
            c.owner_id = assignee.id
            c.assigned_user_id = assignee.id
            c.contract_user_name = (
                data.get("contract_user_name") or c.contract_user_name
                or assignee.full_name
            )
        else:
            # Reassignment to an unregistered email clears ownership and queues
            # the assignment; the new owner is filled in on registration.
            c.owner_id = None
            c.assigned_user_id = None
            c.contract_user_name = data.get("contract_user_name") or c.contract_user_name
            create_pending_assignment(db, c, c.contract_user_email, c.contract_user_name)
        audit_append(db, actor=actor, action="contract.transfer_owner",
                     resource_type="contract", resource_id=str(c.id),
                     payload={"from_owner_id": previous_owner_id,
                              "to_owner_id": c.owner_id,
                              "pending": assignee is None,
                              "contract_user_email": c.contract_user_email})

    # Ownership transfer is Admin-only and validated. Without this, any user
    # permitted to edit a contract (legal included) could hand it to someone
    # else and grant that person access.
    if "owner_id" in data:
        new_owner = data.pop("owner_id")
        if new_owner and new_owner != c.owner_id:
            previous_owner_id = c.owner_id
            c.owner_id = _resolve_owner(db, actor, new_owner)
            c.assigned_user_id = c.owner_id
            audit_append(db, actor=actor, action="contract.transfer_owner",
                         resource_type="contract", resource_id=str(c.id),
                         payload={"from_owner_id": previous_owner_id,
                                  "to_owner_id": c.owner_id})

    for k, v in data.items():
        setattr(c, k, v)
    db.flush()
    audit_append(db, actor=actor, action="contract.update", resource_type="contract",
                 resource_id=str(c.id), payload=data)
    new_link = (
        str(c.organization_id) if c.organization_id else None,
        str(c.primary_contact_id) if c.primary_contact_id else None,
    )
    if new_link != old_link:
        audit_append(
            db, actor=actor, action="contract.organization_link",
            resource_type="contract", resource_id=str(c.id),
            payload={
                "old": {"organization_id": old_link[0], "primary_contact_id": old_link[1]},
                "new": {"organization_id": new_link[0], "primary_contact_id": new_link[1]},
            },
        )
    db.commit()
    db.refresh(c)
    db.expire(c, ["organization", "primary_contact"])
    enriched = _enrich_contract_out(c)
    enriched.assignment_status = "assigned" if c.owner_id else "pending"
    dispatch_global_event({
        "event": "contract_updated",
        "table": "contracts",
        "type": "UPDATE",
        "data": enriched.model_dump(mode="json"),
        "contract_id": str(c.id),
    })
    return enriched


@router.delete("/{contract_id}", status_code=status.HTTP_200_OK)
def delete_contract(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user)
):
    """Permanently removes a contract and cascades to related records.

    Physical deletion destroys approval history, versions and the audit chain,
    so the default lifecycle action is archive (see /{id}/archive). This
    endpoint is Admin-only and must be treated as destructive.
    """
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not has_capability(actor, "contract:delete"):
        raise HTTPException(status_code=403, detail="Only an administrator may delete contracts")

    contract_title = c.title
    tracking_notify(
        db,
        user_id=c.assigned_user_id or c.owner_id,
        contract=None,
        notification_type="contract_deleted",
        title=f"Contract deleted: {contract_title}",
        description=f"{actor.full_name} deleted the contract '{contract_title}'.",
        level="warning",
        link="/contracts",
    )
    db.delete(c)
    db.flush()
    audit_append(db, actor=actor, action="contract.delete", resource_type="contract",
                 resource_id=str(contract_id), payload={"title": contract_title})
    db.commit()
    dispatch_global_event({
        "event": "contract_deleted",
        "table": "contracts",
        "type": "DELETE",
        "data": {"id": contract_id},
        "contract_id": contract_id,
    })
    return {"message": f"Contract '{contract_title}' deleted successfully", "id": contract_id}


@router.get("/upload/supported-types")
def supported_upload_types_endpoint(actor: User = Depends(get_current_user)):
    """Advertise the accepted upload formats and size ceiling to the client."""
    from app.core.config import settings
    return {
        "extensions": supported_upload_types(),
        "max_upload_mb": settings.MAX_UPLOAD_MB,
    }


@router.post("/upload", response_model=ContractOut, status_code=status.HTTP_201_CREATED)
async def upload_contract(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    contract_type: Optional[str] = Form("auto_detect"),
    contract_user_name: Optional[str] = Form(None),
    contract_user_email: Optional[str] = Form(None),
    auto_detect_ai: Optional[bool] = Form(True),
    counterparty: Optional[str] = Form(None),
    department: Optional[str] = Form(None),
    value_amount: Optional[float] = Form(None),
    value_currency: Optional[str] = Form("USD"),
    company_role: Optional[str] = Form(None),
    organization_id: Optional[str] = Form(None),
    primary_contact_id: Optional[str] = Form(None),
    owner_id: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    if not has_capability(actor, "contract:create"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only Admin and Contract User can upload contracts."
        )

    if contract_user_name and actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an administrator may set the Contract User Name.",
        )
    auto_detect_ai = True if auto_detect_ai is None else bool(auto_detect_ai)
    if company_role is not None and not company_policy.validate_company_role(company_role):
        raise HTTPException(
            status_code=400,
            detail=f"company_role must be one of {list(company_policy.COMPANY_ROLES)}",
        )
    actor_company = company_scope.get_actor_company(db, actor)
    upload_company_role = company_role or actor_company.default_role
    upload_org, upload_contact = _resolve_org_contact(
        db, actor, organization_id, primary_contact_id
    )

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file payload")

    try:
        validate_upload(file.filename, len(data))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    contract_title = title or (file.filename or "Uploaded Contract").rsplit(".", 1)[0].replace("_", " ").title()

    # Resolve the admin-entered email to the registered account before saving.
    clean_contract_user_email = (contract_user_email or "").strip().lower() or None
    assigned_user = None
    if clean_contract_user_email:
        if actor.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only an administrator may assign a contract to another user.",
            )
        assigned_user = resolve_contract_assignee(db, clean_contract_user_email)
        contract_user_name = contract_user_name or assigned_user.full_name
    upload_owner_id = assigned_user.id if assigned_user else _resolve_owner(db, actor, owner_id)
    
    # Check for duplicates based on title
    existing = db.query(Contract).filter(Contract.title == contract_title).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"A contract with the title '{contract_title}' already exists in the repository.")

    contract = Contract(
        title=contract_title,
        contract_number=_gen_contract_number(),
        contract_type=contract_type or "vendor",
        contract_user_name=(contract_user_name or "").strip() or None,
        contract_user_email=clean_contract_user_email,
        uploaded_by_user_id=actor.id,
        assigned_user_id=upload_owner_id,
        counterparty=counterparty,
        department=department,
        value_amount=value_amount,
        value_currency=value_currency or "USD",
        company_id=actor_company.id,
        company_role=upload_company_role,
        organization_id=upload_org.id if upload_org is not None else None,
        primary_contact_id=upload_contact.id if upload_contact is not None else None,
        owner_id=upload_owner_id,
        status=ContractStatus.DRAFT.value,
        processing_status="PROCESSING" if auto_detect_ai else "COMPLETED",
        processing_step="Document parsing" if auto_detect_ai else "AI analysis disabled",
        processing_progress=20 if auto_detect_ai else 100,
    )
    db.add(contract)
    db.flush()

    sha = sha256_bytes(data)
    text, pages, page_text, mime = parse_document(file.filename or "upload", data)

    # Classify with the trained model before the record is committed, so the
    # response carries the prediction and its provenance while the uploader can
    # still correct the form. A confirmed type is never overwritten. The model
    # only runs when the uploader chose "Auto Detect Using AI".
    if auto_detect_ai:
        classification = contract_classification_service.classify_text(text)
        apply_classification_to_contract(contract, classification)

    storage_key = f"contracts/{contract.id}/v1_{sha[:10]}_{file.filename}"
    storage = get_storage()
    storage.put(storage_key, data)

    version = ContractVersion(
        contract_id=contract.id,
        version_number=1,
        version_label="v1.0",
        storage_key=storage_key,
        original_filename=file.filename,
        mime_type=mime,
        size_bytes=len(data),
        sha256_hash=sha,
        page_count=pages,
        content_text=text,
        change_summary="Initial contract upload",
        created_by=actor.id,
    )
    db.add(version)
    record_event(
        db, contract, "contract_uploaded", stage="uploaded",
        description=f"Document '{file.filename}' uploaded.",
        actor=actor, previous_status=None, new_status=contract.status,
    )
    record_event(
        db, contract, "duplicate_verification_completed", stage="duplicate_verified",
        description="Duplicate verification passed for this upload.",
        actor=actor,
    )
    if assigned_user and assigned_user.id != actor.id:
        tracking_notify(
            db, user_id=assigned_user.id, contract=contract,
            notification_type="contract_assigned",
            title=f"Contract assigned: {contract.title}",
            description=(
                f"{actor.full_name} uploaded '{contract.title}' and assigned it to you."
            ),
            level="info",
        )
    db.commit()
    db.refresh(contract)
    db.expire(contract, ["organization", "primary_contact"])

    if auto_detect_ai:
        from app.api.v1.ai import process_contract_background
        background_tasks.add_task(
            process_contract_background,
            str(contract.id),
            str(version.id),
            str(contract.company_id) if contract.company_id else None,
        )

    enriched = _enrich_contract_out(contract)
    dispatch_global_event({
        "event": "contract_inserted",
        "table": "contracts",
        "type": "INSERT",
        "data": enriched.model_dump(mode="json"),
        "contract_id": str(contract.id),
    })
    return enriched


@router.post("/{contract_id}/versions", response_model=VersionOut,
             status_code=status.HTTP_201_CREATED)
async def upload_version(
    contract_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    version_label: Optional[str] = Form(None),
    force_duplicate: Optional[bool] = Form(False),
    auto_detect_ai: Optional[bool] = Form(True),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor.role != "admin" and (actor.role != "contract_user" or c.owner_id != actor.id):
        raise HTTPException(status_code=403, detail="Forbidden: Only Admin or Contract Owner may upload contract versions")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file payload")

    try:
        validate_upload(file.filename, len(data))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    sha = sha256_bytes(data)
    text, pages, page_text, mime = parse_document(file.filename or "upload", data)

    auto_detect_ai = True if auto_detect_ai is None else bool(auto_detect_ai)

    # Keep the prediction current with the latest version's text, but only when
    # the uploader enabled "Auto Detect Using AI".
    if auto_detect_ai:
        classification = contract_classification_service.classify_text(text)
        apply_classification_to_contract(c, classification)

    # Multi-Signal Duplicate Detection Check
    if not force_duplicate:
        from app.services.duplicate_service import duplicate_service
        dup_res = duplicate_service.detect_duplicates_in_db(
            db,
            new_text=text,
            new_filename=file.filename or "",
            new_title=c.title or "",
            sha256_hash=sha,
            current_contract_id=c.id,
            threshold=0.85
        )

        if dup_res.get("has_duplicate") and dup_res.get("matches"):
            top = dup_res["matches"][0]
            raise HTTPException(
                status_code=400,
                detail=f"DUPLICATE CONTRACT BLOCKED ({top['similarity_percentage']} Match): {top['reason']}"
            )

    latest = (db.query(ContractVersion)
                .filter(ContractVersion.contract_id == contract_id)
                .order_by(ContractVersion.version_number.desc())
                .first())
    next_n = (latest.version_number + 1) if latest else 1

    storage_key = f"contracts/{c.id}/v{next_n}_{sha[:10]}_{file.filename}"
    storage = get_storage()
    storage.put(storage_key, data)

    version = ContractVersion(
        contract_id=c.id,
        version_number=next_n,
        version_label=version_label or ("amendment" if next_n > 1 else "initial"),
        storage_key=storage_key,
        original_filename=file.filename,
        mime_type=mime,
        size_bytes=len(data),
        sha256_hash=sha,
        page_count=pages,
        content_text=text,
        created_by=actor.id,
    )
    db.add(version)

    # Set contract processing status to QUEUED and record transition. With AI
    # auto-detect off, the document is stored without starting the pipeline and
    # the analysis status is Completed (skipped) rather than left Pending.
    old_proc_status = c.processing_status
    if auto_detect_ai:
        c.processing_status = "QUEUED"
        c.processing_step = "Queued for AI Analysis"
        c.processing_progress = 10
    else:
        c.processing_status = "COMPLETED"
        c.processing_step = "AI analysis disabled"
        c.processing_progress = 100
    c.processing_error = None
    
    from app.services.status_service import record_status_change
    record_status_change(db, str(c.id), old_proc_status, "UPLOADED", str(actor.id), "Document uploaded")
    db.flush()

    audit_append(db, actor=actor, action="contract.version.upload", resource_type="contract_version",
                 resource_id=str(version.id), payload={"contract_id": str(c.id),
                                                       "version": next_n, "sha256": sha,
                                                       "pages": pages})
    record_event(
        db, c, "version_uploaded",
        description=f"Version v{next_n} uploaded ({file.filename}).",
        actor=actor, comments=version_label,
        notify_assignee=c.owner_id != actor.id,
        notification_title=f"New version uploaded: {c.title}",
    )

    # A new version starts a fresh approval chain bound to that version.
    # Decisions made on the old text do not count for the new text. The old
    # rows stay as history (marked superseded).
    if c.status == "pending_approval":
        active = (
            db.query(Approval)
            .filter(
                Approval.contract_id == c.id,
                Approval.superseded_at.is_(None),
                Approval.decision.in_((
                    ApprovalDecision.PENDING.value,
                    ApprovalDecision.NOT_STARTED.value,
                )),
            )
            .all()
        )
        if active:
            # Undecided steps of the old chain are closed as skipped, so the
            # step-order trigger only sees the new chain. Decided steps keep
            # their decision as history.
            now = datetime.now(timezone.utc)
            for row in active:
                row.decision = ApprovalDecision.SKIPPED.value
                row.decided_at = now
                row.comments = f"Superseded by version v{next_n}"
            db.flush()
            chain_workflow = (
                db.query(ApprovalWorkflow)
                .filter(ApprovalWorkflow.id == active[0].workflow_id)
                .first()
            )
            start_workflow(db, c, actor, chain_workflow)
            audit_append(
                db, actor=actor, action="approval.restarted_new_version",
                resource_type="contract", resource_id=str(c.id),
                payload={
                    "new_version": next_n,
                    "previous_version": latest.version_number if latest else None,
                    "superseded_steps": len(active),
                },
            )
    db.commit()
    db.refresh(version)

    # Launch non-blocking background worker only when AI analysis was requested.
    if auto_detect_ai:
        from app.api.v1.ai import process_contract_background
        background_tasks.add_task(
            process_contract_background,
            str(c.id),
            str(version.id),
            str(c.company_id) if c.company_id else None,
        )

    return version


@router.get("/{contract_id}/processing-status", response_model=ProcessingStatusOut)
def get_processing_status(
    contract_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user)
):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    return ProcessingStatusOut(
        contract_id=str(c.id),
        processing_status=c.processing_status or "COMPLETED",
        processing_step=c.processing_step or "Completed",
        processing_progress=c.processing_progress if c.processing_progress is not None else 100,
        processing_error=c.processing_error,
        updated_at=c.updated_at,
    )


@router.post("/{contract_id}/retry-analysis")
def retry_analysis(
    contract_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user)
):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")

    version = (db.query(ContractVersion)
                 .filter(ContractVersion.contract_id == contract_id)
                 .order_by(ContractVersion.version_number.desc())
                 .first())

    if not version:
        raise HTTPException(status_code=400, detail="No document version found to re-analyze")

    c.processing_status = "QUEUED"
    c.processing_step = "Queued for Retry"
    c.processing_progress = 10
    c.processing_error = None
    db.commit()

    from app.api.v1.ai import process_contract_background
    background_tasks.add_task(process_contract_background, str(c.id), str(version.id))

    return {"message": "AI analysis job re-queued successfully", "contract_id": contract_id}


def _word_diff_html(old_text: str, new_text: str) -> tuple[str, str]:
    """Return (base_html, compared_html) with word-level insert/delete marks.

    The reviewer needs to see *what changed*, not a whole-document replacement;
    unchanged runs stay plain, removed words are struck through in the base
    pane and added words are highlighted in the compared pane.
    """
    import difflib
    import html as html_lib

    old_tokens = re.findall(r"\S+\s*", old_text or "")
    new_tokens = re.findall(r"\S+\s*", new_text or "")
    matcher = difflib.SequenceMatcher(a=old_tokens, b=new_tokens, autojunk=False)
    old_parts: List[str] = []
    new_parts: List[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        old_chunk = html_lib.escape("".join(old_tokens[i1:i2]))
        new_chunk = html_lib.escape("".join(new_tokens[j1:j2]))
        if tag == "equal":
            old_parts.append(old_chunk)
            new_parts.append(new_chunk)
            continue
        if old_chunk:
            old_parts.append(
                f'<del style="background:#fee2e2;color:#991b1b;text-decoration:line-through">{old_chunk}</del>'
            )
        if new_chunk:
            new_parts.append(
                f'<ins style="background:#dcfce7;color:#166534;text-decoration:none">{new_chunk}</ins>'
            )
    return (
        "".join(old_parts) or "No content.",
        "".join(new_parts) or "No content.",
    )


@router.get("/{contract_id}/compare")
def compare_contract_versions_view(
    contract_id: str,
    v1: str = Query(..., description="Base version id"),
    v2: str = Query(..., description="Compared version id"),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Side-by-side version comparison with the risk changes of the new version.

    Returns word-level HTML for the two texts, the clause-level diff, and the
    risks the new version introduces, resolves or escalates. The frontend's
    VersionDiffViewer consumes exactly this shape.
    """
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not can_view_contract(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized")

    base = db.query(ContractVersion).filter(
        ContractVersion.id == v1, ContractVersion.contract_id == contract_id
    ).first()
    compared = db.query(ContractVersion).filter(
        ContractVersion.id == v2, ContractVersion.contract_id == contract_id
    ).first()
    if not base or not compared:
        raise HTTPException(status_code=404, detail="One or both versions not found")

    base_clauses = db.query(Clause).filter(Clause.version_id == base.id).all()
    compared_clauses = db.query(Clause).filter(Clause.version_id == compared.id).all()
    d1 = [
        {"clause_number": c.clause_number, "heading": c.heading, "body": c.body,
         "category": c.category, "page_number": c.page_number, "risk_level": c.risk_level}
        for c in base_clauses
    ]
    d2 = [
        {"clause_number": c.clause_number, "heading": c.heading, "body": c.body,
         "category": c.category, "page_number": c.page_number, "risk_level": c.risk_level}
        for c in compared_clauses
    ]
    r1 = db.query(RiskFinding).filter(RiskFinding.version_id == base.id).all()
    r2 = db.query(RiskFinding).filter(RiskFinding.version_id == compared.id).all()

    diff = compare_versions(d1, d2, prev_findings=r1, curr_findings=r2)
    html_v1, html_v2 = _word_diff_html(base.content_text or "", compared.content_text or "")
    diff["risk_delta"] = round(
        sum(float(f.score_total or 0) for f in r2) - sum(float(f.score_total or 0) for f in r1), 2
    )

    return {
        "contract_id": str(contract.id),
        "v1_id": str(base.id),
        "v1_number": base.version_number,
        "v1_label": base.version_label or f"v{base.version_number}",
        "v2_id": str(compared.id),
        "v2_number": compared.version_number,
        "v2_label": compared.version_label or f"v{compared.version_number}",
        "html_v1": html_v1,
        "html_v2": html_v2,
        **diff,
    }


@router.get("/{contract_id}/versions", response_model=List[VersionOut])
def list_versions(contract_id: str, db: Session = Depends(get_db),
                   actor: User = Depends(get_current_user)):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not _user_can_view(actor, c):
        raise HTTPException(status_code=403, detail="Not authorized")
    return db.query(ContractVersion).filter(
        ContractVersion.contract_id == contract_id
    ).order_by(ContractVersion.version_number.desc()).all()


@router.get("/{contract_id}/versions/{version_id}", response_model=VersionOut)
def get_version(contract_id: str, version_id: str, db: Session = Depends(get_db),
                 actor: User = Depends(get_current_user)):
    v = db.query(ContractVersion).filter(ContractVersion.id == version_id,
                                          ContractVersion.contract_id == contract_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Version not found")
    return v


@router.get("/{contract_id}/versions/{version_id}/download")
def download_version(contract_id: str, version_id: str,
                      db: Session = Depends(get_db),
                      actor: User = Depends(get_current_user)):
    v = db.query(ContractVersion).filter(ContractVersion.id == version_id,
                                          ContractVersion.contract_id == contract_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Version not found")
    storage = get_storage()
    if not storage.exists(v.storage_key):
        raise HTTPException(status_code=410, detail="Underlying file missing from storage")
    data = storage.get(v.storage_key)
    # Verify hash on each download
    recomputed = sha256_bytes(data)
    if recomputed != v.sha256_hash:
        raise HTTPException(status_code=500, detail="Stored file hash mismatch - tampering suspected")
    audit_append(db, actor=actor, action="contract.version.download",
                 resource_type="contract_version", resource_id=str(v.id),
                 payload={"contract_id": str(contract_id)})
    db.commit()
    from fastapi.responses import Response
    return Response(content=data, media_type=v.mime_type or "application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{v.original_filename}"'})


@router.post("/{contract_id}/submit-for-review")
@router.post("/{contract_id}/submit-for-approval")
@router.post("/{contract_id}/submit")
def submit_for_review(contract_id: str, db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user)):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor.role != "admin" and (actor.role != "contract_user" or c.owner_id != actor.id):
        raise HTTPException(status_code=403, detail="Forbidden: Only Admin or owner may submit contracts for approval")
    
    old_status_before_submit = c.status
    allowed_statuses = {ContractStatus.DRAFT.value, ContractStatus.REJECTED.value, "analysis_complete", "changes_requested"}
    if c.status not in allowed_statuses:
        raise HTTPException(status_code=400, detail=f"Cannot submit a contract in status {c.status}")
    
    # Require at least one version
    has_version = db.query(ContractVersion).filter(ContractVersion.contract_id == c.id).first()
    if not has_version:
        raise HTTPException(status_code=400, detail="Upload a contract version first")

    # Select or create approval workflow
    workflow = select_workflow_for(db, c)
    if not workflow:
        from app.services.workflow.engine import DEFAULT_WORKFLOW
        wf = db.query(ApprovalWorkflow).filter(ApprovalWorkflow.name == DEFAULT_WORKFLOW["name"]).first()
        if not wf:
            wf = ApprovalWorkflow(**DEFAULT_WORKFLOW)
            db.add(wf)
            db.flush()
        workflow = wf

    approvals = start_workflow(db, c, actor, workflow)
    
    from app.services.status_service import record_status_change
    record_status_change(db, str(c.id), c.status, "pending_approval", str(actor.id), "Submitted contract for approval workflow")
    
    audit_append(db, actor=actor, action="contract.submit_for_approval", resource_type="contract",
                 resource_id=str(c.id), payload={"workflow_id": str(workflow.id),
                                                  "approvals_created": len(approvals)})
    is_resubmission = old_status_before_submit in {"rejected", "changes_requested"}
    record_event(
        db, c,
        "resubmitted" if is_resubmission else "approval_submitted",
        stage="resubmitted" if is_resubmission else "legal_review_pending",
        description=(
            f"Contract resubmitted for approval ({len(approvals)} steps)."
            if is_resubmission else
            f"Contract submitted for approval ({len(approvals)} steps)."
        ),
        actor=actor, previous_status=old_status_before_submit, new_status=c.status,
        notify_assignee=c.owner_id != actor.id,
        notification_title=f"Contract submitted: {c.title}",
    )
    first_pending = next((a for a in approvals if a.decision == "pending"), None)
    if first_pending is not None:
        role_stage = {
            "legal": "legal_review_pending",
            "manager": "manager_review_pending",
            "finance": "finance_review_pending",
            "compliance_security": "compliance_review_pending",
        }.get(first_pending.required_role)
        if role_stage:
            record_event(
                db, c, role_stage, stage=role_stage,
                description=f"Waiting for {first_pending.step_name}.",
                actor=actor,
            )
    db.commit()
    db.refresh(c)
    enriched = _enrich_contract_out(c)
    dispatch_global_event({
        "event": "contract_updated",
        "table": "contracts",
        "type": "UPDATE",
        "data": enriched.model_dump(mode="json"),
        "contract_id": str(c.id),
    })
    dispatch_global_event({
        "event": "approval_updated",
        "table": "approvals",
        "type": "UPDATE",
        "contract_id": str(c.id),
        "contract": enriched.model_dump(mode="json"),
    })
    return {"contract_id": str(c.id), "workflow_id": str(workflow.id), "status": c.status,
            "approvals": [{"id": str(a.id), "step": a.step_name, "role": a.required_role,
                            "decision": a.decision, "due_at": a.due_at.isoformat()} for a in approvals]}


@router.post("/{contract_id}/activate")
def activate_contract(contract_id: str, db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user)):
    c = db.query(Contract).options(selectinload(Contract.approvals)).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if c.status != ContractStatus.APPROVED.value and actor.role != "admin":
        raise HTTPException(status_code=400, detail="Contract is not approved")
    c.status = ContractStatus.ACTIVE.value
    db.flush()
    audit_append(db, actor=actor, action="contract.activate", resource_type="contract",
                 resource_id=str(c.id))
    record_event(db, c, "contract_active", stage="active_contract",
                 description="Contract activated.", actor=actor,
                 notify_assignee=c.owner_id != actor.id,
                 notification_title=f"Contract is now active: {c.title}")
    db.commit()
    db.refresh(c)
    enriched = _enrich_contract_out(c)
    dispatch_global_event({
        "event": "contract_updated",
        "table": "contracts",
        "type": "UPDATE",
        "data": enriched.model_dump(mode="json"),
        "contract_id": str(c.id),
    })
    return {"contract_id": str(c.id), "status": c.status}


@router.post("/{contract_id}/archive")
def archive_contract(contract_id: str, db: Session = Depends(get_db),
                      actor: User = Depends(get_current_user)):
    c = db.query(Contract).options(selectinload(Contract.approvals)).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    # Archiving is an administrative lifecycle action. Reviewers (legal,
    # finance, manager, compliance) must not archive contracts.
    if not has_capability(actor, "contract:archive"):
        raise HTTPException(status_code=403, detail="Only an administrator may archive contracts")
    c.status = ContractStatus.ARCHIVED.value
    db.flush()
    audit_append(db, actor=actor, action="contract.archive", resource_type="contract",
                 resource_id=str(c.id))
    record_event(db, c, "contract_archived", stage="archived",
                 description="Contract archived.", actor=actor)
    db.commit()
    db.refresh(c)
    enriched = _enrich_contract_out(c)
    dispatch_global_event({
        "event": "contract_updated",
        "table": "contracts",
        "type": "UPDATE",
        "data": enriched.model_dump(mode="json"),
        "contract_id": str(c.id),
    })
    return {"contract_id": str(c.id), "status": c.status}


@router.post("/{contract_id}/renew", response_model=ContractOut)
def renew_contract(contract_id: str, db: Session = Depends(get_db),
                    actor: User = Depends(get_current_user)):
    parent = db.query(Contract).filter(Contract.id == contract_id).first()
    if not parent:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor.id != parent.owner_id and actor.role not in {"admin", "legal", "manager"}:
        raise HTTPException(status_code=403, detail="Not authorized")
    duration = None
    if parent.effective_date and parent.expiration_date:
        duration = parent.expiration_date - parent.effective_date
    new_contract = Contract(
        title=f"{parent.title} (Renewal)",
        contract_number=_gen_contract_number(),
        contract_type=parent.contract_type,
        counterparty=parent.counterparty,
        department=parent.department,
        value_amount=parent.value_amount,
        value_currency=parent.value_currency,
        effective_date=parent.expiration_date,
        expiration_date=parent.expiration_date + duration if duration and parent.expiration_date else None,
        auto_renew=parent.auto_renew,
        renewal_notice_days=parent.renewal_notice_days,
        description=parent.description,
        tags=parent.tags or [],
        template_id=parent.template_id,
        parent_contract_id=parent.id,
        owner_id=parent.owner_id,
        assigned_user_id=parent.assigned_user_id or parent.owner_id,
        contract_user_name=parent.contract_user_name,
        contract_user_email=parent.contract_user_email,
        uploaded_by_user_id=actor.id,
        status=ContractStatus.DRAFT.value,
    )
    parent.status = ContractStatus.RENEWED.value
    db.add(new_contract)
    db.flush()
    audit_append(db, actor=actor, action="contract.renew", resource_type="contract",
                 resource_id=str(new_contract.id),
                 payload={"parent_contract_id": str(parent.id)})
    record_event(db, parent, "contract_renewed", stage="renewed",
                 description=f"Renewed as '{new_contract.title}'.", actor=actor)
    record_event(db, new_contract, "contract_created", stage="uploaded",
                 description=f"Renewal of '{parent.title}' created.", actor=actor,
                 notify_assignee=True,
                 notification_title=f"Contract renewed: {new_contract.title}")
    db.commit()
    db.refresh(new_contract)
    parent_enriched = _enrich_contract_out(parent)
    dispatch_global_event({
        "event": "contract_updated",
        "table": "contracts",
        "type": "UPDATE",
        "data": parent_enriched.model_dump(mode="json"),
        "contract_id": str(parent.id),
    })
    enriched = _enrich_contract_out(new_contract)
    dispatch_global_event({
        "event": "contract_inserted",
        "table": "contracts",
        "type": "INSERT",
        "data": enriched.model_dump(mode="json"),
        "contract_id": str(new_contract.id),
    })
    return enriched


@router.post("/{contract_id}/amendments", response_model=ContractOut,
             status_code=status.HTTP_201_CREATED)
def create_amendment(contract_id: str, payload: ContractCreate,
                      db: Session = Depends(get_db),
                      actor: User = Depends(get_current_user)):
    parent = db.query(Contract).filter(Contract.id == contract_id).first()
    if not parent:
        raise HTTPException(status_code=404, detail="Contract not found")
    amendment = Contract(
        title=payload.title or f"Amendment to {parent.title}",
        contract_number=_gen_contract_number(),
        contract_type=parent.contract_type,
        counterparty=parent.counterparty,
        department=parent.department,
        value_amount=payload.value_amount if payload.value_amount is not None else parent.value_amount,
        value_currency=payload.value_currency or parent.value_currency,
        effective_date=payload.effective_date,
        expiration_date=payload.expiration_date or parent.expiration_date,
        auto_renew=parent.auto_renew,
        renewal_notice_days=parent.renewal_notice_days,
        description=payload.description,
        tags=payload.tags or parent.tags or [],
        parent_contract_id=parent.id,
        template_id=parent.template_id,
        owner_id=parent.owner_id,
        assigned_user_id=parent.assigned_user_id or parent.owner_id,
        contract_user_name=parent.contract_user_name,
        contract_user_email=parent.contract_user_email,
        uploaded_by_user_id=actor.id,
        status=ContractStatus.DRAFT.value,
        is_amendment=True,
    )
    db.add(amendment)
    db.flush()
    audit_append(db, actor=actor, action="contract.amend", resource_type="contract",
                 resource_id=str(amendment.id),
                 payload={"parent_contract_id": str(parent.id)})
    db.commit()
    db.refresh(amendment)
    enriched = _enrich_contract_out(amendment)
    dispatch_global_event({
        "event": "contract_inserted",
        "table": "contracts",
        "type": "INSERT",
        "data": enriched.model_dump(mode="json"),
        "contract_id": str(amendment.id),
    })
    return enriched
