from typing import Generator, Optional

from fastapi import Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from sqlalchemy import func

from app.db.session import auth_lookup_user, bind_company, get_db, set_request_company
from app.core.security import decode_token
from app.models.models import User
from app.services.token_revocation import is_token_revoked


def _bind_request_company(db: Session, user: User) -> None:
    """Bind the request transaction to the user's company when RLS is on."""
    if not settings.DB_TENANT_RLS or user is None:
        return
    from app.services.company_scope import DEFAULT_COMPANY_ID

    company_id = str(getattr(user, "company_id", None) or DEFAULT_COMPANY_ID)
    bind_company(db, company_id)


def _resolve_company_for_token(db: Session, user_id: str, email: Optional[str]) -> None:
    """Set app.company_id from the SECURITY DEFINER lookup when RLS is on."""
    if not settings.DB_TENANT_RLS:
        return
    from app.services.company_scope import DEFAULT_COMPANY_ID

    looked = auth_lookup_user(db, auth_user_id=user_id, email=email, user_id=user_id)
    if looked:
        bind_company(db, looked.get("company_id") or DEFAULT_COMPANY_ID)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


from jose import jwt, JWTError
from app.core.config import settings

jwks_cache = None


def get_current_user(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    global jwks_cache
    if not token:
        token = request.headers.get("x-access-token")
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        payload = None
        try:
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
        except JWTError:
            pass

        if not payload:
            supabase_url = getattr(settings, "SUPABASE_URL", None)
            if supabase_url:
                import requests

                if not jwks_cache:
                    jwks_cache = requests.get(
                        f"{supabase_url}/auth/v1/.well-known/jwks.json"
                    ).json()
                payload = jwt.decode(
                    token,
                    jwks_cache,
                    algorithms=["ES256", "HS256"],
                    audience="authenticated",
                )
            else:
                payload = jwt.decode(
                    token, settings.SECRET_KEY, options={"verify_signature": False}
                )
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    if is_token_revoked(db, payload.get("jti")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has been revoked")

    user_id = payload.get("sub")
    email = payload.get("email")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload")

    # Under RLS the users table is company-scoped, so resolve the company from
    # the token identity first through the SECURITY DEFINER lookup.
    _resolve_company_for_token(db, user_id, email)

    # Supported identity resolution, in priority order:
    #   1. a row already bound to this identity source (auth_user_id == sub),
    #   2. an existing local admin-provisioned row matched by email (so a token
    #      from another identity provider can land on the right local profile); if
    #      that row still lacks an identity source, link it,
    #   3. a local row whose primary key is the token subject (the normal local path).
    user = db.query(User).filter(User.auth_user_id == user_id).first()
    if not user and email:
        user = (
            db.query(User)
            .filter(func.lower(User.email) == email.strip().lower())
            .first()
        )
        if user and not user.auth_user_id:
            user.auth_user_id = user_id
            db.commit()
            db.refresh(user)
    if not user:
        user = db.query(User).filter(User.id == user_id).first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "ACCOUNT_NOT_PROVISIONED",
                "message": (
                    f"Account not provisioned ({email or 'unknown email'}). "
                    "An administrator must create this user and assign a role "
                    "before it can sign in."
                ),
            },
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "ACCOUNT_DISABLED",
                "message": "This account has been deactivated. Contact an administrator.",
            },
        )

    _bind_request_company(db, user)
    return user


def get_current_user_optional(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> Optional[User]:
    if not token:
        token = request.headers.get("x-access-token")
    if not token:
        return None
    try:
        payload = decode_token(token)
        if is_token_revoked(db, payload.get("jti")):
            return None
        user_id = payload.get("sub")
        if user_id:
            _resolve_company_for_token(db, user_id, payload.get("email"))
            user = db.query(User).filter(User.id == user_id).first()
            _bind_request_company(db, user)
            return user
    except Exception:
        pass
    return None


def current_token(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
) -> str:
    tok = token or request.headers.get("x-access-token")
    if not tok:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    return tok


def require_role(*roles: str):
    def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles and user.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires one of: {', '.join(roles)}",
            )
        return user

    return dep


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""
