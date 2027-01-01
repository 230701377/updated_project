"""Full RLS coverage for the remaining tables (Task F4 follow-up, 2026-12-20).

Revision ID: 0027_rls_full_coverage
Revises: 0026_tenant_rls

Migration 0026 covered 18 company-scoped tables. This additive migration
covers the remaining 9 tables so every application table has row-level
security enabled and a policy:

* ``users`` - direct ``company_id`` (a NULL company is treated as the default
  company, matching the service-layer fallback); the 0026 policies for
  contracts, organizations, contacts, notifications and contract child tables
  are redefined with the same NULL-to-default COALESCE so legacy rows without
  a company_id stay visible to the default company only;
* ``qa_sessions`` and ``customer_profiles`` - through the owning user's
  company;
* ``customer_organizations`` - through a profile whose user is in the
  company; INSERT/UPDATE need an authenticated company setting;
* ``audit_log`` - global SELECT so the hash chain can be verified across
  companies and appended with the previous entry; INSERT is limited to an
  actor in the current company; no UPDATE/DELETE policy (append-only);
* ``audit_anchors`` - global SELECT; INSERT needs an authenticated company
  setting; no UPDATE/DELETE policy;
* ``approval_workflows``, ``contract_templates`` and ``risk_playbook_policies``
  are shared catalogs: SELECT is global by design; INSERT/UPDATE/DELETE need
  an authenticated company setting.

Login and token authentication need to find a user before app.company_id is
known. The SECURITY DEFINER function ``clm_auth_lookup_user`` returns only
(user_id, company_id) for an email, user id or auth_user_id and is executable
by ``clm_app`` only. It does not expose password hashes or profile fields.
"""
from alembic import op

revision = "0027_rls_full_coverage"
down_revision = "0026_tenant_rls"
branch_labels = None
depends_on = None

APP_ROLE = "clm_app"
DEFAULT_COMPANY = "00000000-0000-0000-0000-000000000001"
SETTING = "NULLIF(current_setting('app.company_id', true), '')::uuid"
COMPANY_SET = "NULLIF(current_setting('app.company_id', true), '') IS NOT NULL"

USER_TABLE = ["users"]
# Both tables reference users.id, which is uuid.
USER_CHILD_TABLES = ["qa_sessions", "customer_profiles"]
CUSTOMER_ORGANIZATION_TABLES = ["customer_organizations"]
AUDIT_TABLES = ["audit_log", "audit_anchors"]
SHARED_CATALOG_TABLES = [
    "approval_workflows", "contract_templates", "risk_playbook_policies",
]
# Legacy rows can have company_id NULL; the service layer treats NULL as the
# default company. Redefine the 0026 policies with the same COALESCE so those
# rows stay visible to the default company only.
LEGACY_DIRECT_TABLES = ["contracts", "organizations"]
LEGACY_CONTRACT_CHILD_TABLES = [
    "clauses", "risk_findings", "approvals", "obligations",
    "contract_versions", "contract_metadata", "contract_status_history",
    "contract_role_reviews", "ai_review_reports", "ai_review_findings",
    "contract_tracking_events", "analysis_feedback",
    "pending_contract_assignments",
]
NEW_TABLES = (
    USER_TABLE + USER_CHILD_TABLES + CUSTOMER_ORGANIZATION_TABLES
    + AUDIT_TABLES + SHARED_CATALOG_TABLES
)

AUTH_LOOKUP_FUNCTION = f"""
CREATE OR REPLACE FUNCTION public.clm_auth_lookup_user(
    p_auth_user_id text DEFAULT NULL,
    p_email text DEFAULT NULL,
    p_id text DEFAULT NULL
)
RETURNS TABLE (user_id uuid, company_id uuid)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT u.id AS user_id, u.company_id AS company_id
    FROM public.users u
    WHERE (p_auth_user_id IS NOT NULL AND u.auth_user_id = p_auth_user_id)
       OR (p_email IS NOT NULL AND lower(u.email) = lower(p_email))
       OR (p_id IS NOT NULL AND u.id::text = p_id)
    ORDER BY CASE
        WHEN p_auth_user_id IS NOT NULL AND u.auth_user_id = p_auth_user_id THEN 1
        WHEN p_email IS NOT NULL AND lower(u.email) = lower(p_email) THEN 2
        ELSE 3
    END
    LIMIT 1
$$;
"""


