"""Concurrent audit appends must keep one consistent chain.

Needs ``DATABASE_URL`` and a disposable database: audit rows are append-only, so
the test cannot remove what it writes. Run it against the scale database:

    DATABASE_URL=postgresql://contracts:contracts@localhost:5432/contracts_scale \
        .venv/Scripts/python.exe -m pytest tests/test_audit_concurrency_db.py -q

What it proves: the transaction-scoped advisory lock serialises appends across
sessions, so 12 threads produce 48 unique, consecutive sequence numbers with no
fork in the chain.
"""
import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class AuditConcurrencyTests(unittest.TestCase):
    THREADS = 12
    PER_THREAD = 4

    def test_concurrent_appends_produce_one_chain(self):
        from app.db.session import SessionLocal
        from app.models.models import User
        from app.services.audit.chain import append, verify_chain

        setup = SessionLocal()
        try:
            admin = setup.query(User).filter(User.email == "admin@acme.io").first()
            self.assertIsNotNone(admin, "seed admin user is required")
            admin_id, admin_email = admin.id, admin.email
            before = verify_chain(setup)
        finally:
            setup.close()

        def write(_):
            db = SessionLocal()
            try:
                entry = append(db, actor=type("Actor", (), {
                    "id": admin_id, "email": admin_email})(),
                    action="concurrency.probe", resource_type="probe",
                    payload={"thread": _})
                return entry.sequence
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=self.THREADS) as pool:
            sequences = list(pool.map(write, range(self.THREADS * self.PER_THREAD)))

        db = SessionLocal()
        try:
            chain = verify_chain(db)
        finally:
            db.close()

        self.assertTrue(chain["valid"], chain["message"])
        self.assertEqual(len(sequences), len(set(sequences)),
                         "two appends received the same sequence number")
        self.assertEqual(len(sequences), self.THREADS * self.PER_THREAD)
        self.assertEqual(chain["total_entries"],
                         before["total_entries"] + len(sequences))


if __name__ == "__main__":
    unittest.main()
