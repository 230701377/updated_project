from contextvars import ContextVar
from typing import Optional
from urllib.parse import quote, urlparse, urlunparse

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, declarative_base, Session
from sqlalchemy.pool import QueuePool

from app.core.config import settings

# Per-request company id for the opt-in database tenant isolation (Task F4).
# When DB_TENANT_RLS is on, each transaction gets
# ``set_config('app.company_id', <id>, true)`` so migration 0026 policies apply.
_request_company_id: ContextVar[Optional[str]] = ContextVar(
    "request_company_id", default=None
)


def set_request_company(company_id: Optional[str]) -> None:
    _request_company_id.set(str(company_id) if company_id else None)


def clear_request_company() -> None:
    _request_company_id.set(None)


def get_request_company() -> Optional[str]:
    return _request_company_id.get()


def _derived_app_database_url() -> str:
    """Build the clm_app URL from DATABASE_URL when APP_DATABASE_URL is empty."""
    raw = settings.sqlalchemy_database_uri
    if not raw.startswith("postgresql"):
        return raw
    parsed = urlparse(raw)
    host = parsed.hostname or "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    user = quote(settings.APP_DATABASE_USER, safe="")
    password = quote(settings.APP_DATABASE_PASSWORD, safe="")
    netloc = f"{user}:{password}@{host}{port}"
    return urlunparse(parsed._replace(netloc=netloc))


def resolve_database_url() -> str:
    """URL used by the application connection pool.

    DB_TENANT_RLS=off: the existing owner DATABASE_URL, unchanged (migrations
    and seed scripts only).
    DB_TENANT_RLS=on (default): APP_DATABASE_URL (the non-superuser clm_app
    role), or a clm_app URL derived from DATABASE_URL when APP_DATABASE_URL
    is empty. The owner role is never used for application traffic by default.
    """
    if not settings.DB_TENANT_RLS:
        return settings.sqlalchemy_database_uri
    if settings.APP_DATABASE_URL:
        return settings.APP_DATABASE_URL
    return _derived_app_database_url()


def bind_company(db: Session, company_id: Optional[str]) -> Optional[str]:
    """Bind the current request and transaction to one company for RLS."""
    cid = str(company_id) if company_id else None
    set_request_company(cid)
    if db is not None:
        # Keep the company on the Session itself. The ContextVar can be lost
        # between FastAPI worker threads, but the Session object stays with
        # the request across commit/refresh and new transactions.
        db.info["company_id"] = cid
    if settings.DB_TENANT_RLS and cid:
        db.execute(
            text("SELECT set_config('app.company_id', :cid, true)"),
            {"cid": cid},
        )
    return cid


def auth_lookup_user(db: Session, *, auth_user_id: Optional[str] = None,
                     email: Optional[str] = None,
                     user_id: Optional[str] = None) -> Optional[dict]:
    """Resolve (user_id, company_id) before a company context exists.

    When RLS is on, the application role cannot read the users table without
    app.company_id. Login and token authentication therefore call the
    SECURITY DEFINER function ``clm_auth_lookup_user`` created in migration
    0027. It returns only the user id and the company id, never a password
    hash or profile data. When RLS is off, returns None and callers use the
    normal owner query.
    """
    if not settings.DB_TENANT_RLS:
        return None
    row = db.execute(
        text(
            "SELECT user_id, company_id FROM public.clm_auth_lookup_user("
            "CAST(:auth AS text), CAST(:email AS text), CAST(:uid AS text))"
        ),
        {"auth": auth_user_id, "email": email,
         "uid": str(user_id) if user_id else None},
    ).mappings().first()
    return dict(row) if row else None


# Pool sizes come from settings so an operator can size them for the database
# without a code change. Defaults are the previous hard-coded values.
engine = create_engine(
    resolve_database_url(),
    poolclass=QueuePool,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_recycle=settings.DB_POOL_RECYCLE_SECONDS,
    pool_pre_ping=True,
    echo=False,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


@event.listens_for(SessionLocal, "after_begin")
def _apply_company_setting(session, transaction, connection) -> None:  # noqa: ARG001
    """Set app.company_id at the start of every transaction when RLS is on."""
    if not settings.DB_TENANT_RLS:
        return
    company_id = session.info.get("company_id") or _request_company_id.get()
    if company_id:
        connection.execute(
            text("SELECT set_config('app.company_id', :cid, true)"),
            {"cid": company_id},
        )


def get_db() -> Session:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.info.pop("company_id", None)
        db.close()
        clear_request_company()
