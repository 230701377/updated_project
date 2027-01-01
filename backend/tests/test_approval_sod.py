"""Separation-of-duties tests: one person, one decision per contract.

Application layer: ``decide`` raises ``SeparationOfDutiesError`` when the same
user already decided another step of the contract.

Database layer: the partial unique index ``uq_approvals_contract_decider``
refuses a second row with the same ``(contract_id, decided_by)`` even when the
statement comes from raw SQL.

The live tests need DATABASE_URL and never leave rows behind.
"""
import os
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.workflow.engine import SeparationOfDutiesError  # noqa: E402


class ErrorContractTests(unittest.TestCase):
    def test_error_is_a_workflow_error_with_a_clear_message(self):
        from app.services.workflow.engine import WorkflowError

        error = SeparationOfDutiesError("x already decided 'Legal Review' on this contract.")
        self.assertIsInstance(error, WorkflowError)
        self.assertIn("already decided", str(error))

    def test_api_maps_the_error_to_409(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "app" / "api" / "v1"
                  / "approvals.py").read_text(encoding="utf-8")
        self.assertIn("SeparationOfDutiesError", source)
        self.assertIn("SEPARATION_OF_DUTIES", source)
        self.assertIn("status_code=409", source)

    def test_engine_sets_decided_by(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "app" / "services"
                  / "workflow" / "engine.py").read_text(encoding="utf-8")
        self.assertIn("approval.decided_by = actor_id", source)

    def test_migration_creates_the_partial_unique_index(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "alembic" / "versions"
                  / "0015_approval_sod.py").read_text(encoding="utf-8")
        self.assertIn("uq_approvals_contract_decider", source)
        self.assertIn("WHERE decided_by IS NOT NULL", source)


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class LiveSeparationOfDutiesTests(unittest.TestCase):
    def setUp(self):
        from app.db.session import SessionLocal
        from app.models.models import Approval, ApprovalWorkflow, Contract, User

        self.db = SessionLocal()
        self.user = self.db.query(User).filter(User.email == "admin@acme.io").first()
        self.legal = self.db.query(User).filter(User.email == "legal@acme.io").first()
        if self.user is None or self.legal is None:
            self.skipTest("seed users missing")
        tag = uuid.uuid4().hex[:8]
        self.contracts = []
        self.workflow = ApprovalWorkflow(name=f"sod-flow-{tag}", definition={"steps": [
            {"name": "Legal Review", "role": "legal"},
            {"name": "Manager Review", "role": "manager"},
        ]})
        self.db.add(self.workflow)
        from app.models.models import ContractVersion
        from app.models.experimental import ApprovalVersionBinding

        for index in range(2):
            contract = Contract(
                title=f"SoD test {tag}-{index}", contract_number=f"SOD-{tag}-{index}",
                contract_type="service", status="pending_approval",
                lifecycle_status="in_approval", analysis_status="completed",
                approval_status="pending", risk_level="low",
            )
            self.db.add(contract)
            self.db.flush()
            version = ContractVersion(
                contract_id=contract.id, version_number=1, version_label="initial",
                storage_key=f"test/{contract.id}/v1.txt", original_filename="test.txt",
                mime_type="text/plain", size_bytes=1, sha256_hash="0" * 64,
                created_by=self.legal.id,
            )
            self.db.add(version)
            self.db.flush()
            steps = []
            for step, (name, role) in enumerate((("Legal Review", "legal"),
                                                 ("Manager Review", "manager"))):
                ap = Approval(
                    contract_id=contract.id, workflow_id=self.workflow.id, step_index=step,
                    step_name=name, required_role=role,
                    decision="pending" if step == 0 else "not_started",
                    due_at=datetime.now(timezone.utc) + timedelta(hours=48),
                )
                self.db.add(ap)
                steps.append(ap)
            self.db.flush()
            for ap in steps:
                self.db.add(ApprovalVersionBinding(
                    approval_id=ap.id, contract_id=contract.id,
                    version_id=version.id, version_number=version.version_number,
                    version_sha256=version.sha256_hash,
                ))
            self.contracts.append(contract)
        self.db.commit()

    def tearDown(self):
        from app.models.models import Approval, Contract

        for contract in self.contracts:
            # Deleting the contract cascades to its approvals. Migration 0017
            # refuses a direct DELETE of a decided approval row.
            self.db.query(Contract).filter(Contract.id == contract.id).delete()
        self.db.query(type(self.workflow)).filter(
            type(self.workflow).id == self.workflow.id).delete()
        self.db.commit()
        self.db.close()

    def test_resubmission_supersedes_instead_of_deleting(self):
        from app.services.workflow.engine import start_workflow

        contract = self.contracts[0]
        start_workflow(self.db, contract, self.user, self.workflow)
        self.db.commit()
        from app.models.models import Approval

        rows = (self.db.query(Approval)
                .filter(Approval.contract_id == contract.id).all())
        current = [r for r in rows if r.superseded_at is None]
        superseded = [r for r in rows if r.superseded_at is not None]
        self.assertEqual(len(current), 2)
        self.assertEqual(len(superseded), 2)
        # History is kept, not removed.
        self.assertEqual(len(rows), 4)

    def test_engine_source_does_not_delete_the_chain(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "app" / "services"
                  / "workflow" / "engine.py").read_text(encoding="utf-8")
        self.assertIn("superseded_at", source)
        self.assertNotIn("filter(Approval.contract_id == contract.id).delete()", source)

    def _steps(self, contract):
        from app.models.models import Approval

        return (self.db.query(Approval).filter(Approval.contract_id == contract.id)
                .order_by(Approval.step_index.asc()).all())

    def test_second_decision_by_same_user_is_refused(self):
        from app.services.workflow.engine import decide

        first_contract = self.contracts[0]
        steps = self._steps(first_contract)
        decide(self.db, steps[0], self.user, "approved", None)
        self.db.commit()
        steps = self._steps(first_contract)
        self.assertEqual(steps[0].decided_by, self.user.id)
        with self.assertRaises(SeparationOfDutiesError):
            decide(self.db, steps[1], self.user, "approved", None)
        self.db.rollback()

    def test_different_users_may_decide_different_steps(self):
        from app.services.workflow.engine import decide

        steps = self._steps(self.contracts[0])
        decide(self.db, steps[0], self.legal, "approved", None)
        self.db.commit()
        steps = self._steps(self.contracts[0])
        decide(self.db, steps[1], self.user, "approved", "manager decision")
        self.db.commit()
        steps = self._steps(self.contracts[0])
        self.assertEqual({s.decided_by for s in steps}, {self.legal.id, self.user.id})

    def test_database_refuses_the_same_decider_twice(self):
        import psycopg2

        steps = self._steps(self.contracts[0])
        with psycopg2.connect(os.environ["DATABASE_URL"].replace("+psycopg2", "")) as conn:
            with conn.cursor() as cur:
                # Migration 0030: an approved step needs a binding to the
                # current version (setUp binds both steps to v1).
                cur.execute("UPDATE approvals SET decided_by=%s, decision='approved', "
                            "decided_at=now() WHERE id=%s", (self.user.id, str(steps[0].id)))
                # Step 1 must be active first, otherwise the ordering rule fires
                # before the decider index can.
                cur.execute("UPDATE approvals SET decision='pending' WHERE id=%s",
                            (str(steps[1].id),))
                with self.assertRaises(psycopg2.errors.UniqueViolation):
                    cur.execute("UPDATE approvals SET decided_by=%s, decision='approved', "
                                "decided_at=now() WHERE id=%s", (self.user.id, str(steps[1].id)))
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
