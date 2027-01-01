"""Database-enforced company isolation (Task F4, opt-in).

Revision ID: 0026_tenant_rls
Revises: 0025_approval_comment_required

Why this migration exists
-------------------------
The application role (``contracts``) is a PostgreSQL superuser with
BYPASSRLS, so company separation exists only in the service layer. This
migration adds the database side:

* a non-superuser role ``clm_app`` (NOLOGIN here; a setup script adds LOGIN)
  without BYPASSRLS, with table grants;
* row-level security policies keyed on the per-transaction setting
  ``app.company_id`` (set with ``SET LOCAL`` / ``set_config(..., true)``) on
  the company-scoped tables;
* RLS is enabled (not forced), so the owner role used for migrations and
  seeding still bypasses policies. With the default ``DB_TENANT_RLS=off`` the
  application keeps connecting as before and nothing changes.

Covered tables
--------------
Direct ``company_id``: contracts, organizations, company_profiles (id).
Through organization: contacts.
Through contract: clauses, risk_findings, approvals, obligations,
contract_versions, contract_metadata, contract_status_history,
contract_role_reviews, ai_review_reports, ai_review_findings,
contract_tracking_events, analysis_feedback, pending_contract_assignments.
Through user's company: notifications.

Uncovered tables are listed in results/task-f4-tenancy/README.md.
"""
from alembic import op

revision = "0026_tenant_rls"
down_revision = "0025_approval_comment_required"
branch_labels = None
depends_on = None

APP_ROLE = "clm_app"

DIRECT_TABLES = ["contracts", "organizations"]
CONTRACT_CHILD_TABLES = [
    "clauses", "risk_findings", "approvals", "obligations",
    "contract_versions", "contract_metadata", "contract_status_history",
    "contract_role_reviews", "ai_review_reports", "ai_review_findings",
    "contract_tracking_events", "analysis_feedback",
    "pending_contract_assignments",
]
# Tables whose RLS was already enabled before this migration (0012/0013).
PREVIOUSLY_ENABLED = {"contracts", "contract_tracking_events", "notifications"}

SETTING = "NULLIF(current_setting('app.company_id', true), '')::uuid"


def _policy_sql() -> list[str]:
    sql: list[str] = []
    for table in DIRECT_TABLES:
        sql += [
            f"DROP POLICY IF EXISTS tenant_company_isolation ON {table};",
            f"CREATE POLICY tenant_company_isolation ON {table} "
            f"FOR ALL USING (company_id = {SETTING}) "
            f"WITH CHECK (company_id = {SETTING});",
        ]
    sql += [
        "DROP POLICY IF EXISTS tenant_company_isolation ON company_profiles;",
        "CREATE POLICY tenant_company_isolation ON company_profiles "
        f"FOR ALL USING (id = {SETTING}) WITH CHECK (id = {SETTING});",
        "DROP POLICY IF EXISTS tenant_company_isolation ON contacts;",
        "CREATE POLICY tenant_company_isolation ON contacts FOR ALL "
        "USING (EXISTS (SELECT 1 FROM organizations o "
        "WHERE o.id = contacts.organization_id "
        f"AND o.company_id = {SETTING})) "
        "WITH CHECK (EXISTS (SELECT 1 FROM organizations o "
        "WHERE o.id = contacts.organization_id "
        f"AND o.company_id = {SETTING}));",
    ]
    for table in CONTRACT_CHILD_TABLES:
        sql += [
            f"DROP POLICY IF EXISTS tenant_company_isolation ON {table};",
            f"CREATE POLICY tenant_company_isolation ON {table} FOR ALL "
            "USING (EXISTS (SELECT 1 FROM contracts c "
            f"WHERE c.id = {table}.contract_id AND c.company_id = {SETTING})) "
            "WITH CHECK (EXISTS (SELECT 1 FROM contracts c "
            f"WHERE c.id = {table}.contract_id AND c.company_id = {SETTING}));",
        ]
    sql += [
        "DROP POLICY IF EXISTS tenant_company_isolation ON notifications;",
        "CREATE POLICY tenant_company_isolation ON notifications FOR ALL "
        "USING (EXISTS (SELECT 1 FROM users u "
        f"WHERE u.id = notifications.user_id AND u.company_id = {SETTING})) "
        "WITH CHECK (EXISTS (SELECT 1 FROM users u "
        f"WHERE u.id = notifications.user_id AND u.company_id = {SETTING}));",
    ]
    return sql


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(
        f"DO $$ BEGIN "
        f"IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN "
        f"CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        f"NOINHERIT NOBYPASSRLS; "
        f"END IF; END $$;"
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE};")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE};"
    )
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE};")
    for statement in _policy_sql():
        op.execute(statement)
    for table in (DIRECT_TABLES + CONTRACT_CHILD_TABLES
                  + ["company_profiles", "contacts", "notifications"]):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in (DIRECT_TABLES + CONTRACT_CHILD_TABLES
                  + ["company_profiles", "contacts", "notifications"]):
        op.execute(f"DROP POLICY IF EXISTS tenant_company_isolation ON {table};")
        if table not in PREVIOUSLY_ENABLED:
            op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
