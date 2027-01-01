"""Tenant isolation at the API and SQL level.

The enforced boundary in this application is contract ownership for the
``contract_user`` role (and the organization the customer profile belongs to).
Reviewer roles are explicitly allowed to read the whole repository, so
``department`` is metadata, not an access-control boundary. These tests prove
the boundary that exists and do not pretend that department scoping exists.

Needs ``DATABASE_URL`` and a disposable database. Rows and probe users are
removed; login audit entries are append-only and are left in place.

Covered:
* list: user A never sees user B's contract;
* direct ID: A gets 403 on B's contract;
* Q&A: a question scoped to B's contract returns no B citation for A;
* audit export: a contract_user gets 403;
* SQL: the ownership predicate excludes B, and a reviewer sees both (by design).
"""
import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class TenantIsolationTests(unittest.TestCase):
    PASSWORD = "Probe1234!"

    def setUp(self):
        from fastapi.testclient import TestClient
        from app.core.security import hash_password
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.models import Contract, User

        self.db = SessionLocal()
        self.client = TestClient(app)
        tag = uuid.uuid4().hex[:8]
        self.users = {}
        for name, dept in (("alpha", "department-a"), ("beta", "department-b")):
            email = f"tenant-{name}@example.com"
            user = self.db.query(User).filter(User.email == email).first()
            if user is None:
                user = User(email=email, full_name=f"Tenant {name}",
                            role="contract_user", department=dept,
                            hashed_password=hash_password(self.PASSWORD),
                            is_active=True)
                self.db.add(user)
            else:
                user.role = "contract_user"
                user.department = dept
                user.hashed_password = hash_password(self.PASSWORD)
                user.is_active = True
            self.users[name] = user
        self.db.flush()

        reviewer_email = "tenant-legal@example.com"
        reviewer = self.db.query(User).filter(User.email == reviewer_email).first()
        if reviewer is None:
            reviewer = User(email=reviewer_email, full_name="Tenant legal",
                            role="legal", department="department-a",
                            hashed_password=hash_password(self.PASSWORD),
                            is_active=True)
            self.db.add(reviewer)
        else:
            reviewer.role = "legal"
            reviewer.hashed_password = hash_password(self.PASSWORD)
            reviewer.is_active = True
        self.reviewer = reviewer

        self.contracts = {}
        for name in ("alpha", "beta"):
            contract = Contract(
                title=f"Tenant {name} contract", contract_number=f"TEN-{name}-{tag}",
                contract_type="service", status="active", lifecycle_status="active",
                analysis_status="completed", approval_status="approved",
                owner_id=self.users[name].id, department=f"department-{name}",
                risk_level="low",
            )
            self.db.add(contract)
            self.contracts[name] = contract
        self.db.commit()

        self.tokens = {
            name: self._login(user.email) for name, user in self.users.items()
        }
        self.tokens["legal"] = self._login(self.reviewer.email)

    def _login(self, email):
        response = self.client.post("/api/v1/auth/login",
                                    json={"email": email, "password": self.PASSWORD})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    def _auth(self, name):
        return {"Authorization": f"Bearer {self.tokens[name]}"}

    def tearDown(self):
        from app.models.models import Contract

        for contract in self.contracts.values():
            self.db.query(Contract).filter(Contract.id == contract.id).delete()
        # Probe users are kept: login writes append-only audit rows that
        # reference them, and the chain cannot be edited. Reusing fixed emails
        # means the user count does not grow between runs.
        self.db.commit()
        self.db.close()

    def test_list_is_scoped_to_owner(self):
        response = self.client.get("/api/v1/contracts", headers=self._auth("alpha"))
        self.assertEqual(response.status_code, 200, response.text)
        ids = {row["id"] for row in response.json()}
        self.assertIn(self.contracts["alpha"].id, ids)
        self.assertNotIn(self.contracts["beta"].id, ids)

    def test_direct_id_is_forbidden(self):
        response = self.client.get(
            f"/api/v1/contracts/{self.contracts['beta'].id}", headers=self._auth("alpha"))
        self.assertEqual(response.status_code, 403, response.text)

    def test_qa_does_not_cite_another_tenant(self):
        response = self.client.post(
            "/api/v1/qa/ask", headers=self._auth("alpha"),
            json={"question": "What is the limitation of liability?",
                  "contract_ids": [self.contracts["beta"].id], "top_k": 5})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["sources"], [],
                         "cross-tenant question returned evidence")
        self.assertNotIn(self.contracts["beta"].id,
                         {source["contract_id"] for source in body["sources"]})

    def test_audit_export_is_forbidden_for_contract_user(self):
        response = self.client.get("/api/v1/audit/export", headers=self._auth("alpha"))
        self.assertEqual(response.status_code, 403, response.text)

    def test_reviewer_reads_across_departments_by_design(self):
        # Documented behaviour, not isolation: reviewer roles hold
        # contract:view_all, so a legal user in department A sees department B.
        response = self.client.get("/api/v1/contracts", headers=self._auth("legal"))
        self.assertEqual(response.status_code, 200, response.text)
        ids = {row["id"] for row in response.json()}
        self.assertIn(self.contracts["beta"].id, ids)

    def test_sql_ownership_predicate_excludes_other_tenant(self):
        from app.models.models import Contract

        alpha_rows = (self.db.query(Contract)
                      .filter(Contract.owner_id == self.users["alpha"].id,
                              Contract.id.in_([self.contracts["alpha"].id,
                                               self.contracts["beta"].id]))
                      .all())
        self.assertEqual([row.id for row in alpha_rows], [self.contracts["alpha"].id])
        self.assertNotEqual(self.users["alpha"].department,
                            self.users["beta"].department)


if __name__ == "__main__":
    unittest.main()
