"""Tests for the ML contract-type upload integration."""
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from starlette.datastructures import UploadFile  # noqa: E402

from app.api.v1.ml import (  # noqa: E402
    classify_contract,
    classify_contract_file,
    list_contract_types,
)
from app.services.ai.contract_classification_service import (  # noqa: E402
    CATEGORY_BY_CLASS,
    STATUS_COMPLETED,
    STATUS_INSUFFICIENT_TEXT,
    STATUS_NEEDS_REVIEW,
    EmptyDocumentError,
    UnsupportedDocumentError,
    apply_classification_to_contract,
    contract_classification_service,
)

NDA_TEXT = """
MUTUAL CONFIDENTIALITY UNDERTAKING

THIS UNDERTAKING is made between the parties identified in the Schedule.

1. Each Receiving Party shall keep secret all Confidential Information belonging
to the Disclosing Party, shall use it solely for the Purpose, and shall not
disclose it to any third party save to those of its officers and professional
advisers who need to know it for the Purpose.

2. The obligations in clause 1 shall not apply to information which is or becomes
public through no breach of this Undertaking, was lawfully in the Receiving
Party's possession before disclosure, or is required to be disclosed by law or
by a competent regulatory authority.

3. On written demand the Receiving Party shall return or destroy all documents
and other materials containing Confidential Information and shall certify that
it has done so.

4. This Undertaking is governed by the laws of England and Wales and the parties
submit to the exclusive jurisdiction of the courts of England and Wales.
"""


class DummyContract:
    """Minimal stand-in for a Contract row, for the persistence helper."""

    def __init__(self, contract_type):
        self.contract_type = contract_type
        self.predicted_contract_type = None
        self.ml_confidence = None
        self.ml_model_version = None
        self.ml_classified_at = None


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = contract_classification_service

    def test_model_is_available(self):
        if not self.service.is_available:
            self.skipTest("no trained artifact; run scripts/train_contract_type_model.py")
        self.assertGreater(len(self.service.supported_classes()), 0)

    def test_predicts_a_supported_class(self):
        if not self.service.is_available:
            self.skipTest("no trained artifact")
        result = self.service.classify_text(NDA_TEXT)
        self.assertIn(result["predicted_class"], self.service.engine.labels)
        self.assertIn(result["status"], {STATUS_COMPLETED, STATUS_NEEDS_REVIEW})
        self.assertGreater(result["confidence"], 0.0)
        self.assertLessEqual(result["confidence"], 1.0)

    def test_probabilities_are_a_distribution(self):
        if not self.service.is_available:
            self.skipTest("no trained artifact")
        result = self.service.classify_text(NDA_TEXT)
        probabilities = result["probabilities"]
        self.assertEqual(len(probabilities), len(self.service.engine.labels))
        self.assertAlmostEqual(
            sum(item["probability"] for item in probabilities), 1.0, places=3
        )
        self.assertEqual(
            probabilities[0]["class"], result["predicted_class"]
        )

    def test_status_follows_the_artifact_threshold(self):
        if not self.service.is_available:
            self.skipTest("no trained artifact")
        result = self.service.classify_text(NDA_TEXT)
        self.assertEqual(
            result["needs_manual_review"],
            result["confidence"] < self.service.threshold,
        )

    def test_short_text_is_not_classified(self):
        result = self.service.classify_text("Short lease.")
        self.assertEqual(result["status"], STATUS_INSUFFICIENT_TEXT)
        self.assertIsNone(result["predicted_class"])
        self.assertTrue(result["needs_manual_review"])

    def test_seven_categories_are_mapped(self):
        labels = {label for _value, label in set(CATEGORY_BY_CLASS.values())}
        self.assertEqual(
            labels,
            {
                "Vendor",
                "Customer",
                "Supplier",
                "Business Partner",
                "Independent Contractor",
                "Licensing",
                "Commercial Lease",
            },
        )

    def test_categories_only_use_model_classes(self):
        if not self.service.is_available:
            self.skipTest("no trained artifact")
        self.assertTrue(set(CATEGORY_BY_CLASS) <= set(self.service.engine.labels))

    def test_document_classification_from_txt(self):
        if not self.service.is_available:
            self.skipTest("no trained artifact")
        result = self.service.classify_document("nda.txt", NDA_TEXT.encode("utf-8"))
        self.assertEqual(result["filename"], "nda.txt")
        self.assertGreater(result["extracted_characters"], 0)
        self.assertIn(result["predicted_class"], self.service.engine.labels)

    def test_unsupported_extension_is_rejected(self):
        with self.assertRaises(UnsupportedDocumentError):
            self.service.classify_document("contract.exe", NDA_TEXT.encode("utf-8"))

    def test_empty_document_is_rejected(self):
        with self.assertRaises(EmptyDocumentError):
            self.service.classify_document("contract.txt", b"")