def _legacy_policy_sql() -> list[str]:
    sql: list[str] = []
    for table in LEGACY_DIRECT_TABLES:
        sql += [
            f"DROP POLICY IF EXISTS tenant_company_isolation ON {table};",
            f"CREATE POLICY tenant_company_isolation ON {table} FOR ALL "
            f"USING (COALESCE(company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING}) "
            f"WITH CHECK (COALESCE(company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING});",
        ]
    sql += [
        "DROP POLICY IF EXISTS tenant_company_isolation ON contacts;",
        "CREATE POLICY tenant_company_isolation ON contacts FOR ALL "
        "USING (EXISTS (SELECT 1 FROM organizations o "
        "WHERE o.id = contacts.organization_id "
        f"AND COALESCE(o.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING})) "
        "WITH CHECK (EXISTS (SELECT 1 FROM organizations o "
        "WHERE o.id = contacts.organization_id "
        f"AND COALESCE(o.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING}));",
    ]
    for table in LEGACY_CONTRACT_CHILD_TABLES:
        sql += [
            f"DROP POLICY IF EXISTS tenant_company_isolation ON {table};",
            f"CREATE POLICY tenant_company_isolation ON {table} FOR ALL "
            "USING (EXISTS (SELECT 1 FROM contracts c "
            f"WHERE c.id = {table}.contract_id "
            f"AND COALESCE(c.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING})) "
            "WITH CHECK (EXISTS (SELECT 1 FROM contracts c "
            f"WHERE c.id = {table}.contract_id "
            f"AND COALESCE(c.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING}));",
        ]
    sql += [
        "DROP POLICY IF EXISTS tenant_company_isolation ON notifications;",
        "CREATE POLICY tenant_company_isolation ON notifications FOR ALL "
        "USING (EXISTS (SELECT 1 FROM users u "
        "WHERE u.id = notifications.user_id "
        f"AND COALESCE(u.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING})) "
        "WITH CHECK (EXISTS (SELECT 1 FROM users u "
        "WHERE u.id = notifications.user_id "
        f"AND COALESCE(u.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING}));",
    ]
    return sql


def _legacy_0026_policy_sql() -> list[str]:
    """Restore the original 0026 policies on downgrade."""
    sql: list[str] = []
    for table in LEGACY_DIRECT_TABLES:
        sql += [
            f"DROP POLICY IF EXISTS tenant_company_isolation ON {table};",
            f"CREATE POLICY tenant_company_isolation ON {table} FOR ALL "
            f"USING (company_id = {SETTING}) WITH CHECK (company_id = {SETTING});",
        ]
    sql += [
        "DROP POLICY IF EXISTS tenant_company_isolation ON contacts;",
        "CREATE POLICY tenant_company_isolation ON contacts FOR ALL "
        "USING (EXISTS (SELECT 1 FROM organizations o "
        "WHERE o.id = contacts.organization_id "
        f"AND o.company_id = {SETTING})) "
        "WITH CHECK (EXISTS (SELECT 1 FROM organizations o "
        "WHERE o.id = contacts.organization_id "
        f"AND o.company_id = {SETTING}));",
    ]
    for table in LEGACY_CONTRACT_CHILD_TABLES:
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


