"""CRM-lite organizations and contacts API (Phase 4).

* All reads are scoped to the actor's company in the service layer.
* Create/update of organizations and contacts is allowed for admin, legal,
  manager and contract_user. Other roles are read-only (403 on write).
* Contracts listed on an organization page are filtered by the same
  visibility rule as the contract repository (``can_view_contract``).
* Every create/update writes an audit-chain entry.
* The optional Zoho sync endpoint never calls the network while
  ``ZOHO_ENABLED`` is false.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.rbac import can_view_contract
from app.db.session import get_db
from app.models.models import Contact, Contract, Obligation, Organization, User
from app.services import company_scope
from app.services.audit.chain import append as audit_append
from app.services.integrations.zoho import default_zoho_adapter

router = APIRouter(prefix="/organizations", tags=["organizations"])

ORG_EDIT_ROLES = {"admin", "legal", "manager", "contract_user"}
ORG_TYPES = ["customer", "supplier", "vendor", "partner"]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class OrganizationCreate(BaseModel):
    name: str
    type: str = "vendor"
    registration_ref: Optional[str] = None
    notes: Optional[str] = None


class OrganizationPatch(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None
    registration_ref: Optional[str] = None
    notes: Optional[str] = None


class ContactCreate(BaseModel):
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    title: Optional[str] = None
    is_primary: bool = False


class ContactPatch(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    title: Optional[str] = None
    is_primary: Optional[bool] = None


def _require_edit_role(actor: User) -> None:
    if actor.role not in ORG_EDIT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires one of roles: {sorted(ORG_EDIT_ROLES)}",
        )


def _iso(value) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _org_dict(org: Organization) -> Dict[str, Any]:
    return {
        "id": str(org.id),
        "company_id": str(org.company_id) if org.company_id else None,
        "name": org.name,
        "type": org.type,
        "registration_ref": org.registration_ref,
        "notes": org.notes,
        "zoho_external_id": org.zoho_external_id,
        "is_synthetic": bool(org.is_synthetic),
        "created_at": _iso(org.created_at),
        "updated_at": _iso(org.updated_at),
    }


def _contact_dict(contact: Contact) -> Dict[str, Any]:
    return {
        "id": str(contact.id),
        "organization_id": str(contact.organization_id),
        "name": contact.name,
        "email": contact.email,
        "phone": contact.phone,
        "title": contact.title,
        "is_primary": bool(contact.is_primary),
        "zoho_external_id": contact.zoho_external_id,
        "is_synthetic": bool(contact.is_synthetic),
        "created_at": _iso(contact.created_at),
        "updated_at": _iso(contact.updated_at),
    }


def _org_or_404(db: Session, org_id: str, actor: User) -> Organization:
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    company_scope.ensure_same_company(actor, org)
    return org


def _clean_org_values(data: Dict[str, Any], partial: bool) -> Dict[str, Any]:
    errors: List[str] = []
    out = dict(data)
    if "name" in out or not partial:
        name = re.sub(r"\s+", " ", (out.get("name") or "").strip())
        if len(name) < 2:
            errors.append("Organization name must be at least 2 characters")
        elif len(name) > 255:
            errors.append("Organization name must be at most 255 characters")
        out["name"] = name
    if "type" in out or not partial:
        org_type = (out.get("type") or "vendor").strip().lower()
        if org_type not in ORG_TYPES:
            errors.append(f"type must be one of {ORG_TYPES}")
        out["type"] = org_type
    for key, limit in (("registration_ref", 120), ("notes", 2000)):
        if key in out:
            value = out[key]
            if value is not None:
                value = str(value).strip() or None
                if len(value) > limit:
                    errors.append(f"{key} is longer than {limit} characters")
            out[key] = value
    if errors:
        raise HTTPException(status_code=400, detail="; ".join(errors))
    return out


def _clean_contact_values(data: Dict[str, Any], partial: bool) -> Dict[str, Any]:
    errors: List[str] = []
    out = dict(data)
    if "name" in out or not partial:
        name = re.sub(r"\s+", " ", (out.get("name") or "").strip())
        if len(name) < 2:
            errors.append("Contact name must be at least 2 characters")
        elif len(name) > 255:
            errors.append("Contact name must be at most 255 characters")
        out["name"] = name
    if "email" in out:
        email = out["email"]
        if email is not None:
            email = str(email).strip().lower() or None
        if email is not None:
            if len(email) > 255 or not EMAIL_RE.match(email):
                errors.append("email must be a valid email address")
        out["email"] = email
    for key, limit in (("phone", 50), ("title", 120)):
        if key in out:
            value = out[key]
            if value is not None:
                value = str(value).strip() or None
                if len(value) > limit:
                    errors.append(f"{key} is longer than {limit} characters")
            out[key] = value
    if "is_primary" in out and out["is_primary"] is None:
        out.pop("is_primary")
    if errors:
        raise HTTPException(status_code=400, detail="; ".join(errors))
    return out


def _name_taken(db: Session, company_id, name: str, exclude_id=None) -> bool:
    query = db.query(Organization).filter(
        Organization.company_id == company_id,
        func.lower(Organization.name) == name.lower(),
    )
    if exclude_id is not None:
        query = query.filter(Organization.id != exclude_id)
    return query.first() is not None


@router.get("")
def list_organizations(
    q: Optional[str] = None,
    type: Optional[str] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    if type and type not in ORG_TYPES:
        raise HTTPException(status_code=400, detail=f"type must be one of {ORG_TYPES}")
    stmt = select(Organization)
    stmt = company_scope.scope_query(stmt, Organization, actor)
    if q:
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(or_(
            Organization.name.ilike(like),
            Organization.registration_ref.ilike(like),
        ))
    if type:
        stmt = stmt.where(Organization.type == type)
    orgs = db.execute(
        stmt.order_by(Organization.name.asc()).offset(skip).limit(limit)
    ).scalars().all()

    rows: List[Dict[str, Any]] = []
    for org in orgs:
        contact_count = db.query(func.count(Contact.id)).filter(
            Contact.organization_id == org.id
        ).scalar() or 0
        contracts = db.query(Contract).filter(Contract.organization_id == org.id).all()
        visible_count = sum(
            1 for c in contracts
            if company_scope.is_same_company(actor, c) and can_view_contract(actor, c)
        )
        row = _org_dict(org)
        row["contact_count"] = int(contact_count)
        row["contract_count"] = int(visible_count)
        rows.append(row)
    return rows


@router.post("", status_code=status.HTTP_201_CREATED)
def create_organization(
    payload: OrganizationCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_edit_role(actor)
    values = _clean_org_values(payload.model_dump(exclude_unset=True), partial=False)
    company = company_scope.get_actor_company(db, actor)
    if _name_taken(db, company.id, values["name"]):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"An organization named '{values['name']}' already exists in your company.",
        )
    org = Organization(
        company_id=company.id,
        name=values["name"],
        type=values.get("type", "vendor"),
        registration_ref=values.get("registration_ref"),
        notes=values.get("notes"),
        is_synthetic=False,
    )
    db.add(org)
    db.flush()
    audit_append(
        db, actor=actor, action="organization.create",
        resource_type="organization", resource_id=str(org.id),
        payload={
            "name": org.name, "type": org.type,
            "company_id": str(company.id),
            "registration_ref": org.registration_ref,
        },
    )
    db.commit()
    db.refresh(org)
    return _org_dict(org)


@router.get("/{org_id}")
def get_organization(
    org_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    org = _org_or_404(db, org_id, actor)
    contacts = sorted(
        org.contacts,
        key=lambda c: (not bool(c.is_primary), (c.name or "").lower()),
    )
    contracts = (
        db.query(Contract)
        .filter(Contract.organization_id == org.id)
        .order_by(Contract.updated_at.desc())
        .all()
    )
    visible_contracts = [
        c for c in contracts
        if company_scope.is_same_company(actor, c) and can_view_contract(actor, c)
    ]
    contract_map = {str(c.id): c for c in visible_contracts}
    obligations: List[Dict[str, Any]] = []
    if contract_map:
        rows = (
            db.query(Obligation)
            .filter(Obligation.contract_id.in_(list(contract_map.keys())))
            .order_by(Obligation.due_date.asc().nulls_last(), Obligation.created_at.asc())
            .limit(200)
            .all()
        )
        for ob in rows:
            parent = contract_map.get(str(ob.contract_id))
            obligations.append({
                "id": str(ob.id),
                "contract_id": str(ob.contract_id),
                "contract_title": parent.title if parent is not None else None,
                "title": ob.title,
                "description": ob.description,
                "responsible_role": ob.responsible_role,
                "due_date": _iso(ob.due_date),
                "priority": ob.priority,
                "status": ob.status,
            })
    return {
        "organization": _org_dict(org),
        "contacts": [_contact_dict(c) for c in contacts],
        "contracts": [
            {
                "id": str(c.id),
                "title": c.title,
                "contract_number": c.contract_number,
                "contract_type": c.contract_type,
                "status": c.status,
                "risk_level": c.risk_level,
                "value_amount": c.value_amount,
                "value_currency": c.value_currency,
                "effective_date": _iso(c.effective_date),
                "expiration_date": _iso(c.expiration_date),
                "company_role": c.company_role,
                "is_synthetic": bool(getattr(c, "is_synthetic", False)),
                "primary_contact_id": str(c.primary_contact_id) if c.primary_contact_id else None,
            }
            for c in visible_contracts
        ],
        "obligations": obligations,
    }


@router.patch("/{org_id}")
def update_organization(
    org_id: str,
    payload: OrganizationPatch,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_edit_role(actor)
    org = _org_or_404(db, org_id, actor)
    changes = _clean_org_values(payload.model_dump(exclude_unset=True), partial=True)
    if not changes:
        return _org_dict(org)
    if "name" in changes and _name_taken(db, org.company_id, changes["name"], exclude_id=org.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"An organization named '{changes['name']}' already exists in your company.",
        )
    before = {key: getattr(org, key) for key in changes}
    for key, value in changes.items():
        setattr(org, key, value)
    audit_append(
        db, actor=actor, action="organization.update",
        resource_type="organization", resource_id=str(org.id),
        payload={"old": before, "new": changes},
    )
    db.commit()
    db.refresh(org)
    return _org_dict(org)


@router.post("/{org_id}/contacts", status_code=status.HTTP_201_CREATED)
def create_contact(
    org_id: str,
    payload: ContactCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_edit_role(actor)
    org = _org_or_404(db, org_id, actor)
    values = _clean_contact_values(payload.model_dump(exclude_unset=True), partial=False)
    contact = Contact(
        organization_id=org.id,
        name=values["name"],
        email=values.get("email"),
        phone=values.get("phone"),
        title=values.get("title"),
        is_primary=bool(values.get("is_primary", False)),
        is_synthetic=False,
    )
    db.add(contact)
    db.flush()
    if contact.is_primary:
        db.query(Contact).filter(
            Contact.organization_id == org.id, Contact.id != contact.id
        ).update({Contact.is_primary: False}, synchronize_session=False)
    audit_append(
        db, actor=actor, action="contact.create",
        resource_type="contact", resource_id=str(contact.id),
        payload={
            "organization_id": str(org.id), "name": contact.name,
            "email": contact.email, "is_primary": bool(contact.is_primary),
        },
    )
    db.commit()
    db.refresh(contact)
    return _contact_dict(contact)


@router.patch("/{org_id}/contacts/{contact_id}")
def update_contact(
    org_id: str,
    contact_id: str,
    payload: ContactPatch,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_edit_role(actor)
    org = _org_or_404(db, org_id, actor)
    contact = (
        db.query(Contact)
        .filter(Contact.id == contact_id, Contact.organization_id == org.id)
        .first()
    )
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    changes = _clean_contact_values(payload.model_dump(exclude_unset=True), partial=True)
    if not changes:
        return _contact_dict(contact)
    before = {key: getattr(contact, key) for key in changes}
    for key, value in changes.items():
        setattr(contact, key, value)
    if changes.get("is_primary") is True:
        db.query(Contact).filter(
            Contact.organization_id == org.id, Contact.id != contact.id
        ).update({Contact.is_primary: False}, synchronize_session=False)
    audit_append(
        db, actor=actor, action="contact.update",
        resource_type="contact", resource_id=str(contact.id),
        payload={"organization_id": str(org.id), "old": before, "new": changes},
    )
    db.commit()
    db.refresh(contact)
    return _contact_dict(contact)


@router.post("/{org_id}/zoho-sync")
def zoho_sync_organization(
    org_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Optional Zoho CRM sync. Off by default; returns a clear mock result."""
    _require_edit_role(actor)
    org = _org_or_404(db, org_id, actor)
    adapter = default_zoho_adapter()
    org_result = adapter.get_organization(str(org.id), org.name)
    contact_results = [
        adapter.sync_contact(str(c.id), c.name, c.email, str(org.id))
        for c in org.contacts
    ]
    sync_status = org_result.get("status", "unknown")
    network_called = bool(org_result.get("network_called", False))
    audit_append(
        db, actor=actor, action="organization.zoho_sync",
        resource_type="organization", resource_id=str(org.id),
        payload={
            "status": sync_status,
            "network_called": network_called,
            "contact_count": len(contact_results),
        },
    )
    db.commit()
    return {
        "organization_id": str(org.id),
        "provider": "zoho",
        "status": sync_status,
        "network_called": network_called,
        "message": org_result.get("message"),
        "enabled": bool(adapter.enabled),
        "organization": org_result.get("result"),
        "contacts": [r.get("result") for r in contact_results],
        "note": (
            "Live Zoho sync is enabled."
            if sync_status == "ok" else
            "Mock preview only. No network call was made and nothing was written to the organization."
        ),
    }
