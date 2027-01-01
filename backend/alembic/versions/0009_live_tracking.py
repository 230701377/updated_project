"""Live contract tracking schema, notifications upgrade and realtime wiring.

Revision ID: 0009_live_tracking
Revises: 0008_contract_assignment

Adds the tracking columns the Amazon-style lifecycle page reads, the
append-only ``contract_tracking_events`` table, the notification columns needed
to link a notification to a contract and its event type, row-level security for
both new surfaces, and adds the tables to the Supabase realtime publication so
subscribed clients receive committed changes.
"""
from alembic import op

revision = "0009_live_tracking"
down_revision = "0008_contract_assignment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- contracts: independent lifecycle dimensions -------------------
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS lifecycle_status VARCHAR(50) DEFAULT 'uploaded'")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS analysis_status VARCHAR(40) DEFAULT 'pending'")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS approval_status VARCHAR(40) DEFAULT 'not_submitted'")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS current_approval_level INTEGER")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ")
    op.execute("CREATE INDEX IF NOT EXISTS ix_contracts_lifecycle_status ON contracts (lifecycle_status)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_contracts_analysis_status ON contracts (analysis_status)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_contracts_approval_status ON contracts (approval_status)")

    # Backfill from the status the existing workflow already maintains so the
    # tracker opens on real history instead of an empty timeline.
    op.execute(
        """
        UPDATE contracts SET lifecycle_status = CASE status
            WHEN 'draft' THEN 'uploaded'
            WHEN 'analysis_complete' THEN 'analysis_complete'
            WHEN 'pending_approval' THEN 'in_approval'
            WHEN 'changes_requested' THEN 'changes_requested'
            WHEN 'rejected' THEN 'rejected'
            WHEN 'approved' THEN 'approved'
            WHEN 'active' THEN 'active'
            WHEN 'renewed' THEN 'renewed'
            WHEN 'expired' THEN 'expired'
            WHEN 'terminated' THEN 'terminated'
            WHEN 'archived' THEN 'archived'
            ELSE lifecycle_status END
        WHERE lifecycle_status IS NULL OR lifecycle_status = 'uploaded'
        """
    )
    op.execute(
        """
        UPDATE contracts SET approval_status = CASE
            WHEN status = 'pending_approval' THEN 'pending'
            WHEN status = 'changes_requested' THEN 'changes_requested'
            WHEN status = 'rejected' THEN 'rejected'
            WHEN status IN ('approved', 'active', 'renewed', 'expired') THEN 'approved'
            ELSE 'not_submitted' END
        WHERE approval_status IS NULL OR approval_status = 'not_submitted'
        """
    )
    op.execute(
        """
        UPDATE contracts SET analysis_status = CASE
            WHEN processing_status = 'COMPLETED' AND status IN
                 ('analysis_complete', 'pending_approval', 'approved', 'active', 'renewed')
                THEN 'completed'
            WHEN processing_status IN ('PROCESSING', 'QUEUED') THEN 'processing'
            WHEN processing_status = 'FAILED' THEN 'failed'
            ELSE 'pending' END
        WHERE analysis_status IS NULL OR analysis_status = 'pending'
        """
    )

    # ---- append-only tracking events -----------------------------------
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS contract_tracking_events (
            id UUID PRIMARY KEY,
            contract_id UUID NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
            assigned_user_id UUID REFERENCES users(id),
            event_type VARCHAR(60) NOT NULL,
            stage VARCHAR(60),
            previous_status VARCHAR(50),
            new_status VARCHAR(50),
            event_description TEXT,
            performed_by UUID REFERENCES users(id),
            performed_by_name VARCHAR(255),
            performed_by_role VARCHAR(50),
            department VARCHAR(120),
            comments TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_tracking_events_contract ON contract_tracking_events (contract_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tracking_events_type ON contract_tracking_events (event_type)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tracking_events_stage ON contract_tracking_events (stage)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tracking_events_assignee ON contract_tracking_events (assigned_user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tracking_events_created ON contract_tracking_events (created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tracking_contract_created ON contract_tracking_events (contract_id, created_at)")

    # Tracking rows are append-only: existing events can never be rewritten.
    # DELETE is left to the database's ON DELETE CASCADE so an admin's hard
    # contract deletion does not fail; the app itself never deletes an event.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.prevent_tracking_event_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'contract_tracking_events is append-only';
        END $$;
        """
    )
    op.execute("DROP TRIGGER IF EXISTS trg_tracking_events_append_only ON contract_tracking_events")
    op.execute(
        """
        CREATE TRIGGER trg_tracking_events_append_only
        BEFORE UPDATE ON contract_tracking_events
        FOR EACH ROW EXECUTE FUNCTION public.prevent_tracking_event_mutation()
        """
    )

    # ---- notifications: link, category, description --------------------
    op.execute("ALTER TABLE notifications ADD COLUMN IF NOT EXISTS contract_id UUID REFERENCES contracts(id) ON DELETE CASCADE")
    op.execute("ALTER TABLE notifications ADD COLUMN IF NOT EXISTS notification_type VARCHAR(60) DEFAULT 'system'")
    op.execute("ALTER TABLE notifications ADD COLUMN IF NOT EXISTS description TEXT")
    op.execute("CREATE INDEX IF NOT EXISTS ix_notifications_contract ON notifications (contract_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_notifications_unread ON notifications (user_id, is_read)")

    # ---- RLS -----------------------------------------------------------
    # Tracking events are readable wherever the underlying contract is
    # readable; only the backend (service role) writes them.
    op.execute("ALTER TABLE public.contract_tracking_events ENABLE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tracking_events_select_policy ON public.contract_tracking_events")
    op.execute(
        """
        CREATE POLICY tracking_events_select_policy ON public.contract_tracking_events
          FOR SELECT
          USING (
            EXISTS (
              SELECT 1 FROM public.contracts c
              WHERE c.id = contract_tracking_events.contract_id
                AND (
                  c.owner_id IN (SELECT u.id FROM public.users u
                                 WHERE u.auth_user_id = public.current_app_user_id()::text)
                  OR c.assigned_user_id IN (SELECT u.id FROM public.users u
                                            WHERE u.auth_user_id = public.current_app_user_id()::text)
                  OR EXISTS (SELECT 1 FROM public.users u
                             WHERE u.auth_user_id = public.current_app_user_id()::text
                               AND u.role IN ('admin','legal','manager','finance',
                                              'compliance_security','executive'))
                )
            )
          )
        """
    )

    op.execute("ALTER TABLE public.notifications ENABLE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS notifications_select_policy ON public.notifications")
    op.execute(
        """
        CREATE POLICY notifications_select_policy ON public.notifications
          FOR SELECT
          USING (
            user_id IN (SELECT u.id FROM public.users u
                        WHERE u.auth_user_id = public.current_app_user_id()::text)
          )
        """
    )
    op.execute("DROP POLICY IF EXISTS notifications_update_policy ON public.notifications")
    op.execute(
        """
        CREATE POLICY notifications_update_policy ON public.notifications
          FOR UPDATE
          USING (
            user_id IN (SELECT u.id FROM public.users u
                        WHERE u.auth_user_id = public.current_app_user_id()::text)
          )
          WITH CHECK (
            user_id IN (SELECT u.id FROM public.users u
                        WHERE u.auth_user_id = public.current_app_user_id()::text)
          )
        """
    )

    # ---- Supabase realtime publication ---------------------------------
    # Only add the tables when the publication exists (it does on Supabase,
    # and does not on a plain Postgres install).
    for table in ("contract_tracking_events", "notifications", "approvals"):
        op.execute(
            f"""
            DO $$
            BEGIN
              IF EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'supabase_realtime') THEN
                IF NOT EXISTS (
                  SELECT 1 FROM pg_publication_tables
                  WHERE pubname = 'supabase_realtime' AND tablename = '{table}'
                ) THEN
                  ALTER PUBLICATION supabase_realtime ADD TABLE public.{table};
                END IF;
              END IF;
            END $$;
            """
        )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_tracking_events_append_only ON contract_tracking_events")
    op.execute("DROP FUNCTION IF EXISTS public.prevent_tracking_event_mutation()")
    op.execute("DROP POLICY IF EXISTS tracking_events_select_policy ON public.contract_tracking_events")
    op.execute("DROP POLICY IF EXISTS notifications_update_policy ON public.notifications")
    op.execute("DROP POLICY IF EXISTS notifications_select_policy ON public.notifications")
    op.execute("DROP TABLE IF EXISTS contract_tracking_events")
    op.execute("ALTER TABLE notifications DROP COLUMN IF EXISTS description")
    op.execute("ALTER TABLE notifications DROP COLUMN IF EXISTS notification_type")
    op.execute("ALTER TABLE notifications DROP COLUMN IF EXISTS contract_id")
    op.execute("DROP INDEX IF EXISTS ix_contracts_approval_status")
    op.execute("DROP INDEX IF EXISTS ix_contracts_analysis_status")
    op.execute("DROP INDEX IF EXISTS ix_contracts_lifecycle_status")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS deleted_at")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS current_approval_level")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS approval_status")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS analysis_status")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS lifecycle_status")
