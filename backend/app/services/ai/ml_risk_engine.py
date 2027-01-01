"""
Machine Learning Risk Analysis Engine.

Provides supervised machine-learning risk detection for contract clauses using
scikit-learn TF-IDF n-gram vectorization, probabilistic classification, and legal
risk pattern recognition. The served model is the versioned artifact trained by
scripts/train_risk_model.py from ml/datasets/risk_clauses.jsonl.

Architecture:
1. Binary Risk Classifier: Computes calibrated probability P(Risky | Clause).
2. Category Risk Classifier: Predicts specific legal risk types (unlimited liability,
   broad indemnity, unilateral termination, IP forfeiture, missing data protection, etc.).
3. Severity Estimation: Maps risk category and probability to canonical severity levels
   ["low", "medium", "high", "critical"].
4. Feature Explainability: Extracts the exact n-grams and tokens that drove the model's prediction.
"""
from typing import Dict, List, Optional, Tuple, Any
import numpy as np
import logging
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# Training artifact produced by scripts/train_risk_model.py. The API prefers it
# over fit-on-boot so a given clause always scores the same across restarts.
_BACKEND_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MODEL_PATH = _BACKEND_ROOT / "ml" / "models" / "risk_model.joblib"
DEFAULT_DATASET_PATH = _BACKEND_ROOT / "ml" / "datasets" / "risk_clauses.jsonl"
SAFE_LABEL = "safe_clause"
VALID_SEVERITIES = {"low", "medium", "high", "critical"}