def _policy_sql() -> list[str]:
    sql: list[str] = _legacy_policy_sql()
    sql += [
        # users: direct company_id; NULL company means the default company.
        "DROP POLICY IF EXISTS tenant_company_isolation ON users;",
        "CREATE POLICY tenant_company_isolation ON users FOR ALL "
        f"USING (COALESCE(company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING}) "
        f"WITH CHECK (COALESCE(company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING});",
    ]
    for table in USER_CHILD_TABLES:
        sql += [
            f"DROP POLICY IF EXISTS tenant_company_isolation ON {table};",
            f"CREATE POLICY tenant_company_isolation ON {table} FOR ALL "
            "USING (EXISTS (SELECT 1 FROM users u "
            f"WHERE u.id = {table}.user_id "
            f"AND COALESCE(u.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING})) "
            "WITH CHECK (EXISTS (SELECT 1 FROM users u "
            f"WHERE u.id = {table}.user_id "
            f"AND COALESCE(u.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING}));",
        ]
    sql += [
        # customer_organizations: read/update/delete through a profile of the
        # company; insert is allowed in an authenticated company context (the
        # org has no company_id and gets its first profile afterwards).
        "DROP POLICY IF EXISTS tenant_company_isolation ON customer_organizations;",
        "CREATE POLICY tenant_company_isolation ON customer_organizations FOR ALL "
        "USING (EXISTS (SELECT 1 FROM customer_profiles cp "
        "JOIN users u ON u.id = cp.user_id "
        "WHERE cp.organization_id = customer_organizations.id "
        f"AND COALESCE(u.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING})) "
        f"WITH CHECK ({COMPANY_SET});",
        # audit_log: global read for chain verification, insert limited to the
        # actor's company, no update/delete policy for the app role.
        "DROP POLICY IF EXISTS audit_chain_read ON audit_log;",
        "DROP POLICY IF EXISTS audit_chain_insert ON audit_log;",
        "CREATE POLICY audit_chain_read ON audit_log FOR SELECT USING (true);",
        "CREATE POLICY audit_chain_insert ON audit_log FOR INSERT "
        f"WITH CHECK ({COMPANY_SET} AND (actor_id IS NULL OR EXISTS ("
        "SELECT 1 FROM users u WHERE u.id = audit_log.actor_id "
        f"AND COALESCE(u.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING})));",
        # audit_anchors: global read; insert needs an authenticated company.
        "DROP POLICY IF EXISTS audit_chain_read ON audit_anchors;",
        "DROP POLICY IF EXISTS audit_chain_insert ON audit_anchors;",
        "CREATE POLICY audit_chain_read ON audit_anchors FOR SELECT USING (true);",
        "CREATE POLICY audit_chain_insert ON audit_anchors FOR INSERT "
        f"WITH CHECK ({COMPANY_SET});",
    ]
    for table in SHARED_CATALOG_TABLES:
        sql += [
            f"DROP POLICY IF EXISTS shared_catalog_read ON {table};",
            f"DROP POLICY IF EXISTS shared_catalog_insert ON {table};",
            f"DROP POLICY IF EXISTS shared_catalog_update ON {table};",
            f"DROP POLICY IF EXISTS shared_catalog_delete ON {table};",
            f"CREATE POLICY shared_catalog_read ON {table} FOR SELECT USING (true);",
            f"CREATE POLICY shared_catalog_insert ON {table} FOR INSERT "
            f"WITH CHECK ({COMPANY_SET});",
            f"CREATE POLICY shared_catalog_update ON {table} FOR UPDATE "
            f"USING ({COMPANY_SET}) WITH CHECK ({COMPANY_SET});",
            f"CREATE POLICY shared_catalog_delete ON {table} FOR DELETE "
            f"USING ({COMPANY_SET});",
        ]
    return sql


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE};"
    )
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE};")
    op.execute(AUTH_LOOKUP_FUNCTION)
    op.execute(
        "REVOKE ALL ON FUNCTION public.clm_auth_lookup_user(text, text, text) FROM PUBLIC;"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.clm_auth_lookup_user(text, text, text) "
        f"TO {APP_ROLE};"
    )
    for statement in _policy_sql():
        op.execute(statement)
    for table in NEW_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for statement in _legacy_0026_policy_sql():
        op.execute(statement)
    for table in USER_TABLE + USER_CHILD_TABLES + CUSTOMER_ORGANIZATION_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_company_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
    for table in AUDIT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS audit_chain_read ON {table};")
        op.execute(f"DROP POLICY IF EXISTS audit_chain_insert ON {table};")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
    for table in SHARED_CATALOG_TABLES:
        for policy in ("shared_catalog_read", "shared_catalog_insert",
                       "shared_catalog_update", "shared_catalog_delete"):
            op.execute(f"DROP POLICY IF EXISTS {policy} ON {table};")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
    op.execute("DROP FUNCTION IF EXISTS public.clm_auth_lookup_user(text, text, text);")
