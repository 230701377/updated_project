"""Company profile and deterministic policy settings API.

A user reads only their own company profile. Admin and legal may edit the
profile and the policy settings. Company roles are data attributes only; they
never grant or deny login or route access.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.models import User
from app.services import company_policy, company_scope
from app.services.audit.chain import append as audit_append

router = APIRouter(prefix="/company", tags=["company"])

COMPANY_EDIT_ROLES = {"admin", "legal"}


class CompanyProfilePatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=255)
    industry: Optional[str] = Field(default=None, max_length=255)
    default_role: Optional[str] = None


class PolicySettingsPatch(BaseModel):
    max_payment_days: Optional[int] = None
    liability_cap_months: Optional[int] = None
    liability_cap_multiplier: Optional[float] = None
    allow_fraud_carveout: Optional[bool] = None


def _require_edit_role(actor: User) -> None:
    if actor.role not in COMPANY_EDIT_ROLES:
        raise HTTPException(
            status_code=403,
            detail=f"Requires one of roles: {sorted(COMPANY_EDIT_ROLES)}",
        )


def _company_dict(company) -> Dict[str, Any]:
    return {
        "id": str(company.id),
        "name": company.name,
        "industry": company.industry,
        "default_role": company.default_role,
        "settings": company_policy.merge_settings(company.settings),
        "is_synthetic": bool(company.is_synthetic),
        "company_roles": list(company_policy.COMPANY_ROLES),
        "setting_limits": {
            "max_payment_days": list(company_policy.SETTING_LIMITS["max_payment_days"]),
            "liability_cap_months": list(company_policy.SETTING_LIMITS["liability_cap_months"]),
            "liability_cap_multiplier": list(company_policy.SETTING_LIMITS["liability_cap_multiplier"]),
        },
        "created_at": company.created_at.isoformat() if company.created_at else None,
        "updated_at": company.updated_at.isoformat() if company.updated_at else None,
    }


@router.get("/profile")
def get_company_profile(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    company = company_scope.get_actor_company(db, actor)
    db.commit()
    db.refresh(company)
    return _company_dict(company)


@router.patch("/profile")
def update_company_profile(
    payload: CompanyProfilePatch,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_edit_role(actor)
    company = company_scope.get_actor_company(db, actor)
    changes = payload.model_dump(exclude_unset=True)
    if "default_role" in changes:
        role = changes["default_role"]
        if not company_policy.validate_company_role(role):
            raise HTTPException(
                status_code=400,
                detail=f"default_role must be one of {list(company_policy.COMPANY_ROLES)}",
            )
    if "name" in changes:
        cleaned = (changes["name"] or "").strip()
        if len(cleaned) < 2:
            raise HTTPException(status_code=400, detail="Company name is too short")
        changes["name"] = cleaned
    if not changes:
        return _company_dict(company)
    before = {
        "name": company.name,
        "industry": company.industry,
        "default_role": company.default_role,
    }
    for key, value in changes.items():
        setattr(company, key, value)
    audit_append(
        db, actor=actor, action="company.profile_update",
        resource_type="company_profile", resource_id=str(company.id),
        payload={"old": before, "new": changes},
    )
    db.commit()
    db.refresh(company)
    return _company_dict(company)


@router.get("/policy-settings")
def get_policy_settings(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    company = company_scope.get_actor_company(db, actor)
    db.commit()
    return {
        "company_id": str(company.id),
        "settings": company_policy.merge_settings(company.settings),
        "limits": _company_dict(company)["setting_limits"],
    }


@router.patch("/policy-settings")
def update_policy_settings(
    payload: PolicySettingsPatch,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    _require_edit_role(actor)
    company = company_scope.get_actor_company(db, actor)
    patch = {
        key: value for key, value in payload.model_dump(exclude_unset=True).items()
        if value is not None
    }
    errors = company_policy.validate_settings_patch(patch)
    if errors:
        raise HTTPException(status_code=400, detail="; ".join(errors))
    before = company_policy.merge_settings(company.settings)
    after = dict(before)
    for key, value in patch.items():
        if key in {"max_payment_days", "liability_cap_months"}:
            value = int(value)
        after[key] = value
    company.settings = after
    audit_append(
        db, actor=actor, action="company.settings_update",
        resource_type="company_profile", resource_id=str(company.id),
        payload={"old": before, "new": after},
    )
    db.commit()
    db.refresh(company)
    return {
        "company_id": str(company.id),
        "settings": after,
        "limits": _company_dict(company)["setting_limits"],
    }
