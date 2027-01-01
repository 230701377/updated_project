"""Phase 4 tests: CRM-lite organizations/contacts and optional Zoho adapter.

Pure tests need no database (Zoho adapter off by default). HTTP/DB tests need
DATABASE_URL and clean up the contracts and organizations they create.
"""
import hashlib
import os
import sys
import unittest
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.integrations.zoho import ZohoAdapter


class ZohoAdapterTests(unittest.TestCase):
    def _failing_transport(self, calls):
        def transport(method, url, payload):
            calls.append((method, url, payload))
            raise AssertionError("network transport must not be called")

        return transport

    def test_disabled_makes_no_network_call_and_returns_mock(self):
        calls = []
        adapter = ZohoAdapter(
            enabled=False,
            transport=self._failing_transport(calls),
            api_base_url="https://zoho.example.invalid",
            client_id="demo-id",
            client_secret="demo-secret",
        )
        org = adapter.get_organization("org-1", "Northstar")
        self.assertEqual(org["status"], "disabled")
        self.assertFalse(org["network_called"])
        self.assertEqual(org["result"]["mock"]["zoho_external_id"], "mock-org-org-1")
        contact = adapter.sync_contact("contact-1", "Priya Nair", "priya@example.com", "org-1")
        self.assertEqual(contact["status"], "disabled")
        self.assertFalse(contact["network_called"])
        self.assertEqual(contact["result"]["mock"]["zoho_external_id"], "mock-contact-contact-1")
        self.assertEqual(calls, [])

    def test_enabled_without_configuration_is_not_configured(self):
        calls = []
        adapter = ZohoAdapter(
            enabled=True,
            transport=self._failing_transport(calls),
            api_base_url="",
            client_id="",
            client_secret="",
        )
        org = adapter.get_organization("org-1", "Northstar")
        self.assertEqual(org["status"], "not_configured")
        self.assertFalse(org["network_called"])
        self.assertEqual(calls, [])

    def test_enabled_with_fake_transport_calls_once_per_request(self):
        calls = []

        def transport(method, url, payload):
            calls.append((method, url, payload))
            return {"id": "zoho-1"}

        adapter = ZohoAdapter(
            enabled=True,
            transport=transport,
            api_base_url="https://zoho.example",
            client_id="demo-id",
            client_secret="demo-secret",
        )
        org = adapter.get_organization("org-1", "Northstar")
        self.assertEqual(org["status"], "ok")
        self.assertTrue(org["network_called"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "GET")
        self.assertEqual(calls[0][1], "https://zoho.example/crm/v2/Accounts/org-1")

        contact = adapter.sync_contact("contact-1", "Priya", "priya@example.com", "org-1")
        self.assertEqual(contact["status"], "ok")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][0], "POST")
        self.assertEqual(calls[1][2]["Name"], "Priya")

    def test_zoho_is_off_by_default_in_settings(self):
        from app.core.config import Settings

        self.assertIs(Settings.model_fields["ZOHO_ENABLED"].default, False)


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class CrmLiteHttpTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from app.core.security import hash_password
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.models import (
            CompanyProfile, Contract, Obligation, User,
        )
        from app.services import company_policy

        self.db = SessionLocal()
        self.client = TestClient(app)
        self.password = "Probe1234!"
        self.tag = uuid.uuid4().hex[:8]
        self.created_contracts = [c["id"] for c in []]
        self.created_orgs = []

        self.company_a = CompanyProfile(
            name=f"Org Alpha Co {self.tag}", industry="Software", default_role="purchaser",
            settings=company_policy.merge_settings({}),
        )
        self.company_b = CompanyProfile(
            name=f"Org Beta Co {self.tag}", industry="Retail", default_role="supplier",
            settings=company_policy.merge_settings({}),
        )
        self.db.add_all([self.company_a, self.company_b])
        self.db.flush()

        self.users = {}
        for key, role, company in (
            ("user_a", "contract_user", self.company_a),
            ("legal_a", "legal", self.company_a),
            ("exec_a", "executive", self.company_a),
            ("legal_b", "legal", self.company_b),
        ):
            user = User(
                email=f"crm-probe-{key}-{self.tag}@example.com",
                full_name=f"CRM probe {key}",
                role=role,
                company_id=company.id,
                hashed_password=hash_password(self.password),
                is_active=True,
            )
            self.db.add(user)
            self.db.flush()
            self.users[key] = user

        self.contract_owned_a = Contract(
            title=f"Owned A {self.tag}", contract_number=f"OA-{self.tag}",
            contract_type="vendor", status="draft", company_id=self.company_a.id,
            company_role="purchaser", owner_id=self.users["user_a"].id,
            assigned_user_id=self.users["user_a"].id,
        )
        self.contract_other_a = Contract(
            title=f"Other A {self.tag}", contract_number=f"OB-{self.tag}",
            contract_type="msa", status="active", company_id=self.company_a.id,
            company_role="purchaser", owner_id=self.users["legal_a"].id,
            assigned_user_id=self.users["legal_a"].id,
        )
        self.contract_b = Contract(
            title=f"Other B {self.tag}", contract_number=f"OC-{self.tag}",
            contract_type="vendor", status="draft", company_id=self.company_b.id,
            company_role="supplier", owner_id=self.users["legal_b"].id,
            assigned_user_id=self.users["legal_b"].id,
        )
        self.db.add_all([self.contract_owned_a, self.contract_other_a, self.contract_b])
        self.db.flush()
        self.created_contract_ids = [
            self.contract_owned_a.id, self.contract_other_a.id, self.contract_b.id,
        ]
        self.obligation_owned = Obligation(
            contract_id=self.contract_owned_a.id, title=f"Owned obligation {self.tag}",
            description="Pay invoice", priority="high", status="open",
            due_date=datetime(2026, 6, 1, tzinfo=timezone.utc),
        )
        self.obligation_other = Obligation(
            contract_id=self.contract_other_a.id, title=f"Other obligation {self.tag}",
            description="Send report", priority="medium", status="open",
            due_date=datetime(2026, 7, 1, tzinfo=timezone.utc),
        )
        self.db.add_all([self.obligation_owned, self.obligation_other])
        self.db.commit()
        self.tokens = {key: self._login(u.email) for key, u in self.users.items()}

    def tearDown(self):
        from app.models.models import CompanyProfile, Contact, Contract, Organization

        try:
            self.db.rollback()
            for contract_id in self.created_contract_ids:
                row = self.db.query(Contract).filter(Contract.id == contract_id).first()
                if row is not None:
                    self.db.delete(row)
            self.db.flush()
            for org_id in self.created_orgs:
                row = self.db.query(Organization).filter(Organization.id == org_id).first()
                if row is not None:
                    self.db.delete(row)
            self.db.flush()
            self.db.query(CompanyProfile).filter(
                CompanyProfile.id.in_([self.company_a.id, self.company_b.id])
            ).delete(synchronize_session=False)
            self.db.commit()
        finally:
            self.db.close()

    def _login(self, email):
        response = self.client.post(
            "/api/v1/auth/login", json={"email": email, "password": self.password},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    def _auth(self, key):
        return {"Authorization": f"Bearer {self.tokens[key]}"}

    def _create_org(self, name=None, key="user_a", org_type="vendor"):
        name = name or f"Org {uuid.uuid4().hex[:6]} {self.tag}"
        res = self.client.post(
            "/api/v1/organizations",
            json={"name": name, "type": org_type},
            headers=self._auth(key),
        )
        self.assertEqual(res.status_code, 201, res.text)
        body = res.json()
        self.created_orgs.append(body["id"])
        return body

    def _create_contact(self, org_id, name="Priya Nair", is_primary=False, key="user_a"):
        res = self.client.post(
            f"/api/v1/organizations/{org_id}/contacts",
            json={
                "name": name, "email": "priya@example.com", "title": "Account Manager",
                "is_primary": is_primary,
            },
            headers=self._auth(key),
        )
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()

    def _create_contract(self, payload, key="user_a"):
        res = self.client.post("/api/v1/contracts", json=payload, headers=self._auth(key))
        if res.status_code == 201:
            self.created_contract_ids.append(res.json()["id"])
        return res

    def test_organization_and_contact_crud_audited_and_company_scoped(self):
        from app.models.models import AuditLog, Contact

        org = self._create_org(org_type="vendor")
        self.assertEqual(org["company_id"], str(self.company_a.id))
        audit = (
            self.db.query(AuditLog)
            .filter(AuditLog.action == "organization.create", AuditLog.resource_id == org["id"])
            .first()
        )
        self.assertIsNotNone(audit)

        dup = self.client.post(
            "/api/v1/organizations",
            json={"name": org["name"].upper(), "type": "vendor"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(dup.status_code, 409, dup.text)

        first = self._create_contact(org["id"], "Priya Nair", is_primary=True)
        second = self._create_contact(org["id"], "Ravi Kumar", is_primary=False)
        self.assertTrue(first["is_primary"])
        patched_contact = self.client.patch(
            f"/api/v1/organizations/{org['id']}/contacts/{second['id']}",
            json={"is_primary": True, "phone": "+1 555 0100"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(patched_contact.status_code, 200, patched_contact.text)
        self.assertEqual(patched_contact.json()["phone"], "+1 555 0100")
        self.db.expire_all()
        first_row = self.db.query(Contact).filter(Contact.id == first["id"]).first()
        self.assertFalse(first_row.is_primary)
        audit = (
            self.db.query(AuditLog)
            .filter(AuditLog.action == "contact.update", AuditLog.resource_id == second["id"])
            .first()
        )
        self.assertIsNotNone(audit)

        patched_org = self.client.patch(
            f"/api/v1/organizations/{org['id']}",
            json={"notes": "Renewal due in Q4"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(patched_org.status_code, 200, patched_org.text)
        self.assertEqual(patched_org.json()["notes"], "Renewal due in Q4")
        audit = (
            self.db.query(AuditLog)
            .filter(AuditLog.action == "organization.update", AuditLog.resource_id == org["id"])
            .first()
        )
        self.assertIsNotNone(audit)

        listing = self.client.get("/api/v1/organizations", headers=self._auth("user_a"))
        self.assertEqual(listing.status_code, 200, listing.text)
        row = next(o for o in listing.json() if o["id"] == org["id"])
        self.assertEqual(row["contact_count"], 2)
        self.assertEqual(row["contract_count"], 0)

        detail = self.client.get(f"/api/v1/organizations/{org['id']}", headers=self._auth("user_a"))
        self.assertEqual(detail.status_code, 200, detail.text)
        body = detail.json()
        self.assertEqual(body["organization"]["name"], org["name"])
        self.assertEqual(len(body["contacts"]), 2)
        self.assertEqual(body["contacts"][0]["id"], second["id"])  # primary first
        self.assertEqual(body["contracts"], [])
        self.assertEqual(body["obligations"], [])

        # Other company: no list entry, no read, no write.
        other_list = self.client.get("/api/v1/organizations", headers=self._auth("legal_b"))
        self.assertEqual(other_list.status_code, 200, other_list.text)
        self.assertNotIn(org["id"], [o["id"] for o in other_list.json()])
        self.assertEqual(
            self.client.get(f"/api/v1/organizations/{org['id']}", headers=self._auth("legal_b")).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/v1/organizations/{org['id']}", json={"notes": "hijack"},
                headers=self._auth("legal_b"),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/organizations/{org['id']}/contacts", json={"name": "Hijack"},
                headers=self._auth("legal_b"),
            ).status_code,
            403,
        )

    def test_organization_and_contact_validation(self):
        bad_name = self.client.post(
            "/api/v1/organizations", json={"name": "x", "type": "vendor"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(bad_name.status_code, 400, bad_name.text)
        bad_type = self.client.post(
            "/api/v1/organizations", json={"name": "Good Name Ltd", "type": "boss"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(bad_type.status_code, 400, bad_type.text)
        org = self._create_org()
        bad_email = self.client.post(
            f"/api/v1/organizations/{org['id']}/contacts",
            json={"name": "Bad Email", "email": "not-an-email"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(bad_email.status_code, 400, bad_email.text)

    def test_forbidden_roles_cannot_write_but_can_read(self):
        org = self._create_org(key="user_a")
        contact = self._create_contact(org["id"], key="user_a")
        forbidden_org = self.client.post(
            "/api/v1/organizations", json={"name": "Exec Org Ltd", "type": "vendor"},
            headers=self._auth("exec_a"),
        )
        self.assertEqual(forbidden_org.status_code, 403, forbidden_org.text)
        self.assertEqual(
            self.client.patch(
                f"/api/v1/organizations/{org['id']}", json={"notes": "exec"},
                headers=self._auth("exec_a"),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/organizations/{org['id']}/contacts", json={"name": "Exec Person"},
                headers=self._auth("exec_a"),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/v1/organizations/{org['id']}/contacts/{contact['id']}",
                json={"phone": "123"},
                headers=self._auth("exec_a"),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/organizations/{org['id']}/zoho-sync", headers=self._auth("exec_a"),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(f"/api/v1/organizations/{org['id']}", headers=self._auth("exec_a")).status_code,
            200,
        )
        self.assertEqual(
            self.client.get("/api/v1/organizations", headers=self._auth("exec_a")).status_code,
            200,
        )

    def test_contract_links_validated_audited_and_scoped_on_org_page(self):
        from app.models.models import AuditLog, Contract

        org = self._create_org(org_type="vendor")
        contact = self._create_contact(org["id"], "Priya Nair", is_primary=True)
        other_org = self._create_org(org_type="customer")
        other_contact = self._create_contact(other_org["id"], "Ravi Kumar")
        org_b = self._create_org(name=f"Beta Org {self.tag}", key="legal_b")
        contact_b = self._create_contact(org_b["id"], "Beta Person", key="legal_b")

        # Create a contract with an organization link through POST /contracts.
        res = self._create_contract({
            "title": f"Linked contract {self.tag}",
            "contract_type": "vendor",
            "organization_id": org["id"],
            "primary_contact_id": contact["id"],
        })
        self.assertEqual(res.status_code, 201, res.text)
        body = res.json()
        linked_contract_id = body["id"]
        self.assertEqual(body["organization_id"], org["id"])
        self.assertEqual(body["primary_contact_id"], contact["id"])
        self.assertEqual(body["organization_name"], org["name"])
        self.assertEqual(body["primary_contact_name"], "Priya Nair")
        audit = (
            self.db.query(AuditLog)
            .filter(AuditLog.action == "contract.create", AuditLog.resource_id == linked_contract_id)
            .first()
        )
        self.assertEqual(audit.payload.get("organization_id"), org["id"])

        # Contact must belong to the organization in the same company.
        wrong_contact = self.client.patch(
            f"/api/v1/contracts/{linked_contract_id}",
            json={"organization_id": org["id"], "primary_contact_id": other_contact["id"]},
            headers=self._auth("user_a"),
        )
        self.assertEqual(wrong_contact.status_code, 400, wrong_contact.text)
        self.assertIn("does not belong", wrong_contact.text)

        # Another company's organization or contact is refused.
        cross_org = self.client.patch(
            f"/api/v1/contracts/{linked_contract_id}",
            json={"organization_id": org_b["id"]},
            headers=self._auth("user_a"),
        )
        self.assertEqual(cross_org.status_code, 403, cross_org.text)
        cross_contact = self.client.patch(
            f"/api/v1/contracts/{linked_contract_id}",
            json={"primary_contact_id": contact_b["id"]},
            headers=self._auth("user_a"),
        )
        self.assertEqual(cross_contact.status_code, 403, cross_contact.text)
        cross_create = self._create_contract({
            "title": f"Cross org contract {self.tag}",
            "contract_type": "vendor",
            "organization_id": org_b["id"],
        })
        self.assertEqual(cross_create.status_code, 403, cross_create.text)

        # Changing organization without a contact clears the old contact.
        changed = self.client.patch(
            f"/api/v1/contracts/{linked_contract_id}",
            json={"organization_id": other_org["id"]},
            headers=self._auth("user_a"),
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["organization_id"], other_org["id"])
        self.assertIsNone(changed.json()["primary_contact_id"])
        # Contact link sets the organization when none is given.
        back = self.client.patch(
            f"/api/v1/contracts/{linked_contract_id}",
            json={"organization_id": org["id"], "primary_contact_id": contact["id"]},
            headers=self._auth("user_a"),
        )
        self.assertEqual(back.status_code, 200, back.text)
        self.db.expire_all()
        links = (
            self.db.query(AuditLog)
            .filter(AuditLog.action == "contract.organization_link",
                    AuditLog.resource_id == linked_contract_id)
            .all()
        )
        self.assertGreaterEqual(len(links), 2)
        self.assertEqual(links[-1].payload["new"]["organization_id"], org["id"])

        # Contract with contact only auto-links the contact's organization.
        contact_only = self._create_contract({
            "title": f"Contact only {self.tag}",
            "contract_type": "msa",
            "primary_contact_id": contact["id"],
        })
        self.assertEqual(contact_only.status_code, 201, contact_only.text)
        self.assertEqual(contact_only.json()["organization_id"], org["id"])

        # Link the pre-existing contracts directly for the visibility test.
        self.db.expire_all()
        row_owned = self.db.query(Contract).filter(Contract.id == self.contract_owned_a.id).first()
        row_owned.organization_id = org["id"]
        row_other = self.db.query(Contract).filter(Contract.id == self.contract_other_a.id).first()
        row_other.organization_id = org["id"]
        self.db.commit()

        # contract_user sees only their own contract and its obligations.
        user_detail = self.client.get(
            f"/api/v1/organizations/{org['id']}", headers=self._auth("user_a")
        )
        self.assertEqual(user_detail.status_code, 200, user_detail.text)
        user_body = user_detail.json()
        visible_ids = {c["id"] for c in user_body["contracts"]}
        self.assertIn(linked_contract_id, visible_ids)
        self.assertIn(self.contract_owned_a.id, visible_ids)
        self.assertNotIn(self.contract_other_a.id, visible_ids)
        obligation_titles = {o["title"] for o in user_body["obligations"]}
        self.assertIn(self.obligation_owned.title, obligation_titles)
        self.assertNotIn(self.obligation_other.title, obligation_titles)
        self.assertNotIn(org_b["id"], [o["id"] for o in self.client.get(
            "/api/v1/organizations", headers=self._auth("user_a")
        ).json()])

        # legal in the same company sees all company contracts and obligations.
        legal_detail = self.client.get(
            f"/api/v1/organizations/{org['id']}", headers=self._auth("legal_a")
        )
        self.assertEqual(legal_detail.status_code, 200, legal_detail.text)
        legal_body = legal_detail.json()
        legal_ids = {c["id"] for c in legal_body["contracts"]}
        self.assertIn(self.contract_other_a.id, legal_ids)
        legal_obligations = {o["title"] for o in legal_body["obligations"]}
        self.assertIn(self.obligation_other.title, legal_obligations)
        for item in legal_body["contracts"]:
            self.assertIn("title", item)

        # Another company cannot read this organization page.
        self.assertEqual(
            self.client.get(
                f"/api/v1/organizations/{org['id']}", headers=self._auth("legal_b")
            ).status_code,
            403,
        )

    def test_zoho_sync_endpoint_is_off_and_never_calls_network(self):
        from app.models.models import AuditLog, Organization

        org = self._create_org()
        self._create_contact(org["id"])
        res = self.client.post(
            f"/api/v1/organizations/{org['id']}/zoho-sync", headers=self._auth("user_a")
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertIn(body["status"], {"disabled", "not_configured"})
        self.assertFalse(body["network_called"])
        self.assertFalse(body["enabled"])
        self.assertIn("Mock preview", body["note"])
        self.assertEqual(body["organization"]["mock"]["zoho_external_id"], f"mock-org-{org['id']}")
        self.assertEqual(len(body["contacts"]), 1)

        self.db.expire_all()
        row = self.db.query(Organization).filter(Organization.id == org["id"]).first()
        self.assertIsNone(row.zoho_external_id)
        audit = (
            self.db.query(AuditLog)
            .filter(AuditLog.action == "organization.zoho_sync", AuditLog.resource_id == org["id"])
            .first()
        )
        self.assertIsNotNone(audit)
        self.assertFalse(audit.payload.get("network_called"))


if __name__ == "__main__":
    unittest.main()
