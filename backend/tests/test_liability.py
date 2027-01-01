"""Tests for the structured capped/uncapped liability reading."""
from app.services.ai.liability import (
    analyze_liability,
    enrich_liability_findings,
    is_liability_clause,
)

CAPPED = (
    "Each party's aggregate liability under this Agreement shall not exceed the "
    "total fees paid in the twelve (12) months preceding the claim. Neither party "
    "shall be liable for indirect, incidental, special or consequential damages."
)

UNCAPPED = (
    "The Supplier's liability under this Agreement shall be unlimited and shall "
    "not be subject to any limitation, except for fraud."
)

CONFLICTING = (
    "The aggregate liability of the Supplier shall not exceed $1,000,000, "
    "provided that the Supplier shall have unlimited liability for breaches of "
    "confidentiality."
)

NEGATED = "Neither party shall have unlimited liability under this Agreement."


def test_capped_clause_is_read_as_capped():
    facts = analyze_liability(CAPPED)
    assert facts.verdict == "capped"
    assert facts.cap_basis == "fees_paid_period"
    assert facts.fee_period_months == 12
    assert facts.mutual is True
    assert facts.severity == "low"


def test_uncapped_clause_is_critical():
    facts = analyze_liability(UNCAPPED)
    assert facts.verdict == "uncapped"
    assert facts.severity == "critical"
    assert facts.evidence


def test_cap_and_unlimited_in_one_clause_conflict():
    facts = analyze_liability(CONFLICTING)
    assert facts.verdict == "conflicting"
    assert facts.severity == "critical"
    assert any(amount["value"] == 1000000 for amount in facts.amounts)


def test_negated_unlimited_is_not_a_finding():
    facts = analyze_liability(NEGATED)
    assert facts.verdict != "uncapped"


def test_carve_outs_are_listed_with_evidence():
    facts = analyze_liability(
        "Liability shall not exceed the fees paid, except for fraud, wilful "
        "misconduct and breach of confidentiality."
    )
    categories = {item["category"] for item in facts.carve_outs}
    assert {"fraud", "wilful misconduct", "confidentiality"} <= categories
    assert all(item["quote"] for item in facts.carve_outs)


def test_amounts_accept_thousands_separators_and_scale_words():
    facts = analyze_liability("The cap is $2,500,000 or 100% of fees paid.")
    values = {amount["value"] for amount in facts.amounts}
    assert 2500000 in values
    assert 100.0 in values


def test_unclear_when_the_clause_says_nothing_about_a_cap():
    facts = analyze_liability("The Supplier shall maintain insurance for its staff.")
    assert facts.verdict == "unclear"
    assert facts.severity == "medium"


def test_is_liability_clause_is_narrow():
    assert is_liability_clause("Limitation of liability applies.")
    assert not is_liability_clause("The parties shall meet on Tuesday.")


def test_enrichment_drops_a_keyword_finding_the_cap_contradicts():
    class Finding:
        def __init__(self, finding_type, page):
            self.finding_type = finding_type
            self.source_page = page

    findings = [Finding("unlimited_liability", 3)]
    clauses = [{"body": CAPPED, "page_number": 3, "heading": "Liability"}]
    out = enrich_liability_findings(findings, clauses)
    assert all(f.finding_type != "unlimited_liability" for f in out)


def test_enrichment_adds_a_structured_uncapped_finding():
    clauses = [{"body": UNCAPPED, "page_number": 9, "heading": "Liability"}]
    out = enrich_liability_findings([], clauses)
    assert len(out) == 1
    assert out[0].finding_type == "liability_uncapped_structured"
    assert out[0].severity == "critical"
    assert out[0].source_page == 9
