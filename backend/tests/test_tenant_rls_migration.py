"""Tests for Task F4: database-enforced company isolation (RLS).

Migration 0026 covers the 18 company-scoped tables. Migration 0027 covers the
remaining 9 tables and the SECURITY DEFINER login lookup. Static checks always
run. The live check runs only when DATABASE_URL is set and reads the catalog
(no rows are changed). The attack matrix itself lives in
scripts/tenant_rls_attack.py and writes results/task-f4-tenancy/matrix.json.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "alembic" / "versions"
MIGRATION = (MIGRATIONS_DIR / "0026_tenant_rls.py").read_text(encoding="utf-8")
MIGRATION_0027 = (MIGRATIONS_DIR / "0027_rls_full_coverage.py").read_text(encoding="utf-8")

COVERED_0026 = [
    "contracts", "organizations", "company_profiles", "contacts",
    "clauses", "risk_findings", "approvals", "obligations",
    "contract_versions", "contract_metadata", "contract_status_history",
    "contract_role_reviews", "ai_review_reports", "ai_review_findings",
    "contract_tracking_events", "analysis_feedback",
    "pending_contract_assignments", "notifications",
]
COVERED_0027 = [
    "users", "qa_sessions", "customer_profiles", "customer_organizations",
    "audit_log", "audit_anchors",
    "approval_workflows", "contract_templates", "risk_playbook_policies",
]
COVERED = COVERED_0026 + COVERED_0027
TENANT_SCOPED_0027 = [
    "users", "qa_sessions", "customer_profiles", "customer_organizations",
]


class TenantRlsMigrationTextTests(unittest.TestCase):
    def test_role_is_non_superuser_without_bypassrls(self):
        self.assertIn("CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER", MIGRATION)
        self.assertIn("NOBYPASSRLS", MIGRATION)
        self.assertNotIn("SUPERUSER BYPASSRLS", MIGRATION)

    def test_policy_reads_per_transaction_company_setting(self):
        self.assertIn("current_setting('app.company_id', true)", MIGRATION)
        self.assertIn("tenant_company_isolation", MIGRATION)

    def test_every_covered_0026_table_gets_rls_enabled(self):
        for table in COVERED_0026:
            self.assertIn(f'"{table}"', MIGRATION, table)
        self.assertIn("ENABLE ROW LEVEL SECURITY", MIGRATION)

    def test_company_profiles_policy_is_keyed_on_id(self):
        self.assertIn("ON company_profiles", MIGRATION)
        self.assertIn("FOR ALL USING (id = {SETTING})", MIGRATION)

    def test_child_tables_are_scoped_through_contract(self):
        self.assertIn("WHERE c.id = ", MIGRATION)
        self.assertIn("c.company_id = ", MIGRATION)

    def test_contacts_are_scoped_through_organization(self):
        self.assertIn("WHERE o.id = contacts.organization_id", MIGRATION)

    def test_policy_has_with_check_for_writes(self):
        self.assertGreaterEqual(MIGRATION.count("WITH CHECK"), 5)


class TenantRlsFullCoverageMigrationTests(unittest.TestCase):
    def test_all_9_remaining_tables_are_enabled(self):
        for table in COVERED_0027:
            self.assertIn(f'"{table}"', MIGRATION_0027, table)
        self.assertIn("ALTER TABLE {table} ENABLE ROW LEVEL SECURITY", MIGRATION_0027)

    def test_users_policy_uses_company_id(self):
        self.assertIn("ON users", MIGRATION_0027)
        self.assertIn("COALESCE(company_id", MIGRATION_0027)

    def test_legacy_null_company_policies_treat_null_as_default(self):
        self.assertIn("def _legacy_policy_sql()", MIGRATION_0027)
        self.assertIn("AND COALESCE(c.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING}", MIGRATION_0027)
        for table in ("contracts", "organizations"):
            self.assertIn(f'"{table}"', MIGRATION_0027)
        self.assertIn("def _legacy_0026_policy_sql()", MIGRATION_0027)

    def test_auth_lookup_function_is_security_definer_and_narrow(self):
        self.assertIn("SECURITY DEFINER", MIGRATION_0027)
        self.assertIn("clm_auth_lookup_user", MIGRATION_0027)
        self.assertIn("RETURNS TABLE (user_id uuid, company_id uuid)", MIGRATION_0027)
        self.assertIn("REVOKE ALL ON FUNCTION", MIGRATION_0027)
        # The lookup returns identity and company only, never a password hash.
        self.assertNotIn("hashed_password", MIGRATION_0027)

    def test_audit_tables_keep_global_read_and_have_no_update_policy(self):
        self.assertIn("CREATE POLICY audit_chain_read ON audit_log FOR SELECT USING (true)", MIGRATION_0027)
        self.assertIn("CREATE POLICY audit_chain_read ON audit_anchors FOR SELECT USING (true)", MIGRATION_0027)
        self.assertNotIn("ON audit_log FOR UPDATE", MIGRATION_0027)
        self.assertNotIn("ON audit_log FOR DELETE", MIGRATION_0027)

    def test_shared_catalogs_are_split_read_and_write(self):
        for table in ("approval_workflows", "contract_templates", "risk_playbook_policies"):
            self.assertIn(f'"{table}"', MIGRATION_0027, table)
        self.assertIn("CREATE POLICY shared_catalog_read ON {table} FOR SELECT USING (true)",
                      MIGRATION_0027)
        self.assertIn("CREATE POLICY shared_catalog_insert ON {table} FOR INSERT", MIGRATION_0027)
        self.assertIn("CREATE POLICY shared_catalog_delete ON {table} FOR DELETE", MIGRATION_0027)

    def test_revision_follows_0026(self):
        self.assertIn('revision = "0027_rls_full_coverage"', MIGRATION_0027)
        self.assertIn('down_revision = "0026_tenant_rls"', MIGRATION_0027)


class TenantRlsSwitchTests(unittest.TestCase):
    def test_default_flag_is_on(self):
        from app.core.config import settings

        self.assertTrue(settings.DB_TENANT_RLS)

    def test_switch_off_uses_normal_database_url(self):
        from app.core.config import settings
        from app.db.session import resolve_database_url

        with mock.patch.object(settings, "DATABASE_URL",
                               "postgresql://contracts:contracts@localhost:5432/contracts"), \
             mock.patch.object(settings, "DB_TENANT_RLS", False), \
             mock.patch.object(settings, "APP_DATABASE_URL",
                               "postgresql://clm_app:local@localhost:5432/contracts"):
            self.assertEqual(
                resolve_database_url(),
                "postgresql://contracts:contracts@localhost:5432/contracts")

    def test_switch_on_uses_app_role_url(self):
        from app.core.config import settings
        from app.db.session import resolve_database_url

        app_url = "postgresql://clm_app:local@localhost:5432/contracts_tenancy"
        with mock.patch.object(settings, "DATABASE_URL",
                               "postgresql://contracts:contracts@localhost:5432/contracts"), \
             mock.patch.object(settings, "DB_TENANT_RLS", True), \
             mock.patch.object(settings, "APP_DATABASE_URL", app_url):
            self.assertEqual(resolve_database_url(), app_url)

    def test_switch_on_without_app_url_derives_clm_app_url(self):
        from app.core.config import settings
        from app.db.session import resolve_database_url

        with mock.patch.object(settings, "DATABASE_URL",
                               "postgresql://contracts:contracts@localhost:5432/contracts"), \
             mock.patch.object(settings, "DB_TENANT_RLS", True), \
             mock.patch.object(settings, "APP_DATABASE_URL", ""), \
             mock.patch.object(settings, "APP_DATABASE_USER", "clm_app"), \
             mock.patch.object(settings, "APP_DATABASE_PASSWORD", "clm_app_local"):
            self.assertEqual(
                resolve_database_url(),
                "postgresql://clm_app:clm_app_local@localhost:5432/contracts")


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class TenantRlsLiveCatalogTests(unittest.TestCase):
    def test_app_role_and_policies_exist(self):
        import psycopg2

        from app.core.config import settings

        dsn = settings.DATABASE_URL.replace("+psycopg2", "").replace(
            "postgresql+psycopg2", "postgresql")
        conn = psycopg2.connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT rolsuper, rolbypassrls FROM pg_roles "
                            "WHERE rolname = 'clm_app'")
                role = cur.fetchone()
                self.assertIsNotNone(role, "clm_app role is missing; run migration 0026")
                self.assertFalse(role[0], "clm_app must not be superuser")
                self.assertFalse(role[1], "clm_app must not have BYPASSRLS")
                cur.execute(
                    "SELECT tablename FROM pg_policies "
                    "WHERE schemaname='public' AND policyname='tenant_company_isolation'")
                tenant_tables = {row[0] for row in cur.fetchall()}
                for table in COVERED_0026 + TENANT_SCOPED_0027:
                    self.assertIn(table, tenant_tables)
                cur.execute(
                    "SELECT tablename FROM pg_policies WHERE schemaname='public'")
                policy_tables = {row[0] for row in cur.fetchall()}
                for table in COVERED_0027:
                    self.assertIn(table, policy_tables)
                cur.execute(
                    "SELECT c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname='public' AND c.relrowsecurity "
                    "AND c.relname = ANY(%s)", (COVERED,))
                enabled = {row[0] for row in cur.fetchall()}
                self.assertEqual(enabled, set(COVERED))
                cur.execute(
                    "SELECT has_function_privilege('clm_app', "
                    "'public.clm_auth_lookup_user(text,text,text)', 'EXECUTE')")
                self.assertTrue(cur.fetchone()[0])
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
