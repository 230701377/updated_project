"""Tests for the segmentation v2 post-pass (off by default)."""
from app.services.ai.segmentation import (
    detect_categories,
    heading_quality,
    is_enabled,
    marker_spans,
    refine_segments,
    split_nested,
)

NESTED = (
    "(a) The Supplier shall deliver the Services in accordance with the agreed "
    "service levels and shall report any failure within one business day.\n"
    "(b) The Customer shall pay each undisputed invoice within thirty days of "
    "receipt, unless a good-faith dispute is raised in writing.\n"
    "(c) Neither party shall be liable for indirect or consequential damages."
)


def test_feature_is_off_by_default(monkeypatch):
    monkeypatch.delenv("FEATURE_SEGMENTATION_V2", raising=False)
    assert is_enabled() is False


def test_nested_items_are_found_with_offsets():
    items = split_nested(NESTED)
    assert len(items) == 3
    assert [item["marker"] for item in items] == ["a", "b", "c"]
    for item in items:
        assert NESTED[item["start"]:item["end"]].strip() == item["body"].strip()


def test_one_item_is_not_a_split():
    assert split_nested("(a) Only one item with enough text to be meaningful here.") == []


def test_marker_spans_carry_offsets_and_quotes():
    body = "The Services are provided as is, provided that the Supplier shall fix defects."
    spans = marker_spans(body)
    assert spans["exception"] or spans["conditional"]
    assert spans["obligation"]
    for group in spans.values():
        for span in group:
            assert 0 <= span["start"] < span["end"] <= len(body)


def test_multiple_categories_in_one_segment_are_reported():
    body = (
        "The Supplier shall indemnify the Customer against third-party claims, and "
        "the aggregate liability for such indemnity shall not exceed the fees paid."
    )
    result = detect_categories(body, primary="indemnification")
    categories = {item["category"] for item in result["secondary"]}
    assert "limitation_of_liability" in categories
    assert result["multi_category"] is True


def test_primary_category_is_not_duplicated():
    result = detect_categories(
        "The Supplier shall indemnify and hold harmless the Customer.", "indemnification"
    )
    assert all(item["category"] != "indemnification" for item in result["secondary"])


def test_ambiguous_heading_is_flagged():
    quality = heading_quality(
        "This section sets out the entire agreement between the parties and supersedes "
        "all earlier discussions and drafts.",
        "body",
        None,
    )
    assert quality["heading_source"] == "ambiguous"
    assert quality["heading_confidence"] < 0.5


def test_repeated_heading_is_marked_inherited():
    quality = heading_quality("Confidentiality", "body", "Confidentiality")
    assert quality["heading_source"] == "inherited"


def test_clean_heading_is_explicit():
    quality = heading_quality("Limitation of Liability", "body", None)
    assert quality["heading_source"] == "explicit"


def test_refine_preserves_existing_fields_and_adds_new_ones():
    clauses = [{
        "clause_number": "4.2",
        "heading": "Limitation of Liability",
        "body": NESTED,
        "page_number": 7,
        "start_offset": 100,
        "end_offset": 400,
        "category": "limitation_of_liability",
    }]
    out = refine_segments(clauses)
    assert len(out) == 1
    enriched = out[0]
    assert enriched["body"] == NESTED
    assert enriched["page_number"] == 7
    assert enriched["start_offset"] == 100
    assert enriched["section_id"]
    assert enriched["nested_item_count"] == 3
    assert enriched["char_range"] == {"start": 100, "end": 400}
    assert enriched["categories"]["primary"] == "limitation_of_liability"
