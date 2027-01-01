"""Task I-3: liability direction, P1/P2 mapping and side-aware severity."""
from app.services.ai.liability import (
    DIRECTIONS,
    analyze_liability,
    enrich_liability_findings,
    liability_direction,
)
from app.services.ai.risk import detect_risks

CAPPED_AMOUNT = "The Supplier's aggregate liability shall not exceed $1,000,000."
CAPPED_FORMULA = (
    "Each party's aggregate liability under this Agreement shall not exceed the total fees "
    "paid in the twelve (12) months preceding the claim."
)
CAPPED_CARVE_OUT = (
    "Liability shall not exceed the fees paid, except for fraud, wilful misconduct and "
    "breach of confidentiality."
)
UNCAPPED = "Vendor's liability under this Agreement shall be unlimited and uncapped."
CONFLICTING = (
    "The aggregate liability of the Supplier shall not exceed $1,000,000, provided that the "
    "Supplier shall have unlimited liability for breaches of confidentiality."
)
NO_AMOUNT = "Liability is capped under this Agreement."


def test_directions_and_severity():
    assert analyze_liability(CAPPED_AMOUNT).verdict == "capped"
    assert analyze_liability(CAPPED_AMOUNT).severity == "low"
    assert analyze_liability(CAPPED_FORMULA).verdict == "capped"
    assert analyze_liability(CAPPED_CARVE_OUT).verdict == "capped_with_carve_outs"
    assert analyze_liability(CAPPED_CARVE_OUT).severity == "high"  # three carve-outs
    one_carve_out = (
        "Liability shall not exceed the fees paid, except for fraud."
    )
    assert analyze_liability(one_carve_out).verdict == "capped_with_carve_outs"
    assert analyze_liability(one_carve_out).severity == "medium"
    assert analyze_liability(UNCAPPED).verdict == "uncapped"
    assert analyze_liability(UNCAPPED).severity == "critical"
    assert analyze_liability(CONFLICTING).verdict == "conflicting"
    assert analyze_liability(CONFLICTING).severity == "critical"
    assert analyze_liability(NO_AMOUNT).verdict == "unclear"
    assert analyze_liability("The parties shall meet on Tuesday.").verdict == "unclear"
    assert set(DIRECTIONS) == {"capped", "capped_with_carve_outs", "uncapped", "conflicting", "unclear"}


def test_direction_maps_to_policy_p1_and_p2():
    assert liability_direction(UNCAPPED)["policy_key"] == "P1"
    assert liability_direction(CONFLICTING)["policy_key"] == "P1"
    assert liability_direction(CAPPED_AMOUNT)["policy_key"] == "P2"
    assert liability_direction(CAPPED_CARVE_OUT)["policy_key"] == "P2"
    assert liability_direction(NO_AMOUNT)["policy_key"] is None


def test_side_aware_severity_for_supplier_and_purchaser():
    assert liability_direction(UNCAPPED, company_role="supplier")["severity_by_role"] == "critical"
    # "Vendor's liability ... unlimited" protects the purchaser side.
    assert liability_direction(UNCAPPED, company_role="purchaser")["severity_by_role"] == "low"
    both = "Each party shall have unlimited liability for all claims."
    assert liability_direction(both, company_role="supplier")["severity_by_role"] == "critical"
    assert liability_direction(both, company_role="purchaser")["severity_by_role"] == "critical"


def test_enrichment_uses_p1_policy_and_blocks():
    clauses = [{"body": UNCAPPED, "page_number": 3, "heading": "Liability"}]
    out = enrich_liability_findings([], clauses)
    assert len(out) == 1
    hit = out[0]
    assert hit.policy_key == "P1"
    assert hit.mitigation and hit.business_impact and hit.mitigation_steps
    assert hit.source_page == 3


