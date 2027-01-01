"""
Machine-learned contract type classifier.

Loads the artifact produced by ``scripts/train_contract_type_model.py`` and maps
an uploaded document's extracted text onto a canonical ``contract_type`` slug.

This sits in front of the hand-written keyword scorer in
``classifier_service``: the model is trained on labeled documents, so it covers
all 19 canonical types and returns a probability rather than an arbitrary score.
When the artifact is missing (fresh checkout, failed training) the engine simply
reports itself as unavailable and callers keep the previous behaviour.

Importing scikit-learn is deferred to call time so the API can boot on an
installation where only the serving dependencies are present.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Training artifact produced by scripts/train_contract_type_model.py. As with
# the risk model, the API prefers this file over fitting on boot so the same
# document always classifies the same way across restarts.
_BACKEND_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MODEL_PATH = _BACKEND_ROOT / "ml" / "models" / "contract_type_model.joblib"
DEFAULT_DATASET_PATH = _BACKEND_ROOT / "ml" / "datasets" / "contract_types.csv"

# Below this length (characters of extracted text) a document carries too little
# evidence to classify. Almost always an image-only scan that needs OCR, so the
# contract goes to human review instead of getting a confident wrong answer.
MIN_TEXT_CHARS = 200

# Used when the artifact does not carry a tuned value.
DEFAULT_THRESHOLD = 0.55

# High-precision document-title markers. A contract's own title is the single
# most reliable signal it carries ("IT SUPPORT SERVICES AGREEMENT"), and the
# trained model is weakest exactly where the body text is short or generic. The
# title is therefore used only to break a low-confidence tie: it can never
# override a confident model prediction.
#
# Some document families in real corpora (affiliate, co-branding, marketing,
# franchise, transportation) are not one of the 19 canonical types. They used to
# be mapped straight onto "other", which made "other" the largest bucket while
# the families were perfectly identifiable from their own titles. Map them onto
# the nearest commercial class instead and keep the title line as evidence.
TITLE_RULES: tuple[tuple[str, str], ...] = (
    # Co-branding sits above the generic "services agreement" rule so a
    # "CO-BRANDING AND ADVERTISING AGREEMENT" is not read as a service contract.
    (r"\bco[- ]?brand(?:ed|ing)?\b", "partnership"),
    (r"\badvertising agreement\b", "service"),
    (r"\bnon[- ]disclosure\b|\bconfidentiality agreement\b|\bnda\b", "nda"),
    (r"\bmaster (?:service|services) agreement\b|\bmsa\b", "msa"),
    (r"\bservice[- ]level agreement\b|\bsla\b", "sla"),
    (r"\bstatement of work\b|\bsow\b", "sow"),
    (r"\bemployment agreement\b|\boffer letter\b|\bemployment contract\b", "employment"),
    (r"\b(?:lease|tenancy) agreement\b|\bcommercial lease\b", "lease"),
    (r"\b(?:licen[cs]e|licensing) agreement\b|\bend user licen[cs]e\b|\beula\b", "license"),
    (r"\bcustomer terms\b|\bterms of service\b", "customer"),
    (r"\bsupport services agreement\b|\bservices agreement\b|\bconsulting agreement\b|\bprofessional services agreement\b", "service"),
    (r"\bpurchase (?:order|agreement)\b", "purchase"),
    (r"\bmaintenance agreement\b|\bmaintenance contract\b", "maintenance"),
    (r"\bpartnership agreement\b|\bjoint venture\b|\bstrategic alliance\b|\bcollaboration agreement\b", "partnership"),
    (r"\bsupplier agreement\b|\bsupply agreement\b|\bprocurement\b", "procurement"),
    (r"\bdistribution agreement\b|\bdistributor agreement\b", "vendor"),
    (r"\breseller agreement\b", "vendor"),
    (r"\bconsulting agreement\b", "consulting"),
    (r"\bhosting agreement\b", "service"),
    (r"\boutsourcing agreement\b", "service"),
    (r"\bdevelopment agreement\b", "service"),
    (r"\binsurance agreement\b", "insurance"),
    (r"\bmanufacturing agreement\b", "vendor"),
    (r"\bfranchise agreement\b", "license"),
    (r"\baffiliate agreement\b", "partnership"),
    (r"\bagency agreement\b", "service"),
    (r"\bendorsement agreement\b", "partnership"),
    (r"\bpromotion agreement\b", "partnership"),
    (r"\bsponsorship agreement\b", "partnership"),
    (r"\bmarketing agreement\b", "service"),
    (r"\btransportation agreement\b", "service"),
)

#: Below this top-1/top-2 gap the prediction is ambiguous even when the top
#: probability clears the threshold; the contract goes to human review.
MIN_MARGIN = 0.10

#: Title evidence is only used below this model confidence.
TITLE_OVERRIDE_CEILING = 0.60


def _match_title_rules(text: Optional[str]) -> Optional[str]:
    import re

    if not text:
        return None
    for pattern, slug in TITLE_RULES:
        if re.search(pattern, text, re.IGNORECASE):
            return slug
    return None


# Lines that are cover-page/filing furniture, never the contract's own title.
_FURNITURE_RE = None


def document_title(text: str, max_scan: int = 8000) -> Optional[str]:
    """Find the contract's own title line near the top of the document.

    Real filings often start with "Exhibit 10.4", "APPENDIX C", an execution
    stamp or a table of contents, and only then give "CO-BRANDING AGREEMENT".
    Scanning only the first line (or 400 characters) misses the actual title and
    mis-types the contract, so we score candidate lines across the opening pages.
    """
    import re

    global _FURNITURE_RE
    if _FURNITURE_RE is None:
        _FURNITURE_RE = re.compile(
            r"^(exhibit|schedule|appendix|annex|attachment|execution|draft|confidential|"
            r"table of contents|index|\[logo\]|signature|by:\s|name:\s|title:\s|date:)",
            re.IGNORECASE,
        )
    title_hint = re.compile(
        r"\b(agreement|contract|license|licence|terms|nda|msa|sow|lease|policy|"
        r"addendum|amendment|memorandum|understanding)\b",
        re.IGNORECASE,
    )
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in (text or "")[:max_scan].splitlines()]
    lines = [ln for ln in lines if ln]

    best, best_score = None, -1
    for idx, line in enumerate(lines[:100]):
        if len(line) < 8 or len(line) > 140:
            continue
        if _FURNITURE_RE.search(line):
            continue
        # Skip table-of-contents rows (dot leaders) and numbered list rows.
        if line.count(".") >= 6 or re.match(r"^\d+(\.\d+)*\.?\s+\S", line):
            continue
        words = line.split()
        score = 0
        if title_hint.search(line):
            score += 5
        if line.isupper():
            score += 2
        if len(words) <= 12:
            score += 1
        if line[:1].isupper():
            score += 1
        # Long sentence-like lines are body text, not titles.
        if len(words) > 14 or (line.endswith(".") and len(words) > 8):
            score -= 4
        # Prefer titles near the very top.
        if idx < 6:
            score += 1
        if score > best_score:
            best, best_score = line, score
    if best_score < 4:
        return None
    return best


def title_class(text: str, filename: Optional[str] = None) -> Optional[str]:
    """Return the contract class implied by the document's own title, if any.

    Precedence: explicit document-heading title, then the opening paragraph,
    then the file name as a secondary supporting signal.
    """
    explicit = document_title(text)
    slug = _match_title_rules(explicit)
    if slug:
        return slug
    slug = _match_title_rules((text or "")[:400])
    if slug:
        return slug
    return filename_class(filename)


def filename_class(filename: Optional[str]) -> Optional[str]:
    """Secondary signal: a type marker in the file name (never authoritative)."""
    import re

    if not filename:
        return None
    name = re.sub(r"[_-]+", " ", filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])
    name = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name)
    for pattern, slug in TITLE_RULES:
        if re.search(pattern, name, re.IGNORECASE):
            return slug
    return None


def _title_excerpt(text: str, slug: str) -> Optional[str]:
    """Return the verbatim line of the document that matched the title rule."""
    import re

    head = (text or "")[:600]
    for pattern, rule_slug in TITLE_RULES:
        if rule_slug != slug:
            continue
        match = re.search(pattern, head, re.IGNORECASE)
        if not match:
            continue
        start = head.rfind("\n", 0, match.start()) + 1
        end = head.find("\n", match.end())
        line = head[start:end if end != -1 else len(head)].strip()
        return line[:220] or None
    return None


def build_contract_vectorizer(max_features: int = 30000):
    """Shared TF-IDF features so training and serving cannot drift.

    Word n-grams capture legal phrasing ("statement of work", "seat license");
    character n-grams keep the model usable when OCR or hyphenation mangles the
    words. Mirrors the risk classifier's feature set.
    """
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import FeatureUnion

    return FeatureUnion(
        [
            (
                "word",
                TfidfVectorizer(
                    ngram_range=(1, 2),
                    sublinear_tf=True,
                    max_features=8000,
                    stop_words="english",
                    token_pattern=r"(?u)\b[a-zA-Z_][a-zA-Z0-9_-]+\b",
                ),
            ),
            (
                "char",
                TfidfVectorizer(
                    analyzer="char_wb",
                    ngram_range=(3, 5),
                    sublinear_tf=True,
                    max_features=max_features,
                ),
            ),
        ]
    )


class MLContractTypeEngine:
    """Supervised contract type classifier backed by a saved artifact."""

    _instance: Optional["MLContractTypeEngine"] = None

    def __init__(self, model_path: Optional[str] = None):
        import os

        self.is_available = False
        self.skip_title_override = False
        self.vectorizer = None
        self.model = None
        self.model_version = "untrained"
        self.trained_at: Optional[str] = None
        self.model_path = str(
            model_path
            or os.environ.get("CONTRACT_TYPE_MODEL_PATH")
            or DEFAULT_MODEL_PATH
        )
        self.labels: List[str] = []
        self.threshold: float = DEFAULT_THRESHOLD
        self.metrics: Dict[str, Any] = {}
        self._load_saved_model()

    @classmethod
    def get_instance(cls) -> "MLContractTypeEngine":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _load_saved_model(self) -> bool:
        path = Path(self.model_path)
        if not path.exists():
            logger.info(
                "Contract type model not found at %s; falling back to keyword rules.",
                path,
            )
            return False
        try:
            import joblib

            payload = joblib.load(path)
            missing = {"vectorizer", "model", "labels"} - set(payload)
            if missing:
                logger.warning(
                    "Contract type model %s is missing %s; falling back to keyword rules.",
                    path,
                    sorted(missing),
                )
                return False
            self.vectorizer = payload["vectorizer"]
            self.model = payload["model"]
            self.labels = list(payload["labels"])
            self.model_version = payload.get("version", "unknown")
            self.trained_at = payload.get("trained_at")
            self.threshold = float(payload.get("threshold", DEFAULT_THRESHOLD))
            self.metrics = payload.get("metrics", {})
            self.skip_title_override = bool(payload.get("skip_title_override", False))
            self.is_available = True
            logger.info(
                "Loaded contract type model %s (%s) with %d labels, threshold %.2f.",
                self.model_version,
                path.name,
                len(self.labels),
                self.threshold,
            )
            return True
        except Exception:
            logger.exception(
                "Could not load contract type model from %s; falling back to keyword rules.",
                path,
            )
            return False

    def _top_feature_terms(self, matrix, slug: str, limit: int = 6) -> Optional[str]:
        """Return the highest-weight document terms for the predicted class."""
        try:
            names = self.vectorizer.get_feature_names_out()
            row = matrix.tocsr()[0]
            classes = [str(c) for c in getattr(self.model, "classes_", [])]
            coef = getattr(self.model, "coef_", None)
            if coef is None or slug not in classes:
                return None
            ci = classes.index(slug)
            weights = coef[ci] if len(coef.shape) > 1 else coef[0]
            contrib = [
                (names[j], float(row[0, j]) * float(weights[j])) for j in row.indices
            ]
            contrib.sort(key=lambda kv: kv[1], reverse=True)
            # Keep human-readable word features only; FeatureUnion prefixes
            # names with the sub-vectorizer ("word__", "char__").
            terms = [
                name.split("__", 1)[-1]
                for name, score in contrib
                if score > 0 and name.startswith("word__")
            ][:limit]
            if not terms:
                terms = [
                    name.split("__", 1)[-1]
                    for name, score in contrib[:limit]
                    if score > 0
                ]
            return ", ".join(terms) if terms else None
        except Exception:
            return None

    def predict(self, text: str, top_k: int = 3, filename: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Classify ``text`` into a canonical contract_type slug.

        Returns ``None`` when the model is unavailable or the document has too
        little text to judge — callers must treat that as "no opinion".
        """
        if not self.is_available or not text:
            return None
        body = text.strip()
        if len(body) < MIN_TEXT_CHARS:
            return None
        try:
            matrix = self.vectorizer.transform([body])
            if hasattr(self.model, "predict_proba"):
                probs = self.model.predict_proba(matrix)[0]
                classes = list(self.model.classes_)
                ranked = sorted(zip(classes, probs), key=lambda kv: kv[1], reverse=True)
            else:  # pragma: no cover - all shipped candidates expose probabilities
                label = str(self.model.predict(matrix)[0])
                ranked = [(label, 1.0)]
        except Exception:
            logger.exception("Contract type prediction failed; using keyword rules.")
            return None

        slug, confidence = str(ranked[0][0]), float(ranked[0][1])
        runner_up = float(ranked[1][1]) if len(ranked) > 1 else 0.0
        margin = confidence - runner_up
        source = "model"
        evidence_text: Optional[str] = None
        evidence_type = "model"

        # Heading-first correction. A contract's own title is the strongest
        # evidence available, and real filings hide it behind "Exhibit 10.x"
        # cover pages; scan the opening pages for it rather than only line one.
        if self.skip_title_override:
            # Candidate artifact: use the model argmax, with no title or keyword
            # correction. This is the measured 0.880 policy on CUAD.
            explicit_title = None
            explicit_slug = None
            title_slug = None
            allow_title_override = False
        else:
            explicit_title = document_title(body)
            explicit_slug = _match_title_rules(explicit_title)
            title_slug = explicit_slug or title_class(body, filename)
            allow_title_override = False
        if title_slug and title_slug in self.labels and title_slug != slug:
            # An explicitly stated document title may override the body model
            # unless the model is very confident. Weaker signals (opening text,
            # file name) only break a low-confidence tie.
            if explicit_slug and confidence < 0.80:
                allow_title_override = True
            elif confidence < 0.50:
                allow_title_override = True
            elif (
                confidence < TITLE_OVERRIDE_CEILING
                and title_slug in [str(label) for label, _ in ranked[:10]]
            ):
                allow_title_override = True
        if not title_slug:
            # The file name is a weak secondary signal, used only when the
            # document head carries no explicit title marker.
            fn_slug = filename_class(filename)
            if fn_slug and fn_slug in self.labels:
                title_slug, evidence_type = fn_slug, "filename"
                evidence_text = filename
        if allow_title_override:
            slug, source = title_slug, "title"
            confidence = max(confidence, runner_up)
        elif (not self.skip_title_override
              and confidence < TITLE_OVERRIDE_CEILING and title_slug is None):
            # Keyword fallback: the keyword scorer is weak on its own, but it
            # gives a content-grounded hint when the model is unsure and the
            # document title carried no explicit type marker.
            try:
                from app.services.classifier_service import classifier_service as _kw

                kw_res = _kw.classify_contract(body, [])
                kw_slug = kw_res.get("canonical_contract_type")
                kw_score = float(kw_res.get("confidence_score") or 0.0)
                if (
                    kw_slug
                    and kw_slug in self.labels
                    and kw_slug != slug
                    and kw_score >= 0.30
                ):
                    slug, source = kw_slug, "keyword"
                    confidence = max(confidence, min(kw_score, 0.50))
            except Exception:
                pass

        if source == "title":
            evidence_type = "title"
            evidence_text = explicit_title or _title_excerpt(body, slug) or body[:220]
        elif source == "keyword":
            evidence_type = "keyword"
            evidence_text = body[:220]
        elif evidence_text is None:
            evidence_type = "model"
            evidence_text = self._top_feature_terms(matrix, slug) or body[:220]

        return {
            "contract_type": slug,
            "confidence": round(confidence, 4),
            "margin": round(margin, 4),
            "ambiguous": margin < MIN_MARGIN,
            "source": source,
            "evidence": {"type": evidence_type, "excerpt": evidence_text},
            "title_class": title_slug,
            "model_version": self.model_version,
            "alternatives": [
                {"contract_type": str(label), "confidence": round(float(score), 4)}
                for label, score in ranked[1 : top_k]
            ],
        }


ml_contract_type_engine = MLContractTypeEngine()
