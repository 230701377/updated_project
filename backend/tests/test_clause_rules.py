"""Tests for the rule signal and the fused clause classifier."""
from app.services.ai.clause_rules import rule_scores
from app.services.ai.clauses import (
    CATEGORIES,
    classify_clause_hybrid,
    classify_rules_only,
)


def test_governing_law_rules_fire_on_characteristic_wording():
    body = (
        "This Agreement shall be governed by and construed in accordance with the "
        "laws of the State of New York, without regard to its conflict of laws principles."
    )
    scores = rule_scores(body)
    assert scores["governing_law"] == 1.0
    assert scores["insurance"] == 0.0


def test_rule_signal_handles_indemnification_and_caps():
    body = (
        "Vendor shall indemnify, defend and hold harmless Customer from any third "
        "party claims. In no event shall either party's aggregate liability exceed "
        "the fees paid in the twelve months preceding the claim."
    )
    scores = rule_scores(body)
    assert scores["indemnification"] > 0
    assert scores["limitation_of_liability"] > 0


def test_rules_only_returns_a_project_category():
    category, score = classify_rules_only(
        "Each party agrees to maintain the confidentiality of all Confidential Information."
    )
    assert category in CATEGORIES
    assert 0.0 <= score <= 1.0


def test_hybrid_flags_below_threshold_and_accepts_above():
    body = (
        "This Agreement shall be governed by and construed in accordance with the "
        "laws of the State of Delaware, without regard to its conflict of laws principles."
    )
    category, score, flagged = classify_clause_hybrid(body, threshold=0.0)
    assert category == "governing_law"
    assert flagged is False
    assert score > 0

    _, _, flagged_high = classify_clause_hybrid(body, threshold=0.99)
    assert flagged_high is True


def test_hybrid_flags_empty_and_very_short_bodies():
    category, score, flagged = classify_clause_hybrid("Section 1.")
    assert (category, score, flagged) == ("boilerplate", 0.0, True)
