"""
Machine-learned clause classifier trained on CUAD v1.

Loads the artifact produced by ``scripts/train_cuad_clause_model.py`` and
classifies a clause body into one of the clause categories the model was
trained on, or ``other`` when the clause belongs to none of them.

Coverage is deliberately partial: CUAD annotates 41 categories, this project
maps 11 of them onto its own taxonomy, and the remaining categories keep using
the hand-written prototypes in ``clauses.py``.  ``other`` therefore means "not
one of the CUAD-backed categories", not "not a clause", and callers fall back
to the prototype classifier in that case.

When the artifact is missing (fresh clone, training not run) the engine reports
itself as unavailable and ``classify_clause`` behaves exactly as before.

Attribution: CUAD - Hendrycks, Burns, Chen, Ball, NeurIPS 2021 Datasets &
Benchmarks, DOI 10.5281/zenodo.4595826, CC BY 4.0.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MODEL_PATH = _BACKEND_ROOT / "ml" / "models" / "cuad_clause_model.joblib"
# Candidate trained by scripts/task_f2_svm_29label.py. It is loaded only when
# CLAUSE_MODEL=svm_calibrated; the default ("served") keeps the current model.
DEFAULT_SVM_MODEL_PATH = (
    _BACKEND_ROOT / "ml" / "models" / "cuad_clause_model_svm_calibrated.joblib"
)
MODEL_CHOICES = ("served", "svm_calibrated")

OTHER_LABEL = "other"


def resolve_model_path(choice: Optional[str] = None) -> Tuple[Path, str]:
    """Return ``(path, choice)`` for the configured clause model.

    Unknown values and a missing candidate file fall back to the served
    artifact with a warning, so a bad setting never breaks classification.
    """
    from app.core.config import settings

    selected = (choice or getattr(settings, "CLAUSE_MODEL", "served") or "served")
    selected = str(selected).strip().lower()
    if selected == "svm_calibrated":
        configured = str(getattr(settings, "CLAUSE_SVM_MODEL_PATH", "") or "").strip()
        path = Path(configured) if configured else DEFAULT_SVM_MODEL_PATH
        if path.exists():
            return path, "svm_calibrated"
        logger.warning(
            "CLAUSE_MODEL=svm_calibrated but %s is missing; using the served model.",
            path,
        )
    elif selected not in ("", "served"):
        logger.warning(
            "Unknown CLAUSE_MODEL=%r; using the served model.", selected
        )
    return DEFAULT_MODEL_PATH, "served"

# Below this length a clause carries too little text for the TF-IDF model to
# say anything useful; callers keep the prototype behaviour instead.
MIN_TEXT_CHARS = 40


class MLClauseClassifier:
    """Supervised clause classifier backed by the CUAD training artifact."""

    _instance: Optional["MLClauseClassifier"] = None

    def __init__(self, model_path: Optional[str] = None, model_choice: Optional[str] = None):
        if model_path:
            self.model_path = Path(model_path)
            self.model_choice = model_choice or "custom"
        else:
            self.model_path, self.model_choice = resolve_model_path(model_choice)
        self.is_available = False
        self.vectorizer = None
        self.model = None
        self.labels: List[str] = []
        self.threshold = 0.5
        self.model_version = "unavailable"
        self.trained_at: Optional[str] = None
        self.metrics: Dict = {}
        self._load()

    @classmethod
    def get_instance(cls) -> "MLClauseClassifier":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _load(self) -> None:
        if not self.model_path.exists():
            logger.info(
                "CUAD clause model not found at %s; using prototype classifier.",
                self.model_path,
            )
            return
        try:
            import joblib

            payload = joblib.load(self.model_path)
            missing = {"vectorizer", "model", "labels", "version"} - set(payload)
            if missing:
                raise ValueError(f"artifact is missing keys: {sorted(missing)}")

            self.vectorizer = payload["vectorizer"]
            self.model = payload["model"]
            self.labels = list(payload["labels"])
            self.threshold = float(payload.get("threshold", 0.5))
            self.model_version = str(payload["version"])
            self.trained_at = payload.get("trained_at")
            self.metrics = payload.get("metrics") or {}
            self.is_available = True

            test = (self.metrics or {}).get("test") or {}
            logger.info(
                "Loaded CUAD clause model %s (%s labels, test accuracy=%s, macro-F1=%s).",
                self.model_version,
                len(self.labels),
                test.get("accuracy"),
                test.get("macro_f1"),
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning(
                "Could not load CUAD clause model %s (%s); using prototypes.",
                self.model_path,
                exc,
            )
            self.is_available = False

    def predict(self, text: str) -> Optional[Tuple[str, float]]:
        """Return ``(label, probability)`` or ``None`` when unusable.

        ``label`` may be ``other``; the caller decides whether that is worth
        overriding the prototype classifier with.
        """
        if not self.is_available or not text or len(text.strip()) < MIN_TEXT_CHARS:
            return None
        try:
            matrix = self.vectorizer.transform([text])
            probabilities = self.model.predict_proba(matrix)[0]
            classes = list(self.model.classes_)
            best = int(probabilities.argmax())
            return str(classes[best]), float(probabilities[best])
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("CUAD clause inference error: %s", exc)
            return None

    def predict_batch(self, texts: List[str]) -> List[Optional[Tuple[str, float]]]:
        if not self.is_available or not texts:
            return [None for _ in texts]
        try:
            matrix = self.vectorizer.transform(texts)
            probabilities = self.model.predict_proba(matrix)
            classes = list(self.model.classes_)
            results: List[Optional[Tuple[str, float]]] = []
            for row in probabilities:
                best = int(row.argmax())
                results.append((str(classes[best]), float(row[best])))
            return results
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("CUAD clause batch inference error: %s", exc)
            return [None for _ in texts]


ml_clause_classifier = MLClauseClassifier()
