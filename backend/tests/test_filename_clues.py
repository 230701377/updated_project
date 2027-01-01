"""Phase 5 tests: filename clues, agreement checks and read-only endpoint.

Pure tests need no database. HTTP tests override ``get_current_user`` so they
also run without a database connection; the endpoint has no database dependency.
"""
import os
import sys
import unittest
from collections import Counter
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.filename_clues import (
    companies_match,
    compare_filename_clue,
    extract_text_clues,
    parse_filename_clues,
)


# 24 filenames covering agree, disagree and unknown outcomes.
CORPUS = [
    # (filename, selected type, selected company, text preview)
    ("Acme_MSA_2025.pdf", "msa", "Acme",
     "MASTER SERVICES AGREEMENT\nEffective Date: 2025-01-15\nAcme Corp and Globex."),
    ("Acme_NDA_2025-01-15.pdf", "nda", "Acme",
     "NON-DISCLOSURE AGREEMENT\nEffective Date: 2025-01-15\nAcme Corp"),
    ("SOW_Acme_2025-02-01.pdf", "sow", "Acme",
     "STATEMENT OF WORK\nDate: 2025-02-01\nAcme Corp"),
    ("Vendor_Agreement_Acme_2025.pdf", "vendor", "Acme",
     "VENDOR AGREEMENT\n2025\nAcme"),
    ("Service_Agreement_Acme_2025-03-10.pdf", "service", "Acme",
     "SERVICE AGREEMENT\nMarch 10, 2025\nAcme"),
    ("Acme_MSA.pdf", "nda", "Acme", None),
    ("Globex_NDA_2025.pdf", "nda", "Acme",
     "NON-DISCLOSURE AGREEMENT\nGlobex"),
    ("Acme_MSA_2025.pdf", "msa", "Acme",
     "MASTER SERVICES AGREEMENT\nEffective Date: 2024-06-01\nAcme"),
    ("NDA_vendor_msa_2025.pdf", "nda", "Acme", None),
    ("Contract_2025_final.pdf", None, None, None),
    ("Acme_Agreement.pdf", None, None, None),
    ("MSA_Acme_vs_Globex_2025.pdf", "msa", "Acme", None),
    ("MSA_Acme_vs_Globex_2025.pdf", "msa", "Initech", None),
    ("MSA_Acme_and_Globex_2025.pdf", "msa", "Globex", None),
    ("MSA_Acme_Globex_2025.pdf", None, None,
     "MASTER SERVICES AGREEMENT between Globex and Initech"),
    ("NDA_Acme_2024-12-31.pdf", "nda", "Acme",
     "NON-DISCLOSURE AGREEMENT\nEffective Date: 2025-01-01\nAcme"),
    ("Acme_Service_Agreement_2025.pdf", None, "Acme",
     "SERVICE AGREEMENT\nAcme"),
    ("Vendor_Services_Agreement_Acme_2025.pdf", "vendor", "Acme",
     "VENDOR SERVICES AGREEMENT\n2025\nAcme"),
    ("Master_Services_Agreement_Acme_2025.docx", "msa", "Acme",
     "MASTER SERVICES AGREEMENT\nAcme"),
    ("Statement_of_Work_Globex.pdf", "sow", "Globex", None),
    ("Acme_NDA_2025.txt", "msa", "Acme",
     "NON-DISCLOSURE AGREEMENT\nAcme"),
    ("MSA_2025.pdf", "auto_detect",
     None, "NON-DISCLOSURE AGREEMENT\n2025"),
    ("Acme_MSA_2025.pdf", "auto_detect", None,
     "MASTER SERVICES AGREEMENT\nAcme\n2025"),
    ("SOW_Acme_2025.md", "sow", "Acme",
     "Statement of Work\nAcme\n2025-07-01"),
]


def _compare(filename, selected_type=None, selected_company=None, preview=None):
    return compare_filename_clue(
        filename,
        selected_contract_type=selected_type,
        selected_company=selected_company,
        text_preview=preview,
    )


