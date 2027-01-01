"""Tests for the aligned paired-comparison harness."""
import pytest

from app.services.ai.model_comparison import (
    ComparisonError,
    TWELVE_LABEL,
    compare_systems,
    mcnemar,
    task_scope,
)


def test_task_scope_separates_the_two_label_sets():
    assert task_scope(12) == TWELVE_LABEL
    assert task_scope(29) != TWELVE_LABEL


def test_mcnemar_reports_direction_of_the_difference():
    a = [True, True, True, False]
    b = [True, False, False, False]
    result = mcnemar(a, b)
    assert result["only_a_correct"] == 2
    assert result["only_b_correct"] == 0
    assert 0.0 <= result["p_value"] <= 1.0


def test_compare_systems_scores_rows_in_the_same_order():
    gold = ["a", "a", "b", "b"]
    report = compare_systems(
        gold,
        {"base": ["a", "a", "b", "b"], "other": ["a", "b", "b", "a"]},
        row_ids=["r1", "r2", "r3", "r4"],
        baseline="base",
    )
    assert report["rows"] == 4
    assert report["alignment_verified"] is True
    assert report["systems"]["base"]["accuracy"] == 1.0
    assert report["systems"]["other"]["accuracy"] == 0.5
    assert "other vs base" in report["pairwise"]
    assert report["pairwise"]["other vs base"]["only_a_correct"] == 2


def test_compare_systems_refuses_unequal_lengths():
    with pytest.raises(ComparisonError):
        compare_systems(["a", "b"], {"x": ["a"]})


def test_compare_systems_refuses_duplicate_row_ids():
    with pytest.raises(ComparisonError):
        compare_systems(["a", "b"], {"x": ["a", "b"]}, row_ids=["same", "same"])


def test_out_of_scope_system_is_flagged():
    gold = ["a", "b"]
    report = compare_systems(
        gold,
        {"deployed": ["a", "b"], "probe": ["a", "a"]},
        scopes={"deployed": "29-label", "probe": "12-label"},
    )
    assert report["systems"]["deployed"]["out_of_scope"] is True
    assert report["systems"]["probe"]["out_of_scope"] is False
