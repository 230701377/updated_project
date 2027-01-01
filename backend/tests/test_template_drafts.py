"""Phase 3 tests: deterministic contract drafts for five contract types.

Pure tests need no database. HTTP/DB tests need DATABASE_URL and clean up the
contracts they create (audit rows and probe users stay, like Phase 2 tests).
"""
import hashlib
import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services import template_drafts
from app.services.ai.clauses import (
    CATEGORIES,
    classify_clauses_detailed_batch,
    extract_clauses,
)
from app.services.parser import parse_document

EXPECTED_TYPES = ["nda", "msa", "sow", "vendor", "service"]
PLACEHOLDERS = template_drafts.PLACEHOLDER_RE


class TemplateFileTests(unittest.TestCase):
    def test_five_templates_with_unique_keys_and_types(self):
        templates = template_drafts.template_document()["templates"]
        self.assertEqual(len(templates), 5)
        keys = [t["template_key"] for t in templates]
        self.assertEqual(len(set(keys)), 5)
        self.assertEqual(sorted(t["contract_type"] for t in templates), sorted(EXPECTED_TYPES))
        for tpl in templates:
            self.assertTrue(tpl["name"])
            self.assertTrue(tpl["document_title"])
            self.assertTrue(tpl["description"])
            self.assertTrue(tpl["fields"])
            self.assertGreaterEqual(len(tpl["clauses"]), 8)
            self.assertTrue(tpl["expected_clause_categories"])

    def test_required_and_recommended_categories_are_known(self):
        for tpl in template_drafts.template_document()["templates"]:
            for cat in tpl["required_clauses"] + tpl["recommended_clauses"] + tpl["expected_clause_categories"]:
                self.assertIn(cat, CATEGORIES, f"{tpl['template_key']}: {cat}")

    def test_fields_schema_is_valid_and_unique(self):
        for tpl in template_drafts.template_document()["templates"]:
            keys = [f["key"] for f in tpl["fields"]]
            self.assertEqual(len(keys), len(set(keys)), tpl["template_key"])
            self.assertIn("our_company_name", keys)
            self.assertIn("counterparty_name", keys)
            self.assertIn("effective_date", keys)
            for spec in tpl["fields"]:
                self.assertIn(spec["type"], {"text", "textarea", "date", "number", "select"})
                if spec["type"] == "select":
                    self.assertTrue(spec.get("options"))
                    self.assertIn(spec.get("default"), spec["options"])
                if spec["type"] == "number":
                    self.assertIn("min", spec)
                    self.assertIn("max", spec)
                    self.assertLessEqual(spec["min"], spec["max"])

    def test_every_placeholder_has_a_field_or_builtin(self):
        builtins = set(template_drafts.BUILTIN_VALUES)
        for tpl in template_drafts.template_document()["templates"]:
            field_keys = {f["key"] for f in tpl["fields"]}
            texts = [tpl.get("preamble", "")] + [c["body"] for c in tpl["clauses"]]
            for text in texts:
                for name in PLACEHOLDERS.findall(text):
                    self.assertTrue(
                        name in field_keys or name in builtins,
                        f"{tpl['template_key']}: placeholder {name} has no source",
                    )