class FilenameParseTests(unittest.TestCase):
    def test_parse_basic_type_company_and_iso_date(self):
        clues = parse_filename_clues("MSA_Acme_Corp_2025-01-15.pdf")
        self.assertEqual(clues["extension"], "pdf")
        self.assertEqual(clues["type"]["suggested"], "msa")
        self.assertEqual(clues["type"]["confidence"], "high")
        self.assertEqual([c["name"] for c in clues["companies"]], ["Acme Corp"])
        self.assertEqual([d["value"] for d in clues["dates"]], ["2025-01-15"])
        self.assertEqual(clues["dates"][0]["kind"], "full")
        self.assertIn("type_keyword:msa", clues["rules_used"])
        self.assertIn("date:iso", clues["rules_used"])

    def test_parse_phrases_win_over_vehicle_keywords(self):
        master = parse_filename_clues("Master_Services_Agreement_Acme_2025.docx")
        self.assertEqual(master["type"]["candidates"], ["msa"])
        vendor = parse_filename_clues("Vendor_Services_Agreement_Acme_2025.pdf")
        self.assertEqual(vendor["type"]["candidates"], ["vendor"])
        service = parse_filename_clues("Service_Agreement_Globex_2025.pdf")
        self.assertEqual(service["type"]["candidates"], ["service"])
        nda = parse_filename_clues("Acme_Non-Disclosure_Agreement_2025.pdf")
        self.assertEqual(nda["type"]["candidates"], ["nda"])

    def test_parse_misleading_ambiguous_filename(self):
        clues = parse_filename_clues("NDA_vendor_msa_2025.pdf")
        self.assertIsNone(clues["type"]["suggested"])
        self.assertEqual(set(clues["type"]["candidates"]), {"nda", "msa", "vendor"})
        self.assertEqual(clues["type"]["confidence"], "low")
        self.assertEqual(clues["companies"], [])
        self.assertEqual([d["value"] for d in clues["dates"]], ["2025"])
        result = _compare("NDA_vendor_msa_2025.pdf", "nda", "Acme")
        self.assertEqual(result["type_check"]["status"], "unknown")
        self.assertIn("more than one contract type keyword", result["type_check"]["reason"])
        self.assertEqual(result["overall_status"], "unknown")

    def test_parse_no_type_and_no_company(self):
        clues = parse_filename_clues("Contract_2025_final.pdf")
        self.assertEqual(clues["type"]["candidates"], [])
        self.assertIsNone(clues["type"]["suggested"])
        self.assertEqual(clues["companies"], [])
        self.assertEqual([d["value"] for d in clues["dates"]], ["2025"])
        result = _compare("Contract_2025_final.pdf")
        self.assertEqual(result["type_check"]["status"], "unknown")
        self.assertEqual(result["company_check"]["status"], "unknown")
        self.assertEqual(result["date_check"]["status"], "unknown")
        self.assertEqual(result["overall_status"], "unknown")

    def test_parse_short_dates_year_month_and_compact(self):
        month = parse_filename_clues("MSA_Acme_2025-04.pdf")
        self.assertEqual([d["value"] for d in month["dates"]], ["2025-04"])
        self.assertEqual(month["dates"][0]["kind"], "month")
        compact = parse_filename_clues("MSA_Acme_20250310.pdf")
        self.assertEqual([d["value"] for d in compact["dates"]], ["2025-03-10"])
        self.assertEqual(compact["dates"][0]["kind"], "full")

    def test_parse_multi_company_candidates(self):
        vs = parse_filename_clues("MSA_Acme_vs_Globex_2025.pdf")
        self.assertEqual([c["name"] for c in vs["companies"]], ["Acme", "Globex"])
        and_case = parse_filename_clues("MSA_Acme_and_Globex_2025.pdf")
        self.assertEqual([c["name"] for c in and_case["companies"]], ["Acme", "Globex"])

    def test_company_match_allows_short_name_subset(self):
        self.assertTrue(companies_match("Acme", "Acme Corp"))
        self.assertTrue(companies_match("Acme Corp", "acme"))
        self.assertFalse(companies_match("Acme", "Globex"))
        self.assertFalse(companies_match("", "Acme"))

    def test_text_clues_use_title_and_first_page_window(self):
        text = "MASTER SERVICES AGREEMENT\nEffective Date: 2025-01-15\nAcme Corp\n" + "x" * 2000
        info = extract_text_clues(text)
        self.assertEqual(info["type"]["candidates"], ["msa"])
        self.assertEqual([d["value"] for d in info["dates"]], ["2025-01-15"])
        self.assertEqual(len(info["preview"]), 1500)

    def test_ambiguous_filename_is_unknown_even_with_selection(self):
        result = _compare("NDA_vendor_msa_2025.pdf", "msa", None, None)
        self.assertEqual(result["suggested_type"], None)
        self.assertEqual(result["type_check"]["status"], "unknown")
        self.assertIn("ambiguous", result["type_check"]["reason"].lower())


