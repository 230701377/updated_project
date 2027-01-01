"""Tests for the r12 security hardening changes.

* Demo password fallback is off by default.
* /auth/logout revokes the access token and the refresh token.
* The rate limiter returns 429 over the limit and exempts /health.
"""
import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class RateLimitTests(unittest.TestCase):
    def test_limit_and_exempt_path(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.core.config import settings
        from app.core.rate_limit import RateLimitMiddleware

        mini = FastAPI()

        @mini.get("/health")
        def health():
            return {"ok": True}

        @mini.get("/ping")
        def ping():
            return {"ok": True}

        @mini.post("/api/v1/auth/login")
        def login():
            return {"ok": True}

        mini.add_middleware(RateLimitMiddleware)
        old_enabled = settings.RATE_LIMIT_ENABLED
        old_api = settings.RATE_LIMIT_PER_MIN
        old_login = settings.LOGIN_RATE_LIMIT_PER_MIN
        settings.RATE_LIMIT_ENABLED = True
        settings.RATE_LIMIT_PER_MIN = 3
        settings.LOGIN_RATE_LIMIT_PER_MIN = 2
        try:
            client = TestClient(mini)
            for _ in range(5):
                self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.get("/ping").status_code, 200)
            self.assertEqual(client.get("/ping").status_code, 200)
            self.assertEqual(client.get("/ping").status_code, 200)
            blocked = client.get("/ping")
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("Retry-After", blocked.headers)
            # Login has a separate bucket.
            self.assertEqual(client.post("/api/v1/auth/login").status_code, 200)
            self.assertEqual(client.post("/api/v1/auth/login").status_code, 200)
            self.assertEqual(client.post("/api/v1/auth/login").status_code, 429)
        finally:
            settings.RATE_LIMIT_ENABLED = old_enabled
            settings.RATE_LIMIT_PER_MIN = old_api
            settings.LOGIN_RATE_LIMIT_PER_MIN = old_login


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class AuthHardeningTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from app.core.config import settings
        from app.core.security import hash_password
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.models import User

        self.settings = settings
        self.password = "Real1234!"
        self.client = TestClient(app)
        self.db = SessionLocal()
        tag = uuid.uuid4().hex[:8]
        self.email = f"hardening-{tag}@acme.io"
        self.user = User(
            email=self.email, full_name="Hardening Probe", role="contract_user",
            hashed_password=hash_password(self.password), is_active=True,
        )
        self.db.add(self.user)
        self.db.commit()
        self.user_id = str(self.user.id)

    def tearDown(self):
        from sqlalchemy import text
        from app.models.models import User
        from app.services.token_revocation import clear_memory

        # Remove rows that reference the user first, then the user row.
        for stmt in (
            "DELETE FROM revoked_tokens WHERE actor_id = :uid",
            "DELETE FROM audit_log WHERE actor_id = CAST(:uid AS uuid)",
            "DELETE FROM users WHERE id = CAST(:uid AS uuid)",
        ):
            try:
                self.db.execute(text(stmt), {"uid": self.user_id})
                self.db.commit()
            except Exception:
                self.db.rollback()
        clear_memory()
        self.db.close()

    def _login(self, password):
        return self.client.post(
            "/api/v1/auth/login",
            json={"email": self.email, "password": password},
        )

    def test_demo_password_fallback_is_off_by_default(self):
        self.assertFalse(self.settings.DEMO_PASSWORD_FALLBACK)
        response = self._login("Demo1234!")
        self.assertEqual(response.status_code, 401, response.text)
        old = self.settings.DEMO_PASSWORD_FALLBACK
        self.settings.DEMO_PASSWORD_FALLBACK = True
        try:
            self.assertEqual(self._login("Demo1234!").status_code, 200)
        finally:
            self.settings.DEMO_PASSWORD_FALLBACK = old

    def test_logout_revokes_access_and_refresh_tokens(self):
        response = self._login(self.password)
        self.assertEqual(response.status_code, 200, response.text)
        tokens = response.json()
        headers = {"Authorization": f"Bearer {tokens['access_token']}"}

        self.assertEqual(
            self.client.get("/api/v1/auth/me", headers=headers).status_code, 200)
        out = self.client.post(
            "/api/v1/auth/logout", headers=headers,
            json={"refresh_token": tokens["refresh_token"]},
        )
        self.assertEqual(out.status_code, 200, out.text)
        self.assertEqual(out.json()["revoked"], 2)

        # Both tokens are now refused.
        self.assertEqual(
            self.client.get("/api/v1/auth/me", headers=headers).status_code, 401)
        refreshed = self.client.post(
            "/api/v1/auth/refresh",
            params={"refresh_token": tokens["refresh_token"]},
        )
        self.assertEqual(refreshed.status_code, 401, refreshed.text)


if __name__ == "__main__":
    unittest.main()
