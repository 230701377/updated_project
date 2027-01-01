"""Tests for the contract-type dataset, training split, artifact and inference."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.ai.ml_contract_type import (  # noqa: E402
    DEFAULT_DATASET_PATH,
    MIN_TEXT_CHARS,
    MLContractTypeEngine,
    ml_contract_type_engine,
)
from app.services.classifier_service import CANONICAL_CONTRACT_TYPES  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from train_contract_type_model import (  # noqa: E402
    DEFAULT_REALWORLD_PATH,
    load_realworld_rows,
    load_training_rows,
    split_realworld_rows,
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


class DatasetTests(unittest.TestCase):
    def test_synthetic_dataset_present(self):
        rows = load_training_rows(DEFAULT_DATASET_PATH)
        self.assertGreaterEqual(len(rows), 1000)
        self.assertTrue({row["label"] for row in rows} >= set(CANONICAL_CONTRACT_TYPES))

    def test_realworld_dataset_present_and_labelled(self):
        self.assertTrue(DEFAULT_REALWORLD_PATH.exists())
        rows = load_realworld_rows(DEFAULT_REALWORLD_PATH)
        self.assertGreaterEqual(len(rows), 20)
        labels = {row["label"] for row in rows}
        self.assertEqual(set(CANONICAL_CONTRACT_TYPES) - labels, set())
        for row in rows:
            self.assertTrue(row["id"])
            self.assertGreater(len(row["text"]), MIN_TEXT_CHARS)


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.rows = load_realworld_rows(DEFAULT_REALWORLD_PATH)

    def test_split_is_disjoint_and_complete(self):
        train, holdout = split_realworld_rows(self.rows, 0.5, seed=42)
        train_ids = {row["id"] for row in train}
        holdout_ids = {row["id"] for row in holdout}
        self.assertEqual(train_ids & holdout_ids, set())
        self.assertEqual(train_ids | holdout_ids, {row["id"] for row in self.rows})
        self.assertGreater(len(train), 0)
        self.assertGreater(len(holdout), 0)

    def test_split_is_deterministic(self):
        first = split_realworld_rows(self.rows, 0.5, seed=42)
        second = split_realworld_rows(self.rows, 0.5, seed=42)
        self.assertEqual(
            [row["id"] for row in first[0]], [row["id"] for row in second[0]]
        )
        self.assertEqual(
            [row["id"] for row in first[1]], [row["id"] for row in second[1]]
        )


class ArtifactTests(unittest.TestCase):
    def test_artifact_is_usable(self):
        engine = MLContractTypeEngine()
        if not engine.is_available:
            self.skipTest("no trained artifact; run scripts/train_contract_type_model.py")
        self.assertEqual(engine.labels, sorted(CANONICAL_CONTRACT_TYPES))
        self.assertGreater(engine.threshold, 0.0)
        self.assertLess(engine.threshold, 1.0)
        self.assertEqual(engine.metrics["cuad_test"]["samples"], 50)


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = ml_contract_type_engine

    def test_model_is_available(self):
        if not self.engine.is_available:
            self.skipTest("no trained artifact; run scripts/train_contract_type_model.py")

    def test_predicts_nda(self):
        if not self.engine.is_available:
            self.skipTest("no trained artifact")
        prediction = self.engine.predict(NDA_TEXT)
        self.assertIsNotNone(prediction)
        self.assertEqual(prediction["contract_type"], "nda")
        self.assertGreater(prediction["confidence"], 0.0)
        self.assertLessEqual(len(prediction["alternatives"]), 2)

    def test_short_text_is_not_classified(self):
        if not self.engine.is_available:
            self.skipTest("no trained artifact")
        self.assertIsNone(self.engine.predict("Short lease."))

    def test_prediction_is_deterministic(self):
        if not self.engine.is_available:
            self.skipTest("no trained artifact")
        first = self.engine.predict(NDA_TEXT)
        second = self.engine.predict(NDA_TEXT)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
