"""Sprint 1: contract assignment must survive an unregistered assignee.

The rule under test: when an Admin provisions a contract for an email that has
no account yet, the uploader must NOT become the owner. The assignment is
queued in ``pending_contract_assignments`` and transferred exactly once when
that person registers (``POST /auth/users``) or signs in (``GET /auth/me``).

These tests run against the configured Postgres database, create their own
throwaway rows and delete them again. They skip themselves when the
``0010_pending_assignment`` migration has not been applied.
"""
import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text

PREFIX = "sprint1-"
PASSWORD = "Test1234!"

# Everything that must go before a test contract/user can be deleted. Each
# statement runs in its own transaction so one missing table cannot roll back
# the whole cleanup (Postgres aborts the transaction on the first error).
_CONTRACT_CHILD_DELETES = [
    "contract_tracking_events",
    "approvals",
    "notifications",
    "contract_versions",
    "contract_status_history",
    "pending_contract_assignments",
    "obligations",
    "clauses",
    "risk_findings",
    "ai_review_findings",
    "ai_review_reports",
    "contract_metadata",
    "contract_role_reviews",
]

_USER_CHILD_DELETES = [
    ("notifications", "user_id"),
    ("qa_sessions", "user_id"),
    ("customer_profiles", "user_id"),
    ("audit_log", "actor_id"),
    ("ai_review_findings", "reviewed_by"),
    ("ai_review_reports", "reviewed_by"),
    ("contract_role_reviews", "reviewer_id"),
    ("obligations", "owner_id"),
]