def test_analyzer_flag_switches_structured_finding(monkeypatch):
    clauses = [{"body": UNCAPPED, "page_number": 3, "heading": "Liability",
                "category": "limitation_of_liability"}]
    monkeypatch.delenv("FEATURE_LIABILITY_ANALYZER", raising=False)
    off = detect_risks(clauses)
    monkeypatch.setenv("FEATURE_LIABILITY_ANALYZER", "1")
    on = detect_risks(clauses)
    on_unlimited = [f for f in on if f.finding_type == "unlimited_liability"]
    assert on_unlimited and on_unlimited[0].policy_key == "P1"
    assert on_unlimited[0].severity == "critical"
    assert on_unlimited[0].mitigation and on_unlimited[0].mitigation_steps
    # A clause the keyword rule does not match gets a structured finding only
    # when the analyzer flag is on.
    structured_clause = [{
        "body": "The Supplier shall not be subject to any limitation or cap on damages.",
        "page_number": 5, "heading": "Liability", "category": "limitation_of_liability",
    }]
    monkeypatch.delenv("FEATURE_LIABILITY_ANALYZER", raising=False)
    off2 = detect_risks(structured_clause)
    monkeypatch.setenv("FEATURE_LIABILITY_ANALYZER", "1")
    on2 = detect_risks(structured_clause)
    structured_types = {"liability_uncapped_structured", "liability_cap_conflict"}
    assert not any(f.finding_type in structured_types for f in off2)
    structured = [f for f in on2 if f.finding_type in structured_types]
    assert structured and structured[0].policy_key == "P1"
    assert structured[0].mitigation and structured[0].mitigation_steps
    # A capped clause is not reported as unlimited liability under either setting
    capped_clauses = [{"body": CAPPED_CARVE_OUT, "page_number": 4, "heading": "Liability",
                       "category": "limitation_of_liability"}]
    monkeypatch.delenv("FEATURE_LIABILITY_ANALYZER", raising=False)
    for f in detect_risks(capped_clauses):
        assert f.finding_type not in {"unlimited_liability", "uncapped_damages"}
    # With the flag on, a cap with carve-outs gets its own structured finding.
    monkeypatch.setenv("FEATURE_LIABILITY_ANALYZER", "1")
    on_carve = detect_risks(capped_clauses)
    carve = [f for f in on_carve if f.finding_type == "liability_carve_outs"]
    assert carve and carve[0].severity == "high"
    assert carve[0].mitigation and carve[0].mitigation_steps


def test_real_style_cap_language_is_read():
    aggregate = (
        "IN NO EVENT SHALL EITHER PARTY'S AGGREGATE LIABILITY ARISING OUT OF THIS "
        "AGREEMENT EXCEED THE TOTAL AMOUNT ACTUALLY RECEIVED BY IT HEREUNDER DURING "
        "THE PREVIOUS SIX (6) MONTHS."
    )
    facts = analyze_liability(aggregate)
    assert facts.verdict == "capped"
    assert facts.cap_basis == "fees_paid_period"
    assert facts.fee_period_months == 6

    max_aggregate = (
        "THE MAXIMUM, AGGREGATE LIABILITY OF THE SUPPLIER UPON ANY CLAIMS HOWSOEVER "
        "ARISING OUT OF THIS AGREEMENT WILL IN ANY EVENT BE ABSOLUTELY LIMITED TO THE "
        "DIRECT DAMAGES ACTUALLY INCURRED UP TO THE AMOUNT PAID BY THE CUSTOMER "
        "UNDER THIS AGREEMENT."
    )
    facts = analyze_liability(max_aggregate)
    assert facts.verdict == "capped"
    assert facts.cap_basis == "fees_based"

    word_amount = (
        "Except for claims under Section 9 hereof, the liability of a party to the "
        "other for direct damages shall not exceed fifteen million dollars."
    )
    facts = analyze_liability(word_amount)
    assert facts.verdict == "capped_with_carve_outs"
    assert facts.cap_basis == "fixed_amount"
    assert any(amount["value"] == 15000000 for amount in facts.amounts)
    assert any("claims under section 9" in c["category"].lower() for c in facts.carve_outs)

    exclusion = (
        "NEITHER PARTY SHALL BE ENTITLED TO RECOVER FROM THE OTHER PARTY ANY SPECIAL, "
        "INCIDENTAL, CONSEQUENTIAL OR PUNITIVE DAMAGES; provided, however, that this "
        "Section shall neither (a) apply to any liability for damages arising from "
        "breach of confidentiality, nor (b) limit the indemnification obligations of "
        "the parties."
    )
    facts = analyze_liability(exclusion)
    assert facts.verdict == "capped_with_carve_outs"
    assert facts.cap_basis == "excluded_damages_only"
    categories = {item["category"] for item in facts.carve_outs}
    assert {"confidentiality", "indemnification"} <= categories

    waiver = (
        "Buyer expressly waives any and all limitations or liability caps, if any, "
        "on Buyer's contribution liability to Seller."
    )
    assert analyze_liability(waiver).verdict == "uncapped"

    exclusion_with_exception = (
        "Except for a party's obligations under Article 13 and any breach of "
        "confidentiality, in no event will either party be liable to the other party "
        "for lost revenue, or any consequential, incidental or indirect damages."
    )
    facts = analyze_liability(exclusion_with_exception)
    assert facts.verdict == "capped_with_carve_outs"
    assert "confidentiality" in {c["category"] for c in facts.carve_outs}
