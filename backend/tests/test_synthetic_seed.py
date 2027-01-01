"""Phase 6 tests: synthetic seed counts, idempotence, flags and scenarios.

Pure tests need no database. DB/HTTP tests need DATABASE_URL and use the
existing seeded demo users/workflow; the seeder leaves its synthetic rows in
place (they are the demo data) and can be run again safely.
"""
import os
import sys
import unittest
from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import seed_synthetic_demo as seed_mod


class SyntheticSeedPureTests(unittest.TestCase):
    def test_expected_counts_are_exact(self):
        self.assertEqual(
            seed_mod.EXPECTED_COUNTS,
            {
                "company_profiles": 5,
                "organizations": 10,
                "contacts": 10,
                "templates": 5,
                "contracts": 20,
                "approval_scenarios": 5,
            },
        )

    def test_seed_specs_have_exact_sizes_and_markers(self):
        self.assertEqual(len(seed_mod.COMPANY_SPECS), 5)
        self.assertEqual(len(seed_mod.ORG_SPECS), 10)
        self.assertEqual(len(seed_mod.TEMPLATE_SPECS), 5)
        self.assertEqual(len(seed_mod.TYPE_SEQUENCE), 20)
        self.assertEqual(len(seed_mod.ROLE_SEQUENCE), 20)
        self.assertEqual(len(seed_mod.SCENARIO_SPECS), 5)
        for spec in seed_mod.COMPANY_SPECS:
            self.assertTrue(spec["name"].startswith(seed_mod.PREFIX))
        for spec in seed_mod.ORG_SPECS:
            self.assertTrue(spec["name"].startswith(seed_mod.PREFIX))
            self.assertTrue(spec["contact_name"].startswith(seed_mod.PREFIX))
            self.assertTrue(spec["contact_email"].endswith(seed_mod.DEMO_EMAIL_DOMAIN))
        for spec in seed_mod.TEMPLATE_SPECS:
            self.assertTrue(spec["name"].startswith(seed_mod.PREFIX))
            self.assertTrue(spec["template_key"].startswith("synthetic_demo_"))
        self.assertEqual(seed_mod.FIXED_SEED, 20261217)

    def test_five_templates_cover_required_types(self):
        self.assertEqual(
            {spec["contract_type"] for spec in seed_mod.TEMPLATE_SPECS},
            {"nda", "msa", "sow", "vendor", "service"},
        )

    def test_twenty_contracts_cover_all_four_company_roles_and_five_types(self):
        roles = Counter(seed_mod.ROLE_SEQUENCE)
        types = Counter(seed_mod.TYPE_SEQUENCE)
        self.assertEqual(
            roles,
            {"supplier": 5, "service_provider": 5, "customer": 5, "purchaser": 5},
        )
        self.assertEqual(
            types,
            {"nda": 4, "msa": 4, "sow": 4, "vendor": 4, "service": 4},
        )

    def test_five_approval_scenarios_include_rejection_and_change_request(self):
        actions = {spec["action"] for spec in seed_mod.SCENARIO_SPECS.values()}
        self.assertEqual(
            actions,
            {"pending_legal", "manager_pending", "approved", "rejected", "changes_requested"},
        )
        rejected = seed_mod.SCENARIO_SPECS[3]
        changes = seed_mod.SCENARIO_SPECS[4]
        self.assertTrue(rejected["comment"].strip())
        self.assertTrue(changes["comment"].strip())
        self.assertIn("rejection", rejected["comment"].lower())
        self.assertIn("change request", changes["comment"].lower())

    def test_stable_ids_are_deterministic(self):
        self.assertEqual(seed_mod.stable_id("contract:SYN-DEMO-001"), seed_mod.stable_id("contract:SYN-DEMO-001"))
        self.assertNotEqual(seed_mod.stable_id("contract:SYN-DEMO-001"), seed_mod.stable_id("contract:SYN-DEMO-002"))
        self.assertEqual(
            [seed_mod._contract_number(i) for i in range(3)],
            ["SYN-DEMO-001", "SYN-DEMO-002", "SYN-DEMO-003"],
        )

    def test_scenario_contract_body_contains_risky_phrases(self):
        body = seed_mod._scenario_body("[SYNTHETIC] Meridian Manufacturing", "[SYNTHETIC] Orbit Logistics")
        self.assertIn("unlimited", body.lower())
        self.assertIn("no reference to gdpr", body.lower())
        self.assertIn("net 5", body.lower())
        self.assertIn("synthetic demo", body.lower())


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class SyntheticSeedDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.db.session import SessionLocal
        from app.models.models import (
            Approval, CompanyProfile, Contact, Contract, ContractTemplate,
            Organization, RiskFinding, Obligation,
        )

        cls.db = SessionLocal()
        cls.models = {
            "CompanyProfile": CompanyProfile,
            "Organization": Organization,
            "Contact": Contact,
            "ContractTemplate": ContractTemplate,
            "Contract": Contract,
            "Approval": Approval,
            "RiskFinding": RiskFinding,
            "Obligation": Obligation,
        }
        try:
            cls.first = seed_mod.seed(cls.db)
            cls.second = seed_mod.seed(cls.db)
        except RuntimeError as exc:
            cls.db.close()
            raise unittest.SkipTest(str(exc))

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def _synthetic_contracts(self):
        Contract = self.models["Contract"]
        return (
            self.db.query(Contract)
            .filter(Contract.contract_number.like("SYN-DEMO-%"))
            .order_by(Contract.contract_number.asc())
            .all()
        )

    def test_exact_counts_and_no_duplicates_after_second_run(self):
        m = self.models
        self.assertEqual(self.first["counts"], seed_mod.EXPECTED_COUNTS)
        self.assertEqual(self.second["counts"], seed_mod.EXPECTED_COUNTS)
        companies = self.db.query(m["CompanyProfile"]).filter(
            m["CompanyProfile"].name.startswith(seed_mod.PREFIX)
        ).all()
        orgs = self.db.query(m["Organization"]).filter(
            m["Organization"].name.startswith(seed_mod.PREFIX)
        ).all()
        contacts = self.db.query(m["Contact"]).filter(
            m["Contact"].name.startswith(seed_mod.PREFIX)
        ).all()
        templates = self.db.query(m["ContractTemplate"]).filter(
            m["ContractTemplate"].name.startswith(seed_mod.PREFIX)
        ).all()
        contracts = self._synthetic_contracts()
        self.assertEqual(len(companies), 5)
        self.assertEqual(len(orgs), 10)
        self.assertEqual(len(contacts), 10)
        self.assertEqual(len(templates), 5)
        self.assertEqual(len(contracts), 20)
        self.assertEqual(len({c.contract_number for c in contracts}), 20)
        self.assertEqual(len({o.name for o in orgs}), 10)

        # Second run created nothing new.
        self.assertEqual(sum(self.second["created"].values()), 0)

        # Every seeded row in a flagged table is marked synthetic.
        for row in companies + orgs + contacts + templates + contracts:
            self.assertTrue(row.is_synthetic, f"not synthetic: {row}")
        for c in contracts:
            self.assertTrue(c.title.startswith(seed_mod.PREFIX), c.title)
            self.assertIn("synthetic_demo", (c.tags or []))

    def test_five_approval_scenarios_flagged_and_scenario_states(self):
        m = self.models
        contracts = self._synthetic_contracts()
        scenario_contracts = [c for c in contracts if c.contract_number in {
            "SYN-DEMO-001", "SYN-DEMO-002", "SYN-DEMO-003", "SYN-DEMO-004", "SYN-DEMO-005"
        }]
        self.assertEqual(len(scenario_contracts), 5)
        approval_contract_ids = {
            str(a.contract_id)
            for a in self.db.query(m["Approval"]).filter(m["Approval"].is_synthetic == True).all()  # noqa: E712
        }
        self.assertEqual(approval_contract_ids, {str(c.id) for c in scenario_contracts})
        for c in scenario_contracts:
            rows = (
                self.db.query(m["Approval"])
                .filter(m["Approval"].contract_id == c.id)
                .order_by(m["Approval"].step_index.asc())
                .all()
            )
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(a.is_synthetic for a in rows))

        by_num = {c.contract_number: c for c in scenario_contracts}
        self.assertEqual(by_num["SYN-DEMO-001"].status, "pending_approval")
        self.assertEqual(
            self.db.query(m["Approval"])
            .filter(m["Approval"].contract_id == by_num["SYN-DEMO-001"].id)
            .order_by(m["Approval"].step_index.asc()).first().decision,
            "pending",
        )
        self.assertEqual(by_num["SYN-DEMO-002"].status, "pending_approval")
        rows_002 = (
            self.db.query(m["Approval"])
            .filter(m["Approval"].contract_id == by_num["SYN-DEMO-002"].id)
            .order_by(m["Approval"].step_index.asc()).all()
        )
        self.assertEqual([r.decision for r in rows_002[:2]], ["approved", "pending"])
        self.assertEqual(by_num["SYN-DEMO-003"].status, "approved")
        self.assertTrue(all(
            r.decision == "approved" for r in self.db.query(m["Approval"]).filter(
                m["Approval"].contract_id == by_num["SYN-DEMO-003"].id
            ).all()
        ))
        rejected_001 = (
            self.db.query(m["Approval"])
            .filter(m["Approval"].contract_id == by_num["SYN-DEMO-004"].id)
            .order_by(m["Approval"].step_index.asc()).first()
        )
        self.assertEqual(by_num["SYN-DEMO-004"].status, "rejected")
        self.assertEqual(rejected_001.decision, "rejected")
        self.assertTrue((rejected_001.comments or "").strip())
        changes_001 = (
            self.db.query(m["Approval"])
            .filter(m["Approval"].contract_id == by_num["SYN-DEMO-005"].id)
            .order_by(m["Approval"].step_index.asc()).first()
        )
        self.assertEqual(by_num["SYN-DEMO-005"].status, "changes_requested")
        self.assertEqual(changes_001.decision, "changes_requested")
        self.assertTrue((changes_001.comments or "").strip())

    def test_visible_to_default_company_and_has_demo_artifacts(self):
        from app.services.company_scope import DEFAULT_COMPANY_ID

        contracts = self._synthetic_contracts()
        for c in contracts[:5]:
            self.assertEqual(str(c.company_id), DEFAULT_COMPANY_ID)
            self.assertIsNotNone(c.organization_id)
            self.assertIsNotNone(c.primary_contact_id)
        scenario = contracts[0]
        findings = self.db.query(self.models["RiskFinding"]).filter(
            self.models["RiskFinding"].contract_id == scenario.id
        ).all()
        self.assertGreaterEqual(len(findings), 1)
        self.assertTrue(any(f.business_impact for f in findings))
        self.assertTrue(any(f.mitigation_steps for f in findings))
        self.assertTrue(any(f.alternative_wording for f in findings))
        self.assertTrue(any(f.wording_disclaimer for f in findings))
        obligations = self.db.query(self.models["Obligation"]).filter(
            self.models["Obligation"].contract_id.in_([c.id for c in contracts])
        ).all()
        self.assertGreater(len(obligations), 0)

    def test_http_responses_expose_synthetic_flags_for_ui_badges(self):
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user
        from app.main import app
        from app.services.company_scope import DEFAULT_COMPANY_ID

        actor = SimpleNamespace(
            id="synthetic-seed-read",
            email="admin@acme.io",
            full_name="Admin",
            role="admin",
            company_id=DEFAULT_COMPANY_ID,
            is_active=True,
        )
        original = app.dependency_overrides.get(get_current_user)
        app.dependency_overrides[get_current_user] = lambda: actor
        try:
            client = TestClient(app)
            contracts = client.get("/api/v1/contracts", params={"limit": 500})
            self.assertEqual(contracts.status_code, 200, contracts.text)
            synthetic_contracts = [
                c for c in contracts.json() if str(c.get("contract_number", "")).startswith("SYN-DEMO-")
            ]
            self.assertEqual(len(synthetic_contracts), 20)
            self.assertTrue(all(c["is_synthetic"] is True for c in synthetic_contracts))

            templates = client.get("/api/v1/templates")
            self.assertEqual(templates.status_code, 200, templates.text)
            synthetic_templates = [t for t in templates.json() if t["is_synthetic"]]
            self.assertEqual(len(synthetic_templates), 5)

            orgs = client.get("/api/v1/organizations", params={"limit": 500})
            self.assertEqual(orgs.status_code, 200, orgs.text)
            synthetic_orgs = [o for o in orgs.json() if o.get("is_synthetic")]
            self.assertEqual(len(synthetic_orgs), 10)
            detail = client.get(f"/api/v1/organizations/{synthetic_orgs[0]['id']}")
            self.assertEqual(detail.status_code, 200, detail.text)
            contacts = detail.json()["contacts"]
            self.assertTrue(contacts)
            self.assertTrue(all(c["is_synthetic"] is True for c in contacts))
        finally:
            if original is None:
                app.dependency_overrides.pop(get_current_user, None)
            else:
                app.dependency_overrides[get_current_user] = original

    def test_demo_pages_have_synthetic_obligations_renewals_and_valid_audit(self):
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user
        from app.main import app
        from app.services.company_scope import DEFAULT_COMPANY_ID

        actor = SimpleNamespace(
            id="synthetic-seed-read",
            email="admin@acme.io",
            full_name="Admin",
            role="admin",
            company_id=DEFAULT_COMPANY_ID,
            is_active=True,
        )
        original = app.dependency_overrides.get(get_current_user)
        app.dependency_overrides[get_current_user] = lambda: actor
        try:
            client = TestClient(app)
            obligations = client.get("/api/v1/obligations")
            self.assertEqual(obligations.status_code, 200, obligations.text)
            synthetic_obligations = [
                o for o in obligations.json()
                if str(o.get("contract_id")) in {str(c.id) for c in self._synthetic_contracts()}
            ]
            self.assertGreater(len(synthetic_obligations), 0)

            renewals = client.get("/api/v1/obligations/renewals", params={"days": 365})
            self.assertEqual(renewals.status_code, 200, renewals.text)
            by_number = {r.get("contract_number"): r for r in renewals.json()}
            self.assertIn("SYN-DEMO-007", by_number)
            self.assertTrue(by_number["SYN-DEMO-007"]["auto_renew"])
            self.assertTrue(by_number["SYN-DEMO-007"]["action_required"])

            verify = client.get("/api/v1/audit/verify")
            self.assertEqual(verify.status_code, 200, verify.text)
            self.assertTrue(verify.json()["valid"])
        finally:
            if original is None:
                app.dependency_overrides.pop(get_current_user, None)
            else:
                app.dependency_overrides[get_current_user] = original

    def test_frontend_uses_reusable_badge_on_required_pages(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        badge = (root / "frontend/components/SyntheticBadge.tsx").read_text(encoding="utf-8")
        self.assertIn("Synthetic demo data", badge)
        for rel in [
            "frontend/app/(app)/contracts/page.tsx",
            "frontend/app/(app)/contracts/[id]/page.tsx",
            "frontend/app/(app)/organizations/page.tsx",
            "frontend/app/(app)/organizations/[id]/page.tsx",
        ]:
            source = (root / rel).read_text(encoding="utf-8")
            self.assertIn("SyntheticBadge", source, rel)
        contracts_page = (root / "frontend/app/(app)/contracts/page.tsx").read_text(encoding="utf-8")
        self.assertIn("Synthetic demo templates", contracts_page)