def purge_contracts_and_users(engine, contract_ids, user_ids):
    """Delete throwaway test rows in dependency order, per statement."""
    failures = []

    def run(statement, params):
        try:
            with engine.begin() as conn:
                conn.execute(text(statement), params)
        except Exception as exc:  # reported, never silently swallowed
            failures.append(f"{statement.split()[2] if len(statement.split()) > 2 else statement}: {exc.__class__.__name__}")

    for contract_id in contract_ids:
        for table in _CONTRACT_CHILD_DELETES:
            run(f"delete from {table} where contract_id = CAST(:id AS uuid)", {"id": contract_id})
        run("delete from audit_log where resource_id::text = :id", {"id": contract_id})
        run("delete from contracts where id = CAST(:id AS uuid)", {"id": contract_id})

    for user_id in user_ids:
        for table, column in _USER_CHILD_DELETES:
            run(f"delete from {table} where {column} = CAST(:id AS uuid)", {"id": user_id})
        run("delete from users where id = CAST(:id AS uuid)", {"id": user_id})

    if failures:
        print(f"[cleanup] {len(failures)} statement(s) failed: {sorted(set(failures))}")


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class PendingAssignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.db.session import engine, SessionLocal

        cls.engine = engine
        cls.SessionLocal = SessionLocal
        cls.contracts: list[str] = []
        cls.users: list[str] = []
        cls.run_id = uuid.uuid4().hex[:8]

        with engine.connect() as conn:
            table = conn.execute(
                text("select to_regclass('public.pending_contract_assignments')")
            ).scalar()
            owner_nullable = conn.execute(
                text(
                    "select is_nullable from information_schema.columns "
                    "where table_name='contracts' and column_name='owner_id'"
                )
            ).scalar()

        if not table:
            raise unittest.SkipTest(
                "pending_contract_assignments is missing - run `alembic upgrade head`"
            )
        if owner_nullable != "YES":
            raise unittest.SkipTest(
                "contracts.owner_id is NOT NULL - run `alembic upgrade head` "
                "(0010_pending_assignment)"
            )

        from fastapi.testclient import TestClient
        from app.main import app

        cls.client = TestClient(app)
        cls.admin_email = f"{PREFIX}admin-{cls.run_id}@example.com"
        cls.admin_id = cls._make_user(cls.admin_email, "Sprint Admin", "admin")
        cls.admin_token = cls._login(cls.admin_email)

    # -- helpers ---------------------------------------------------------
    @classmethod
    def _make_user(cls, email, name, role):
        """Insert a user the way a completed registration leaves the table."""
        from app.models.models import User
        from app.core.security import hash_password

        db = cls.SessionLocal()
        try:
            user = User(
                email=email,
                full_name=name,
                role=role,
                hashed_password=hash_password(PASSWORD),
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            cls.users.append(str(user.id))
            return str(user.id)
        finally:
            db.close()

    @classmethod
    def _login(cls, email):
        res = cls.client.post(
            "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
        )
        assert res.status_code == 200, res.text
        return res.json()["access_token"]

    def _auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    def _create_contract(self, email, label):
        res = self.client.post(
            "/api/v1/contracts",
            headers=self._auth(self.admin_token),
            json={
                "title": f"{PREFIX}{label}-{self.run_id}",
                "contract_type": "msa",
                "counterparty": f"{PREFIX}counterparty-{self.run_id}",
                "contract_user_email": email,
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        self.contracts.append(body["id"])
        return body

    def _fresh_contract(self, contract_id):
        from app.models.models import Contract

        db = self.SessionLocal()
        try:
            return db.query(Contract).filter(Contract.id == contract_id).first()
        finally:
            db.close()

    def _pending_rows(self, contract_id, resolved=None):
        from app.models.models import PendingContractAssignment

        db = self.SessionLocal()
        try:
            query = db.query(PendingContractAssignment).filter(
                PendingContractAssignment.contract_id == contract_id
            )
            if resolved is not None:
                query = query.filter(
                    PendingContractAssignment.resolved.is_(resolved)
                )
            return query.all()
        finally:
            db.close()

    def _assigned_event_count(self, contract_id):
        db = self.SessionLocal()
        try:
            return (
                db.execute(
                    text(
                        "select count(*) from contract_tracking_events "
                        "where contract_id = CAST(:cid AS uuid) "
                        "and event_type = 'contract_assigned'"
                    ),
                    {"cid": contract_id},
                ).scalar()
                or 0
            )
        finally:
            db.close()

    # -- tests -----------------------------------------------------------
    def test_registered_email_assigns_directly(self):
        email = f"{PREFIX}alice-{self.run_id}@example.com"
        alice_id = self._make_user(email, "Alice", "contract_user")

        body = self._create_contract(email, "registered")

        self.assertEqual(body["owner_id"], alice_id)
        self.assertEqual(body["assigned_user_id"], alice_id)
        self.assertEqual(body["assignment_status"], "assigned")
        self.assertEqual(self._pending_rows(body["id"]), [])

    def test_unregistered_email_creates_pending_instead_of_admin_ownership(self):
        email = f"{PREFIX}dave-{self.run_id}@example.com"

        body = self._create_contract(email, "pending")

        self.assertIsNone(body["owner_id"], "uploader must not become the owner")
        self.assertIsNone(body["assigned_user_id"])
        self.assertNotEqual(body["owner_id"], self.admin_id)
        self.assertEqual(body["assignment_status"], "pending")
        self.assertEqual(body["contract_user_email"], email)

        pending = self._pending_rows(body["id"], resolved=False)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].email, email)

    def test_registration_resolves_pending_once(self):
        email = f"{PREFIX}bob-{self.run_id}@example.com"
        contract = self._create_contract(email, "late-register")

        # Admin registers Bob through the API: the pending assignment must be
        # transferred during POST /auth/users, not left for a manual step.
        res = self.client.post(
            "/api/v1/auth/users",
            headers=self._auth(self.admin_token),
            json={
                "email": email,
                "full_name": "Bob",
                "password": PASSWORD,
                "role": "contract_user",
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        bob_id = res.json()["id"]
        self.users.append(bob_id)

        stored = self._fresh_contract(contract["id"])
        self.assertEqual(str(stored.owner_id), bob_id)
        self.assertEqual(str(stored.assigned_user_id), bob_id)
        self.assertTrue(all(row.resolved for row in self._pending_rows(contract["id"])))

        # Bob can now see it in his own portal list.
        bob_token = self._login(email)
        mine = self.client.get("/api/v1/my-contracts", headers=self._auth(bob_token))
        self.assertEqual(mine.status_code, 200, mine.text)
        self.assertIn(contract["id"], [item["id"] for item in mine.json()["items"]])

        # Resolution is idempotent: signing in does not duplicate the event.
        self.client.get("/api/v1/auth/me", headers=self._auth(bob_token))
        self.assertEqual(self._assigned_event_count(contract["id"]), 1)

    def test_get_me_resolves_pending_and_is_idempotent(self):
        email = f"{PREFIX}carol-{self.run_id}@example.com"
        contract = self._create_contract(email, "me-resolution")

        # Simulate a registration that happened outside the API.
        carol_id = self._make_user(email, "Carol", "contract_user")
        token = self._login(email)

        first = self.client.get("/api/v1/auth/me", headers=self._auth(token))
        self.assertEqual(first.status_code, 200, first.text)
        stored = self._fresh_contract(contract["id"])
        self.assertEqual(str(stored.owner_id), carol_id)

        second = self.client.get("/api/v1/auth/me", headers=self._auth(token))
        self.assertEqual(second.status_code, 200, second.text)

        stored = self._fresh_contract(contract["id"])
        self.assertEqual(str(stored.owner_id), carol_id)
        self.assertEqual(self._assigned_event_count(contract["id"]), 1)

    def test_other_users_email_does_not_resolve(self):
        email = f"{PREFIX}charlie-{self.run_id}@example.com"
        contract = self._create_contract(email, "wrong-user")

        erin_id = self._make_user(
            f"{PREFIX}erin-{self.run_id}@example.com", "Erin", "contract_user"
        )

        from app.models.models import User
        from app.services.user_lookup import resolve_pending_assignments

        db = self.SessionLocal()
        try:
            erin = db.query(User).filter(User.id == erin_id).first()
            resolved = resolve_pending_assignments(db, erin)
            db.commit()
        finally:
            db.close()

        self.assertEqual(resolved, [])
        stored = self._fresh_contract(contract["id"])
        self.assertIsNone(stored.owner_id)
        unresolved = self._pending_rows(contract["id"], resolved=False)
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0].email, email)

    # -- cleanup ---------------------------------------------------------
    @classmethod
    def tearDownClass(cls):
        if not getattr(cls, "engine", None):
            return
        purge_contracts_and_users(cls.engine, cls.contracts, cls.users)



if __name__ == "__main__":
    unittest.main()
