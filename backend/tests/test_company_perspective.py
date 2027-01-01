"""Phase 2 tests: company viewpoint, policy settings and company scoping.

Pure tests need no database. The HTTP/DB tests need DATABASE_URL and clean up
the contracts they create.
"""
import hashlib
import os
import sys
import unittest
import uuid
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services import company_policy
from app.services.ai.playbook import DEFAULT_POLICIES, PROHIBITED_TERMS, evaluate_policies_with
from app.services.ai.risk import detect_risks


def clause(body, heading="Clause", category="limitation_of_liability", page=2):
    return {
        "clause_number": "5",
        "heading": heading,
        "body": body,
        "category": category,
        "page_number": page,
    }


def _policy_from(name):
    definition = next(p for p in DEFAULT_POLICIES if p["name"] == name)
    return SimpleNamespace(**definition, is_active=True, updated_at=None)


P1 = "Liability must be capped"
P4 = "Payment terms not longer than Net 45"
P6 = "No unilateral termination for convenience"


class SideAwarePlaybookTests(unittest.TestCase):
    """Six worked examples: same clause, different company role, different result."""

    def _eval(self, policy_name, body, category, role, settings=None):
        return evaluate_policies_with(
            [_policy_from(policy_name)], "msa", [clause(body, category=category)],
            company_role=role, settings=settings,
        )

    # --- Uncapped liability (2 examples, both directions) -----------------
    def test_liability_supplier_side_heavily_exposed_purchaser_protected(self):
        body = "The Supplier shall have unlimited liability under this Agreement."
        supplier = self._eval(P1, body, "limitation_of_liability", "supplier")
        purchaser = self._eval(P1, body, "limitation_of_liability", "purchaser")
        self.assertEqual(len(supplier), 1)
        self.assertEqual(len(purchaser), 1)
        self.assertEqual(supplier[0].severity, "critical")
        self.assertEqual(purchaser[0].severity, "low")
        self.assertNotEqual(supplier[0].severity, purchaser[0].severity)
        self.assertEqual(supplier[0].viewpoint_role, "supplier")
        self.assertEqual(purchaser[0].viewpoint_role, "purchaser")

    def test_liability_purchaser_side_heavily_exposed_supplier_protected(self):
        body = "The Purchaser shall have unlimited liability under this Agreement."
        purchaser = self._eval(P1, body, "limitation_of_liability", "purchaser")
        supplier = self._eval(P1, body, "limitation_of_liability", "supplier")
        self.assertEqual(purchaser[0].severity, "critical")
        self.assertEqual(supplier[0].severity, "low")

    # --- Payment terms (2 examples, both directions) ----------------------
    def test_payment_terms_longer_than_limit_high_for_supplier_medium_for_purchaser(self):
        body = "Invoices are payable Net 60 from receipt."
        supplier = self._eval(P4, body, "payment_terms", "supplier")
        purchaser = self._eval(P4, body, "payment_terms", "purchaser")
        self.assertEqual(len(supplier), 1)
        self.assertEqual(len(purchaser), 1)
        self.assertEqual(supplier[0].severity, "high")
        self.assertEqual(purchaser[0].severity, "medium")
        self.assertNotEqual(supplier[0].severity, purchaser[0].severity)

    def test_payment_terms_within_or_raised_setting_removes_violation(self):
        body = "Invoices are payable within sixty (60) days of receipt."
        default = self._eval(P4, body, "payment_terms", "supplier")
        raised = self._eval(P4, body, "payment_terms", "supplier",
                            settings={"max_payment_days": 90})
        self.assertEqual(len(default), 1)
        self.assertEqual(default[0].severity, "high")
        self.assertEqual(raised, [])

    # --- Termination for convenience (2 examples, both directions) --------
    def test_termination_holder_right_low_for_holder_high_for_other_side(self):
        body = "The Purchaser may terminate this Agreement at any time without cause."
        purchaser = self._eval(P6, body, "termination", "purchaser")
        supplier = self._eval(P6, body, "termination", "supplier")
        self.assertEqual(purchaser[0].severity, "low")
        self.assertEqual(supplier[0].severity, "high")

    def test_termination_supplier_holder_right_low_for_supplier_high_for_purchaser(self):
        body = "The Supplier may terminate this Agreement for convenience."
        supplier = self._eval(P6, body, "termination", "supplier")
        purchaser = self._eval(P6, body, "termination", "purchaser")
        self.assertEqual(supplier[0].severity, "low")
        self.assertEqual(purchaser[0].severity, "high")

    def test_no_company_role_keeps_original_severity(self):
        body = "The Supplier shall have unlimited liability under this Agreement."
        neutral = self._eval(P1, body, "limitation_of_liability", None)
        self.assertEqual(neutral[0].severity, "critical")
        self.assertIsNone(neutral[0].viewpoint_role)

    def test_settings_stricter_limit_catches_payment_term_regex_misses(self):
        body = "Invoices are payable Net 40."
        strict = self._eval(P4, body, "payment_terms", "supplier",
                            settings={"max_payment_days": 30})
        default = self._eval(P4, body, "payment_terms", "supplier")
        self.assertEqual(len(strict), 1)
        self.assertEqual(strict[0].severity, "high")
        self.assertEqual(default, [])

    def test_company_role_changes_rule_detector_severity_too(self):
        body = "The Supplier's liability under this Agreement shall be unlimited."
        supplier = detect_risks([clause(body)], company_role="supplier")
        purchaser = detect_risks([clause(body)], company_role="purchaser")
        s_hit = next(f for f in supplier if f.finding_type == "unlimited_liability")
        p_hit = next(f for f in purchaser if f.finding_type == "unlimited_liability")
        self.assertEqual(s_hit.severity, "critical")
        self.assertEqual(p_hit.severity, "low")
        self.assertEqual(s_hit.viewpoint_role, "supplier")
        self.assertEqual(p_hit.viewpoint_role, "purchaser")

    def test_settings_validation_deterministic(self):
        self.assertEqual(
            company_policy.validate_settings_patch(
                {"max_payment_days": 60, "liability_cap_months": 24,
                 "liability_cap_multiplier": 2, "allow_fraud_carveout": False}
            ),
            [],
        )
        self.assertTrue(company_policy.validate_settings_patch({"max_payment_days": 0}))
        self.assertTrue(company_policy.validate_settings_patch({"max_payment_days": 181}))
        self.assertTrue(company_policy.validate_settings_patch({"liability_cap_months": 37}))
        self.assertTrue(company_policy.validate_settings_patch({"unknown": 1}))
        self.assertTrue(company_policy.validate_settings_patch({"allow_fraud_carveout": "yes"}))


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class CompanyScopeHttpTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from app.core.security import hash_password
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.models import (
            Clause, CompanyProfile, Contract, ContractVersion, RiskFinding, User,
        )

        self.db = SessionLocal()
        self.client = TestClient(app)
        self.password = "Probe1234!"
        self.tag = uuid.uuid4().hex[:8]
        self.contracts = []

        self.company_a = CompanyProfile(
            name=f"Alpha Co {self.tag}", industry="Software", default_role="supplier",
            settings=company_policy.merge_settings({"max_payment_days": 45}),
        )
        self.company_b = CompanyProfile(
            name=f"Beta Co {self.tag}", industry="Retail", default_role="purchaser",
            settings=company_policy.merge_settings({"max_payment_days": 45}),
        )
        self.db.add_all([self.company_a, self.company_b])
        self.db.flush()

        self.users = {}
        for key, role, company in (
            ("legal_a", "legal", self.company_a),
            ("legal_b", "legal", self.company_b),
            ("user_a", "contract_user", self.company_a),
        ):
            user = User(
                email=f"company-probe-{key}-{self.tag}@example.com",
                full_name=f"Company probe {key}",
                role=role,
                company_id=company.id,
                hashed_password=hash_password(self.password),
                is_active=True,
            )
            self.db.add(user)
            self.db.flush()
            self.users[key] = user

        text = "The Supplier shall have unlimited liability under this Agreement."
        self.contract_a = Contract(
            title=f"Company A contract {self.tag}", contract_number=f"CA-{self.tag}",
            contract_type="msa", status="draft", company_id=self.company_a.id,
            company_role="supplier", owner_id=self.users["user_a"].id,
            assigned_user_id=self.users["user_a"].id, risk_level="high",
        )
        self.contract_b = Contract(
            title=f"Company B contract {self.tag}", contract_number=f"CB-{self.tag}",
            contract_type="msa", status="draft", company_id=self.company_b.id,
            company_role="purchaser", owner_id=self.users["legal_b"].id,
            assigned_user_id=self.users["legal_b"].id, risk_level="high",
        )
        self.db.add_all([self.contract_a, self.contract_b])
        self.db.flush()

        version = ContractVersion(
            contract_id=self.contract_a.id, version_number=1,
            storage_key=f"probe/{self.tag}.txt", original_filename="probe.txt",
            mime_type="text/plain",
            sha256_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            content_text=text, created_by=self.users["legal_a"].id,
        )
        self.db.add(version)
        self.db.flush()
        self.clause = Clause(
            contract_id=self.contract_a.id, version_id=version.id,
            clause_number="5", heading="Limitation of Liability", body=text,
            category="limitation_of_liability", page_number=2,
        )
        self.db.add(self.clause)
        self.db.flush()
        self.finding = RiskFinding(
            contract_id=self.contract_a.id, version_id=version.id,
            clause_id=self.clause.id, finding_type="unlimited_liability",
            severity="critical", title="Unlimited liability", description="Unlimited liability",
            source_excerpt=text, source_page=2, confidence=0.9, review_status="open",
            finding_source="rule_match", policy_key="P1", viewpoint_role="supplier",
        )
        self.db.add(self.finding)
        self.db.commit()
        self.tokens = {key: self._login(u.email) for key, u in self.users.items()}

    def tearDown(self):
        from app.models.models import CompanyProfile, Contract

        try:
            self.db.rollback()
            for contract_id in [self.contract_a.id, self.contract_b.id] + self.contracts:
                row = self.db.query(Contract).filter(Contract.id == contract_id).first()
                if row is not None:
                    self.db.delete(row)
            self.db.flush()
            # Users stay (audit rows point at them); the company rows are removed.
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

    def test_profile_and_settings_are_company_scoped_and_audited(self):
        from app.models.models import AuditLog

        a = self.client.get("/api/v1/company/profile", headers=self._auth("legal_a"))
        b = self.client.get("/api/v1/company/profile", headers=self._auth("legal_b"))
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(b.status_code, 200, b.text)
        self.assertEqual(a.json()["id"], str(self.company_a.id))
        self.assertEqual(b.json()["id"], str(self.company_b.id))
        self.assertEqual(a.json()["name"], f"Alpha Co {self.tag}")

        patched = self.client.patch(
            "/api/v1/company/profile",
            json={"default_role": "purchaser"},
            headers=self._auth("legal_a"),
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["default_role"], "purchaser")
        b_after = self.client.get("/api/v1/company/profile", headers=self._auth("legal_b")).json()
        self.assertEqual(b_after["default_role"], "purchaser")
        # Company B kept its own name, so A's edit never touched B.
        self.assertEqual(b_after["name"], f"Beta Co {self.tag}")

        bad = self.client.patch(
            "/api/v1/company/profile",
            json={"default_role": "boss"},
            headers=self._auth("legal_a"),
        )
        self.assertEqual(bad.status_code, 400, bad.text)

        settings = self.client.patch(
            "/api/v1/company/policy-settings",
            json={"max_payment_days": 60, "liability_cap_months": 24},
            headers=self._auth("legal_a"),
        )
        self.assertEqual(settings.status_code, 200, settings.text)
        self.assertEqual(settings.json()["settings"]["max_payment_days"], 60)
        self.assertEqual(settings.json()["settings"]["liability_cap_months"], 24)

        invalid = self.client.patch(
            "/api/v1/company/policy-settings",
            json={"max_payment_days": 999},
            headers=self._auth("legal_a"),
        )
        self.assertEqual(invalid.status_code, 400, invalid.text)

        forbidden = self.client.patch(
            "/api/v1/company/policy-settings",
            json={"max_payment_days": 30},
            headers=self._auth("user_a"),
        )
        self.assertEqual(forbidden.status_code, 403, forbidden.text)
        forbidden_profile = self.client.patch(
            "/api/v1/company/profile", json={"name": "Hijack"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(forbidden_profile.status_code, 403, forbidden_profile.text)

        self.db.expire_all()
        actions = {
            row.action for row in self.db.query(AuditLog)
            .filter(AuditLog.resource_id == str(self.company_a.id)).all()
        }
        self.assertIn("company.profile_update", actions)
        self.assertIn("company.settings_update", actions)

    def test_contract_list_and_read_are_company_scoped(self):
        a_list = self.client.get("/api/v1/contracts", headers=self._auth("legal_a"))
        b_list = self.client.get("/api/v1/contracts", headers=self._auth("legal_b"))
        self.assertEqual(a_list.status_code, 200, a_list.text)
        self.assertEqual(b_list.status_code, 200, b_list.text)
        a_ids = {c["id"] for c in a_list.json()}
        b_ids = {c["id"] for c in b_list.json()}
        self.assertIn(self.contract_a.id, a_ids)
        self.assertNotIn(self.contract_b.id, a_ids)
        self.assertIn(self.contract_b.id, b_ids)
        self.assertNotIn(self.contract_a.id, b_ids)

        cross_read = self.client.get(f"/api/v1/contracts/{self.contract_a.id}",
                                     headers=self._auth("legal_b"))
        self.assertEqual(cross_read.status_code, 403, cross_read.text)
        cross_update = self.client.patch(
            f"/api/v1/contracts/{self.contract_a.id}",
            json={"title": "Hijacked"}, headers=self._auth("legal_b"),
        )
        self.assertEqual(cross_update.status_code, 403, cross_update.text)
        own_read = self.client.get(f"/api/v1/contracts/{self.contract_a.id}",
                                   headers=self._auth("legal_a"))
        self.assertEqual(own_read.status_code, 200, own_read.text)

    def test_cross_company_findings_and_review_are_blocked(self):
        from app.models.models import AuditLog

        cross_compliance = self.client.get(
            f"/api/v1/governance/contracts/{self.contract_a.id}/compliance",
            headers=self._auth("legal_b"),
        )
        self.assertEqual(cross_compliance.status_code, 403, cross_compliance.text)
        cross_risks = self.client.get(
            f"/api/v1/ai/risks/{self.contract_a.id}", headers=self._auth("legal_b"),
        )
        self.assertEqual(cross_risks.status_code, 403, cross_risks.text)
        cross_review = self.client.post(
            f"/api/v1/governance/risks/{self.finding.id}/review",
            json={"review_status": "accepted"}, headers=self._auth("legal_b"),
        )
        self.assertEqual(cross_review.status_code, 403, cross_review.text)

        own = self.client.get(
            f"/api/v1/governance/contracts/{self.contract_a.id}/compliance",
            headers=self._auth("legal_a"),
        )
        self.assertEqual(own.status_code, 200, own.text)
        data = own.json()
        self.assertEqual(data["company_role"], "supplier")
        self.assertEqual(data["viewpoint"], "supplier")
        self.assertEqual(data["findings"][0]["viewpoint"], "supplier")

        # Same clause, same stored contract, read from purchaser side: the
        # live playbook violation severity changes.
        self.db.expire_all()
        contract_a = self.db.query(type(self.contract_a)).filter(
            type(self.contract_a).id == self.contract_a.id).one()
        contract_a.company_role = "purchaser"
        self.db.commit()
        purchaser_view = self.client.get(
            f"/api/v1/governance/contracts/{self.contract_a.id}/compliance",
            headers=self._auth("legal_a"),
        )
        self.assertEqual(purchaser_view.status_code, 200, purchaser_view.text)
        violations = purchaser_view.json()["playbook_violations"]
        p1 = next(v for v in violations if v.get("policy_key") == "P1")
        self.assertEqual(p1["severity"], "low")
        self.assertEqual(p1["viewpoint"], "purchaser")

        review = self.client.post(
            f"/api/v1/governance/risks/{self.finding.id}/review",
            json={"review_status": "accepted"}, headers=self._auth("legal_a"),
        )
        self.assertEqual(review.status_code, 200, review.text)
        self.db.expire_all()
        self.assertIsNotNone(
            self.db.query(AuditLog).filter(
                AuditLog.action == "risk.review",
                AuditLog.resource_id == str(self.finding.id),
            ).first()
        )

    def test_contract_company_role_create_and_update_are_validated_and_audited(self):
        from app.models.models import AuditLog, Contract

        bad = self.client.post(
            "/api/v1/contracts",
            json={"title": f"Bad role {self.tag}", "contract_type": "msa",
                  "company_role": "boss"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(bad.status_code, 400, bad.text)

        created = self.client.post(
            "/api/v1/contracts",
            json={"title": f"Role contract {self.tag}", "contract_type": "msa",
                  "company_role": "purchaser"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.contracts.append(body["id"])
        self.assertEqual(body["company_role"], "purchaser")
        self.assertEqual(body["company_id"], str(self.company_a.id))

        patched = self.client.patch(
            f"/api/v1/contracts/{body['id']}",
            json={"company_role": "service_provider"},
            headers=self._auth("user_a"),
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["company_role"], "service_provider")

        invalid_patch = self.client.patch(
            f"/api/v1/contracts/{body['id']}",
            json={"company_role": "boss"}, headers=self._auth("user_a"),
        )
        self.assertEqual(invalid_patch.status_code, 400, invalid_patch.text)

        self.db.expire_all()
        audits = self.db.query(AuditLog).filter(
            AuditLog.resource_id == body["id"],
            AuditLog.action.in_(["contract.create", "contract.update"]),
        ).all()
        actions = {a.action for a in audits}
        self.assertIn("contract.create", actions)
        self.assertIn("contract.update", actions)
        update = next(a for a in audits if a.action == "contract.update")
        self.assertEqual(update.payload.get("company_role"), "service_provider")
        row = self.db.query(Contract).filter(Contract.id == body["id"]).one()
        self.assertEqual(row.company_id, self.company_a.id)


if __name__ == "__main__":
    unittest.main()
