from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    PROJECT_NAME: str = "Contract Lifecycle & Approval Management"
    VERSION: str = "1.0.0"
    API_V1_PREFIX: str = "/api/v1"
    ENVIRONMENT: str = "development"

    SECRET_KEY: str = "change-me-in-production-please-use-a-real-secret-key-32chars"

    def model_post_init(self, __context):
        # Reject placeholder even if pydantic-settings loaded .env successfully.
        if self.SECRET_KEY == "change-me-in-production-please-use-a-real-secret-key-32chars":
            raise RuntimeError(
                "SECRET_KEY must be set via environment/.env. Do not run with the placeholder value."
            )
        return super().model_post_init(__context)

    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 8
    REFRESH_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7
    SUPABASE_JWT_SECRET: str = ""
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""

    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "contracts"
    POSTGRES_PASSWORD: str = "contracts"
    POSTGRES_DB: str = "contracts"

    DATABASE_URL: str = "postgresql://contracts:contracts@localhost:5432/contracts"

    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"

    STORAGE_BACKEND: str = "local"
    STORAGE_LOCAL_PATH: str = "./storage"
    S3_ENDPOINT_URL: str = ""
    S3_ACCESS_KEY: str = ""
    S3_SECRET_KEY: str = ""
    S3_BUCKET: str = "contracts"

    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "http://localhost:3002",
        "http://127.0.0.1:3002",
    ]

    LLM_PROVIDER: str = "heuristic"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_MODEL_ENDPOINT: str = ""

    AZURE_AI_ENABLED: bool = False
    AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT: str = ""
    AZURE_DOCUMENT_INTELLIGENCE_KEY: str = ""
    AZURE_DOCUMENT_INTELLIGENCE_MODEL: str = "prebuilt-layout"
    AZURE_OPENAI_ENDPOINT: str = ""
    AZURE_OPENAI_KEY: str = ""
    AZURE_OPENAI_DEPLOYMENT_NAME: str = "gpt-4o"
    AZURE_OPENAI_API_VERSION: str = "2024-02-01-preview"

    EMBEDDING_MODEL: str = "local-tfidf"
    EMBEDDING_DIM: int = 384

    AI_RISK_RULE_WEIGHT: float = 0.45
    AI_RISK_NLP_WEIGHT: float = 0.30
    AI_RISK_LLM_WEIGHT: float = 0.25

    # Optional key for the audit hash chain. When set, entries are HMAC-SHA256
    # instead of plain SHA-256, so a writer without the key cannot recompute a
    # forged chain. Leave empty to keep the unkeyed (backwards-compatible) chain.
    AUDIT_HMAC_KEY: str = ""

    # Separate key for signing an exported audit bundle. It must differ from
    # AUDIT_HMAC_KEY: the export signature is what lets a third party verify a
    # bundle without holding the chain key. Empty disables signed export.
    AUDIT_ANCHOR_KEY: str = ""
    AUDIT_ANCHOR_KEY_ID: str = "anchor-1"
    # Append-only JSON-lines file that receives one signed chain-head record per
    # day. Keep it outside the database volume and ship it to off-site storage.
    AUDIT_ANCHOR_FILE: str = "storage/audit_anchor.jsonl"

    # Experimental feature flags. All are off by default so the served
    # behaviour and the existing benchmark numbers do not change.
    FEATURE_SEGMENTATION_V2: bool = False
    FEATURE_RAG_ADVANCED: bool = False
    FEATURE_LIABILITY_ANALYZER: bool = False
    FEATURE_NEURAL_BASELINE: bool = False

    # Optional Zoho CRM adapter (Phase 4). Off by default: the app works fully
    # without it and no network call is made when ZOHO_ENABLED is false.
    # Leave the values empty in .env; never commit real credentials.
    ZOHO_ENABLED: bool = False
    ZOHO_API_BASE_URL: str = ""
    ZOHO_CLIENT_ID: str = ""
    ZOHO_CLIENT_SECRET: str = ""

    # Connection pool. The defaults match the values that were hard-coded, so
    # behaviour does not change unless an operator sets them.
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_RECYCLE_SECONDS: int = 1800

    # Database-enforced tenant isolation (Task F4 / RLS follow-up). On by
    # default: the app connects as the non-superuser role ``clm_app`` (no
    # BYPASSRLS) through APP_DATABASE_URL, or through a URL derived from
    # DATABASE_URL with the clm_app user and password below, and sets
    # app.company_id for each request transaction so the row-level security
    # policies from migrations 0026 and 0027 apply. Set DB_TENANT_RLS=off only
    # for the owner-role migration/seed scripts.
    DB_TENANT_RLS: bool = True
    APP_DATABASE_URL: str = ""
    APP_DATABASE_USER: str = "clm_app"
    # Local-only default password; set APP_DATABASE_URL (or this password) in
    # the deployment environment. Never a production credential.
    APP_DATABASE_PASSWORD: str = "clm_app_local"

    DEFAULT_SLA_HOURS: int = 48

    # Clause classifier selection (Task F2). "served" keeps the current
    # logistic-regression artifact; "svm_calibrated" loads the calibrated
    # LinearSVC candidate trained on the same 29-label corpus. The default
    # does not change.
    CLAUSE_MODEL: str = "served"
    CLAUSE_SVM_MODEL_PATH: str = ""

    # Maximum accepted contract upload size in megabytes.
    MAX_UPLOAD_MB: int = 50

    RATE_LIMIT_PER_MIN: int = 120
    LOGIN_RATE_LIMIT_PER_MIN: int = 20
    RATE_LIMIT_ENABLED: bool = True

    # Demo password fallback: when true, an @acme.io account accepts the known
    # demo passwords even when the stored hash does not match. Off by default.
    # Demo accounts created by seed.py have real hashes and need no fallback.
    DEMO_PASSWORD_FALLBACK: bool = False

    @property
    def sqlalchemy_database_uri(self) -> str:
        url = self.DATABASE_URL
        if url.startswith("postgresql://") and not ("+" in url.split("://")[0]):
            try:
                import psycopg2  # noqa: F401
            except (ImportError, Exception):
                try:
                    import pg8000  # noqa: F401
                    return url.replace("postgresql://", "postgresql+pg8000://", 1)
                except ImportError:
                    pass
        return url


settings = Settings()