class PersistenceTests(unittest.TestCase):
    def classification(self, **overrides):
        base = {
            "predicted_class": "vendor",
            "confidence": 0.91,
            "model_version": "contract-type-clf-v2",
        }
        base.update(overrides)
        return base

    def test_confirmed_type_is_preserved(self):
        contract = DummyContract("msa")
        self.assertTrue(
            apply_classification_to_contract(contract, self.classification())
        )
        self.assertEqual(contract.contract_type, "msa")
        self.assertEqual(contract.predicted_contract_type, "vendor")
        self.assertEqual(contract.ml_confidence, 0.91)
        self.assertEqual(contract.ml_model_version, "contract-type-clf-v2")
        self.assertIsNotNone(contract.ml_classified_at)

    def test_placeholder_type_is_replaced(self):
        contract = DummyContract("auto_detect")
        apply_classification_to_contract(contract, self.classification())
        self.assertEqual(contract.contract_type, "vendor")

    def test_no_prediction_leaves_contract_untouched(self):
        contract = DummyContract("auto_detect")
        self.assertFalse(
            apply_classification_to_contract(contract, {"predicted_class": None})
        )
        self.assertEqual(contract.contract_type, "auto_detect")
        self.assertIsNone(contract.predicted_contract_type)


class EndpointTests(unittest.TestCase):
    def test_contract_types_endpoint_lists_model_classes(self):
        payload = list_contract_types(actor=None)
        self.assertTrue(payload["classes"])
        self.assertEqual(len(payload["categories"]), 7)
        self.assertIn("threshold", payload)

    def test_classify_endpoint(self):
        if not contract_classification_service.is_available:
            self.skipTest("no trained artifact")
        result = classify_contract({"text": NDA_TEXT}, actor=None)
        self.assertIn(result["predicted_class"], contract_classification_service.engine.labels)

    def test_classify_endpoint_rejects_empty_text(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            classify_contract({"text": "   "}, actor=None)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_classify_endpoint_rejects_unsupported_format(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            classify_contract({"text": NDA_TEXT, "filename": "x.exe"}, actor=None)
        self.assertEqual(ctx.exception.status_code, 415)

    def test_file_endpoint(self):
        import asyncio

        if not contract_classification_service.is_available:
            self.skipTest("no trained artifact")
        upload = UploadFile(
            filename="nda.txt",
            file=io.BytesIO(NDA_TEXT.encode("utf-8")),
        )
        result = asyncio.run(classify_contract_file(file=upload, actor=None))
        self.assertIn(result["predicted_class"], contract_classification_service.engine.labels)


SUPPORT_SERVICES_TEXT = (
    "IT SUPPORT SERVICES AGREEMENT\n\n"
    "1. Scope. Ashfield Legal LLP appoints Corvus Technology Services Ltd to provide "
    "helpdesk and desktop support services. 2. Fees. The Firm shall pay the monthly fee "
    "set out in Schedule 1 within thirty days. 3. Term. This agreement runs for twelve "
    "months and renews for successive periods unless terminated on sixty days notice. "
    "4. Service levels. The Supplier shall meet the response times in Schedule 2."
)

CUSTOMER_TERMS_TEXT = (
    "CUSTOMER TERMS\n\n"
    "These terms apply to your use of the mobile services supplied by Beacon Mobile "
    "Limited. 1. Your contract starts when we activate your SIM and continues for the "
    "minimum term. 2. Charges are billed monthly in advance and must be paid within "
    "fourteen days. 3. We may suspend the service for non-payment. 4. You may cancel "
    "with thirty days notice after the minimum term."
)


class TitleAndCanonicalTypeTests(unittest.TestCase):
    """The two real-world holdout errors and the 19-class -> 10-type mapping."""

    def setUp(self):
        if not contract_classification_service.is_available:
            self.skipTest("no trained artifact")

    def test_support_services_agreement_is_service_not_sla(self):
        prediction = contract_classification_service.engine.predict(SUPPORT_SERVICES_TEXT)
        self.assertEqual(prediction["contract_type"], "service")

    def test_customer_terms_is_customer_not_service(self):
        prediction = contract_classification_service.engine.predict(CUSTOMER_TERMS_TEXT)
        self.assertEqual(prediction["contract_type"], "customer")

    def test_ambiguous_prediction_is_flagged_for_review(self):
        result = contract_classification_service.classify_text(SUPPORT_SERVICES_TEXT)
        self.assertTrue(result["ambiguous"] or result["needs_manual_review"])

    def test_model_classes_are_stored_as_their_own_canonical_type(self):
        # Folding classes into service/vendor/license made seven taxonomy
        # buckets unreachable from the upload flow.
        from app.services.ai.contract_classification_service import canonical_for

        for slug in ("sla", "consulting", "software", "supplier", "maintenance",
                     "procurement", "purchase", "insurance", "nda"):
            self.assertEqual(canonical_for(slug), slug)

    def test_off_taxonomy_titles_map_to_the_nearest_commercial_class(self):
        from app.services.ai.ml_contract_type import _match_title_rules

        self.assertEqual(_match_title_rules("AFFILIATE AGREEMENT"), "partnership")
        self.assertEqual(_match_title_rules("CO-BRANDING AGREEMENT"), "partnership")
        self.assertEqual(_match_title_rules("MARKETING AGREEMENT"), "service")
        self.assertEqual(_match_title_rules("FRANCHISE AGREEMENT"), "license")
        self.assertEqual(_match_title_rules("TRANSPORTATION AGREEMENT"), "service")

    def test_placeholder_contract_gets_canonical_type(self):
        contract = DummyContract("auto_detect")
        apply_classification_to_contract(
            contract,
            {
                "predicted_class": "sla",
                "confidence": 0.8,
                "model_version": "contract-type-clf-v2",
            },
        )
        self.assertEqual(contract.contract_type, "sla")
        self.assertEqual(contract.predicted_contract_type, "sla")


if __name__ == "__main__":
    unittest.main()
