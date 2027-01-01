"""Service-layer company scoping.

One user belongs to one company (``users.company_id``). This module is the
single place that resolves the actor's company and checks same-company access.

Limitation: the database role used by the app can bypass row-level security.
Isolation is enforced here in the service layer, not by database RLS.
"""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy.orm import Session

DEFAULT_COMPANY_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_COMPANY_NAME = "Default Company"


def _company_model():
    from app.models.models import CompanyProfile

    return CompanyProfile


def ensure_default_company(db: Session):
    """Return the default company row, creating it if an old database lacks it."""
    CompanyProfile = _company_model()
    company = db.query(CompanyProfile).filter(CompanyProfile.id == DEFAULT_COMPANY_ID).first()
    if company is None:
        company = CompanyProfile(
            id=DEFAULT_COMPANY_ID,
            name=DEFAULT_COMPANY_NAME,
            industry="General",
            default_role="supplier",
            settings={},
            is_synthetic=False,
        )
        db.add(company)
        db.flush()
    return company


def company_id_for(db: Session, actor: Any) -> str:
    """Company id of the actor. Unassigned users map to the default company."""
    company_id = getattr(actor, "company_id", None)
    if company_id:
        return str(company_id)
    company = ensure_default_company(db)
    try:
        actor.company_id = company.id
        db.flush()
    except Exception:
        pass
    return str(company.id)


def get_actor_company(db: Session, actor: Any):
    """Return the CompanyProfile row for the actor."""
    CompanyProfile = _company_model()
    company_id = company_id_for(db, actor)
    company = db.query(CompanyProfile).filter(CompanyProfile.id == company_id).first()
    if company is None:
        company = ensure_default_company(db)
        if getattr(actor, "company_id", None) != company.id:
            actor.company_id = company.id
            db.flush()
    return company


def is_same_company(actor: Any, row: Any) -> bool:
    """True when the actor may see a company-owned row.

    A legacy row with ``company_id is None`` predates company scoping and stays
    visible, so existing single-company data is not hidden after migration.
    """
    row_company = getattr(row, "company_id", None)
    if row_company is None:
        return True
    actor_company = getattr(actor, "company_id", None)
    if actor_company is None:
        return str(row_company) == DEFAULT_COMPANY_ID
    return str(row_company) == str(actor_company)


def ensure_same_company(actor: Any, row: Any) -> None:
    """Raise 403 when the row belongs to another company."""
    from fastapi import HTTPException

    if not is_same_company(actor, row):
        raise HTTPException(status_code=403, detail="Not authorized for another company's data")


def scope_query(query, model, actor: Any):
    """Filter a query to the actor's company, keeping legacy unscoped rows."""
    column = getattr(model, "company_id", None)
    if column is None:
        return query
    from sqlalchemy import or_

    actor_company = getattr(actor, "company_id", None)
    if actor_company is None:
        return query.filter(or_(column == DEFAULT_COMPANY_ID, column.is_(None)))
    return query.filter(or_(column == str(actor_company), column.is_(None)))


def contract_policy_context(db: Session, contract: Any):
    """Return ``(company_role, settings)`` used to analyse one contract.

    The contract's explicit role wins. If the contract has no role, the owning
    company's default role is used. Settings come from that company profile and
    are merged with the deterministic defaults.
    """
    from app.services.company_policy import merge_settings

    role = getattr(contract, "company_role", None)
    settings = None
    company_id = getattr(contract, "company_id", None)
    if company_id:
        CompanyProfile = _company_model()
        company = db.query(CompanyProfile).filter(CompanyProfile.id == company_id).first()
        if company is not None:
            settings = company.settings
            if not role:
                role = company.default_role
    return role, merge_settings(settings)
