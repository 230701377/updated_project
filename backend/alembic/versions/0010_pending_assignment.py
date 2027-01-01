"""Pending contract assignment for unregistered assignees.

Revision ID: 0010_pending_assignment
Revises: 0009_live_tracking

An Admin may provision a contract for an email that has not registered yet.
Previously the uploader silently became the owner, so the intended Contract
User never saw the contract. This revision:

* creates ``pending_contract_assignments`` (idempotent, because some dev
  databases already have the table from an earlier ``create_all``),
* allows ``contracts.owner_id`` to be NULL while an assignment is pending,
  so the Admin is only the custodian (``uploaded_by_user_id``), never the
  owner,
* adds a partial unique index so the same email cannot be queued twice for
  one contract,
* adds RLS for the table when the Supabase helper function is installed.

The table is resolved by ``resolve_pending_assignments`` on registration and
on ``GET /auth/me``.
"""
from alembic import op

revision = "0010_pending_assignment"
down_revision = "0009_live_tracking"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Ownership is deliberately unset until the assignee exists. The uploader
    # stays recorded in uploaded_by_user_id as the custodian.
    op.execute("ALTER TABLE contracts ALTER COLUMN owner_id DROP NOT NULL")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_contract_assignments (
            id UUID PRIMARY KEY,
            contract_id UUID NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
            email VARCHAR(255) NOT NULL,
            name VARCHAR(255),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            resolved BOOLEAN NOT NULL DEFAULT false
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pending_contract_assignments_contract_id "
        "ON pending_contract_assignments (contract_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pending_contract_assignments_email "
        "ON pending_contract_assignments (email)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pending_contract_assignments_resolved "
        "ON pending_contract_assignments (resolved)"
    )
    # One *unresolved* assignment per (contract, email). Resolved rows are kept
    # as history and never block a later reassignment.
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_pending_assignment_active
        ON pending_contract_assignments (contract_id, email)
        WHERE resolved = false
        """
    )

    # The backend (service role) is the only writer; a signed-in user may read
    # only the pending rows addressed to their own email.
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (
            SELECT 1 FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE p.proname = 'current_app_user_id' AND n.nspname = 'public'
          ) THEN
            ALTER TABLE public.pending_contract_assignments ENABLE ROW LEVEL SECURITY;
            DROP POLICY IF EXISTS pending_assignments_select_policy
              ON public.pending_contract_assignments;
            CREATE POLICY pending_assignments_select_policy
              ON public.pending_contract_assignments
              FOR SELECT
              USING (
                EXISTS (
                  SELECT 1 FROM public.users u
                  WHERE lower(u.email) = lower(pending_contract_assignments.email)
                    AND u.auth_user_id = public.current_app_user_id()::text
                )
              );
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS pending_assignments_select_policy "
        "ON public.pending_contract_assignments"
    )
    op.execute(
        "DROP INDEX IF EXISTS uq_pending_assignment_active"
    )
    op.execute("DROP TABLE IF EXISTS pending_contract_assignments")

    # Restore the NOT NULL constraint only when no unassigned contract remains;
    # otherwise the downgrade would destroy real ownership state.
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM contracts WHERE owner_id IS NULL) THEN
            ALTER TABLE contracts ALTER COLUMN owner_id SET NOT NULL;
          END IF;
        END $$;
        """
    )
