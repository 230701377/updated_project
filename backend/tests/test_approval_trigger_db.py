"""Database trigger tests for approval transitions.

Two layers:

* a static check of migration 0014, so the trigger cannot silently revert to
  ``UPDATE OF decision`` or lose the INSERT guard;
* a live PostgreSQL check, skipped unless ``DATABASE_URL`` is set, that attempts
  forged inserts and illegal updates with raw SQL and asserts the trigger
  refuses them.

The live part never commits: it works inside a transaction that is rolled back.
"""
import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MIGRATION = (Path(__file__).resolve().parents[1] / "alembic" / "versions"
             / "0014_approval_trigger_hardening.py").read_text(encoding="utf-8")


DELETE_MIGRATION = (Path(__file__).resolve().parents[1] / "alembic" / "versions"
                    / "0017_approval_delete_guard.py").read_text(encoding="utf-8")

HARDENING_MIGRATION = (Path(__file__).resolve().parents[1] / "alembic" / "versions"
                       / "0019_approval_truncate_and_delete_hardening.py").read_text(encoding="utf-8")

COMMENT_MIGRATION = (Path(__file__).resolve().parents[1] / "alembic" / "versions"
                     / "0025_approval_comment_required.py").read_text(encoding="utf-8")


class DeleteGuardMigrationTests(unittest.TestCase):
    def test_before_delete_trigger_exists(self):
        self.assertIn("BEFORE DELETE ON approvals", DELETE_MIGRATION)

    def test_decided_rows_and_later_decisions_are_protected(self):
        self.assertIn("OLD.decision <> 'pending'", DELETE_MIGRATION)
        self.assertIn("a later step already has a decision", DELETE_MIGRATION)

    def test_contract_cascade_is_allowed(self):
        self.assertIn("FROM contracts WHERE id = OLD.contract_id", DELETE_MIGRATION)

    def test_resubmission_columns_exist(self):
        self.assertIn("superseded_at", DELETE_MIGRATION)
        self.assertIn("uq_approvals_current_step", DELETE_MIGRATION)


class HardeningMigrationTests(unittest.TestCase):
    def test_truncate_trigger_blocks_approvals(self):
        self.assertIn("BEFORE TRUNCATE ON approvals", HARDENING_MIGRATION)

    def test_every_delete_is_refused_while_contract_exists(self):
        self.assertIn("cannot be deleted; resubmission marks the chain superseded",
                      HARDENING_MIGRATION)

    def test_decider_and_time_are_immutable_after_decision(self):
        self.assertIn("decider and decision time are immutable", HARDENING_MIGRATION)
        self.assertIn("NEW.decided_by IS DISTINCT FROM OLD.decided_by", HARDENING_MIGRATION)
        self.assertIn("NEW.decided_at IS DISTINCT FROM OLD.decided_at", HARDENING_MIGRATION)


class CommentRequiredMigrationTests(unittest.TestCase):
    def test_comment_check_covers_reject_and_change_request(self):
        self.assertIn("NEW.decision IN ('rejected', 'changes_requested')", COMMENT_MIGRATION)
        self.assertIn("NEW.comments IS NULL OR btrim(NEW.comments) = ''", COMMENT_MIGRATION)
        self.assertIn("needs a non-empty comment", COMMENT_MIGRATION)

    def test_previous_rules_are_kept(self):
        for rule in ("is already final", "cannot activate", "cannot move from",
                     "decider and decision time are immutable"):
            self.assertIn(rule, COMMENT_MIGRATION)