class FilenameComparisonTests(unittest.TestCase):
    def test_filename_agrees_with_selected_type_and_company(self):
        result = _compare("Acme_MSA_2025.pdf", "msa", "Acme")
        self.assertEqual(result["type_check"]["status"], "agrees")
        self.assertEqual(result["company_check"]["status"], "agrees")
        self.assertEqual(result["overall_status"], "agrees")
        self.assertFalse(result["applied"])
        self.assertTrue(result["read_only"])
        self.assertIn("does not change", result["note"])

    def test_filename_disagrees_with_selected_type_without_changing_it(self):
        result = _compare("Acme_MSA_2025.pdf", "nda", "Acme")
        self.assertEqual(result["suggested_type"], "msa")
        self.assertEqual(result["type_check"]["status"], "disagrees")
        self.assertEqual(result["selected"]["contract_type"], "nda")
        self.assertEqual(result["type_check"]["selected"], "nda")
        self.assertFalse(result["applied"])
        self.assertIn("selected type is NDA", result["type_check"]["reason"])

    def test_wrong_date_in_filename_disagrees_with_text(self):
        result = _compare(
            "NDA_Acme_2024-12-31.pdf", "nda", "Acme",
            "NON-DISCLOSURE AGREEMENT\nEffective Date: 2025-01-01\nAcme",
        )
        self.assertEqual(result["date_check"]["status"], "disagrees")
        self.assertEqual(result["overall_status"], "disagrees")
        self.assertIn("2024-12-31", result["date_check"]["reason"])

    def test_date_agrees_when_year_matches_text(self):
        result = _compare(
            "Acme_MSA_2025.pdf", "msa", "Acme",
            "MASTER SERVICES AGREEMENT\nEffective Date: 2025-01-15\nAcme",
        )
        self.assertEqual(result["date_check"]["status"], "agrees")
        self.assertIn("2025", result["date_check"]["reason"])

    def test_multi_company_selected_matches_one_candidate(self):
        result = _compare("MSA_Acme_vs_Globex_2025.pdf", "msa", "Acme")
        self.assertEqual(result["company_check"]["status"], "agrees")
        self.assertEqual(result["company_check"]["candidates"], ["Acme", "Globex"])
        self.assertIn("Globex", result["company_check"]["reason"])

    def test_multi_company_selected_missing_from_filename_disagrees(self):
        result = _compare("MSA_Acme_vs_Globex_2025.pdf", "msa", "Initech")
        self.assertEqual(result["company_check"]["status"], "disagrees")
        self.assertEqual(result["overall_status"], "disagrees")
        self.assertIn("selected company", result["company_check"]["reason"])

    def test_company_compared_with_text_when_none_selected(self):
        result = _compare(
            "MSA_Acme_2025.pdf", "msa", None,
            "MASTER SERVICES AGREEMENT\nAcme Corp\n2025",
        )
        self.assertEqual(result["company_check"]["status"], "agrees")
        self.assertIn("text preview mentions", result["company_check"]["reason"])

    def test_company_not_in_text_preview_disagrees(self):
        result = _compare(
            "MSA_Acme_2025.pdf", None, None,
            "MASTER SERVICES AGREEMENT\nGlobex Corp",
        )
        self.assertEqual(result["company_check"]["status"], "disagrees")
        self.assertIn("does not mention", result["company_check"]["reason"])

    def test_selected_type_with_auto_detect_uses_text_title(self):
        result = _compare(
            "MSA_2025.pdf", "auto_detect", None,
            "NON-DISCLOSURE AGREEMENT\n2025",
        )
        self.assertEqual(result["selected"]["contract_type"], None)
        self.assertEqual(result["type_check"]["status"], "disagrees")
        self.assertIn("document title suggests", result["type_check"]["reason"])

    def test_same_filename_can_agree_when_auto_detect_and_text_agree(self):
        result = _compare(
            "Acme_MSA_2025.pdf", "auto_detect", None,
            "MASTER SERVICES AGREEMENT\nAcme\n2025",
        )
        self.assertEqual(result["type_check"]["status"], "agrees")
        self.assertEqual(result["company_check"]["status"], "agrees")
        self.assertEqual(result["date_check"]["status"], "agrees")
        self.assertTrue(result["text_preview_used"])

    def test_selected_type_rounded_and_returned_unchanged(self):
        result = _compare("Acme_MSA_2025.pdf", "NDA", "Acme")
        self.assertEqual(result["selected"]["contract_type"], "nda")
        self.assertEqual(result["selected"]["company"], "Acme")
        self.assertEqual(result["selected"]["contract_type"], "nda")
        self.assertFalse(result["applied"])

    def test_corpus_of_24_filenames_and_status_counts(self):
        counts = Counter()
        observed = []
        for filename, selected_type, selected_company, preview in CORPUS:
            result = _compare(filename, selected_type, selected_company, preview)
            counts[result["overall_status"]] += 1
            observed.append((filename, result["overall_status"]))
        print("\nFilename clue corpus overall counts:", dict(counts))
        print("Corpus overall statuses:", observed)
        self.assertEqual(len(CORPUS), 24)
        self.assertEqual(sum(counts.values()), 24)
        # The corpus must exercise all three outcomes.
        self.assertGreater(counts["agrees"], 0)
        self.assertGreater(counts["disagrees"], 0)
        self.assertGreater(counts["unknown"], 0)
        # Misleading and no-type cases must stay unknown.
        by_name = {}
        for filename, status in observed:
            by_name.setdefault(filename, []).append(status)
        self.assertEqual(by_name["NDA_vendor_msa_2025.pdf"], ["unknown"])
        self.assertEqual(by_name["Contract_2025_final.pdf"], ["unknown"])
        # Wrong date and wrong selected type must disagree.
        self.assertEqual(by_name["NDA_Acme_2024-12-31.pdf"], ["disagrees"])
        self.assertIn("disagrees", by_name["Acme_MSA.pdf"])


class FilenameClueEndpointTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user
        from app.main import app

        self.app = app
        self.client = TestClient(app)
        self._original = app.dependency_overrides.get(get_current_user)
        self.actor = SimpleNamespace(id="clue-test", role="contract_user")
        app.dependency_overrides[get_current_user] = lambda: self.actor

    def tearDown(self):
        from app.api.deps import get_current_user

        if self._original is None:
            self.app.dependency_overrides.pop(get_current_user, None)
        else:
            self.app.dependency_overrides[get_current_user] = self._original

    def _post(self, payload):
        return self.client.post("/api/v1/contracts/filename-clue", json=payload)

    def test_endpoint_returns_read_only_hint_and_keeps_selection(self):
        res = self._post({
            "filename": "Acme_MSA_2025.pdf",
            "size_bytes": 1024,
            "selected_contract_type": "nda",
            "selected_company": "Acme",
        })
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["suggested_type"], "msa")
        self.assertEqual(body["type_check"]["status"], "disagrees")
        self.assertEqual(body["selected"]["contract_type"], "nda")
        self.assertEqual(body["selected"]["company"], "Acme")
        self.assertFalse(body["applied"])
        self.assertTrue(body["read_only"])
        self.assertEqual(body["company_check"]["status"], "agrees")

    def test_endpoint_uses_optional_text_preview(self):
        res = self._post({
            "filename": "Acme_NDA_2024-12-31.pdf",
            "text_preview": "NON-DISCLOSURE AGREEMENT\nEffective Date: 2025-01-01\nAcme",
            "selected_contract_type": "nda",
            "selected_company": "Acme",
        })
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["date_check"]["status"], "disagrees")
        self.assertTrue(body["text_preview_used"])
        self.assertEqual(body["overall_status"], "disagrees")

    def test_non_creating_role_is_forbidden(self):
        self.actor = SimpleNamespace(id="clue-exec", role="executive")
        res = self._post({"filename": "Acme_MSA_2025.pdf"})
        self.assertEqual(res.status_code, 403, res.text)

    def test_invalid_extension_is_rejected_like_upload(self):
        res = self._post({"filename": "Acme_MSA_2025.xlsx", "size_bytes": 100})
        self.assertEqual(res.status_code, 400, res.text)
        self.assertIn("Unsupported file type", res.json()["detail"])

    def test_oversize_file_is_rejected_like_upload(self):
        res = self._post({
            "filename": "Acme_MSA_2025.pdf",
            "size_bytes": 51 * 1024 * 1024,
        })
        self.assertEqual(res.status_code, 400, res.text)
        self.assertIn("exceeds", res.json()["detail"])

    def test_empty_filename_is_rejected(self):
        res = self._post({"filename": ""})
        self.assertEqual(res.status_code, 422, res.text)

    def test_frontend_clue_effects_do_not_change_selection(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        upload_page = (root / "frontend/app/(app)/contracts/page.tsx").read_text(encoding="utf-8")
        new_page = (root / "frontend/app/(app)/contracts/new/page.tsx").read_text(encoding="utf-8")
        upload_block = upload_page[
            upload_page.index("// Phase 5: read-only filename clue"):
            upload_page.index("// Run the trained contract-type model")
        ]
        self.assertNotIn("setForm(", upload_block)
        new_block = new_page[
            new_page.index("// The clue is read-only"):
            new_page.index("const preview = useMutation")
        ]
        self.assertNotIn("setContractType(", new_block)
        self.assertNotIn("setFields(", new_block)
        self.assertIn("FilenameClueCard", upload_page)
        self.assertIn("FilenameClueCard", new_page)


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL not set")
class FilenameClueNoSideEffectDbTests(unittest.TestCase):
    def test_endpoint_writes_no_contract_or_audit_row(self):
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user
        from app.db.session import SessionLocal
        from app.main import app
        from app.models.models import AuditLog, Contract

        db = SessionLocal()
        before_contracts = db.query(Contract).count()
        before_audit = db.query(AuditLog).count()
        original = app.dependency_overrides.get(get_current_user)
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id="clue-test", role="contract_user"
        )
        try:
            res = TestClient(app).post(
                "/api/v1/contracts/filename-clue",
                json={
                    "filename": "NDA_vendor_msa_2025.pdf",
                    "selected_contract_type": "nda",
                    "selected_company": "Acme",
                },
            )
            self.assertEqual(res.status_code, 200, res.text)
            body = res.json()
            self.assertEqual(body["overall_status"], "unknown")
            self.assertEqual(body["selected"]["contract_type"], "nda")
            self.assertFalse(body["applied"])
        finally:
            if original is None:
                app.dependency_overrides.pop(get_current_user, None)
            else:
                app.dependency_overrides[get_current_user] = original
            db.expire_all()
            self.assertEqual(db.query(Contract).count(), before_contracts)
            self.assertEqual(db.query(AuditLog).count(), before_audit)
            db.close()
