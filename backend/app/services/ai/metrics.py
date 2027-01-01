"""Shared metric definitions for the paper scripts and the API.

One place defines the words the reports use. See ``docs/METRICS.md``.

Two acceptance rules exist in the project history and they give different
coverage numbers on the same clauses:

* ``label_and_probability`` - a clause is accepted when the predicted label is
  not ``other`` (and, for the 12-label CUAD protocol, is one of the 12 evaluated
  labels) AND the top-1 probability is at least the threshold;
* ``probability_only`` - a clause is accepted when the top-1 probability is at
  least the threshold, whatever the label.

Both rules are implemented here so every script reports the same numbers
instead of re-implementing the rule inline.

Everything in this module is pure and deterministic.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence

ACCEPTANCE_DEFINITIONS = {
    "label_and_probability": (
        "Accepted when the predicted label is not 'other' (and, when "
        "allowed_labels is given, is one of the evaluated labels) AND the "
        "top-1 probability is >= threshold."
    ),
    "benchmark_labels_with_probability": (
        "Accepted when the predicted label is one of the evaluated labels "
        "(including 'other' when it is in allowed_labels) AND the top-1 "
        "probability is >= threshold. This is the rule the F2 threshold table "
        "used (its 0.838 served coverage at 0.45)."
    ),
    "probability_only": (
        "Accepted when the top-1 probability is >= threshold, whatever the "
        "label is."
    ),
}

#: Clause categories named by policies P1-P8. Used for review priority.
POLICY_TOUCHED_CATEGORIES = {
    "limitation_of_liability",
    "indemnification",
    "payment_terms",
    "auto_renewal",
    "termination",
    "data_protection",
    "intellectual_property",
}


def is_accepted(
    label: Optional[str],
    probability: Optional[float],
    threshold: float = 0.45,
    definition: str = "label_and_probability",
    allowed_labels: Optional[Iterable[str]] = None,
) -> bool:
    """Return True when a clause is accepted under the named rule."""
    if definition not in ACCEPTANCE_DEFINITIONS:
        raise ValueError(f"unknown acceptance definition: {definition}")
    if probability is None:
        return False
    prob = float(probability)
    if definition == "probability_only":
        return prob >= threshold
    name = (label or "").strip()
    if definition == "benchmark_labels_with_probability":
        if allowed_labels is not None and name not in set(allowed_labels):
            return False
        return bool(name) and prob >= threshold
    if not name or name == "other":
        return False
    if allowed_labels is not None and name not in set(allowed_labels):
        return False
    return prob >= threshold


def coverage(
    labels: Sequence[Optional[str]],
    probabilities: Sequence[Optional[float]],
    threshold: float = 0.45,
    definition: str = "label_and_probability",
    allowed_labels: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Coverage = accepted clauses / all clauses, under one definition."""
    n = len(labels)
    accepted = sum(
        1
        for label, prob in zip(labels, probabilities)
        if is_accepted(label, prob, threshold, definition, allowed_labels)
    )
    return {
        "definition": definition,
        "definition_text": ACCEPTANCE_DEFINITIONS[definition],
        "threshold": threshold,
        "clauses": n,
        "accepted": accepted,
        "coverage": round(accepted / n, 4) if n else None,
        "share_not_accepted": round(1.0 - accepted / n, 4) if n else None,
    }