def build_vectorizer(max_features: int = 30000):
    """Shared TF-IDF features so training and serving cannot drift.

    Word n-grams capture legal phrasing; character n-grams make the model
    robust to inflection, hyphenation and boilerplate variation, which matters
    a lot on a small clause corpus.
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


def load_training_rows(path: Optional[Any] = None) -> List[Dict[str, str]]:
    """Read the labeled clause dataset (one JSON object per line)."""
    dataset_path = Path(path) if path else DEFAULT_DATASET_PATH
    rows: List[Dict[str, str]] = []
    if not dataset_path.exists():
        return rows
    with dataset_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            text = item.get("text")
            label = item.get("label")
            if not text or not label:
                continue
            severity = (item.get("severity") or "medium").lower()
            rows.append(
                {
                    "text": text,
                    "label": label,
                    "severity": severity if severity in VALID_SEVERITIES else "medium",
                }
            )
    return rows

# Curated, diverse training corpus of legal clauses across commercial agreements
TRAINING_CORPUS: List[Tuple[str, str, str]] = [
    # --- UNLIMITED / UNCAPPED LIABILITY (Critical / High) ---
    ("The Supplier's total liability under or in connection with this Agreement shall be unlimited and uncapped for any and all claims.", "unlimited_liability", "critical"),
    ("Neither party shall be subject to any limitation of liability or cap on damages for breach of warranty or contract.", "unlimited_liability", "critical"),
    ("Vendor agrees to accept full and unlimited liability for any direct, indirect, special or consequential damages.", "unlimited_liability", "critical"),
    ("In no event shall any financial ceiling, liability cap, or aggregate maximum apply to losses incurred by Customer.", "unlimited_liability", "critical"),
    ("Customer shall not be limited in the recovery of damages, including lost profits, business interruption, or punitive damages.", "unlimited_liability", "high"),
    ("Any provision purporting to limit the liability of either party shall be null, void, and unenforceable.", "unlimited_liability", "high"),
    ("Under no circumstances shall Vendor's liability be capped or restricted in any manner whatsoever.", "unlimited_liability", "critical"),
    ("The aggregate liability of Supplier shall not be subject to any monetary ceiling or fee multiplier.", "unlimited_liability", "critical"),

    # --- BROAD / ONE-SIDED INDEMNIFICATION (High) ---
    ("Supplier shall indemnify, defend, and hold harmless Customer from and against any and all claims, losses, damages, liabilities, and expenses of any kind.", "broad_indemnification", "high"),
    ("Vendor assumes entire responsibility and liability for any and all damage or injury of any kind caused by or arising out of the performance of the services.", "broad_indemnification", "high"),
    ("Customer shall be indemnified against all third party claims regardless of Customer's sole or contributory negligence or fault.", "broad_indemnification", "high"),
    ("Contractor agrees to defend and indemnify Company from any claims whatsoever, including attorney fees, arising out of any act or omission.", "broad_indemnification", "high"),
    ("The indemnity obligations under this Section shall survive termination indefinitely and shall not be subject to any monetary cap.", "broad_indemnification", "high"),
    ("Supplier shall defend, hold harmless, and indemnify Customer from any loss, liability, cost, or expense without limitation.", "broad_indemnification", "high"),

    # --- UNILATERAL TERMINATION WITHOUT CAUSE (Medium / High) ---
    ("Customer may terminate this Agreement at any time, with or without cause, immediately upon verbal or written notice without liability.", "unilateral_termination", "medium"),
    ("The Company reserves the absolute right to cancel and terminate this agreement immediately without penalty and without cure period.", "unilateral_termination", "medium"),
    ("Party A may terminate immediately for convenience upon twenty-four (24) hours notice, while Party B must fulfill all remaining obligations.", "unilateral_termination", "high"),
    ("Either party may terminate immediately without opportunity to cure any alleged default or material breach.", "unilateral_termination", "medium"),
    ("Customer may terminate this Agreement immediately for convenience without any payment of early termination fees.", "unilateral_termination", "medium"),

    # --- INTELLECTUAL PROPERTY FORFEITURE (High) ---
    ("Contractor hereby assigns and transfers to Company all worldwide right, title, and interest in and to all intellectual property, inventions, and works created at any time.", "ip_assignment", "high"),
    ("All pre-existing intellectual property, background technology, and proprietary tools used in connection with the project shall become the exclusive property of Customer.", "ip_assignment", "high"),
    ("Vendor grants Customer an irrevocable, perpetual, worldwide, royalty-free, exclusive license with full right to sublicense and transfer all provider technology.", "ip_assignment", "high"),
    ("Employee or contractor waives all moral rights and unconditionally assigns all works of authorship whether or not within the scope of work.", "ip_assignment", "high"),
    ("Customer shall own all rights, title, and interest in all ideas, concepts, and materials developed or possessed by Vendor.", "ip_assignment", "high"),

    # --- MISSING / DEFICIENT DATA PROTECTION (High) ---
    ("There is no reference to GDPR, CCPA, or applicable data protection regulations; the parties agree to handle personal data at their own discretion.", "missing_data_protection", "high"),
    ("Vendor shall not be required to maintain specific cybersecurity safeguards, encryption standards, or incident response notification timelines.", "missing_data_protection", "high"),
    ("Supplier makes no representation or warranty regarding the protection, confidentiality, or backup of Customer personal or sensitive data.", "missing_data_protection", "high"),
    ("Customer data may be processed, transferred, and stored globally without prior audit or data processing agreement commitments.", "missing_data_protection", "high"),
    ("The agreement omits personal data protection, breach notification procedures, and regulatory compliance standards.", "missing_data_protection", "high"),

    # --- LIQUIDATED DAMAGES & ONEROUS PENALTIES (High) ---
    ("In the event of any service delay, Supplier shall pay liquidated damages in excess of USD 500,000 per calendar day as a punitive measure.", "excessive_damages", "high"),
    ("Failure to meet delivery milestones shall result in automatic forfeiture of all previously paid fees plus liquidated damages of 200% contract value.", "excessive_damages", "high"),
    ("Vendor agrees to punitive damages and liquidated compensation regardless of whether Customer suffered actual financial harm.", "excessive_damages", "high"),

    # --- AUTO-RENEWAL SHORT NOTICE TRAP (Medium / High) ---
    ("This Agreement shall automatically renew for successive terms of three (3) years unless cancelled by written notice delivered at least 15 days prior.", "auto_renewal_trap", "medium"),
    ("The contract renews automatically for thirty-six months. Written notice of non-renewal must be received exactly between 10 and 15 days before expiration.", "auto_renewal_trap", "high"),
    ("Failure to provide notice of cancellation thirty days before the anniversary shall lock Customer into an automatic multi-year renewal.", "auto_renewal_trap", "medium"),
    ("Agreement automatically renews for successive 24-month periods unless notice of termination is given within 14 days of expiration.", "auto_renewal_trap", "medium"),

    # --- UNRESTRICTED / UNLIMITED AUDIT RIGHTS (Medium) ---
    ("Customer and its designated auditors may conduct full audits of Supplier premises, systems, and source code at any time without prior notice.", "unlimited_audit", "medium"),
    ("Unlimited audit rights: Client may inspect all financial records, technical logs, and personnel files at its sole discretion with 24 hours notice.", "unlimited_audit", "medium"),
    ("Auditor shall have unrestricted access to all facilities and operational data at Supplier's sole cost and expense.", "unlimited_audit", "medium"),

    # --- OVERBROAD NON-COMPETE & EXCLUSIVITY (High / Medium) ---
    ("Vendor agrees not to engage in any competing business worldwide across any industry for a period of five (5) years following termination.", "non_compete_restriction", "high"),
    ("Provider shall exclusively provide services to Customer without additional compensation and shall not provide similar services to any other entity.", "non_compete_restriction", "medium"),
    ("Contractor covenants not to work for, advise, or invest in any technology enterprise globally for thirty-six months post-contract.", "non_compete_restriction", "high"),

    # --- ONEROUS PAYMENT TERMS (Medium) ---
    ("All invoices are due and payable Net 5 days from receipt. Late payments shall accrue interest at 5% per month compounded daily.", "onerous_payment_terms", "medium"),
    ("Payment shall be made within 7 calendar days. Any disputed invoice must be paid in full prior to raising any dispute.", "onerous_payment_terms", "medium"),
    ("Late fees of 3% per week shall apply to any invoice not paid within 10 days of issuance.", "onerous_payment_terms", "medium"),

    # --- MISSING IP WARRANTY & DISCLAIMERS (Medium) ---
    ("The software and services are provided AS IS without warranty of any kind, and Provider expressly disclaims all warranties of non-infringement.", "missing_warranty", "medium"),
    ("Supplier makes no warranty that the deliverables will not infringe any third party patent, copyright, or trade secret rights.", "missing_warranty", "medium"),

    # --- UNFAVORABLE JURISDICTION & ARBITRATION (Low / Medium) ---
    ("This Agreement shall be governed by the laws of a foreign jurisdiction, and all disputes shall be settled exclusively in foreign arbitration courts.", "unfavorable_jurisdiction", "medium"),
    ("Each party unconditionally waives any right to a trial by jury in any legal proceeding arising out of or related to this Agreement.", "unfavorable_jurisdiction", "low"),

    # --- SAFE / BENCHMARK MUTUAL CLAUSES (Low / Safe) ---
    ("Each party's aggregate liability under this Agreement shall be limited to the total fees paid by Customer in the twelve (12) months preceding the claim.", "safe_clause", "low"),
    ("Neither party shall be liable for indirect, incidental, special, or consequential damages arising out of this Agreement.", "safe_clause", "low"),
    ("Either party may terminate this Agreement for material breach upon thirty (30) days prior written notice and opportunity to cure.", "safe_clause", "low"),
    ("Each party shall retain all right, title, and interest in and to its own pre-existing intellectual property and proprietary materials.", "safe_clause", "low"),
    ("Customer shall pay all undisputed invoices within forty-five (45) days of receipt (Net 45).", "safe_clause", "low"),
    ("Customer shall pay undisputed invoices within thirty (30) days from the date of an accurate invoice.", "safe_clause", "low"),
    ("Each party agrees to hold the other party's Confidential Information in strict confidence using at least reasonable care.", "safe_clause", "low"),
    ("Supplier agrees to comply with applicable data protection laws, including GDPR and standard contractual clauses for cross-border data transfer.", "safe_clause", "low"),
    ("Either party may prevent automatic renewal by providing written notice of non-renewal at least sixty (60) days prior to the expiration date.", "safe_clause", "low"),
    ("Customer may audit Supplier's compliance once per calendar year upon at least thirty (30) days prior written notice during normal business hours.", "safe_clause", "low"),
    ("Supplier warrants that the Services will be performed in a professional and workmanlike manner in accordance with industry standards.", "safe_clause", "low"),
    ("Supplier warrants that the Deliverables do not and will not infringe any third party intellectual property right.", "safe_clause", "low"),
    ("This Agreement shall be governed by and construed in accordance with the laws of the State of Delaware, without regard to conflicts of law.", "safe_clause", "low"),
    ("The term of this Agreement shall commence on the Effective Date and continue for a period of one (1) year.", "safe_clause", "low"),
    ("All notices under this Agreement shall be in writing and delivered to the addresses set forth on the signature page.", "safe_clause", "low"),
    ("This Agreement constitutes the entire agreement between the parties and supersedes all prior agreements.", "safe_clause", "low"),
]

RECOMMENDATIONS: Dict[str, str] = {
    "unlimited_liability": "Negotiate a mutual liability cap tied to fees paid in the trailing 12 months, with express exclusion of consequential damages.",
    "broad_indemnification": "Limit indemnification to third-party IP claims and direct damages caused by gross negligence or willful misconduct.",
    "unilateral_termination": "Require mutual termination rights for material breach with a mandatory 30-day written notice and cure period.",
    "ip_assignment": "Ensure IP assignment is strictly confined to newly created custom deliverables, explicitly carving out pre-existing background IP.",
    "missing_data_protection": "Execute a formal Data Processing Addendum (DPA) incorporating GDPR/CCPA standard contractual clauses and 72-hour breach notification.",
    "excessive_damages": "Benchmark liquidated damages against realistic direct financial harm and cap cumulative delay remedies to 10% of contract value.",
    "auto_renewal_trap": "Extend the non-renewal notice window to at least 60 or 90 days and limit renewal duration to 12 months.",
    "unlimited_audit": "Restrict audits to once annually during business hours with at least 30 days written notice, subject to confidentiality.",
    "non_compete_restriction": "Narrow non-compete scope to active direct competitors, cap duration to ≤12 months, and restrict geographic boundary.",
    "onerous_payment_terms": "Standardize payment terms to Net 30 or Net 45 days and cap late payment interest to statutory or reasonable rates (e.g. 1.5%/month).",
    "missing_warranty": "Require an express warranty of non-infringement and professional standard of service with specific breach remedies.",
    "unfavorable_jurisdiction": "Align governing law with standard commercial jurisdictions (e.g. Delaware, New York, or local corporate domicile).",
}

FRIENDLY_TITLES: Dict[str, str] = {
    "unlimited_liability": "Unlimited Liability Exposure",
    "broad_indemnification": "Overbroad Indemnification Obligation",
    "unilateral_termination": "Unilateral Termination for Convenience",
    "ip_assignment": "Broad Intellectual Property Forfeiture",
    "missing_data_protection": "Deficient Data Protection & Compliance Commitments",
    "excessive_damages": "Onerous Liquidated Damages & Penalties",
    "auto_renewal_trap": "Auto-Renewal Lock-In with Short Notice",
    "unlimited_audit": "Unrestricted / On-Demand Audit Rights",
    "non_compete_restriction": "Overbroad Non-Compete & Exclusivity Constraint",
    "onerous_payment_terms": "Abbreviated Payment Window & Severe Penalties",
    "missing_warranty": "Disclaimer of Non-Infringement & Core Warranties",
    "unfavorable_jurisdiction": "Unfavorable Foreign Forum or Jury Trial Waiver",
}


@dataclass
class MLRiskPrediction:
    finding_type: str
    severity: str
    confidence: float
    score_ml: float
    title: str
    description: str
    recommendation: str
    key_features: List[str]


class MLRiskEngine:
    """Supervised Machine Learning Risk Analysis Engine."""

    _instance = None

    def __init__(self):
        self.is_trained = False
        self.vectorizer = None
        self.binary_model = None
        self.category_model = None
        self.category_severities: Dict[str, str] = {}
        self.model_version = "untrained"
        self.trained_at: Optional[str] = None
        self.metrics: Dict[str, Any] = {}
        self.model_path: Optional[str] = None
        if self._load_saved_model():
            return
        self._train()

    @classmethod
    def get_instance(cls) -> "MLRiskEngine":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _load_saved_model(self) -> bool:
        """Load the versioned artifact produced by scripts/train_risk_model.py."""
        path = Path(DEFAULT_MODEL_PATH)
        if not path.exists():
            return False
        try:
            import joblib

            payload = joblib.load(path)
            missing = {
                "vectorizer",
                "binary_model",
                "category_model",
                "category_severities",
                "version",
            } - set(payload.keys())
            if missing:
                raise ValueError(f"artifact is missing keys: {sorted(missing)}")

            self.vectorizer = payload["vectorizer"]
            self.binary_model = payload["binary_model"]
            self.category_model = payload["category_model"]
            self.category_severities = dict(payload["category_severities"])
            self.model_version = str(payload["version"])
            self.trained_at = payload.get("trained_at")
            self.metrics = payload.get("metrics") or {}
            self.model_path = str(path)
            self.is_trained = True

            holdout = (self.metrics or {}).get("holdout") or {}
            logger.info(
                "Loaded risk model %s from %s (holdout macro-F1=%s, rows=%s).",
                self.model_version,
                path,
                holdout.get("macro_f1"),
                (payload.get("dataset") or {}).get("rows"),
            )
            return True
        except Exception as exc:
            logger.warning(
                "Could not load risk model %s (%s); retraining from the dataset.", path, exc
            )
            return False

    def _train(self, rows: Optional[List[Dict[str, str]]] = None):
        """Fit in memory from the dataset file, falling back to the bundled corpus.

        The supported path is the offline pipeline in
        scripts/train_risk_model.py; this fallback only exists so a missing or
        corrupt artifact never silently disables risk scoring.
        """
        try:
            from sklearn.naive_bayes import MultinomialNB

            rows = rows or load_training_rows()
            if not rows:
                rows = [
                    {"text": text, "label": label, "severity": severity}
                    for text, label, severity in TRAINING_CORPUS
                ]

            texts = [row["text"] for row in rows]
            categories = [row["label"] for row in rows]
            binary_labels = [0 if label == SAFE_LABEL else 1 for label in categories]

            # Most frequent severity per risk label, for stable severity output.
            counts: Dict[str, Counter] = {}
            for row in rows:
                if row["label"] == SAFE_LABEL:
                    continue
                counts.setdefault(row["label"], Counter())[row["severity"]] += 1
            self.category_severities = {
                label: counter.most_common(1)[0][0] for label, counter in counts.items()
            }

            self.vectorizer = build_vectorizer()
            X = self.vectorizer.fit_transform(texts)

            # 1. Binary Risk Classifier (Safe vs Risky)
            self.binary_model = MultinomialNB(alpha=0.1)
            self.binary_model.fit(X, binary_labels)

            # 2. Category Risk Classifier
            self.category_model = MultinomialNB(alpha=0.1)
            self.category_model.fit(X, categories)

            self.is_trained = True
            self.model_version = "risk-clf-v2-inline"
            self.trained_at = None
            self.metrics = {}
            self.model_path = None
            logger.info("Trained inline risk model on %d labeled clauses.", len(texts))
        except Exception as e:
            logger.error("Failed to initialize ML Risk Analysis Engine: %s", e)
            self.is_trained = False

    def predict_clause(self, text: str) -> Optional[MLRiskPrediction]:
        """Run ML inference on a contract clause body."""
        if not self.is_trained or not text or len(text.strip()) < 15:
            return None

        try:
            X = self.vectorizer.transform([text])

            # Check binary risk probability: P(Risky | Clause)
            bin_probs = self.binary_model.predict_proba(X)[0]
            risk_probability = float(bin_probs[1])

            # If the binary ML model determines the clause is safe with high probability
            if risk_probability < 0.55:
                return None

            # Predict risk category
            cat_probs = self.category_model.predict_proba(X)[0]
            cat_classes = self.category_model.classes_

            # The category model is trained with ``safe_clause`` as a real class.
            # Previously it was filtered out and the second-best risk label was
            # always returned, so a clause the model itself called safe still
            # produced a finding. The safe class now wins on its own merits.
            probs_by_class = {str(cls): float(cat_probs[i]) for i, cls in enumerate(cat_classes)}
            safe_probability = probs_by_class.get(SAFE_LABEL, 0.0)
            if safe_probability >= risk_probability:
                return None
            if safe_probability >= 0.35:
                return None

            risk_scores = [(name, p) for name, p in probs_by_class.items() if name != SAFE_LABEL]
            if not risk_scores:
                return None

            risk_scores.sort(key=lambda x: x[1], reverse=True)
            top_category, top_cat_prob = risk_scores[0]

            # The category must be a meaningful share of the distribution; a
            # 0.05 top category is noise, not a detection.
            if top_cat_prob < 0.20:
                return None

            # Read the clause for caps and mutuality. These guards mirror the
            # deterministic ones in risk.py so the two detectors cannot
            # disagree about a clearly protective clause.
            from app.services.ai.risk_signals import (
                has_liability_cap,
                is_mutual_indemnity,
                states_unlimited_liability,
            )

            if top_category == "unlimited_liability" and not states_unlimited_liability(text):
                return None
            if top_category in {"uncapped_damages", "unlimited_liability"} and has_liability_cap(text):
                return None
            if top_category == "broad_indemnification" and is_mutual_indemnity(text):
                return None

            # Confidence is the model's own probability of risk. It is NOT
            # severity and it is no longer inflated by rescaling the category
            # probability, which made every prediction look confident.
            combined_confidence = float(np.clip(risk_probability * (0.5 + 0.5 * top_cat_prob), 0.0, 0.99))

            severity = self.category_severities.get(top_category, "medium")

            # Score ML between 1.0 and 4.0 based on severity and confidence
            sev_weights = {"critical": 4.0, "high": 3.0, "medium": 2.0, "low": 1.0}
            base_sev = sev_weights.get(severity, 2.0)
            score_ml = min(4.0, base_sev * (0.6 + 0.4 * combined_confidence))

            # Extract key predictive n-grams from the clause
            feature_names = self.vectorizer.get_feature_names_out()
            clause_vector = X.toarray()[0]
            top_indices = np.argsort(clause_vector)[::-1][:4]
            key_features = [feature_names[i] for i in top_indices if clause_vector[i] > 0]

            title = FRIENDLY_TITLES.get(top_category, top_category.replace("_", " ").title())
            rec = RECOMMENDATIONS.get(top_category, "Review clause with legal counsel to adjust terms.")

            desc = (
                f"Machine Learning risk detection identified risk pattern for '{title}' "
                f"with {combined_confidence * 100:.1f}% statistical confidence. "
                f"Key predictive signals: {', '.join(repr(f) for f in key_features[:3])}."
            )

            return MLRiskPrediction(
                finding_type=top_category,
                severity=severity,
                confidence=round(combined_confidence, 3),
                score_ml=round(score_ml, 3),
                title=title,
                description=desc,
                recommendation=rec,
                key_features=key_features,
            )
        except Exception as err:
            logger.warning("ML risk inference error: %s", err)
            return None


def get_ml_risk_engine() -> MLRiskEngine:
    return MLRiskEngine.get_instance()
