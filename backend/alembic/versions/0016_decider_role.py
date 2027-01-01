"""Make the database itself check that the decider holds the step's role.

Revision ID: 0016_decider_role
Revises: 0015_approval_sod

Migration 0015 records ``decided_by`` and refuses a second decision by the same
person on one contract. It did not check that the decider is allowed to act on
that step; the API checked that in Python. Reviewer 3 asked for database-level
enforcement, so this migration adds the check to the trigger.

Rule: when an UPDATE writes a final decision, the decider (``NEW.decided_by``)
must hold ``NEW.required_role``, or the ``admin`` role. The check runs inside
the same statement that writes the decision, so a direct SQL write is bound by
it too.

The trigger stays PostgreSQL-only; SQLite test runs are unchanged.
"""
from alembic import op

revision = "0016_decider_role"
down_revision = "0015_approval_sod"
branch_labels = None
depends_on = None


FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION enforce_approval_transition() RETURNS trigger AS $$
DECLARE
    prev_unapproved integer;
    decider_role text;
BEGIN
    IF TG_OP = 'INSERT' THEN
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

    IF NEW.contract_id  IS DISTINCT FROM OLD.contract_id
       OR NEW.workflow_id IS DISTINCT FROM OLD.workflow_id
       OR NEW.step_index  IS DISTINCT FROM OLD.step_index
       OR NEW.required_role IS DISTINCT FROM OLD.required_role THEN
        RAISE EXCEPTION 'approval % identity, position and role are immutable', OLD.id
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.decision IS DISTINCT FROM OLD.decision THEN
        IF OLD.decision IN ('approved', 'rejected', 'changes_requested', 'skipped') THEN
            RAISE EXCEPTION 'approval % is already final (%)', OLD.id, OLD.decision
                USING ERRCODE = 'check_violation';
        END IF;

        IF NEW.decision IN ('approved', 'rejected', 'changes_requested')
           AND OLD.decision <> 'pending' THEN
            RAISE EXCEPTION 'approval % cannot move from % to %',
                OLD.id, OLD.decision, NEW.decision
                USING ERRCODE = 'check_violation';
        END IF;

        IF NEW.decision IN ('approved', 'rejected', 'changes_requested') THEN
            IF NEW.decided_by IS NULL THEN
                RAISE EXCEPTION 'approval % needs decided_by', OLD.id
                    USING ERRCODE = 'check_violation';
            END IF;
            -- Role authority is checked where the decision is written, so the
            -- database refuses a finance user deciding a legal step even when
            -- the API is bypassed.
            SELECT role INTO decider_role FROM users WHERE id = NEW.decided_by;
            IF decider_role IS NULL THEN
                RAISE EXCEPTION 'approval % decider % does not exist', OLD.id, NEW.decided_by
                    USING ERRCODE = 'check_violation';
            END IF;
            IF decider_role <> NEW.required_role AND decider_role <> 'admin' THEN
                RAISE EXCEPTION 'user role % cannot decide % step on approval %',
                    decider_role, NEW.required_role, OLD.id
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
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

_SQL_0015 = FUNCTION_SQL.replace(
    """            -- Role authority is checked where the decision is written, so the
            -- database refuses a finance user deciding a legal step even when
            -- the API is bypassed.
            SELECT role INTO decider_role FROM users WHERE id = NEW.decided_by;
            IF decider_role IS NULL THEN
                RAISE EXCEPTION 'approval % decider % does not exist', OLD.id, NEW.decided_by
                    USING ERRCODE = 'check_violation';
            END IF;
            IF decider_role <> NEW.required_role AND decider_role <> 'admin' THEN
                RAISE EXCEPTION 'user role % cannot decide % step on approval %',
                    decider_role, NEW.required_role, OLD.id
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
""",
    "",
).replace("    decider_role text;\n", "")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(FUNCTION_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(_SQL_0015)
