"""Regression test for GET /api/v1/auth/users.

The endpoint returned HTTP 500 when any stored account had an email the
response validator rejected (probe accounts at reserved domains such as
example.invalid). UserOut now keeps the email as a plain string on output.
"""
import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.models import User
from app.schemas.schemas import UserOut


class UserResponseTests(unittest.TestCase):
    def test_reserved_domain_email_is_returned(self):
        row = User(
            id="22222222-2222-2222-2222-222222222222",
            email="http-probe-demo-admin@example.invalid",
            full_name="Probe Admin",
            role="admin",
            is_active=True,
            created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        out = UserOut.model_validate(row)
        self.assertEqual(out.email, "http-probe-demo-admin@example.invalid")

    def test_normal_email_still_valid(self):
        row = User(
            id="33333333-3333-3333-3333-333333333333",
            email="admin@acme.io",
            full_name="Admin",
            role="admin",
            is_active=True,
            created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        self.assertEqual(UserOut.model_validate(row).email, "admin@acme.io")


if __name__ == "__main__":
    unittest.main()
