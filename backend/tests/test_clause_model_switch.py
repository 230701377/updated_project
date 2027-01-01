"""Tests for the CLAUSE_MODEL config switch (Task F2).

The served clause classifier stays the default. The calibrated LinearSVC
candidate is loaded only when CLAUSE_MODEL=svm_calibrated. These tests check:

* the default is still "served" and the switch resolves the candidate path;
* a missing or unknown candidate falls back to the served model;
* a calibrated LinearSVC artifact exposes calibrated probabilities (sum to 1)
  and works through ``classify_clause_detailed`` with the same threshold and
  fallback rules, including the "uncertain, send to human" flag.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import settings  # noqa: E402
from app.services.ai import clauses  # noqa: E402
from app.services.ai.ml_clause_classifier import (  # noqa: E402
    DEFAULT_MODEL_PATH,
    DEFAULT_SVM_MODEL_PATH,
    MLClauseClassifier,
    resolve_model_path,
)

TEXTS = [
    "The parties agree to keep all confidential information secret for five years.",
    "The Supplier shall keep the Customer Confidential Information confidential and not disclose it.",
    "Neither party shall disclose the other party's confidential information to any third party.",
    "This Agreement is governed by the laws of the State of New York without regard to its conflicts.",
    "The laws of England and Wales shall govern this Agreement and its interpretation.",
    "This Agreement and its performance shall be governed by the laws of California.",
    "Customer shall pay each invoice within thirty (30) days of the invoice date.",
    "Payment of all amounts shall be made within 30 days after receipt of a valid invoice.",
    "All fees are payable within thirty days of the date of the invoice.",
    "Either party may terminate this Agreement for convenience on thirty days written notice.",
    "This Agreement may be terminated by either party upon thirty (30) days prior written notice.",
]
LABELS = [
    "confidentiality", "confidentiality", "confidentiality",
    "governing_law", "governing_law", "governing_law",
    "payment_terms", "payment_terms", "payment_terms",
    "termination", "termination",
]


def _make_candidate(tmp_path: Path, threshold: float = 0.0) -> Path:
    import joblib
    from sklearn.calibration import CalibratedClassifierCV
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.svm import LinearSVC

    vectorizer = TfidfVectorizer()
    matrix = vectorizer.fit_transform(TEXTS)
    calibrated = CalibratedClassifierCV(
        LinearSVC(C=1.0, random_state=0), method="sigmoid", cv=2)
    calibrated.fit(matrix, LABELS)
    payload = {
        "version": "test-svm-candidate",
        "vectorizer": vectorizer,
        "model": calibrated,
        "labels": sorted(set(LABELS)),
        "threshold": threshold,
        "metrics": {},
    }
    path = tmp_path / "candidate.joblib"
    joblib.dump(payload, path)
    return path


class ClauseModelSwitchTests(unittest.TestCase):
    def test_default_choice_is_served(self):
        self.assertEqual(settings.CLAUSE_MODEL, "served")
        self.assertIn("served", ("served", "svm_calibrated"))
        path, choice = resolve_model_path("served")
        self.assertEqual(choice, "served")
        self.assertEqual(path, DEFAULT_MODEL_PATH)

    def test_svm_choice_uses_candidate_file_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / "candidate.joblib"
            candidate.write_bytes(b"placeholder")
            with mock.patch.object(settings, "CLAUSE_MODEL", "svm_calibrated"), \
                 mock.patch.object(settings, "CLAUSE_SVM_MODEL_PATH", str(candidate)):
                path, choice = resolve_model_path()
            self.assertEqual(choice, "svm_calibrated")
            self.assertEqual(path, candidate)

    def test_missing_candidate_falls_back_to_served(self):
        with mock.patch.object(settings, "CLAUSE_MODEL", "svm_calibrated"), \
             mock.patch.object(settings, "CLAUSE_SVM_MODEL_PATH",
                               str(Path(tempfile.gettempdir()) / "no_such_candidate.joblib")):
            path, choice = resolve_model_path()
        self.assertEqual(choice, "served")
        self.assertEqual(path, DEFAULT_MODEL_PATH)
        self.assertEqual(DEFAULT_SVM_MODEL_PATH.name, "cuad_clause_model_svm_calibrated.joblib")

    def test_unknown_choice_falls_back_to_served(self):
        path, choice = resolve_model_path("not-a-model")
        self.assertEqual(choice, "served")
        self.assertEqual(path, DEFAULT_MODEL_PATH)


class CalibratedSvmBehaviourTests(unittest.TestCase):
    def test_served_artifact_still_loads(self):
        classifier = MLClauseClassifier()
        self.assertEqual(classifier.model_choice, "served")
        self.assertTrue(classifier.is_available)
        self.assertTrue(classifier.threshold > 0)

    def test_candidate_returns_calibrated_probabilities(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as tmp:
            path = _make_candidate(Path(tmp))
            classifier = MLClauseClassifier(model_path=str(path), model_choice="svm_calibrated")
            self.assertTrue(classifier.is_available)
            self.assertEqual(classifier.model_choice, "svm_calibrated")
            probs = classifier.model.predict_proba(
                classifier.vectorizer.transform([TEXTS[0]]))[0]
            self.assertAlmostEqual(float(np.sum(probs)), 1.0, places=5)
            label, confidence = classifier.predict(TEXTS[0])
            self.assertIn(label, ("confidentiality", "governing_law",
                                  "payment_terms", "termination"))
            self.assertGreaterEqual(confidence, 0.0)
            self.assertLessEqual(confidence, 1.0)

    def test_threshold_drives_uncertain_send_to_human_behaviour(self):
        with tempfile.TemporaryDirectory() as tmp:
            low_dir = Path(tmp) / "low"
            high_dir = Path(tmp) / "high"
            low_dir.mkdir()
            high_dir.mkdir()
            # Low threshold: the calibrated model is confident enough to be served.
            confident = MLClauseClassifier(
                model_path=str(_make_candidate(low_dir, threshold=0.0)))
            original = clauses._ML_ENGINE
            try:
                clauses._ML_ENGINE = confident
                result = clauses.classify_clause_detailed(TEXTS[0])
                self.assertEqual(result["source"], "ml")
                self.assertEqual(result["model_category"], result["category"])
                self.assertIsNotNone(result["model_confidence"])

                # Threshold above the calibrated probability: the model output is
                # rejected and the clause goes to the fallback with review flag.
                uncertain = MLClauseClassifier(
                    model_path=str(_make_candidate(high_dir, threshold=1.01)))
                clauses._ML_ENGINE = uncertain
                result = clauses.classify_clause_detailed(TEXTS[0])
                self.assertNotEqual(result["source"], "ml")
                self.assertTrue(result["needs_review"])
                self.assertEqual(result["model_category"], result["category"])
                self.assertIsNotNone(result["model_confidence"])
            finally:
                clauses._ML_ENGINE = original


@unittest.skipUnless(DEFAULT_SVM_MODEL_PATH.exists(),
                     "candidate SVM artifact not built (run scripts/task_f2_svm_29label.py)")
class RealCandidateArtifactTests(unittest.TestCase):
    def test_candidate_artifact_loads_with_29_labels(self):
        classifier = MLClauseClassifier(model_path=str(DEFAULT_SVM_MODEL_PATH),
                                        model_choice="svm_calibrated")
        self.assertTrue(classifier.is_available)
        self.assertEqual(len(classifier.labels), 29)
        self.assertGreater(classifier.threshold, 0.0)
        result = classifier.predict(TEXTS[0])
        self.assertIsNotNone(result)
        label, confidence = result
        self.assertGreaterEqual(confidence, 0.0)
        self.assertLessEqual(confidence, 1.0)


if __name__ == "__main__":
    unittest.main()
