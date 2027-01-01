"""Task I: shared metric definitions (docs/METRICS.md)."""
from pathlib import Path

from app.services.ai.metrics import (
    ACCEPTANCE_DEFINITIONS,
    accuracy_on_accepted,
    agreement,
    coverage,
    is_accepted,
    needs_review_breakdown,
    overall_with_fallback,
    priority_order,
    review_cause,
    review_reason,
)

BACKEND = Path(__file__).resolve().parents[1]


def test_both_acceptance_definitions_differ_on_other():
    assert is_accepted("governing_law", 0.9, 0.45, "label_and_probability")
    assert not is_accepted("other", 0.9, 0.45, "label_and_probability")
    assert is_accepted("other", 0.9, 0.45, "probability_only")
    assert not is_accepted("governing_law", 0.2, 0.45, "probability_only")


def test_coverage_reports_both_definitions():
    labels = ["governing_law", "other", "termination", "other"]
    probs = [0.90, 0.80, 0.30, 0.10]
    lab = coverage(labels, probs, 0.45, "label_and_probability")
    prob = coverage(labels, probs, 0.45, "probability_only")
    assert lab["accepted"] == 1 and lab["coverage"] == 0.25
    assert prob["accepted"] == 2 and prob["coverage"] == 0.5
    assert set(ACCEPTANCE_DEFINITIONS) == {
        "label_and_probability",
        "benchmark_labels_with_probability",
        "probability_only",
    }
    assert not is_accepted("other", 0.9, 0.45, "benchmark_labels_with_probability", ["governing_law"])
    assert is_accepted("other", 0.9, 0.45, "benchmark_labels_with_probability", ["governing_law", "other"])


def test_accuracy_on_accepted_and_fallback():
    gold = ["governing_law", "other", "termination"]
    pred = ["governing_law", "other", "termination"]
    prob = [0.9, 0.9, 0.2]
    lab = overall_with_fallback(gold, pred, prob, 0.45, "label_and_probability", ["governing_law", "termination"])
    assert lab["accepted"] == 1  # "other" is not accepted under label_and_probability
    assert lab["accuracy_on_accepted"] == 1.0
    assert round(lab["overall_accuracy_with_fallback"], 4) == 0.6667
    prob_only = overall_with_fallback(gold, pred, prob, 0.45, "probability_only")
    assert prob_only["accepted"] == 2
    acc = accuracy_on_accepted(gold, pred, prob, 0.45, "probability_only")
    assert acc["accuracy_on_accepted"] == 1.0


def test_agreement_raw_and_kappa():
    out = agreement(["a", "b", "b", "a"], ["a", "b", "a", "a"])
    assert out["n"] == 4
    assert out["raw_agreement"] == 0.75
    assert out["kappa"] is not None


def test_review_causes_and_breakdown():
    clauses = [
        {"id": "1", "needs_review": True, "category": "other", "confidence": 0.8,
         "classification_source": "hybrid", "body": "This is a normal clause body with enough letters in it.", "page_number": 1},
        {"id": "2", "needs_review": True, "category": "governing_law", "confidence": 0.30,
         "classification_source": "ml", "body": "This is a normal clause body with enough letters in it.", "page_number": 1},
        {"id": "3", "needs_review": True, "category": "governing_law", "confidence": 0.55,
         "classification_source": "hybrid", "body": "This is a normal clause body with enough letters in it.", "page_number": 2},
        {"id": "4", "needs_review": True, "category": "term", "confidence": 0.9,
         "classification_source": "ml", "body": "x" * 2500, "page_number": 2},
        {"id": "5", "needs_review": True, "category": "term", "confidence": 0.9,
         "classification_source": "ml", "body": "bad \ufffd\ufffd", "page_number": 3},
        {"id": "6", "needs_review": False, "category": "term", "confidence": 0.9,
         "classification_source": "ml", "body": "Not flagged " * 10, "page_number": 3},
    ]
    assert review_cause(clauses[0]) == "label_other"
    assert review_cause(clauses[1]) == "low_confidence"
    assert review_cause(clauses[2]) == "rule_model_disagreement"
    assert review_cause(clauses[3]) == "very_long_clause"
    assert review_cause(clauses[4]) == "parse_oddity"
    assert review_cause(clauses[5]) is None
    assert review_reason(clauses[0])
    bd = needs_review_breakdown(clauses)
    assert bd["clauses"] == 6 and bd["needs_review"] == 5
    assert bd["by_cause"]["label_other"] == 1
    assert bd["long_clause_total"] == 1


def test_priority_order_puts_risk_relevant_flagged_clauses_first():
    clauses = [
        {"id": "a", "needs_review": True, "category": "notices", "confidence": 0.9, "page_number": 1, "clause_number": "1"},
        {"id": "b", "needs_review": True, "category": "termination", "confidence": 0.5, "page_number": 2, "clause_number": "2"},
        {"id": "c", "needs_review": True, "category": "notices", "confidence": 0.8, "page_number": 3, "clause_number": "3"},
        {"id": "d", "needs_review": False, "category": "limitation_of_liability", "confidence": 0.9, "page_number": 1, "clause_number": "4"},
    ]
    ordered = [c["id"] for c in priority_order(clauses)]
    assert ordered[0] == "b"  # P6 category
    assert ordered[-1] == "d"  # not flagged
    # A finding mapped to a policy raises the clause above the category-only case
    ordered2 = [c["id"] for c in priority_order(clauses, {"c": ["P2"]})]
    assert ordered2[0] == "c"


def test_scripts_use_shared_metric_helpers():
    for relative in ("scripts/h_real_cuad_compare.py",
                     "scripts/task_f2_svm_29label.py",
                     "scripts/ml_revision_evidence.py"):
        source = (BACKEND / relative).read_text(encoding="utf-8")
        assert "from app.services.ai.metrics import" in source, relative
