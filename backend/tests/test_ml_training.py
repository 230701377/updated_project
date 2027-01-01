"""Tests for the risk-model dataset, training artifact and inference."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.ai.ml_risk_engine import (  # noqa: E402
    DEFAULT_DATASET_PATH,
    DEFAULT_MODEL_PATH,
    SAFE_LABEL,
    MLRiskEngine,
    load_training_rows,
)

RISK_LABELS = {
    "unlimited_liability",
    "broad_indemnification",
    "unilateral_termination",
    "ip_assignment",
    "missing_data_protection",
    "excessive_damages",
    "auto_renewal_trap",
    "unlimited_audit",
    "non_compete_restriction",
    "onerous_payment_terms",
    "missing_warranty",
    "unfavorable_jurisdiction",
}


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.rows = load_training_rows()

    def test_dataset_exists_and_has_rows(self):
        self.assertTrue(DEFAULT_DATASET_PATH.exists())
        self.assertGreaterEqual(len(self.rows), 120)

    def test_every_label_is_covered(self):
        labels = {row["label"] for row in self.rows}
        self.assertEqual(RISK_LABELS - labels, set())
        self.assertIn(SAFE_LABEL, labels)

    def test_rows_are_well_formed(self):
        valid = {"low", "medium", "high", "critical"}
        for row in self.rows:
            self.assertGreaterEqual(len(row["text"].split()), 5)
            self.assertIn(row["severity"], valid)


class ArtifactTests(unittest.TestCase):
    def test_artifact_meets_quality_gate(self):
        if not DEFAULT_MODEL_PATH.exists():
            self.skipTest("no trained artifact; run scripts/train_risk_model.py")
        engine = MLRiskEngine()
        self.assertTrue(engine.is_trained)
        self.assertEqual(engine.model_version, "risk-clf-v2")
        macro_f1 = engine.metrics["holdout"]["macro_f1"]
        self.assertGreaterEqual(macro_f1, 0.75, f"holdout macro-F1 was {macro_f1}")


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = MLRiskEngine()

    def test_model_is_trained(self):
        self.assertTrue(self.engine.is_trained)

    def test_detects_unlimited_liability(self):
        prediction = self.engine.predict_clause(
            "Vendor's aggregate liability under this Agreement shall be unlimited "
            "and uncapped in all circumstances."
        )
        self.assertIsNotNone(prediction)
        self.assertEqual(prediction.finding_type, "unlimited_liability")
        self.assertIn(prediction.severity, {"high", "critical"})

    def test_mutual_cap_is_not_flagged(self):
        prediction = self.engine.predict_clause(
            "Each party's aggregate liability shall be limited to the total fees "
            "paid in the twelve months preceding the claim."
        )
        self.assertTrue(
            prediction is None or prediction.severity == "low",
            f"safe mutual cap flagged as {prediction and prediction.finding_type}",
        )

    def test_predictions_are_deterministic(self):
        text = (
            "All invoices are due and payable Net 5 days from receipt with late "
            "interest of 5% per month."
        )
        first = self.engine.predict_clause(text)
        second = self.engine.predict_clause(text)
        self.assertEqual(
            None if first is None else (first.finding_type, first.confidence),
            None if second is None else (second.finding_type, second.confidence),
        )


if __name__ == "__main__":
    unittest.main()
