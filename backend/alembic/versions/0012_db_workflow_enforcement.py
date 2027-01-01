"""Database-level enforcement of sequential approval transitions.

Revision ID: 0012_db_enforcement
Revises: 0011_governance

The application already serialises decisions with ``SELECT ... FOR UPDATE`` and
validates the step order in ``workflow.engine.decide``. Reviewer 3 (point 2)
correctly notes that this is service-layer enforcement. This migration adds a
PostgreSQL trigger so the same invariants hold even when an operator or a
script updates ``approvals`` directly, bypassing the application:

* a later step cannot become active while an earlier step is not approved;
* a step cannot be approved/rejected while it is still locked (``not_started``);
* a final decision cannot be changed.

The trigger is a no-op on non-PostgreSQL engines (test runs use SQLite).
"""
from alembic import op

revision = "0012_db_enforcement"
down_revision = "0011_governance"
branch_labels = None
depends_on = None


FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION enforce_approval_transition() RETURNS trigger AS $$
DECLARE
    prev_unapproved integer;
BEGIN
    IF TG_OP = 'INSERT' THEN
        -- Only the first step may be created active.
        IF NEW.decision = 'pending' AND NEW.step_index > 0 THEN
            RAISE EXCEPTION 'approval step % cannot be created active', NEW.step_index
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.decision IS DISTINCT FROM OLD.decision THEN
        -- Final decisions are immutable; corrections require a new workflow.
        IF OLD.decision IN ('approved', 'rejected', 'changes_requested') THEN
            RAISE EXCEPTION 'approval % is already final (%)', OLD.id, OLD.decision
                USING ERRCODE = 'check_violation';
        END IF;

        -- A decision can only be recorded for the currently active step.
        IF NEW.decision IN ('approved', 'rejected', 'changes_requested')
           AND OLD.decision <> 'pending' THEN
            RAISE EXCEPTION 'approval % cannot move from % to %',
                OLD.id, OLD.decision, NEW.decision
                USING ERRCODE = 'check_violation';
        END IF;

        -- Activating a step requires every earlier step to be approved/skipped.
        IF NEW.decision = 'pending' AND OLD.decision = 'not_started' THEN
            SELECT count(*) INTO prev_unapproved
              FROM approvals a
             WHERE a.contract_id = NEW.contract_id
               AND a.step_index < NEW.step_index
               AND a.decision NOT IN ('approved', 'skipped');
            IF prev_unapproved > 0 THEN
                RAISE EXCEPTION 'approval step % cannot activate: % earlier step(s) not approved',
                    NEW.step_index, prev_unapproved
                    USING ERRCODE = 'check_violation';
            END IF;
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(FUNCTION_SQL)
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_approval_transition ON approvals;")
    op.execute(
        "CREATE TRIGGER trg_enforce_approval_transition "
        "BEFORE INSERT OR UPDATE OF decision ON approvals "
        "FOR EACH ROW EXECUTE FUNCTION enforce_approval_transition();"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_approval_transition ON approvals;")
    op.execute("DROP FUNCTION IF EXISTS enforce_approval_transition();")