class TemplateChoiceTests(unittest.TestCase):
    def test_choice_by_type_and_role_for_all_five_types(self):
        expected = {
            "nda": "nda_standard",
            "msa": "msa_standard",
            "sow": "sow_standard",
            "vendor": "vendor_standard",
            "service": "service_standard",
        }
        for ctype in EXPECTED_TYPES:
            for role in ["supplier", "service_provider", "customer", "purchaser"]:
                chosen = template_drafts.choose_template(ctype, role)
                self.assertIsNotNone(chosen, (ctype, role))
                self.assertEqual(chosen["template_key"], expected[ctype])

    def test_aliases_and_case_are_resolved(self):
        cases = {
            "NDA": "nda_standard",
            "Mutual NDA": "nda_standard",
            "Master Services Agreement": "msa_standard",
            "Statement of Work": "sow_standard",
            "Vendor Agreement": "vendor_standard",
            "Vendor Services Agreement": "vendor_standard",
            "Service Agreement": "service_standard",
            "Services Agreement": "service_standard",
        }
        for raw, key in cases.items():
            chosen = template_drafts.choose_template(raw, "purchaser")
            self.assertIsNotNone(chosen, raw)
            self.assertEqual(chosen["template_key"], key, raw)

    def test_unknown_type_returns_none(self):
        self.assertIsNone(template_drafts.choose_template("lease", "supplier"))
        self.assertIsNone(template_drafts.choose_template("", "supplier"))

    def test_list_templates_filters_by_type(self):
        rows = template_drafts.list_templates("vendor", "purchaser")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["template_key"], "vendor_standard")
        self.assertTrue(rows[0]["allowed_for_role"])
        self.assertEqual(len(rows[0]["fields"]), len(
            template_drafts.get_template("vendor_standard")["fields"]
        ))


class TemplateValidationTests(unittest.TestCase):
    def _vendor(self):
        return template_drafts.get_template("vendor_standard")

    def _valid_fields(self):
        tpl = self._vendor()
        fields = template_drafts.sample_fields(tpl, "purchaser")
        fields["our_company_name"] = "Acme Buyer Ltd"
        fields["counterparty_name"] = "Northstar Vendor Inc"
        fields["effective_date"] = "2026-01-01"
        fields["expiration_date"] = "2026-12-31"
        return fields

    def test_valid_fields_pass_and_have_no_errors(self):
        tpl = self._vendor()
        cleaned, errors = template_drafts.validate_fields(tpl, self._valid_fields(), "purchaser")
        self.assertEqual(errors, [])
        self.assertEqual(cleaned["counterparty_name"], "Northstar Vendor Inc")
        self.assertEqual(cleaned["payment_days"], 30)

    def test_missing_required_field_is_reported(self):
        tpl = self._vendor()
        fields = self._valid_fields()
        del fields["counterparty_name"]
        fields["effective_date"] = ""
        _, errors = template_drafts.validate_fields(tpl, fields, "purchaser")
        self.assertTrue(any("Counterparty name" in e for e in errors))
        self.assertTrue(any("Effective date" in e for e in errors))

    def test_unknown_field_is_rejected(self):
        tpl = self._vendor()
        fields = self._valid_fields()
        fields["injected"] = "value"
        _, errors = template_drafts.validate_fields(tpl, fields, "purchaser")
        self.assertTrue(any("Unknown field 'injected'" in e for e in errors))

    def test_expiration_before_effective_is_rejected(self):
        tpl = self._vendor()
        fields = self._valid_fields()
        fields["effective_date"] = "2026-12-31"
        fields["expiration_date"] = "2026-01-01"
        _, errors = template_drafts.validate_fields(tpl, fields, "purchaser")
        self.assertTrue(any("Expiration date" in e for e in errors))

    def test_bad_date_and_number_ranges_are_rejected(self):
        tpl = self._vendor()
        fields = self._valid_fields()
        fields["effective_date"] = "01/01/2026"
        fields["payment_days"] = 999
        fields["fees"] = -5
        fields["liability_cap_months"] = 2.5
        fields["currency"] = "BTC"
        _, errors = template_drafts.validate_fields(tpl, fields, "purchaser")
        joined = " | ".join(errors)
        self.assertIn("YYYY-MM-DD", joined)
        self.assertIn("Payment days", joined)
        self.assertIn("Total fees", joined)
        self.assertIn("whole number", joined)
        self.assertIn("Currency", joined)

    def test_long_text_and_control_characters_are_rejected(self):
        tpl = self._vendor()
        fields = self._valid_fields()
        fields["our_company_name"] = "A" * 500
        fields["counterparty_name"] = "Bad\x00Name"
        _, errors = template_drafts.validate_fields(tpl, fields, "purchaser")
        joined = " | ".join(errors)
        self.assertIn("longer than", joined)
        self.assertIn("control characters", joined)

    def test_invalid_company_role_is_rejected(self):
        tpl = self._vendor()
        _, errors = template_drafts.validate_fields(tpl, self._valid_fields(), "boss")
        self.assertTrue(any("company_role" in e for e in errors))

    def test_render_is_deterministic_for_same_fields(self):
        tpl = self._vendor()
        cleaned, errors = template_drafts.validate_fields(tpl, self._valid_fields(), "purchaser")
        self.assertEqual(errors, [])
        first = template_drafts.render_text(tpl, cleaned, "purchaser")
        second = template_drafts.render_text(tpl, cleaned, "purchaser")
        self.assertEqual(first, second)
        self.assertIn("Acme Buyer Ltd", first)
        self.assertIn("Northstar Vendor Inc", first)
        self.assertIn("\"Customer\"", first)
        self.assertIn("\"Vendor\"", first)
        self.assertIn("Net 30", first)

    def test_role_changes_party_labels(self):
        tpl = template_drafts.get_template("msa_standard")
        fields = template_drafts.sample_fields(tpl, "supplier")
        fields["our_company_name"] = "Acme Seller Ltd"
        fields["counterparty_name"] = "Northstar Buyer Inc"
        supplier_text = template_drafts.preview(
            "msa_standard", None, "supplier", fields
        )["rendered_text"]
        purchaser_text = template_drafts.preview(
            "msa_standard", None, "purchaser", fields
        )["rendered_text"]
        self.assertIn("Acme Seller Ltd (\"Supplier\")", supplier_text)
        self.assertIn("Acme Seller Ltd (\"Customer\")", purchaser_text)
        self.assertNotEqual(supplier_text, purchaser_text)


