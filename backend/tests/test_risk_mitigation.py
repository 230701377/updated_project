"""Phase 1 tests: playbook mitigation file, three finding blocks, review actions.

Pure tests need no database. The HTTP/DB tests need DATABASE_URL and clean up
the rows they create.
"""
import hashlib
import os
import sys
import unittest
import uuid
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services import risk_playbook
from app.services.ai.playbook import DEFAULT_POLICIES, PROHIBITED_TERMS, evaluate_policies_with
from app.services.ai.risk import RiskHit, detect_risks


def clause(body, heading="Liability", category="limitation_of_liability", page=3):
    return {
        "clause_number": "8",
        "heading": heading,
        "body": body,
        "category": category,
        "page_number": page,
    }


def _policy(**overrides):
    base = {
        "name": "Liability must be capped",
        "clause_category": "limitation_of_liability",
        "requirement": PROHIBITED_TERMS,
        "applies_to_types": [],
        "prohibited_patterns": [r"\bunlimited liability\b"],
        "severity": "critical",
        "guidance": "Cap liability.",
        "is_active": True,
        "updated_at": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class PlaybookFileTests(unittest.TestCase):
    def test_file_is_valid_and_matches_default_policies(self):
        data = risk_playbook.load_playbook()
        self.assertEqual(risk_playbook.validate_playbook(data), [])
        policies = data["policies"]
        self.assertEqual(len(policies), 8)
        self.assertEqual([p["key"] for p in policies], [f"P{i}" for i in range(1, 9)])
        self.assertEqual(
            {p["name"] for p in policies},
            {p["name"] for p in DEFAULT_POLICIES},
        )

    def test_all_8_policies_have_mitigation_and_legal_review_wording(self):
        covered = 0
        for policy in risk_playbook.file_policies():
            self.assertTrue(policy["business_impact"], policy["key"])
            self.assertTrue(policy["mitigation_steps"], policy["key"])
            wordings = policy["alternative_wordings"]
            self.assertTrue(wordings, policy["key"])
            for wording in wordings:
                self.assertIn("legal review", wording["disclaimer"].lower())
                self.assertTrue(wording["text"].strip())
            covered += 1
        self.assertEqual(covered, 8)

    def test_playbook_file_fields_are_merged_for_api(self):
        fields = risk_playbook.playbook_file_fields("Liability must be capped")
        self.assertEqual(fields["policy_key"], "P1")
        self.assertTrue(fields["mitigation_steps"])
        self.assertEqual(fields["wording_disclaimer"], "Draft, for legal review")
        self.assertEqual(set(fields["applies_to_company_roles"]),
                         set(risk_playbook.COMPANY_ROLES))


class SupplementaryMitigationMapTests(unittest.TestCase):
    def test_supplementary_map_is_valid_and_keeps_core_eight(self):
        data = risk_playbook.load_mitigation_map()
        self.assertEqual(risk_playbook.validate_mitigation_map(data), [])
        self.assertEqual(len(risk_playbook.file_policies()), 8)
        self.assertGreaterEqual(len(risk_playbook.supplementary_policies()), 7)

    def test_fallback_types_now_map_to_a_policy(self):
        cases = {
            "conflict:termination_notice": "P6",
            "missing_clause:termination": "P6",
            "unfavorable_jurisdiction": "P9",
            "waiver_of_jury_trial": "P9",
            "missing_clause:governing_law": "P9",
            "missing_warranty": "P10",
            "missing_clause:term": "P11",
            "missing_clause:confidentiality": "P12",
            "assignment_without_consent": "P13",
            "audit_rights_unlimited": "P14",
            "missing_clause:insurance": "P15",
            "missing_clause:intellectual_property": "P8",
            "auto_renewal_trap": "P5",
            "excessive_damages": "P1",
            "conflict:indemnification": "P3",
        }
        for finding_type, key in cases.items():
            policy = risk_playbook.policy_for_finding(finding_type)
            self.assertIsNotNone(policy, finding_type)
            self.assertEqual(policy["key"], key, finding_type)
            fields = risk_playbook.enrichment_for_finding(finding_type)
            self.assertTrue(fields["business_impact"], finding_type)
            self.assertTrue(fields["mitigation_steps"], finding_type)
            self.assertTrue(fields["alternative_wordings"], finding_type)

    def test_truly_unmapped_finding_stays_generic(self):
        class Legacy:
            finding_type = "high_risk_language_density"
            severity = "medium"

        blocks = risk_playbook.finding_blocks(Legacy())
        self.assertTrue(blocks["mitigation_is_generic"])
        self.assertIsNone(blocks["policy"])

    def test_supplementary_mapped_row_is_not_generic(self):
        class Row:
            finding_type = "conflict:termination_notice"
            severity = "medium"
            policy_key = None

        blocks = risk_playbook.finding_blocks(Row())
        self.assertFalse(blocks["mitigation_is_generic"])
        self.assertEqual(blocks["policy"]["key"], "P6")
        self.assertIn("legal review", blocks["wording_disclaimer"].lower())


class DensityTriggerSplitTests(unittest.TestCase):
    ALIASES = {
        "without limitation": "P1",
        "unlimited": "P1",
        "uncapped": "P1",
        "punitive": "P1",
        "liquidated damages": "P1",
        "forfeiture": "P1",
        "penalty": "P1",
        "penalties": "P1",
        "sole discretion": "P6",
        "unilaterally": "P6",
        "immediately terminate": "P6",
        "as is": "P10",
        "no warranty": "P10",
        "irrevocable": "P8",
        "assigns all": "P8",
        "exclusively": "P8",
        "perpetual": "P8",
        "worldwide": "P16",
        "non-compete": "P16",
    }

    def test_map_is_valid(self):
        self.assertEqual(
            risk_playbook.validate_mitigation_map(risk_playbook.load_mitigation_map()), [])

    def test_each_density_trigger_alias_maps_to_its_policy(self):
        finding_map = risk_playbook.load_mitigation_map()["finding_type_map"]
        for trigger, key in self.ALIASES.items():
            alias = f"high_risk_language_density:{trigger}"
            self.assertEqual(finding_map.get(alias), key, alias)
            policy = risk_playbook.policy_for_finding(
                "high_risk_language_density", trigger=trigger)
            self.assertIsNotNone(policy, alias)
            self.assertEqual(policy["key"], key, alias)
            fields = risk_playbook.enrichment_for_finding(
                "high_risk_language_density", trigger=trigger)
            self.assertTrue(fields["business_impact"], alias)
            self.assertTrue(fields["mitigation_steps"], alias)
            self.assertIn("legal review", fields["wording_disclaimer"].lower(), alias)

    def test_trigger_without_fitting_policy_stays_generic(self):
        for trigger in (None, "", "notwithstanding", "from time to time", "not a lexicon word"):
            self.assertIsNone(risk_playbook.policy_for_finding(
                "high_risk_language_density", trigger=trigger), repr(trigger))

    def test_density_finding_names_trigger_without_changing_type_or_severity(self):
        body = "The Supplier grants an irrevocable right to use the deliverables in all territories."
        findings = detect_risks([clause(body, heading="Licence", category="intellectual_property")])
        hit = next(f for f in findings if f.finding_type == "high_risk_language_density")
        self.assertIn("trigger: irrevocable", hit.evidence)
        self.assertIn("Trigger word: irrevocable.", hit.description)
        self.assertEqual(hit.policy_key, "P8")
        self.assertFalse(hit.mitigation_generic)
        expected_severity = "high" if hit.score_nlp >= 3.0 else (
            "medium" if hit.score_nlp >= 2.0 else "low")
        self.assertEqual(hit.severity, expected_severity)

    def test_legacy_row_maps_by_stored_evidence_trigger(self):
        class Row:
            finding_type = "high_risk_language_density"
            severity = "medium"
            evidence = "NLP density score: 2.50; trigger: sole discretion"
            description = "Clause 'X' contains an unusually high density of risk-laden language."
            clause_evidence = None
            source_excerpt = "Service may change at its sole discretion."

        blocks = risk_playbook.finding_blocks(Row())
        self.assertFalse(blocks["mitigation_is_generic"])
        self.assertEqual(blocks["policy"]["key"], "P6")

    def test_legacy_row_without_mappable_trigger_stays_generic(self):
        class Row:
            finding_type = "high_risk_language_density"
            severity = "medium"
            evidence = "NLP density score: 2.01"
            description = "Clause 'X' contains an unusually high density of risk-laden language."
            clause_evidence = {"text": "This Agreement may be amended from time to time."}

        blocks = risk_playbook.finding_blocks(Row())
        self.assertTrue(blocks["mitigation_is_generic"])
        self.assertIsNone(blocks["policy"])


class ThreeBlockTests(unittest.TestCase):
    def test_rule_finding_has_rule_source_evidence_and_mitigation(self):
        body = "Vendor's liability under this Agreement shall be unlimited and uncapped."
        findings = detect_risks([clause(body)])
        hit = next(f for f in findings if f.finding_type == "unlimited_liability")
        self.assertEqual(hit.finding_source, "rule_match")
        self.assertEqual(hit.policy_key, "P1")
        self.assertTrue(hit.business_impact)
        self.assertTrue(hit.mitigation_steps)
        self.assertTrue(hit.alternative_wording)
        self.assertIn("legal review", hit.wording_disclaimer.lower())
        evidence = hit.clause_evidence
        self.assertEqual(evidence["page"], 3)
        self.assertEqual(evidence["heading"], "Liability")
        self.assertEqual(evidence["clause_number"], "8")
        self.assertLessEqual(evidence["start_offset"], evidence["end_offset"])
        self.assertIn("unlimited", evidence["text"].lower())

    def test_policy_finding_has_policy_source_and_evidence(self):
        body = "Supplier's unlimited liability applies in all cases."
        findings = evaluate_policies_with([_policy()], "msa", [clause(body)])
        self.assertEqual(len(findings), 1)
        hit = findings[0]
        self.assertEqual(hit.finding_source, "policy_violation")
        self.assertEqual(hit.policy_key, "P1")
        self.assertIn("unlimited liability", hit.clause_evidence["text"].lower())
        self.assertTrue(hit.mitigation_steps)
        self.assertEqual(hit.wording_disclaimer, "Draft, for legal review")

    def test_three_layers_keep_distinct_sources_and_do_not_overwrite(self):
        body = "Supplier's unlimited liability applies in all cases."
        rule_hit = detect_risks([clause(body)])[0]
        policy_hit = evaluate_policies_with([_policy()], "msa", [clause(body)])[0]
        model_hit = RiskHit(
            finding_type="uncapped_damages",
            severity="critical",
            score_rule=0.0,
            score_nlp=0.9,
            score_llm=0.0,
            title="ML uncapped damages",
            description="Model prediction",
            evidence="ML",
            recommendation="Cap it.",
            source_excerpt=body,
            source_page=3,
            confidence=0.88,
            finding_source="model_prediction",
            clause_evidence={"text": body, "page": 3, "clause_id": None,
                             "heading": "Liability", "clause_number": "8",
                             "start_offset": 0, "end_offset": len(body)},
        )
        blocks = {
            "rule": risk_playbook.finding_blocks(rule_hit),
            "policy": risk_playbook.finding_blocks(policy_hit),
            "model": risk_playbook.finding_blocks(model_hit),
        }
        self.assertEqual(blocks["rule"]["source"], "rule_match")
        self.assertEqual(blocks["policy"]["source"], "policy_violation")
        self.assertEqual(blocks["model"]["source"], "model_prediction")
        self.assertEqual(len({b["source"] for b in blocks.values()}), 3)
        self.assertTrue(blocks["policy"]["policy_violation"])
        self.assertFalse(blocks["rule"]["policy_violation"])
        self.assertIsNotNone(blocks["model"]["model_prediction"])
        self.assertEqual(blocks["model"]["model_prediction"]["label"], "uncapped_damages")
        self.assertEqual(blocks["model"]["model_prediction"]["confidence"], 0.88)
        self.assertIsNone(blocks["rule"]["model_prediction"])
        self.assertTrue(blocks["rule"]["model_prediction_reason"])

    def test_every_finding_has_all_three_blocks(self):
        required = {
            "source", "model_prediction", "model_prediction_reason", "policy",
            "policy_violation", "clause_evidence", "business_impact", "mitigation",
            "mitigation_steps", "alternative_wording", "alternative_wordings",
            "wording_disclaimer", "viewpoint", "review_status", "reviewed_by",
            "reviewed_at", "recommendation", "source_excerpt", "source_page",
        }
        # A legacy-style row: no new columns set at all.
        legacy = SimpleNamespace(
            id="f-1", contract_id="c-1", version_id="v-1", clause_id=None,
            finding_type="missing_clause:payment_terms", severity="medium",
            title="Missing payment terms", description="No payment clause.",
            evidence="", recommendation="Add a payment clause.",
            source_excerpt=None, source_page=None, score_total=1.0, confidence=0.6,
            review_status="open", reviewer_comment=None, reviewed_by=None,
            reviewed_at=None, detector_version="hybrid-2.0", created_at=None,
        )
        blocks = risk_playbook.finding_blocks(legacy)
        self.assertTrue(required.issubset(blocks.keys()))
        self.assertEqual(blocks["source"], "rule_match")
        self.assertIsNone(blocks["model_prediction"])
        self.assertEqual(blocks["policy"]["key"], "P4")
        self.assertTrue(blocks["mitigation_steps"])
        self.assertIn("legal review", blocks["wording_disclaimer"].lower())


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class RiskReviewHttpTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from app.core.security import hash_password
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.models import User

        self.db = SessionLocal()
        self.client = TestClient(app)
        self.password = "Probe1234!"
        self.tag = uuid.uuid4().hex[:8]
        self.users = {}
        for role in ("legal", "contract_user"):
            email = f"risk-probe-{role}@example.com"
            existing = self.db.query(User).filter(User.email == email).first()
            if existing is not None:
                existing.hashed_password = hash_password(self.password)
                existing.role = role
                existing.is_active = True
                user = existing
            else:
                user = User(
                    email=email,
                    full_name=f"Risk probe {role}",
                    role=role,
                    hashed_password=hash_password(self.password),
                    is_active=True,
                )
                self.db.add(user)
            self.users[role] = user
        self.db.flush()

        from app.models.models import Clause, Contract, ContractVersion, RiskFinding

        self.contract = Contract(
            title=f"Risk mitigation probe {self.tag}",
            contract_number=f"RISK-{self.tag}",
            contract_type="service",
            status="draft",
            lifecycle_status="uploaded",
            analysis_status="completed",
            approval_status="not_submitted",
            risk_level="high",
        )
        self.db.add(self.contract)
        self.db.flush()
        self.text = "Vendor's liability under this Agreement shall be unlimited and uncapped."
        self.version = ContractVersion(
            contract_id=self.contract.id,
            version_number=1,
            storage_key=f"probe/{self.tag}.txt",
            original_filename="probe.txt",
            mime_type="text/plain",
            sha256_hash=hashlib.sha256(self.text.encode("utf-8")).hexdigest(),
            content_text=self.text,
            created_by=self.users["legal"].id,
        )
        self.db.add(self.version)
        self.db.flush()
        self.clause = Clause(
            contract_id=self.contract.id,
            version_id=self.version.id,
            clause_number="8",
            heading="Limitation of Liability",
            body=self.text,
            category="limitation_of_liability",
            page_number=3,
        )
        self.db.add(self.clause)
        self.db.flush()
        self.finding = RiskFinding(
            contract_id=self.contract.id,
            version_id=self.version.id,
            clause_id=self.clause.id,
            finding_type="unlimited_liability",
            severity="critical",
            score_rule=4.0,
            score_total=4.0,
            title="Unlimited liability exposure",
            description="Clause matches the rule for unlimited liability.",
            evidence="Matched pattern",
            recommendation="Negotiate a liability cap.",
            source_excerpt=self.text,
            source_page=3,
            confidence=0.9,
            review_status="open",
            finding_source="rule_match",
            policy_key="P1",
            clause_evidence={"text": self.text, "page": 3, "clause_id": self.clause.id,
                             "heading": "Limitation of Liability", "clause_number": "8",
                             "start_offset": 0, "end_offset": len(self.text)},
            business_impact="Uncapped liability puts the company balance sheet at risk.",
            mitigation="Set a cap equal to 12 months of fees.",
            mitigation_steps=["Set a cap equal to fees paid in the last 12 months."],
            alternative_wording="Draft wording: liability is capped at fees paid in the last 12 months.",
            wording_disclaimer="Draft, for legal review",
        )
        self.db.add(self.finding)
        self.db.commit()

        self.tokens = {role: self._login(user.email) for role, user in self.users.items()}

    def tearDown(self):
        from app.models.models import Contract

        try:
            contract = self.db.query(Contract).filter(Contract.id == self.contract.id).first()
            if contract is not None:
                self.db.delete(contract)
                self.db.commit()
        finally:
            self.db.close()

    def _login(self, email):
        response = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": self.password},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    def _auth(self, role):
        return {"Authorization": f"Bearer {self.tokens[role]}"}

    def _snapshot(self):
        from app.models.models import Clause, ContractVersion

        self.db.expire_all()
        version = self.db.query(ContractVersion).filter(ContractVersion.id == self.version.id).one()
        clause = self.db.query(Clause).filter(Clause.id == self.clause.id).one()
        return (
            version.content_text,
            hashlib.sha256(version.content_text.encode("utf-8")).hexdigest(),
            version.sha256_hash,
            clause.body,
        )

    def test_compliance_response_has_three_blocks_for_each_finding(self):
        response = self.client.get(
            f"/api/v1/governance/contracts/{self.contract.id}/compliance",
            headers=self._auth("legal"),
        )
        self.assertEqual(response.status_code, 200, response.text)
        findings = response.json()["findings"]
        self.assertEqual(len(findings), 1)
        f = findings[0]
        for key in (
            "source", "model_prediction", "model_prediction_reason", "policy",
            "policy_violation", "clause_evidence", "business_impact", "mitigation",
            "mitigation_steps", "alternative_wording", "wording_disclaimer",
            "viewpoint", "review_status", "reviewed_by", "reviewed_at",
        ):
            self.assertIn(key, f)
        self.assertEqual(f["source"], "rule_match")
        self.assertIsNone(f["model_prediction"])
        self.assertEqual(f["policy"]["key"], "P1")
        self.assertEqual(f["clause_evidence"]["page"], 3)
        self.assertTrue(f["mitigation_steps"])
        self.assertEqual(f["wording_disclaimer"], "Draft, for legal review")

    def test_review_actions_change_status_and_never_change_contract_text(self):
        from app.models.models import AuditLog

        before = self._snapshot()
        for status in ("accepted", "escalated", "dismissed"):
            response = self.client.post(
                f"/api/v1/governance/risks/{self.finding.id}/review",
                json={"review_status": status, "comment": f"decision: {status}"},
                headers=self._auth("legal"),
            )
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["review_status"], status)
            self.assertEqual(body["reviewer_comment"], f"decision: {status}")
            self.assertIsNotNone(body["reviewed_by"])
            self.assertIn("policy_violation", body)
            self.assertIn("mitigation_steps", body)
            self.assertEqual(self._snapshot(), before)

        self.db.expire_all()
        audits = (
            self.db.query(AuditLog)
            .filter(AuditLog.action == "risk.review",
                    AuditLog.resource_id == str(self.finding.id))
            .order_by(AuditLog.sequence.asc())
            .all()
        )
        self.assertEqual(len(audits), 3)
        self.assertEqual(audits[0].payload.get("old_status"), "open")
        self.assertEqual(audits[0].payload.get("status"), "accepted")
        self.assertEqual(audits[0].payload.get("comment"), "decision: accepted")
        self.assertEqual(audits[-1].payload.get("status"), "dismissed")

    def test_contract_user_cannot_review_a_finding(self):
        response = self.client.post(
            f"/api/v1/governance/risks/{self.finding.id}/review",
            json={"review_status": "accepted"},
            headers=self._auth("contract_user"),
        )
        self.assertEqual(response.status_code, 403, response.text)

    def test_playbook_endpoint_returns_mitigation_and_roles(self):
        response = self.client.get("/api/v1/governance/playbook", headers=self._auth("legal"))
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["playbook_version"], "1.0")
        self.assertEqual(data["wording_disclaimer"], "Draft, for legal review")
        policy = next(p for p in data["policies"] if p["name"] == "Liability must be capped")
        self.assertEqual(policy["policy_key"], "P1")
        self.assertTrue(policy["business_impact"])
        self.assertTrue(policy["mitigation_steps"])
        self.assertTrue(policy["alternative_wordings"])
        self.assertEqual(len(policy["applies_to_company_roles"]), 4)


if __name__ == "__main__":
    unittest.main()
