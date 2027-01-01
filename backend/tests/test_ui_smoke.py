"""Browser smoke tests for the Phase 1-6 pages (Task F3).

These tests need the local backend (127.0.0.1:8000) and frontend
(127.0.0.1:3000) running with the seeded demo data (DEMO.md). They use
Playwright with the installed Chrome browser and are skipped unless
``UI_SMOKE=1`` is set, so the normal full test suite does not need browsers.

Each test checks: the page loads (HTTP 200), key text is present, and the
browser console has no error and no uncaught page error. The login page is
checked without the console assertion because the app has no /favicon.ico
(one benign 404 console line on /login only).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = "http://127.0.0.1:3000"
API = "http://127.0.0.1:8000/api/v1"
RUN = os.getenv("UI_SMOKE") == "1"


@unittest.skipUnless(RUN, "set UI_SMOKE=1 with backend and frontend running")
class UISmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(channel="chrome", headless=True)
        cls.context = cls.browser.new_context(
            viewport={"width": 1440, "height": 900}, locale="en-US")
        page = cls.context.new_page()
        page.goto(f"{BASE}/login", wait_until="networkidle")
        page.fill('input[type="email"]', "admin@acme.io")
        page.fill('input[type="password"]', "admin1234!")
        page.click('button[type="submit"]')
        page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
        page.wait_for_load_state("networkidle")
        token = page.evaluate("() => localStorage.getItem('access_token')")
        headers = {"Authorization": f"Bearer {token}"}
        contracts = page.request.get(
            f"{API}/contracts?limit=100", headers=headers).json()
        items = contracts if isinstance(contracts, list) else contracts.get("items", [])
        cls.demo1_id = next(c["id"] for c in items
                            if c.get("contract_number") == "SYN-DEMO-001")
        orgs = page.request.get(f"{API}/organizations", headers=headers).json()
        org_items = orgs if isinstance(orgs, list) else orgs.get(
            "items", orgs.get("organizations", []))
        cls.org_id = next(o["id"] for o in org_items if o.get("is_synthetic"))
        page.close()

    @classmethod
    def tearDownClass(cls):
        cls.context.close()
        cls.browser.close()
        cls.pw.stop()

    def _open(self, path, wait_text=None, keep_open=False):
        page = self.context.new_page()
        errors = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        response = page.goto(f"{BASE}{path}", wait_until="networkidle")
        if wait_text:
            page.get_by_text(wait_text, exact=False).first.wait_for(
                state="visible", timeout=20000)
        body = page.inner_text("body")
        status = response.status if response is not None else None
        if keep_open:
            return page, status, body, errors
        page.close()
        return status, body, errors

    def _assert_clean(self, status, errors):
        self.assertEqual(status, 200)
        self.assertEqual(errors, [], f"browser console errors: {errors}")

    def test_01_login_page_loads(self):
        page = self.context.new_page()
        try:
            response = page.goto(f"{BASE}/login", wait_until="networkidle")
            self.assertEqual(response.status, 200)
            body = page.inner_text("body")
            self.assertIn("Contract Lifecycle & Approval", body)
            self.assertEqual(page.locator('input[type="email"]').count(), 1)
            self.assertEqual(page.locator('input[type="password"]').count(), 1)
            self.assertEqual(page.locator('button[type="submit"]').count(), 1)
        finally:
            page.close()

    def test_02_company_settings(self):
        status, body, errors = self._open("/settings/company", "Company profile")
        self._assert_clean(status, errors)
        self.assertIn("Policy settings", body)
        self.assertIn("Maximum payment days", body)

    def test_03_playbook(self):
        status, body, errors = self._open(
            "/playbook", "Auto-renewal needs a 60-day opt-out")
        self._assert_clean(status, errors)
        self.assertIn("Enterprise Risk Playbook", body)
        self.assertIn("Auto-renewal needs a 60-day opt-out", body)
        self.assertIn("Alternative wording", body)

    def test_04_contracts_list(self):
        status, body, errors = self._open("/contracts", "SYN-DEMO-001")
        self._assert_clean(status, errors)
        self.assertIn("Contracts", body)
        self.assertIn("Synthetic demo data", body)
        self.assertIn("New from template", body)

    def test_05_contract_detail_findings(self):
        page, status, body, errors = self._open(
            f"/contracts/{self.demo1_id}", "SYN-DEMO-001", keep_open=True)
        try:
            self._assert_clean(status, errors)
            page.get_by_role("button", name="Risks (", exact=False).first.click()
            page.get_by_text("Suggested mitigation", exact=False).first.wait_for(
                state="visible", timeout=20000)
            page.wait_for_timeout(500)
            body = page.inner_text("body")
            # The blocks are rendered uppercase by CSS, so inner_text is uppercase.
            self.assertIn("1 · MODEL PREDICTION", body)
            self.assertIn("2 · COMPANY POLICY VIOLATION", body)
            self.assertIn("3 · SUGGESTED MITIGATION", body)
            self.assertIn("Accept", body)
            self.assertIn("Escalate", body)
            self.assertEqual(errors, [], f"browser console errors: {errors}")
        finally:
            page.close()

    def test_06_contracts_new(self):
        status, body, errors = self._open(
            "/contracts/new", "Create contract from template")
        self._assert_clean(status, errors)
        self.assertIn("1. Contract type and our role", body)
        self.assertIn("2. Fill in the contract details", body)

    def test_07_upload_dialog(self):
        page, status, body, errors = self._open(
            "/contracts", "Contracts", keep_open=True)
        try:
            self._assert_clean(status, errors)
            page.get_by_role("button", name="New contract").first.click(timeout=10000)
            page.get_by_text("Upload & Create Contract", exact=False).first.wait_for(
                state="visible", timeout=10000)
            body = page.inner_text("body")
            self.assertIn("Drag & drop your contract file here", body)
            self.assertIn("Our role in this contract", body)
            self.assertEqual(errors, [], f"browser console errors: {errors}")
        finally:
            page.close()

    def test_08_organizations(self):
        status, body, errors = self._open(
            "/organizations", "[SYNTHETIC] Alder Security Systems")
        self._assert_clean(status, errors)
        self.assertIn("[SYNTHETIC] Alder Security Systems", body)
        self.assertIn("Synthetic demo data", body)

    def test_09_organization_detail(self):
        status, body, errors = self._open(
            f"/organizations/{self.org_id}", "Organization details")
        self._assert_clean(status, errors)
        self.assertIn("Contacts (", body)
        self.assertIn("Synthetic demo data", body)

    def test_10_approvals_and_decision_modal(self):
        page, status, body, errors = self._open(
            "/approvals", "SYN-DEMO-001", keep_open=True)
        try:
            self._assert_clean(status, errors)
            self.assertIn("Approval Management Inbox", body)
            card = page.locator(".card", has_text="SYN-DEMO-001").first
            card.locator('button:has-text("Request Changes")').first.click(timeout=10000)
            page.get_by_text("Risk findings for this decision", exact=False).first.wait_for(
                state="visible", timeout=10000)
            body = page.inner_text("body")
            self.assertIn("RISK FINDINGS FOR THIS DECISION", body)
            self.assertIn("Reason / Feedback (Required)", body)
            self.assertEqual(errors, [], f"browser console errors: {errors}")
        finally:
            page.close()


if __name__ == "__main__":
    unittest.main()
