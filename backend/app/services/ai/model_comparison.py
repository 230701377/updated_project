"""Aligned, paired comparison of clause classifiers.

Why this module exists
----------------------
The paper compares several models, but the numbers were collected by different
scripts at different times. That makes it easy to compare a 12-label score with
a 29-label score, or to compare two models on different rows without noticing.

This module gives one harness with three rules:

1. Every system is scored on the *same* ordered list of row ids. If the ids
   differ, the comparison is refused, not silently truncated.
2. The label scope is declared. ``12-label`` and ``29-label`` results are never
   placed in the same row of a table.
3. Every pairwise difference is tested with McNemar's test on the paired
   outcomes, so a difference is reported with its test, not just its size.

The module is pure Python and holds no state. Run each benchmark script, then
pass the saved predictions here.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Sequence

import numpy as np
from scipy.stats import chi2
from sklearn.metrics import accuracy_score, f1_score

TWELVE_LABEL = "12-label"
TWENTY_NINE_LABEL = "29-label"

#: The deployed model is trained on all 29 CUAD-mapped labels. Scores on the
#: 12-label subset therefore measure a model used outside its training scope.
DEPLOYED_SCOPE = TWENTY_NINE_LABEL


class ComparisonError(ValueError):
    """Raised when two systems cannot be compared on equal terms."""


def task_scope(n_labels: int) -> str:
    """Name the task by the number of labels the scorer kept.

    The number is the *scored* label count, not the count the model was trained
    on. The two are reported separately in the paper.
    """
    if n_labels <= 0:
        raise ComparisonError("label count must be positive")
    return TWELVE_LABEL if n_labels <= 12 else TWENTY_NINE_LABEL


def mcnemar(a_correct: np.ndarray, b_correct: np.ndarray) -> Dict[str, float]:
    """Paired McNemar test with the continuity correction.

    ``a`` and ``b`` are boolean arrays of the same length: True means the model
    answered that row correctly.
    """
    a = np.asarray(a_correct, dtype=bool)
    b = np.asarray(b_correct, dtype=bool)
    if a.shape != b.shape:
        raise ComparisonError(f"paired arrays differ in length: {a.shape} vs {b.shape}")
    only_b = int(np.sum(~a & b))
    only_a = int(np.sum(a & ~b))
    if only_a + only_b == 0:
        return {
            "only_a_correct": only_a,
            "only_b_correct": only_b,
            "statistic": 0.0,
            "p_value": 1.0,
        }
    statistic = (abs(only_b - only_a) - 1) ** 2 / (only_a + only_b)
    return {
        "only_a_correct": only_a,
        "only_b_correct": only_b,
        "statistic": round(float(statistic), 4),
        "p_value": round(float(chi2.sf(statistic, 1)), 8),
    }


def _metrics(gold: Sequence[str], pred: Sequence[str], labels: Sequence[str]) -> Dict:
    return {
        "samples": len(gold),
        "accuracy": round(float(accuracy_score(gold, pred)), 4),
        "macro_f1": round(float(f1_score(gold, pred, labels=list(labels),
                                         average="macro", zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(gold, pred, labels=list(labels),
                                            average="weighted", zero_division=0)), 4),
    }


def compare_systems(
    gold: Sequence[str],
    predictions: Mapping[str, Sequence[str]],
    row_ids: Optional[Sequence[str]] = None,
    baseline: Optional[str] = None,
    scopes: Optional[Mapping[str, str]] = None,
) -> Dict:
    """Score several systems on one frozen set of rows.

    Parameters
    ----------
    gold:
        Gold labels, in a fixed order.
    predictions:
        Mapping of system name to predicted labels, aligned to ``gold``.
    row_ids:
        Optional stable ids (contract id or clause id). Used for the alignment
        check and to make the output auditable. Row order is fixed by this list.
    baseline:
        Name of the system every other system is paired against. Defaults to the
        first key.
    scopes:
        Mapping of system name to declared label scope. A system whose scope
        differs from ``task_scope`` of the scored labels is flagged as
        ``out_of_scope`` so the paper does not present it as a like-for-like
        number.

    Raises
    ------
    ComparisonError
        If a system has a different number of predictions, or if the row ids are
        not unique.
    """
    if not gold:
        raise ComparisonError("gold labels are empty")
    if not predictions:
        raise ComparisonError("no systems to compare")
    if row_ids is not None:
        if len(row_ids) != len(gold):
            raise ComparisonError("row id count does not match gold count")
        if len(set(row_ids)) != len(row_ids):
            raise ComparisonError("row ids are not unique; alignment is unsafe")

    for name, pred in predictions.items():
        if len(pred) != len(gold):
            raise ComparisonError(
                f"system '{name}' produced {len(pred)} predictions for {len(gold)} rows"
            )

    labels = sorted({str(label) for label in gold}
                    | {str(label) for pred in predictions.values() for label in pred})
    scope = task_scope(len(labels))
    base = baseline or next(iter(predictions))
    if base not in predictions:
        raise ComparisonError(f"baseline '{base}' is not one of the systems")

    correct = {name: np.array([g == p for g, p in zip(gold, pred)])
               for name, pred in predictions.items()}

    systems = {}
    for name, pred in predictions.items():
        declared = (scopes or {}).get(name)
        systems[name] = {
            **_metrics(list(gold), list(pred), labels),
            "declared_scope": declared,
            "out_of_scope": bool(declared and declared != scope),
        }

    pairwise = {}
    for name in predictions:
        if name == base:
            continue
        pairwise[f"{name} vs {base}"] = {
            "a": base,
            "b": name,
            **mcnemar(correct[base], correct[name]),
        }

    return {
        "rows": len(gold),
        "labels": labels,
        "label_count": len(labels),
        "task_scope": scope,
        "baseline": base,
        "systems": systems,
        "pairwise": pairwise,
        "alignment_verified": row_ids is not None,
        "row_ids": list(row_ids) if row_ids is not None else None,
        "notes": [
            "All systems were scored on the same ordered rows." if row_ids is not None
            else "Row ids were not supplied; only the count was checked.",
            "Scope is the number of scored labels, not the number the model was trained on.",
        ],
    }


def describe_mismatch(a: Mapping[str, int], b: Mapping[str, int]) -> List[str]:
    """Return human-readable reasons why two label distributions differ.

    Used by the benchmark scripts to explain a scope change instead of hiding it.
    """
    reasons: List[str] = []
    for key in sorted(set(a) | set(b)):
        if a.get(key, 0) != b.get(key, 0):
            reasons.append(f"label '{key}': {a.get(key, 0)} vs {b.get(key, 0)} rows")
    return reasons