def accuracy_on_accepted(
    gold: Sequence[str],
    predictions: Sequence[str],
    probabilities: Sequence[Optional[float]],
    threshold: float = 0.45,
    definition: str = "label_and_probability",
    allowed_labels: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Accuracy among accepted clauses only (needs gold labels)."""
    n = len(gold)
    accepted = [
        i
        for i, (label, prob) in enumerate(zip(predictions, probabilities))
        if is_accepted(label, prob, threshold, definition, allowed_labels)
    ]
    correct = sum(1 for i in accepted if predictions[i] == gold[i])
    out = coverage(predictions, probabilities, threshold, definition, allowed_labels)
    out.update({
        "gold_clauses": n,
        "correct_on_accepted": correct,
        "accuracy_on_accepted": round(correct / len(accepted), 4) if accepted else None,
    })
    return out


def overall_with_fallback(
    gold: Sequence[str],
    predictions: Sequence[str],
    probabilities: Sequence[Optional[float]],
    threshold: float = 0.45,
    definition: str = "label_and_probability",
    allowed_labels: Optional[Iterable[str]] = None,
    fallback: str = "other",
) -> Dict[str, Any]:
    """Accuracy over all clauses; a non-accepted clause falls back to ``other``."""
    n = len(gold)
    final = []
    for label, pred, prob in zip(gold, predictions, probabilities):
        if is_accepted(pred, prob, threshold, definition, allowed_labels):
            final.append(pred)
        else:
            final.append(fallback)
    correct = sum(1 for g, p in zip(gold, final) if g == p)
    out = accuracy_on_accepted(gold, predictions, probabilities, threshold, definition, allowed_labels)
    out.update({
        "fallback_label": fallback,
        "correct_with_fallback": correct,
        "overall_accuracy_with_fallback": round(correct / n, 4) if n else None,
    })
    return out


def agreement(first: Sequence[Any], second: Sequence[Any]) -> Dict[str, Any]:
    """Raw agreement and Cohen's kappa between two label lists."""
    n = len(first)
    if n == 0:
        return {"n": 0, "raw_agreement": None, "kappa": None}
    po = sum(1 for a, b in zip(first, second) if a == b) / n
    ca, cb = Counter(first), Counter(second)
    pe = sum((ca[k] / n) * (cb[k] / n) for k in set(ca) | set(cb))
    if pe >= 1.0:
        kappa = 1.0
    else:
        kappa = (po - pe) / (1 - pe)
    return {"n": n, "raw_agreement": round(po, 4), "kappa": round(kappa, 4)}


# ---------------------------------------------------------------------------
# Review burden: why a clause needs review, and in what order a reviewer reads
# ---------------------------------------------------------------------------

#: Order matters: the first matching cause is reported.
REVIEW_CAUSES = {
    "parse_oddity": "The extracted text looks damaged or incomplete (very short body, control characters or replacement characters).",
    "very_long_clause": "The clause is very long, so one label may cover several different provisions.",
    "label_other": "The model labelled the clause 'other', outside the 11 CUAD-backed categories.",
    "low_confidence": "The classifier confidence is below 0.45.",
    "rule_model_disagreement": "The supervised model did not accept this label; the rule + prototype fallback decided it.",
}

VERY_LONG_CLAUSE_CHARS = 2000
LOW_CONFIDENCE_BELOW = 0.45


def _field(clause: Any, name: str, default: Any = None) -> Any:
    if isinstance(clause, dict):
        return clause.get(name, default)
    return getattr(clause, name, default)


def review_cause(clause: Any) -> Optional[str]:
    """Return the cause key for a clause flagged needs_review, else None."""
    if not _field(clause, "needs_review", False):
        return None
    body = str(_field(clause, "body", "") or "")
    stripped = body.strip()
    printable = [ch for ch in stripped if not ch.isspace()]
    bad = sum(1 for ch in printable if ord(ch) < 32 or ch == "\ufffd")
    alnum = sum(1 for ch in stripped if ch.isalnum())
    if len(stripped) < 40 or alnum < 25 or (printable and bad / len(printable) > 0.05):
        return "parse_oddity"
    if len(stripped) > VERY_LONG_CLAUSE_CHARS:
        return "very_long_clause"
    if str(_field(clause, "category", "") or "") == "other":
        return "label_other"
    confidence = float(_field(clause, "confidence", 0.0) or 0.0)
    if confidence < LOW_CONFIDENCE_BELOW:
        return "low_confidence"
    source = str(_field(clause, "classification_source", "") or "")
    if source == "hybrid":
        return "rule_model_disagreement"
    return "low_confidence"


def review_reason(clause: Any) -> Optional[str]:
    """Short reviewer-facing sentence: why this clause needs review."""
    cause = review_cause(clause)
    if cause is None:
        return None
    return REVIEW_CAUSES[cause]


def needs_review_breakdown(clauses: Sequence[Any]) -> Dict[str, Any]:
    """Count flagged clauses by cause, plus how many are not flagged."""
    flagged = [c for c in clauses if _field(c, "needs_review", False)]
    counts = Counter(review_cause(c) or "low_confidence" for c in flagged)
    total = len(clauses)
    out: Dict[str, Any] = {
        "clauses": total,
        "needs_review": len(flagged),
        "needs_review_share": round(len(flagged) / total, 4) if total else None,
        "by_cause": dict(counts.most_common()),
        "cause_text": REVIEW_CAUSES,
    }
    # "Very long clause" also reports how many flagged clauses are long even
    # when another cause was reported first.
    out["long_clause_total"] = sum(
        1 for c in flagged if len(str(_field(c, "body", "") or "").strip()) > VERY_LONG_CLAUSE_CHARS
    )
    return out


def clause_risk_relevance(clause: Any, policy_keys: Optional[Iterable[str]] = None) -> int:
    """0 = a finding on this clause touches P1-P8; 1 = category touches P1-P8; 2 = other."""
    keys = {str(k) for k in (policy_keys or []) if k}
    if keys & {f"P{i}" for i in range(1, 9)}:
        return 0
    category = str(_field(clause, "category", "") or "").strip().lower()
    if category in POLICY_TOUCHED_CATEGORIES:
        return 1
    return 2


def clause_touches_policies(clause: Any, policy_keys: Optional[Iterable[str]] = None) -> List[str]:
    keys = sorted({str(k) for k in (policy_keys or []) if k})
    category = str(_field(clause, "category", "") or "").strip().lower()
    if category in POLICY_TOUCHED_CATEGORIES and f"P{_category_policy(category)}" not in keys:
        keys.append(f"P{_category_policy(category)}")
    return keys


def _category_policy(category: str) -> int:
    return {
        "limitation_of_liability": 1,
        "indemnification": 3,
        "payment_terms": 4,
        "auto_renewal": 5,
        "termination": 6,
        "data_protection": 7,
        "intellectual_property": 8,
    }.get(category, 9)


def priority_order(clauses: Sequence[Any], policy_keys_by_clause: Optional[Dict[str, Iterable[str]]] = None) -> List[Any]:
    """Reviewer reading order.

    Clauses that need review come first, sorted by risk relevance (any finding
    mapped to P1-P8, then a category touched by P1-P8), then by confidence
    descending, page and clause number. Clauses that do not need review follow
    in their original order.
    """
    keys_map = policy_keys_by_clause or {}

    def key(clause: Any):
        cid = str(_field(clause, "id", "") or "")
        needs = bool(_field(clause, "needs_review", False))
        relevance = clause_risk_relevance(clause, keys_map.get(cid))
        confidence = float(_field(clause, "confidence", 0.0) or 0.0)
        page = int(_field(clause, "page_number", 0) or 0)
        number = str(_field(clause, "clause_number", "") or "")
        return (0 if needs else 1, relevance, -confidence, page, number)

    return sorted(list(clauses), key=key)
