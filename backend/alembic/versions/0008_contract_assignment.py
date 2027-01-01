"""Explicit contract assignment columns and RLS alignment.

``owner_id`` remains the single source of truth for existing ownership code,
but it cannot express "which Admin provisioned this on behalf of whom" on its
own. This revision adds:

* ``assigned_user_id``  -- the registered user the contract is assigned to
                           (backfilled from and kept in sync with owner_id),
* ``uploaded_by_user_id`` -- the Admin who uploaded / provisioned it,
* ``contract_user_email`` -- the admin-entered email used to resolve the
                           registered account.

It also refreshes the contracts RLS policies so visibility is keyed on the
local ``users.id`` mapped from the Supabase JWT ``sub``, instead of comparing
``owner_id`` directly with the auth uid (which only worked when the two
happened to be identical).

Revision ID: 0008_contract_assignment
Revises: 0007_contract_user_name
"""
from alembic import op

revision = "0008_contract_assignment"
down_revision = "0007_contract_user_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS contract_user_email VARCHAR(255)")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS assigned_user_id UUID REFERENCES users(id)")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS uploaded_by_user_id UUID REFERENCES users(id)")

    # Existing rows were owned by exactly one user; that user is both the
    # assignee and (for historical rows) the best available uploader record.
    op.execute("UPDATE contracts SET assigned_user_id = owner_id WHERE assigned_user_id IS NULL")
    op.execute(
        "UPDATE contracts SET uploaded_by_user_id = owner_id WHERE uploaded_by_user_id IS NULL"
    )

    op.execute("CREATE INDEX IF NOT EXISTS ix_contracts_assigned_user_id ON contracts (assigned_user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_contracts_uploaded_by_user_id ON contracts (uploaded_by_user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_contracts_contract_user_email ON contracts (contract_user_email)")

    # ------------------------------------------------------------------
    # Row Level Security: identity is the Supabase auth subject mapped to
    # the local users row, and assignment can come from either column.
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.current_app_user_id()
        RETURNS uuid
        LANGUAGE sql
        STABLE
        AS $$
          SELECT NULLIF(
            current_setting('request.jwt.claims', true)::jsonb ->> 'sub',
            ''
          )::uuid
        $$
        """
    )
    op.execute("ALTER TABLE public.contracts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.contracts FORCE ROW LEVEL SECURITY")

    op.execute("DROP POLICY IF EXISTS contracts_select_policy ON public.contracts")
    op.execute(
        """
        CREATE POLICY contracts_select_policy ON public.contracts
          FOR SELECT
          USING (
            owner_id IN (
              SELECT u.id FROM public.users u
              WHERE u.auth_user_id = public.current_app_user_id()::text
            )
            OR assigned_user_id IN (
              SELECT u.id FROM public.users u
              WHERE u.auth_user_id = public.current_app_user_id()::text
            )
            OR EXISTS (
              SELECT 1 FROM public.users u
              WHERE u.auth_user_id = public.current_app_user_id()::text
                AND u.role IN ('admin', 'legal', 'manager', 'finance',
                               'compliance_security', 'executive')
            )
          )
        """
    )

    op.execute("DROP POLICY IF EXISTS contracts_admin_write_policy ON public.contracts")
    op.execute(
        """
        CREATE POLICY contracts_admin_write_policy ON public.contracts
          FOR ALL
          USING (
            EXISTS (
              SELECT 1 FROM public.users u
              WHERE u.auth_user_id = public.current_app_user_id()::text
                AND u.role = 'admin'
            )
          )
          WITH CHECK (
            EXISTS (
              SELECT 1 FROM public.users u
              WHERE u.auth_user_id = public.current_app_user_id()::text
                AND u.role = 'admin'
            )
          )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS contracts_admin_write_policy ON public.contracts")
    op.execute("DROP POLICY IF EXISTS contracts_select_policy ON public.contracts")
    op.execute("DROP INDEX IF EXISTS ix_contracts_contract_user_email")
    op.execute("DROP INDEX IF EXISTS ix_contracts_uploaded_by_user_id")
    op.execute("DROP INDEX IF EXISTS ix_contracts_assigned_user_id")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS uploaded_by_user_id")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS assigned_user_id")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS contract_user_email")
