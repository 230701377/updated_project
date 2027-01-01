"""Close the remaining gaps in the approval-transition trigger.

Revision ID: 0014_approval_hardening
Revises: 0013_audit_hardening

Why this migration exists
-------------------------
Migration 0012 already created ``trg_enforce_approval_transition`` as

    BEFORE INSERT OR UPDATE OF decision ON approvals

so INSERT is covered, contrary to the note in the paper draft. A direct SQL
review found three holes that this migration closes:

1. ``UPDATE OF decision`` fires only when the ``decision`` column is in the SET
   list. A statement such as ``UPDATE approvals SET step_index = 9`` moved a
   step without any check. The trigger now fires on every INSERT and UPDATE.
2. An INSERT could create a step already in a final state, for example
   ``INSERT ... decision = 'approved'`` for step 3. The INSERT branch only
   rejected ``pending`` beyond step 0.
3. A step's identity (contract, workflow, index, required role) could be
   changed after creation, which re-labelled history instead of recording it.

The new rules:
* INSERT: decision must be ``not_started``, or ``pending`` with step_index = 0.
* UPDATE: the identity columns and a final decision are immutable; a decision
  may only move from ``pending`` to a final value; activation requires every
  earlier step to be approved or skipped.

The trigger stays PostgreSQL-only, so the SQLite test path is unchanged.
"""
from alembic import op

revision = "0014_approval_hardening"
down_revision = "0013_audit_hardening"
branch_labels = None
depends_on = None


FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION enforce_approval_transition() RETURNS trigger AS $$
DECLARE
    prev_unapproved integer;
BEGIN
    IF TG_OP = 'INSERT' THEN
        -- A workflow is created in one transaction: step 0 active, the rest
        -- locked. Nothing may be born completed and only step 0 may be active.
        IF NEW.decision = 'pending' AND NEW.step_index > 0 THEN
            RAISE EXCEPTION 'approval step % cannot be created active', NEW.step_index
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.decision NOT IN ('not_started', 'pending') THEN
            RAISE EXCEPTION 'approval step % cannot be created with decision %',
                NEW.step_index, NEW.decision
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;

    -- Identity and position are immutable: rewriting them would falsify which
    -- step was decided instead of recording a new decision.
    IF NEW.contract_id  IS DISTINCT FROM OLD.contract_id
       OR NEW.workflow_id IS DISTINCT FROM OLD.workflow_id
       OR NEW.step_index  IS DISTINCT FROM OLD.step_index
       OR NEW.required_role IS DISTINCT FROM OLD.required_role THEN
        RAISE EXCEPTION 'approval % identity, position and role are immutable', OLD.id
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.decision IS DISTINCT FROM OLD.decision THEN
        -- Final decisions are immutable; corrections require a new workflow.
        IF OLD.decision IN ('approved', 'rejected', 'changes_requested', 'skipped') THEN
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
        "BEFORE INSERT OR UPDATE ON approvals "
        "FOR EACH ROW EXECUTE FUNCTION enforce_approval_transition();"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # Restore the 0012 shape: INSERT, plus UPDATE limited to the decision column.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION enforce_approval_transition() RETURNS trigger AS $$
        DECLARE
            prev_unapproved integer;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.decision = 'pending' AND NEW.step_index > 0 THEN
                    RAISE EXCEPTION 'approval step % cannot be created active', NEW.step_index
                        USING ERRCODE = 'check_violation';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.decision IS DISTINCT FROM OLD.decision THEN
                IF OLD.decision IN ('approved', 'rejected', 'changes_requested') THEN
                    RAISE EXCEPTION 'approval % is already final (%)', OLD.id, OLD.decision
                        USING ERRCODE = 'check_violation';
                END IF;
                IF NEW.decision IN ('approved', 'rejected', 'changes_requested')
                   AND OLD.decision <> 'pending' THEN
                    RAISE EXCEPTION 'approval % cannot move from % to %',
                        OLD.id, OLD.decision, NEW.decision
                        USING ERRCODE = 'check_violation';
                END IF;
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
    )
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_approval_transition ON approvals;")
    op.execute(
        "CREATE TRIGGER trg_enforce_approval_transition "
        "BEFORE INSERT OR UPDATE OF decision ON approvals "
        "FOR EACH ROW EXECUTE FUNCTION enforce_approval_transition();"
    )
