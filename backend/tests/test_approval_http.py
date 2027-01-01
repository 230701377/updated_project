"""HTTP-level approval authorization tests.

These call the real FastAPI application through ``TestClient``: login, routing,
dependency injection, the workflow engine and the exception-to-HTTP mapping all
run. They are not unit tests of ``can_decide_step``.

Two responses are captured and written to
``results/task-1.3-sod/http_responses.json``:

* a wrong-role user approving an active step -> 403 FORBIDDEN;
* the same admin deciding a second step of one contract -> 409
  SEPARATION_OF_DUTIES.

The tests need DATABASE_URL and clean up their own probe rows.
"""
import json
import os
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OUT = (Path(__file__).resolve().parents[2] / "results" / "task-1.3-sod"
       / "http_responses.json")


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class ApprovalHttpTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from app.core.security import hash_password
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.models import Approval, ApprovalWorkflow, Contract, User

        self.db = SessionLocal()
        self.client = TestClient(app)
        tag = uuid.uuid4().hex[:8]
        self.password = "Probe1234!"
        self.users = {}
        for role in ("legal", "manager", "admin"):
            email = f"http-probe-{role}@example.com"
            existing = self.db.query(User).filter(User.email == email).first()
            if existing is not None:
                existing.hashed_password = hash_password(self.password)
                existing.role = role
                existing.is_active = True
                self.users[role] = existing
            else:
                user = User(
                    email=email,
                    full_name=f"HTTP probe {role}",
                    role=role,
                    hashed_password=hash_password(self.password),
                    is_active=True,
                )
                self.db.add(user)
                self.users[role] = user
        self.db.flush()

        self.workflow = ApprovalWorkflow(
            name=f"http-probe-flow-{tag}",
            definition={"steps": [
                {"name": "Legal Review", "role": "legal"},
                {"name": "Manager Review", "role": "manager"},
            ]},
        )
        self.db.add(self.workflow)
        self.db.flush()

        self.contracts = []
        self.contracts.append(self._contract(
            f"HTTP wrong-role {tag}", f"HTTP-WR-{tag}", ("manager", "finance")))
        self.contracts.append(self._contract(
            f"HTTP SoD {tag}", f"HTTP-SOD-{tag}", ("admin", "admin")))
        self.contracts.append(self._contract(
            f"HTTP comment {tag}", f"HTTP-CMT-{tag}", ("legal", "manager")))
        self.db.commit()

        self.tokens = {
            role: self._login(user.email) for role, user in self.users.items()
        }

    def _contract(self, title, number, roles):
        from app.models.models import Approval, Contract, ContractVersion
        from app.models.experimental import ApprovalVersionBinding

        contract = Contract(
            title=title, contract_number=number, contract_type="service",
            status="pending_approval", lifecycle_status="in_approval",
            analysis_status="completed", approval_status="pending",
            risk_level="low",
        )
        self.db.add(contract)
        self.db.flush()
        version = ContractVersion(
            contract_id=contract.id, version_number=1, version_label="initial",
            storage_key=f"test/{contract.id}/v1.txt", original_filename="test.txt",
            mime_type="text/plain", size_bytes=1, sha256_hash="0" * 64,
            created_by=self.users["admin"].id,
        )
        self.db.add(version)
        self.db.flush()
        approvals = []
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
                version_id=version.id, version_number=version.version_number,
                version_sha256=version.sha256_hash,
            ))
        return contract

    def _login(self, email):
        response = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": self.password},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    def _auth(self, role):
        return {"Authorization": f"Bearer {self.tokens[role]}"}

    def _active_approval(self, contract):
        from app.models.models import Approval

        return (self.db.query(Approval)
                .filter(Approval.contract_id == contract.id, Approval.step_index == 0)
                .first())

    def tearDown(self):
        from app.models.models import Approval, ApprovalWorkflow, Contract, User

        for contract in self.contracts:
            # The cascade removes the approvals; migration 0017 refuses a
            # direct DELETE of a decided approval row.
            self.db.query(Contract).filter(Contract.id == contract.id).delete()
        self.db.query(ApprovalWorkflow).filter(
            ApprovalWorkflow.id == self.workflow.id).delete()
        # Probe users are reused across runs and not deleted: the audit chain
        # references them, and the chain is append-only.
        self.db.commit()
        self.db.close()

    def _save(self, payload):
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    def test_wrong_role_gets_403(self):
        contract = self.contracts[0]
        approval = self._active_approval(contract)
        response = self.client.post(
            f"/api/v1/approvals/{approval.id}/decide",
            headers=self._auth("legal"),
            json={"decision": "approved", "comments": "wrong role probe"},
        )
        self.assertEqual(response.status_code, 403, response.text)
        body = response.json()
        self.assertEqual(body["detail"]["error"], "FORBIDDEN")

        sod = self.client.post(
            f"/api/v1/approvals/{self._active_approval(self.contracts[1]).id}/decide",
            headers=self._auth("admin"),
            json={"decision": "approved", "comments": "first admin decision"},
        )
        self.assertEqual(sod.status_code, 200, sod.text)
        self.db.expire_all()
        second = (self.db.query(type(self._active_approval(contract)))
                  .filter_by(contract_id=self.contracts[1].id, step_index=1).first())
        sod2 = self.client.post(
            f"/api/v1/approvals/{second.id}/decide",
            headers=self._auth("admin"),
            json={"decision": "approved", "comments": "second admin decision"},
        )
        self.assertEqual(sod2.status_code, 409, sod2.text)
        self.assertEqual(sod2.json()["detail"]["error"], "SEPARATION_OF_DUTIES")

        self._save({
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "client": "fastapi.testclient.TestClient (in-process ASGI, full app stack)",
            "wrong_role": {"status": response.status_code, "body": body},
            "separation_of_duties": {"status": sod2.status_code, "body": sod2.json()},
        })


    def test_reject_and_change_request_require_comment(self):
        contract = self.contracts[2]
        approval = self._active_approval(contract)
        for decision in ("rejected", "changes_requested"):
            for comments in ("", "   ", None):
                response = self.client.post(
                    f"/api/v1/approvals/{approval.id}/decide",
                    headers=self._auth("legal"),
                    json={"decision": decision, "comments": comments},
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(response.json()["detail"]["error"], "COMMENT_REQUIRED")
        # A real comment is accepted and the database stores it.
        response = self.client.post(
            f"/api/v1/approvals/{approval.id}/decide",
            headers=self._auth("legal"),
            json={"decision": "rejected", "comments": "unacceptable liability cap"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.db.expire_all()
        row = self._active_approval(contract)
        self.assertEqual(row.decision, "rejected")
        self.assertEqual(row.comments, "unacceptable liability cap")


if __name__ == "__main__":
    unittest.main()