class MigrationTextTests(unittest.TestCase):
    def test_trigger_covers_insert_and_every_update(self):
        upgrade_body = MIGRATION.split("def upgrade")[1].split("def downgrade")[0]
        self.assertIn("BEFORE INSERT OR UPDATE ON approvals", upgrade_body)
        self.assertNotIn("UPDATE OF decision", upgrade_body)

    def test_insert_cannot_be_born_final(self):
        self.assertIn("NEW.decision NOT IN ('not_started', 'pending')", MIGRATION)

    def test_identity_columns_are_immutable(self):
        for column in ("NEW.contract_id", "NEW.workflow_id", "NEW.step_index",
                       "NEW.required_role"):
            self.assertIn(column, MIGRATION.split("IF TG_OP = 'INSERT'")[1])

    def test_previous_rules_are_kept(self):
        for rule in ("is already final", "cannot activate", "cannot move from"):
            self.assertIn(rule, MIGRATION)


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class LiveTriggerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg2

        from app.core.config import settings

        cls.dsn = settings.DATABASE_URL.replace("+psycopg2", "").replace(
            "postgresql+psycopg2", "postgresql")
        cls.conn = psycopg2.connect(cls.dsn)
        cls.conn.autocommit = False
        with cls.conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_triggerdef(oid) FROM pg_trigger "
                "WHERE tgname = 'trg_enforce_approval_transition'"
            )
            row = cur.fetchone()
            if row is None:
                cls.conn.rollback()
                raise unittest.SkipTest("approval trigger is not installed")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "conn", None) is not None:
            cls.conn.rollback()
            cls.conn.close()

    def _user_for_role(self, cur, role):
        """Return a user id for the role; create a probe user inside the
        open transaction if the database has none (fresh CI database)."""
        cur.execute("SELECT id FROM users WHERE role=%s LIMIT 1", (role,))
        row = cur.fetchone()
        if row is not None:
            return row[0]
        uid = str(uuid.uuid4())
        cur.execute(
            "INSERT INTO users (id, email, full_name, role, hashed_password, "
            "is_active, created_at, updated_at) "
            "VALUES (%s,%s,%s,%s,%s,true,now(),now())",
            (uid, f"trigger-probe-{role}-{uid[:8]}@example.com",
             f"Trigger probe {role}", role, "x"),
        )
        return uid

    def _probe(self):
        """Create one contract + version + workflow + 3 bound steps in the open transaction."""
        import json

        contract_id, workflow_id, version_id = (str(uuid.uuid4()), str(uuid.uuid4()),
                                                str(uuid.uuid4()))
        steps = []
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO contracts (id, title, contract_number, contract_type, status, "
                "lifecycle_status, analysis_status, approval_status, risk_level, created_at, updated_at) "
                "VALUES (%s,'Trigger test','TRG-TEST-' || %s,'service','pending_approval','in_approval',"
                "'completed','pending','low',now(),now())",
                (contract_id, contract_id[:8]),
            )
            creator = self._user_for_role(cur, "legal")
            cur.execute(
                "INSERT INTO contract_versions (id, contract_id, version_number, version_label, "
                "storage_key, original_filename, mime_type, size_bytes, sha256_hash, created_by, "
                "created_at) VALUES (%s,%s,1,'initial',%s,'test.txt','text/plain',1,%s,%s,now())",
                (version_id, contract_id, f"test/{contract_id}/v1.txt", "0" * 64, creator),
            )
            cur.execute(
                "INSERT INTO approval_workflows (id, name, definition, is_default, is_active, "
                "created_at, updated_at) VALUES (%s,%s,%s,false,true,now(),now())",
                (workflow_id, f"test-flow-{workflow_id[:8]}",
                 json.dumps({"steps": [{"name": f"S{i}", "role": r} for i, r in
                                       enumerate(("legal", "manager", "finance"))]})),
            )
            for index, decision in enumerate(("pending", "not_started", "not_started")):
                step_id = str(uuid.uuid4())
                cur.execute(
                    "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
                    "required_role, decision, sla_hours, due_at, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,48,now(),now())",
                    (step_id, contract_id, workflow_id, index, f"S{index}",
                     ("legal", "manager", "finance")[index], decision),
                )
                # Migration 0030: approved steps need a binding to the current version.
                cur.execute(
                    "INSERT INTO approval_version_bindings (id, approval_id, contract_id, "
                    "version_id, version_number, version_sha256, bound_at) "
                    "VALUES (%s,%s,%s,%s,1,%s,now())",
                    (str(uuid.uuid4()), step_id, contract_id, version_id, "0" * 64),
                )
                steps.append(step_id)
        return contract_id, workflow_id, steps

    def _expect_rejected(self, sql, params=()):
        import psycopg2

        with self.conn.cursor() as cur:
            cur.execute("SAVEPOINT t")
            with self.assertRaises(psycopg2.Error):
                cur.execute(sql, params)
            cur.execute("ROLLBACK TO SAVEPOINT t")

    def test_forged_inserts_and_illegal_updates_are_rejected(self):
        contract_id, workflow_id, steps = self._probe()
        step0, step1, step2 = steps

        self._expect_rejected(
            "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
            "required_role, decision, sla_hours, due_at, created_at) "
            "VALUES (%s,%s,%s,1,'Forged','manager','pending',48,now(),now())",
            (str(uuid.uuid4()), contract_id, workflow_id),
        )
        self._expect_rejected(
            "INSERT INTO approvals (id, contract_id, workflow_id, step_index, step_name, "
            "required_role, decision, sla_hours, due_at, decided_at, created_at) "
            "VALUES (%s,%s,%s,3,'Forged','finance','approved',48,now(),now(),now())",
            (str(uuid.uuid4()), contract_id, workflow_id),
        )
        self._expect_rejected("UPDATE approvals SET decision='pending' WHERE id=%s", (step2,))
        self._expect_rejected("UPDATE approvals SET decision='approved' WHERE id=%s", (step1,))
        self._expect_rejected("UPDATE approvals SET step_index=9 WHERE id=%s", (step1,))

        # Legal transitions still pass. Since 0015 a final decision must name
        # its decider, and since 0016 that decider must hold the step role.
        with self.conn.cursor() as cur:
            legal = self._user_for_role(cur, "legal")
            manager = self._user_for_role(cur, "manager")
            cur.execute("UPDATE approvals SET decision='approved', decided_by=%s, "
                        "decided_at=now() WHERE id=%s", (legal, step0))
            cur.execute("UPDATE approvals SET decision='pending' WHERE id=%s", (step1,))
            cur.execute("UPDATE approvals SET decision='approved', decided_by=%s, "
                        "decided_at=now() WHERE id=%s", (manager, step1))
        self._expect_rejected("UPDATE approvals SET decision='pending' WHERE id=%s", (step0,))
        self._expect_rejected("UPDATE approvals SET decision='approved', decided_by=%s, "
                              "decided_at=now() WHERE id=%s", (legal, step2))
        # Migration 0019: the decider of a final row is immutable.
        with self.conn.cursor() as cur:
            admin = self._user_for_role(cur, "admin")
        self._expect_rejected("UPDATE approvals SET decided_by=%s WHERE id=%s", (admin, step0))

        # DELETE guards. A decided row cannot be removed.
        self._expect_rejected("DELETE FROM approvals WHERE id=%s", (step1,))
        self._expect_rejected("DELETE FROM approvals WHERE id=%s", (step2,))
        # TRUNCATE is refused by the statement trigger.
        self._expect_rejected("TRUNCATE approvals")

        # Migration 0025: rejection and change request need a non-empty comment.
        comment_contract, _, comment_steps = self._probe()
        with self.conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE role='legal' LIMIT 1")
            legal = cur.fetchone()[0]
        self._expect_rejected(
            "UPDATE approvals SET decision='rejected', decided_by=%s, "
            "decided_at=now() WHERE id=%s", (legal, comment_steps[0]))
        self._expect_rejected(
            "UPDATE approvals SET decision='changes_requested', decided_by=%s, "
            "decided_at=now(), comments='   ' WHERE id=%s", (legal, comment_steps[0]))
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE approvals SET decision='rejected', decided_by=%s, "
                "decided_at=now(), comments='not acceptable' WHERE id=%s",
                (legal, comment_steps[0]))
        # The same rule holds for a change request with a real comment.
        cr_contract, _, cr_steps = self._probe()
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE approvals SET decision='changes_requested', decided_by=%s, "
                "decided_at=now(), comments='please fix payment terms' WHERE id=%s",
                (legal, cr_steps[0]))
            cur.execute("DELETE FROM contracts WHERE id=%s", (cr_contract,))
            cur.execute("DELETE FROM contracts WHERE id=%s", (comment_contract,))

        # A pending row also cannot be deleted while its contract exists
        # (migration 0019). Deleting the whole contract is still possible: the
        # cascade runs after the parent row is gone, so the guard treats it as
        # record deletion.
        pending_contract, _, pending_steps = self._probe()
        self._expect_rejected("DELETE FROM approvals WHERE id=%s", (pending_steps[0],))
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM contracts WHERE id=%s", (pending_contract,))
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM contracts WHERE id=%s", (contract_id,))


if __name__ == "__main__":
    unittest.main()
