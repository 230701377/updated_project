"""ML contract type classification for the upload workflow.

Thin application layer over the artifact loaded by ``ml_contract_type_engine``
(imported once at process start, so the model is loaded once and never
retrained here). It adds the presentation contract the upload flow needs:

  * the predicted canonical class plus a human-readable label;
  * the seven relationship categories requested for the upload form, mapped
    onto the canonical slugs the artifact actually predicts;
  * a review status derived from the artifact's own confidence threshold;
  * the full class-probability table.

No keyword rules and no fallback guesses live here. When the artifact is
missing or the document is too short, ``status`` says so and the caller must
not invent a contract type.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.services.ai.ml_contract_type import MIN_TEXT_CHARS, ml_contract_type_engine
from app.services.classifier_service import contract_type_label
from app.services.parser import (
    file_extension,
    is_allowed_extension,
    parse_document,
    validate_upload,
)

STATUS_COMPLETED = "completed"
STATUS_NEEDS_REVIEW = "needs_manual_review"
STATUS_INSUFFICIENT_TEXT = "insufficient_text"
STATUS_MODEL_UNAVAILABLE = "model_unavailable"

# The seven relationship categories the upload form asks for. Each maps onto
# the canonical slugs the trained artifact emits; a slug that does not belong to
# one of these groups keeps its own label rather than being forced into a
# category. The model's real class names are never renamed.
_SEVEN_CATEGORIES: List[tuple[str, str]] = [
    ("vendor", "Vendor"),
    ("customer", "Customer"),
    ("supplier", "Supplier"),
    ("business_partner", "Business Partner"),
    ("independent_contractor", "Independent Contractor"),
    ("licensing", "Licensing"),
    ("commercial_lease", "Commercial Lease"),
]

CATEGORY_BY_CLASS: Dict[str, tuple[str, str]] = {
    "vendor": ("vendor", "Vendor"),
    "customer": ("customer", "Customer"),
    "supplier": ("supplier", "Supplier"),
    "partnership": ("business_partner", "Business Partner"),
    "employment": ("independent_contractor", "Independent Contractor"),
    "license": ("licensing", "Licensing"),
    "software": ("licensing", "Licensing"),
    "lease": ("commercial_lease", "Commercial Lease"),
}

# Values the create/upload form uses before the user has confirmed a type.
PLACEHOLDER_CONTRACT_TYPES = {"", "auto_detect", "auto", "none", "unknown", "null"}

# The trained artifact's 19 document classes are exactly the 19 canonical
# contract types in ``classifier_service.CANONICAL_CONTRACT_TYPES``, so a model
# class is stored as itself. An earlier version folded eight of them
# (consulting/sla/maintenance -> service, software -> license,
# supplier/procurement/purchase -> vendor, insurance -> other). That made the
# folded classes unreachable from the upload flow: the analytics breakdown
# showed Supplier, SLA, Software, Consulting, Maintenance, Purchase and
# Procurement permanently at zero while real contracts piled into
# service/vendor/other. Type-specific clause requirements and playbook policies
# still apply to the broader family because they normalise aliases themselves
# (``missing_clauses.normalize_type``, ``playbook._type_family``).


def canonical_for(contract_class: Optional[str]) -> Optional[str]:
    """Return the canonical type stored on the contract for a model class.

    The model's own class is canonical, so this is the identity; it stays a
    function because callers and stored rows depend on the seam.
    """
    if not contract_class:
        return None
    return str(contract_class)


class UnsupportedDocumentError(ValueError):
    """Raised when a file extension cannot be parsed into text."""


class EmptyDocumentError(ValueError):
    """Raised when an upload contains no bytes."""


def category_for(contract_class: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Map a canonical model class onto (category slug, category label)."""
    if not contract_class:
        return (None, None)
    return CATEGORY_BY_CLASS.get(contract_class, (None, None))


def apply_classification_to_contract(contract: Any, classification: Dict[str, Any]) -> bool:
    """Store the prediction on a Contract, preserving a user-confirmed type.

    ``contract.contract_type`` is the authoritative, user-confirmed value. The
    prediction and its provenance always land in the ``predicted_*`` / ``ml_*``
    columns; the confirmed value is only replaced when it is still a form
    placeholder such as ``auto_detect``.
    """
    predicted = classification.get("predicted_class")
    if not predicted:
        return False

    contract.predicted_contract_type = predicted
    contract.ml_confidence = classification.get("confidence")
    contract.ml_model_version = classification.get("model_version")
    contract.ml_classified_at = datetime.now(timezone.utc)

    current = str(getattr(contract, "contract_type", "") or "").strip().lower()
    if current in PLACEHOLDER_CONTRACT_TYPES:
        contract.contract_type = canonical_for(predicted) or predicted
    return True


