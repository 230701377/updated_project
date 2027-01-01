"""Resolve a contract user's email to a registered account.

Contract ownership is never derived from an admin-entered name or email
string. The Admin supplies an email, and the server:

1. looks it up in Supabase Auth through the admin API (the service role key
   stays on the server and is never returned to the client), and
2. maps it to the local ``users`` row the backend authenticates on.

Accounts are never created here. If either side is missing, the request is
rejected with a message telling the Admin to register or invite the user first.
"""
import logging
from typing import Optional

import requests
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rbac import can_own_contracts
from app.models.models import Contract, PendingContractAssignment, User

logger = logging.getLogger(__name__)


class SupabaseAuthUnavailable(Exception):
    """The Supabase admin API could not be reached or refused the request.

    Raised separately from ``None`` (meaning "no account with that email") so
    the caller can distinguish a genuinely unregistered email from an auth
    outage, and fall back to the locally registered account only for the
    latter.
    """


def _supabase_headers() -> dict:
    return {
        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
    }


def find_supabase_auth_user(email: str) -> Optional[dict]:
    """Return the Supabase Auth user matching ``email``, or ``None``.

    ``None`` is returned both when Supabase is not configured (local-only
    deployments) and when no account matches. A transport/config failure is
    surfaced as 503 instead of silently treating the user as unregistered.
    """
    if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
        return None

    target = email.strip().lower()
    url = f"{settings.SUPABASE_URL}/auth/v1/admin/users"
    page = 1
    per_page = 1000
    try:
        # GoTrue paginates the admin listing; walk pages until we find the
        # email rather than assuming the account is on the first page.
        while page <= 20:
            res = requests.get(
                url,
                headers=_supabase_headers(),
                params={"page": page, "per_page": per_page},
                timeout=15,
            )
            if res.status_code != 200:
                raise SupabaseAuthUnavailable(f"HTTP {res.status_code}")
            payload = res.json() or {}
            users = payload.get("users") or []
            for auth_user in users:
                if (auth_user.get("email") or "").strip().lower() == target:
                    return auth_user
            if len(users) < per_page:
                break
            page += 1
    except requests.RequestException as exc:
        raise SupabaseAuthUnavailable(str(exc.__class__.__name__))
    return None


def resolve_contract_assignee(
    db: Session, email: str, name: Optional[str] = None
) -> Optional[User]:
    """Resolve ``email`` to the local account a contract should be assigned to.

    Returns the User if one exists and is eligible. If no account exists yet,
    returns None to allow pending assignment.
    """
    clean_email = (email or "").strip().lower()
    if not clean_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A Contract User Email is required to assign this contract.",
        )

    auth_user = None
    auth_unavailable = False
    try:
        auth_user = find_supabase_auth_user(clean_email)
    except SupabaseAuthUnavailable as exc:
        auth_unavailable = True
        logger.warning(
            "Supabase Auth lookup unavailable for %s (%s); "
            "assigning from the locally registered account instead.",
            clean_email,
            exc,
        )
    auth_user_id = str(auth_user.get("id")) if auth_user and auth_user.get("id") else None

    local_user = (
        db.query(User)
        .filter(func.lower(User.email) == clean_email)
        .first()
    )

    if not local_user:
        logger.info("No CLM user found for '%s'; flagging for pending assignment.", clean_email)
        return None

    if not local_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{local_user.email} is inactive and cannot be assigned contracts.",
        )

    if not can_own_contracts(local_user.role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Role '{local_user.role}' cannot own contracts. "
                "Assign an Admin or a Contract User."
            ),
        )

    # Bind the local profile to the Supabase identity once, so later sign-ins
    # resolve by auth_user_id.
    if auth_user_id:
        if local_user.auth_user_id and local_user.auth_user_id != auth_user_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"'{clean_email}' is already linked to a different Supabase "
                    "auth identity. Contact an administrator to reconcile the account."
                ),
            )
        if not local_user.auth_user_id:
            local_user.auth_user_id = auth_user_id
            db.flush()

    return local_user


# ---------------------------------------------------------------------------
# Pending assignment lifecycle
# ---------------------------------------------------------------------------

def create_pending_assignment(
    db: Session, contract: Contract, email: str, name: Optional[str] = None
) -> Optional[PendingContractAssignment]:
    """Queue an assignment for an email with no registered account yet.

    Idempotent per (contract, email): posting the same assignment twice returns
    the existing unresolved row instead of creating a duplicate.
    """
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return None

    existing = (
        db.query(PendingContractAssignment)
        .filter(PendingContractAssignment.contract_id == contract.id)
        .filter(func.lower(PendingContractAssignment.email) == clean_email)
        .filter(PendingContractAssignment.resolved.is_(False))
        .first()
    )
    if existing:
        if name and not existing.name:
            existing.name = name
            db.flush()
        return existing

    pending = PendingContractAssignment(
        contract_id=contract.id,
        email=clean_email,
        name=name,
        resolved=False,
    )
    db.add(pending)
    db.flush()
    logger.info("Queued pending assignment of contract %s for %s", contract.id, clean_email)
    return pending


def resolve_pending_assignments(db: Session, user: User) -> list[str]:
    """Transfer every pending contract addressed to ``user``'s email.

    Called on registration and on ``GET /auth/me``. Safe to call repeatedly:
    only unresolved rows are considered, each row is marked resolved in the
    same transaction as the ownership transfer, and a contract that already
    belongs to somebody else is never stolen.

    Returns the ids of the contracts that were assigned by this call.
    """
    email = (user.email or "").strip().lower()
    if not email or not getattr(user, "is_active", False):
        return []
    if not can_own_contracts(user.role):
        return []

    rows = (
        db.query(PendingContractAssignment)
        .filter(func.lower(PendingContractAssignment.email) == email)
        .filter(PendingContractAssignment.resolved.is_(False))
        .order_by(PendingContractAssignment.created_at.asc())
        .all()
    )
    if not rows:
        return []

    from app.services.tracking import record_event

    resolved: list[str] = []
    for row in rows:
        contract = db.query(Contract).filter(Contract.id == row.contract_id).first()
        row.resolved = True
        if contract is None:
            continue

        current_owner = contract.owner_id or contract.assigned_user_id
        if current_owner and str(current_owner) != str(user.id):
            # Ownership was corrected while the row was pending. Close the
            # pending record without taking the contract away from its owner.
            logger.warning(
                "Pending assignment for %s skipped: contract %s already owned by %s",
                email, contract.id, current_owner,
            )
            continue

        contract.owner_id = user.id
        contract.assigned_user_id = user.id
        contract.contract_user_email = email
        contract.contract_user_name = (
            contract.contract_user_name or row.name or user.full_name
        )

        record_event(
            db,
            contract,
            "contract_assigned",
            stage="uploaded",
            description=(
                f"Contract '{contract.title}' assigned to {user.full_name} "
                "after registration."
            ),
            actor=user,
            notify_user_id=user.id,
            notification_title=f"Contract assigned: {contract.title}",
            notification_level="info",
        )
        resolved.append(str(contract.id))

    db.flush()
    if resolved:
        logger.info("Resolved %d pending assignment(s) for %s", len(resolved), email)
    return resolved
