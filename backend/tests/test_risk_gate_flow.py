"""HTTP tests for the served version binding and risk gate (migration 0030).

The three rules under test:

* R1: a step can be approved only when it is bound to the contract's current
  version; uploading a new version while approval is running restarts the
  chain on the new version.
* R2: the final step cannot be approved while the contract has an open critical
  finding.
* R3: an admin (not the contract owner) can record an append-only override with
  a reason; the override unblocks the final step and writes one audit entry.

These tests need DATABASE_URL (PostgreSQL with migration 0030 applied). They
create probe rows. The contract that receives an override is left in the
database: overrides are append-only, so it cannot be deleted.
"""
import io
import os
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class RiskGateFlowTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from app.core.security import hash_password
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.models import ApprovalWorkflow, User

        self.db = SessionLocal()
        self.client = TestClient(app)
        tag = uuid.uuid4().hex[:8]
        self.password = "Probe1234!"
        self.users = {}
        for role, email in (
            ("legal", "gate-probe-legal@example.com"),
            ("manager", "gate-probe-manager@example.com"),
            ("admin", "gate-probe-admin@example.com"),
            ("contract_user", "gate-probe-owner@example.com"),
        ):
            user = self.db.query(User).filter(User.email == email).first()
            if user is not None:
                user.hashed_password = hash_password(self.password)
                user.role = role
                user.is_active = True
            else:
                user = User(
                    email=email, full_name=f"Gate probe {role}", role=role,
                    hashed_password=hash_password(self.password), is_active=True,
                )
                self.db.add(user)
            self.users[role] = user
        self.db.flush()

        self.workflow = ApprovalWorkflow(
            name=f"gate-probe-flow-{tag}",
            definition={"steps": [
                {"name": "Legal Review", "role": "legal"},
                {"name": "Manager Review", "role": "manager"},
            ]},
        )
        self.db.add(self.workflow)
        self.db.commit()
        self.keep_contracts = []
        self.tokens = {role: self._login(u.email) for role, u in self.users.items()}

    def tearDown(self):
        from app.models.models import Contract

        for contract in self.keep_contracts:
            try:
                self.db.query(Contract).filter(Contract.id == contract.id).delete()
                self.db.commit()
            except Exception:
                self.db.rollback()
                # Append-only override rows keep this probe contract (expected).
        self.db.close()

    def _login(self, email):
        response = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": self.password},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    def _auth(self, role):
        return {"Authorization": f"Bearer {self.tokens[role]}"}

    def _make_contract(self, status="pending_approval", roles=("legal",),
                       critical=False, with_approvals=True):
        """Create a contract with v1; optionally add approvals bound to v1."""
        from app.models.experimental import ApprovalVersionBinding
        from app.models.models import (
            Approval, Contract, ContractVersion, RiskFinding,
        )

        tag = uuid.uuid4().hex[:8]
        contract = Contract(
            title=f"Risk gate test {tag}", contract_number=f"GATE-{tag}",
            contract_type="service", status=status,
            lifecycle_status="in_approval" if with_approvals else "draft",
            analysis_status="completed", approval_status="pending",
            risk_level="critical" if critical else "low",
            owner_id=self.users["contract_user"].id,
        )
        self.db.add(contract)
        self.db.flush()
        version = ContractVersion(
            contract_id=contract.id, version_number=1, version_label="initial",
            storage_key=f"test/{contract.id}/v1.txt", original_filename="test.txt",
            mime_type="text/plain", size_bytes=1, sha256_hash="0" * 64,
            created_by=self.users["contract_user"].id,
        )
        self.db.add(version)
        self.db.flush()
        if critical:
            self.db.add(RiskFinding(
                contract_id=contract.id, version_id=version.id,
                finding_type="rule:unlimited_liability", severity="critical",
                title="Unlimited liability", description="No liability cap.",
                review_status="open",
            ))
        approvals = []
        if with_approvals:
            for index, role in enumerate(roles):
                ap = Approval(
                    contract_id=contract.id, workflow_id=self.workflow.id,
                    step_index=index, step_name=f"Step {index}", required_role=role,
                    decision="pending" if index == 0 else "not_started",
                    due_at=datetime.now(timezone.utc) + timedelta(hours=48),
                )
                self.db.add(ap)
                approvals.append(ap)
            self.db.flush()
            for ap in approvals:
                self.db.add(ApprovalVersionBinding(
                    approval_id=ap.id, contract_id=contract.id,
                    version_id=version.id, version_number=1,
                    version_sha256=version.sha256_hash,
                ))
        self.db.commit()
        self.keep_contracts.append(contract)
        return contract, version, approvals

    def _current_approvals(self, contract):
        from app.models.models import Approval

        return (self.db.query(Approval)
                .filter(Approval.contract_id == contract.id,
                        Approval.superseded_at.is_(None))
                .order_by(Approval.step_index.asc()).all())

    def test_submit_creates_a_binding_for_each_step(self):
        from app.models.experimental import ApprovalVersionBinding
        from app.models.models import ContractVersion

        contract, version, _ = self._make_contract(
            status="draft", with_approvals=False)
        response = self.client.post(
            f"/api/v1/contracts/{contract.id}/submit-for-approval",
            headers=self._auth("contract_user"),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.db.expire_all()
        steps = self._current_approvals(contract)
        current = (self.db.query(ContractVersion)
                   .filter(ContractVersion.contract_id == contract.id)
                   .order_by(ContractVersion.version_number.desc()).first())
        self.assertGreaterEqual(len(steps), 1)
        self.assertEqual(steps[0].decision, "pending")
        for step in steps:
            binding = (self.db.query(ApprovalVersionBinding)
                       .filter(ApprovalVersionBinding.approval_id == step.id)
                       .first())
            self.assertIsNotNone(binding, f"step {step.step_index} has no binding")
            self.assertEqual(str(binding.version_id), str(current.id))

    def test_stale_version_is_blocked_until_rebound(self):
        from app.models.experimental import ApprovalVersionBinding
        from app.models.models import ContractVersion

        contract, version, approvals = self._make_contract()
        # A newer version appears without a workflow restart: the binding is stale.
        v2 = ContractVersion(
            contract_id=contract.id, version_number=2, version_label="amendment",
            storage_key=f"test/{contract.id}/v2.txt", original_filename="test2.txt",
            mime_type="text/plain", size_bytes=1, sha256_hash="1" * 64,
            created_by=self.users["contract_user"].id,
        )
        self.db.add(v2)
        self.db.commit()
        response = self.client.post(
            f"/api/v1/approvals/{approvals[0].id}/decide",
            headers=self._auth("legal"),
            json={"decision": "approved", "comments": "looks fine"},
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["error"], "STALE_VERSION")

        binding = (self.db.query(ApprovalVersionBinding)
                   .filter(ApprovalVersionBinding.approval_id == approvals[0].id)
                   .first())
        binding.version_id = v2.id
        binding.version_number = 2
        binding.version_sha256 = v2.sha256_hash
        self.db.commit()
        response = self.client.post(
            f"/api/v1/approvals/{approvals[0].id}/decide",
            headers=self._auth("legal"),
            json={"decision": "approved", "comments": "looks fine"},
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_open_critical_blocks_final_step_and_admin_override_unblocks(self):
        from sqlalchemy import text

        contract, _version, approvals = self._make_contract(critical=True)
        response = self.client.post(
            f"/api/v1/approvals/{approvals[0].id}/decide",
            headers=self._auth("legal"),
            json={"decision": "approved", "comments": "approved with critical risk"},
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["error"], "BLOCKING_RISK")

        finding_id = self.db.execute(
            text("SELECT id FROM risk_findings WHERE contract_id=:cid "
                 "AND severity='critical'"),
            {"cid": str(contract.id)},
        ).scalar()

        # A non-admin cannot override.
        response = self.client.post(
            f"/api/v1/governance/risks/{finding_id}/override",
            headers=self._auth("legal"),
            json={"reason": "legal tries to override"},
        )
        self.assertEqual(response.status_code, 403, response.text)

        # Admin override needs a reason.
        response = self.client.post(
            f"/api/v1/governance/risks/{finding_id}/override",
            headers=self._auth("admin"),
            json={"reason": ""},
        )
        self.assertEqual(response.status_code, 422, response.text)

        response = self.client.post(
            f"/api/v1/governance/risks/{finding_id}/override",
            headers=self._auth("admin"),
            json={"reason": "board accepted the liability exposure"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        override = response.json()
        self.assertEqual(override["reason"], "board accepted the liability exposure")

        # The override is append-only: a second override for the same finding is refused.
        response = self.client.post(
            f"/api/v1/governance/risks/{finding_id}/override",
            headers=self._auth("admin"),
            json={"reason": "second attempt"},
        )
        self.assertEqual(response.status_code, 409, response.text)

        # The override entry is in the audit chain and the chain still verifies.
        audit_count = self.db.execute(
            text("SELECT count(*) FROM audit_log WHERE action='risk_override.created' "
                 "AND payload->>'override_id' = :oid"),
            {"oid": str(override["id"])},
        ).scalar()
        self.assertEqual(audit_count, 1)
        verify = self.client.get("/api/v1/audit/verify", headers=self._auth("admin"))
        self.assertEqual(verify.status_code, 200, verify.text)
        self.assertTrue(verify.json()["valid"], verify.text)

        response = self.client.post(
            f"/api/v1/approvals/{approvals[0].id}/decide",
            headers=self._auth("legal"),
            json={"decision": "approved", "comments": "override recorded"},
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_new_version_restarts_chain_on_the_new_version(self):
        from app.models.experimental import ApprovalVersionBinding
        from app.models.models import ContractVersion

        contract, _v1, approvals = self._make_contract(roles=("legal", "manager"))
        response = self.client.post(
            f"/api/v1/contracts/{contract.id}/versions",
            headers=self._auth("contract_user"),
            files={"file": ("amendment.txt", io.BytesIO(b"AMENDMENT\n\n1. Updated term.\n"),
                            "text/plain")},
            data={"force_duplicate": "true", "auto_detect_ai": "false"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.db.expire_all()
        v2 = (self.db.query(ContractVersion)
              .filter(ContractVersion.contract_id == contract.id)
              .order_by(ContractVersion.version_number.desc()).first())
        self.assertEqual(v2.version_number, 2)

        steps = self._current_approvals(contract)
        self.assertEqual(len(steps), 2)
        for step in steps:
            self.assertNotIn(step.id, [a.id for a in approvals])
            binding = (self.db.query(ApprovalVersionBinding)
                       .filter(ApprovalVersionBinding.approval_id == step.id)
                       .first())
            self.assertIsNotNone(binding)
            self.assertEqual(str(binding.version_id), str(v2.id))

        response = self.client.post(
            f"/api/v1/approvals/{steps[0].id}/decide",
            headers=self._auth("legal"),
            json={"decision": "approved", "comments": "approve new version"},
        )
        self.assertEqual(response.status_code, 200, response.text)


if __name__ == "__main__":
    unittest.main()