class ContractClassificationService:
    """Predict contract type for uploaded text using the saved model artifact."""

    @property
    def engine(self):
        return ml_contract_type_engine

    @property
    def is_available(self) -> bool:
        return bool(ml_contract_type_engine.is_available)

    @property
    def threshold(self) -> float:
        return float(ml_contract_type_engine.threshold)

    def supported_classes(self) -> List[Dict[str, Any]]:
        """The artifact's real label set, with display label and category."""
        classes: List[Dict[str, Any]] = []
        for slug in sorted(ml_contract_type_engine.labels):
            category, category_label = category_for(slug)
            classes.append(
                {
                    "value": slug,
                    "label": contract_type_label(slug),
                    "category": category,
                    "category_label": category_label,
                }
            )
        return classes

    def describe(self) -> Dict[str, Any]:
        """Model metadata so a client never hardcodes the label set."""
        return {
            "model_version": ml_contract_type_engine.model_version,
            "trained_at": ml_contract_type_engine.trained_at,
            "threshold": self.threshold,
            "min_text_chars": MIN_TEXT_CHARS,
            "is_available": self.is_available,
            "classes": self.supported_classes(),
            "categories": [
                {"value": value, "label": label} for value, label in _SEVEN_CATEGORIES
            ],
        }

    def _empty_result(self, status: str, characters: int) -> Dict[str, Any]:
        category_values = [value for value, _ in _SEVEN_CATEGORIES]
        return {
            "predicted_class": None,
            "predicted_label": None,
            "category": None,
            "category_label": None,
            "confidence": None,
            "status": status,
            "needs_manual_review": True,
            "threshold": self.threshold,
            "probabilities": [],
            "model_version": ml_contract_type_engine.model_version,
            "trained_at": ml_contract_type_engine.trained_at,
            "classified_at": datetime.now(timezone.utc).isoformat(),
            "characters": characters,
            "categories": category_values,
        }

    def classify_text(self, text: str, filename: Optional[str] = None) -> Dict[str, Any]:
        """Classify extracted contract text and report confidence honestly."""
        body = (text or "").strip()
        if not self.is_available:
            return self._empty_result(STATUS_MODEL_UNAVAILABLE, len(body))
        if len(body) < MIN_TEXT_CHARS:
            return self._empty_result(STATUS_INSUFFICIENT_TEXT, len(body))

        prediction = ml_contract_type_engine.predict(
            body,
            top_k=max(len(ml_contract_type_engine.labels), 1),
            filename=filename,
        )
        if prediction is None:
            return self._empty_result(STATUS_INSUFFICIENT_TEXT, len(body))

        predicted = prediction["contract_type"]
        confidence = float(prediction["confidence"])
        category, category_label = category_for(predicted)
        # Review is required when the model is not confident enough OR when the
        # top two classes are too close to distinguish. A confident prediction
        # with a narrow margin is still a coin flip.
        needs_review = confidence < self.threshold or bool(prediction.get("ambiguous"))

        probabilities = [
            {
                "class": item["contract_type"],
                "label": contract_type_label(item["contract_type"]),
                "probability": float(item["confidence"]),
            }
            for item in [{"contract_type": predicted, "confidence": confidence}]
            + prediction["alternatives"]
        ]
        probabilities.sort(key=lambda item: item["probability"], reverse=True)

        return {
            "predicted_class": predicted,
            "predicted_label": contract_type_label(predicted),
            "canonical_class": canonical_for(predicted),
            "canonical_label": contract_type_label(canonical_for(predicted) or predicted),
            "category": category,
            "category_label": category_label,
            "confidence": round(confidence, 4),
            "margin": prediction.get("margin"),
            "ambiguous": bool(prediction.get("ambiguous")),
            "source": prediction.get("source", "model"),
            "evidence": prediction.get("evidence"),
            "status": STATUS_NEEDS_REVIEW if needs_review else STATUS_COMPLETED,
            "needs_manual_review": needs_review,
            "threshold": self.threshold,
            "probabilities": probabilities,
            "model_version": prediction["model_version"],
            "trained_at": ml_contract_type_engine.trained_at,
            "classified_at": datetime.now(timezone.utc).isoformat(),
            "characters": len(body),
        }

    def classify_document(self, filename: Optional[str], data: bytes) -> Dict[str, Any]:
        """Extract text from an uploaded file and classify it.

        Uses the same parser as the upload endpoint, so the text the model sees
        here is the text the contract record receives.
        """
        if not data:
            raise EmptyDocumentError("The uploaded document is empty.")
        if not is_allowed_extension(filename):
            extension = file_extension(filename) or "<none>"
            raise UnsupportedDocumentError(
                f"Unsupported document format '{extension}'. "
                "Upload a PDF, DOCX, DOC, TXT, MD, RTF, HTML or image file."
            )
        try:
            validate_upload(filename, len(data))
        except ValueError as exc:  # size / type limits from the shared parser
            raise UnsupportedDocumentError(str(exc)) from exc

        text, pages, _page_text, mime_type = parse_document(filename or "upload", data)
        result = self.classify_text(text, filename=filename)
        result.update(
            {
                "filename": filename,
                "mime_type": mime_type,
                "pages": pages,
                "extracted_characters": len((text or "").strip()),
            }
        )
        return result


contract_classification_service = ContractClassificationService()
