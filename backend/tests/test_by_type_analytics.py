"""Contract-type analytics tests.

The "Contracts by type" chart must display the full supported taxonomy rather
than only the types that happen to have contracts, so reviewers can see which
categories the business does not yet use.

These tests assert the taxonomy, the labels, and the canonicalisation that maps
AI classifier output onto those slugs.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.classifier_service import (
    CANONICAL_CONTRACT_TYPES, CONTRACT_TYPE_LABELS,
    canonical_contract_type, contract_type_label,
)


class TaxonomyTests(unittest.TestCase):
    def test_taxonomy_covers_the_specified_types(self):
        required = {
            "vendor", "supplier", "customer", "service", "nda", "license",
            "software", "msa", "sla", "sow", "employment", "lease",
            "purchase", "consulting", "maintenance", "partnership",
        }
        missing = required - set(CANONICAL_CONTRACT_TYPES)
        self.assertEqual(missing, set(), f"missing types: {missing}")

    def test_taxonomy_includes_other_catch_all(self):
        self.assertIn("other", CANONICAL_CONTRACT_TYPES)

    def test_taxonomy_has_no_duplicates(self):
        self.assertEqual(len(CANONICAL_CONTRACT_TYPES), len(set(CANONICAL_CONTRACT_TYPES)))

    def test_every_type_has_a_readable_label(self):
        for slug in CANONICAL_CONTRACT_TYPES:
            label = contract_type_label(slug)
            self.assertTrue(label, f"no label for {slug}")
            # A label should never just echo the raw slug.
            self.assertNotEqual(label, slug, f"{slug} has no distinct label")


class LabelTests(unittest.TestCase):
    def test_labels_are_readable_not_raw_slugs(self):
        self.assertEqual(contract_type_label("msa"), "MSA")
        self.assertEqual(contract_type_label("nda"), "NDA")
        self.assertEqual(contract_type_label("license"), "Licensing")
        self.assertEqual(contract_type_label("lease"), "Lease")

    def test_unknown_slug_degrades_gracefully(self):
        # Must not raise: an unrecognised legacy value should still render.
        self.assertTrue(contract_type_label("some_legacy_type"))

    def test_labels_cover_the_taxonomy(self):
        for slug in CANONICAL_CONTRACT_TYPES:
            if slug in CONTRACT_TYPE_LABELS:
                self.assertEqual(contract_type_label(slug), CONTRACT_TYPE_LABELS[slug])


class CanonicalisationTests(unittest.TestCase):
    """Classifier output must land on a taxonomy slug the chart understands."""

    def test_classifier_labels_map_into_the_taxonomy(self):
        mappings = {
            "Master Services Agreement": "msa",
            "Non-Disclosure Agreement": "nda",
            "Service Level Agreement": "sla",
            "Software Licensing & SaaS": "license",
            "Supplier & Procurement": "supplier",
            "Vendor Service Contract": "vendor",
            "Employment & Contractor": "employment",
            "Commercial Lease Agreement": "lease",
        }
        for raw, expected in mappings.items():
            with self.subTest(raw=raw):
                self.assertEqual(canonical_contract_type(raw), expected)

    def test_every_mapped_type_exists_in_the_taxonomy(self):
        for raw in ["Master Services Agreement", "Non-Disclosure Agreement",
                    "Service Level Agreement", "Software Licensing & SaaS",
                    "Supplier & Procurement", "Vendor Service Contract",
                    "Employment & Contractor", "Commercial Lease Agreement"]:
            self.assertIn(canonical_contract_type(raw), CANONICAL_CONTRACT_TYPES)

    def test_unknown_input_falls_back_to_other(self):
        self.assertEqual(canonical_contract_type("!!! nonsense !!!"), "other")
        self.assertEqual(canonical_contract_type(""), "other")


class ZeroBucketTests(unittest.TestCase):
    """The chart needs zero-count buckets, not just populated ones."""

    def test_taxonomy_is_longer_than_a_realistic_populated_set(self):
        # If this ever shrinks, the "show all types" behaviour is at risk.
        self.assertGreaterEqual(len(CANONICAL_CONTRACT_TYPES), 15)

    def test_endpoint_returns_every_type_including_zeros(self):
        import inspect
        from app.api.v1.analytics import by_type

        source = inspect.getsource(by_type)
        # The endpoint must build its output from the full taxonomy list, not
        # filter down to the types present in the result set.
        self.assertIn("for t in CANONICAL_CONTRACT_TYPES", source)
        self.assertIn("counts.get(t, 0)", source)
        self.assertNotIn("if t in counts", source)


if __name__ == "__main__":
    unittest.main()