class TemplatePipelineTests(unittest.TestCase):
    """Each of the 5 templates: DOCX -> parse_document -> clauses -> classifier."""

    def test_five_templates_roundtrip_parser_clause_extraction_and_classifier(self):
        report = {}
        for tpl in template_drafts.template_document()["templates"]:
            role = "purchaser"
            fields = template_drafts.sample_fields(tpl, role)
            cleaned, errors = template_drafts.validate_fields(tpl, fields, role)
            self.assertEqual(errors, [], tpl["template_key"])

            docx_bytes = template_drafts.render_docx(tpl, cleaned, role)
            text, pages, page_text, mime = parse_document("draft.docx", docx_bytes)
            self.assertIn("wordprocessingml", mime)
            self.assertGreaterEqual(len(text), 500, tpl["template_key"])

            raw_clauses = extract_clauses(page_text)
            self.assertGreaterEqual(len(raw_clauses), 8, tpl["template_key"])
            classifications = classify_clauses_detailed_batch(raw_clauses)
            categories = [c["category"] for c in classifications]
            report[tpl["template_key"]] = {
                "clauses_extracted": len(raw_clauses),
                "categories": sorted(set(categories)),
            }
            missing = set(tpl["expected_clause_categories"]) - set(categories)
            self.assertEqual(
                missing, set(),
                f"{tpl['template_key']} missing categories {missing}; "
                f"got {sorted(set(categories))}",
            )
        print("TEMPLATE_PIPELINE_REPORT", report)


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class TemplateDraftHttpTests(unittest.TestCase):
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
        self.created_contracts = []

        self.users = {}
        for key, role in (("user", "contract_user"), ("legal", "legal")):
            user = User(
                email=f"draft-probe-{key}-{self.tag}@example.com",
                full_name=f"Draft probe {key}",
                role=role,
                hashed_password=hash_password(self.password),
                is_active=True,
            )
            self.db.add(user)
            self.db.flush()
            self.users[key] = user
        self.db.commit()
        self.tokens = {key: self._login(u.email) for key, u in self.users.items()}

    def tearDown(self):
        from app.models.models import Contract

        try:
            self.db.rollback()
            for contract_id in self.created_contracts:
                row = self.db.query(Contract).filter(Contract.id == contract_id).first()
                if row is not None:
                    self.db.delete(row)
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

    def _vendor_fields(self):
        tpl = template_drafts.get_template("vendor_standard")
        fields = template_drafts.sample_fields(tpl, "purchaser")
        fields["our_company_name"] = f"Acme Buyer {self.tag}"
        fields["counterparty_name"] = f"Northstar Vendor {self.tag}"
        fields["effective_date"] = "2026-01-01"
        fields["expiration_date"] = "2026-12-31"
        fields["fees"] = 25000
        return fields

    def test_templates_endpoint_returns_schema_and_choice(self):
        res = self.client.get(
            "/api/v1/contract-drafts/templates",
            params={"contract_type": "vendor", "company_role": "purchaser"},
            headers=self._auth("user"),
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["selected_template_key"], "vendor_standard")
        self.assertEqual(len(body["templates"]), 1)
        self.assertEqual(body["templates"][0]["template_key"], "vendor_standard")
        self.assertTrue(body["templates"][0]["fields"])
        self.assertEqual(sorted(body["contract_types"]), sorted(EXPECTED_TYPES))

        bad = self.client.get(
            "/api/v1/contract-drafts/templates",
            params={"contract_type": "made_up"},
            headers=self._auth("user"),
        )
        self.assertEqual(bad.status_code, 400, bad.text)

    def test_preview_validates_fields_and_renders_text(self):
        res = self.client.post(
            "/api/v1/contract-drafts/preview",
            json={
                "contract_type": "vendor",
                "company_role": "purchaser",
                "fields": self._vendor_fields(),
            },
            headers=self._auth("legal"),
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["template_key"], "vendor_standard")
        self.assertIn(f"Northstar Vendor {self.tag}", body["rendered_text"])
        self.assertIn("Limitation of Liability", body["rendered_text"])
        self.assertEqual(body["clause_count"], 12)

        invalid_fields = self._vendor_fields()
        invalid_fields["payment_days"] = 0
        del invalid_fields["counterparty_name"]
        bad = self.client.post(
            "/api/v1/contract-drafts/preview",
            json={
                "contract_type": "vendor",
                "company_role": "purchaser",
                "fields": invalid_fields,
            },
            headers=self._auth("legal"),
        )
        self.assertEqual(bad.status_code, 400, bad.text)
        self.assertIn("Payment days", bad.text)
        self.assertIn("Counterparty name", bad.text)

    def test_forbidden_role_cannot_create_draft(self):
        res = self.client.post(
            "/api/v1/contract-drafts",
            json={
                "template_key": "vendor_standard",
                "company_role": "purchaser",
                "fields": self._vendor_fields(),
                "title": f"Forbidden draft {self.tag}",
            },
            headers=self._auth("legal"),
        )
        self.assertEqual(res.status_code, 403, res.text)

    def test_contract_user_creates_draft_with_version_clauses_and_audit(self):
        from app.models.models import AuditLog, Clause, Contract, ContractVersion

        title = f"Vendor draft {self.tag}"
        res = self.client.post(
            "/api/v1/contract-drafts",
            json={
                "contract_type": "vendor",
                "company_role": "purchaser",
                "fields": self._vendor_fields(),
                "title": title,
                "department": "Procurement",
            },
            headers=self._auth("user"),
        )
        self.assertEqual(res.status_code, 201, res.text)
        body = res.json()
        contract = body["contract"]
        self.created_contracts.append(contract["id"])
        self.assertEqual(contract["title"], title)
        self.assertEqual(contract["contract_type"], "vendor")
        self.assertEqual(contract["company_role"], "purchaser")
        self.assertEqual(contract["status"], "draft")
        self.assertAlmostEqual(contract["value_amount"], 25000.0)
        self.assertEqual(body["template_key"], "vendor_standard")
        self.assertGreaterEqual(body["clause_count"], 8)
        self.assertIn("payment_terms", body["clause_categories"])
        self.assertIn("limitation_of_liability", body["clause_categories"])
        self.assertIn(f"Northstar Vendor {self.tag}", body["rendered_text"])

        row = self.db.query(Contract).filter(Contract.id == contract["id"]).first()
        self.assertIsNotNone(row)
        self.assertIsNotNone(row.template_id)
        self.assertIsNotNone(row.company_id)

        versions = (
            self.db.query(ContractVersion)
            .filter(ContractVersion.contract_id == contract["id"])
            .all()
        )
        self.assertEqual(len(versions), 1)
        self.assertIn(f"Northstar Vendor {self.tag}", versions[0].content_text or "")
        self.assertEqual(versions[0].mime_type,
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document")

        clauses = self.db.query(Clause).filter(Clause.contract_id == contract["id"]).all()
        self.assertEqual(len(clauses), body["clause_count"])
        for clause in clauses:
            self.assertTrue(clause.category)
            self.assertIn(clause.category, CATEGORIES)

        audit = (
            self.db.query(AuditLog)
            .filter(
                AuditLog.action == "contract.draft_create",
                AuditLog.resource_id == contract["id"],
            )
            .first()
        )
        self.assertIsNotNone(audit)
        self.assertEqual(audit.payload.get("template_key"), "vendor_standard")
        self.assertEqual(audit.payload.get("company_role"), "purchaser")
        self.assertEqual(audit.payload.get("clause_count"), body["clause_count"])

        # Same title in the same company is refused.
        dup = self.client.post(
            "/api/v1/contract-drafts",
            json={
                "template_key": "vendor_standard",
                "company_role": "purchaser",
                "fields": self._vendor_fields(),
                "title": title,
            },
            headers=self._auth("user"),
        )
        self.assertEqual(dup.status_code, 409, dup.text)

    def test_edited_text_is_saved_and_clauses_are_extracted(self):
        from app.models.models import ContractVersion

        edited = (
            "Service Agreement\n\n"
            "This Service Agreement is entered into between Acme Buyer and Northstar Vendor.\n\n"
            "1. Payment Terms\n"
            "The Customer shall pay all undisputed invoices within thirty days of receipt. "
            "Invoices are payable Net 30 from the invoice date.\n\n"
            "2. Termination\n"
            "Either party may terminate this Agreement for material breach upon thirty days written notice of termination.\n"
        )
        service_fields = template_drafts.sample_fields(
            template_drafts.get_template("service_standard"), "purchaser"
        )
        service_fields["our_company_name"] = f"Acme Buyer {self.tag}"
        service_fields["counterparty_name"] = f"Northstar Vendor {self.tag}"
        service_fields["effective_date"] = "2026-01-01"
        service_fields["expiration_date"] = "2026-12-31"
        res = self.client.post(
            "/api/v1/contract-drafts",
            json={
                "template_key": "service_standard",
                "company_role": "purchaser",
                "fields": service_fields,
                "title": f"Edited draft {self.tag}",
                "document_text": edited,
            },
            headers=self._auth("user"),
        )
        self.assertEqual(res.status_code, 201, res.text)
        body = res.json()
        self.created_contracts.append(body["contract"]["id"])
        self.assertTrue(body["edited_text"])
        self.assertIn("Acme Buyer and Northstar Vendor", body["rendered_text"])
        self.assertGreaterEqual(body["clause_count"], 2)
        self.assertIn("payment_terms", body["clause_categories"])

        version = (
            self.db.query(ContractVersion)
            .filter(ContractVersion.contract_id == body["contract"]["id"])
            .first()
        )
        self.assertIn("Acme Buyer and Northstar Vendor", version.content_text or "")

    def test_unknown_field_in_create_is_rejected_without_rows(self):
        from app.models.models import Contract

        before = self.db.query(Contract).count()
        fields = self._vendor_fields()
        fields["bogus"] = "x"
        res = self.client.post(
            "/api/v1/contract-drafts",
            json={
                "template_key": "vendor_standard",
                "company_role": "purchaser",
                "fields": fields,
                "title": f"Bad draft {self.tag}",
            },
            headers=self._auth("user"),
        )
        self.assertEqual(res.status_code, 400, res.text)
        self.assertIn("Unknown field", res.text)
        self.assertEqual(self.db.query(Contract).count(), before)


if __name__ == "__main__":
    unittest.main()
