"""Task I-3: every finding carries the three reviewer blocks."""
from app.services import risk_playbook
from app.services.ai.conflicts import detect_conflicts
from app.services.ai.missing_clauses import detect_missing_clauses
from app.services.ai.risk import RiskHit, detect_risks


def _three_blocks(blocks: dict):
    # 1. source + evidence, 2. business impact, 3. mitigation
    assert blocks.get("source") in RISK_SOURCES
    assert "clause_evidence" in blocks
    assert (blocks.get("business_impact") or "").strip()
    assert (blocks.get("mitigation") or "").strip()
    assert blocks.get("mitigation_steps")
    assert blocks.get("wording_disclaimer")


RISK_SOURCES = {"model_prediction", "policy_violation", "rule_match"}


def test_rule_conflict_and_missing_findings_have_three_blocks_after_ensure_blocks():
    clauses = [
        {"body": "Vendor's liability under this Agreement shall be unlimited and uncapped.",
         "page_number": 2, "heading": "Liability", "category": "limitation_of_liability"},
        {"body": "The Supplier's aggregate liability shall not exceed $1,000,000.",
         "page_number": 2, "heading": "Cap", "category": "limitation_of_liability"},
    ]
    findings = list(detect_risks(clauses)) + list(detect_conflicts(clauses))
    findings += list(detect_missing_clauses(
        [{"category": "term"}], "msa",
        {"limitation_of_liability": "required", "confidentiality": "required"},
    ))
    assert findings
    for finding in findings:
        risk_playbook.ensure_blocks(finding)
        blocks = risk_playbook.finding_blocks(finding)
        _three_blocks(blocks)
        if not blocks.get("policy"):
            assert blocks["mitigation_is_generic"] is True


def test_legacy_row_without_columns_gets_generic_blocks():
    class Legacy:
        finding_type = "conflict:payment_terms"
        severity = "medium"
        source_page = 5

    blocks = risk_playbook.finding_blocks(Legacy())
    _three_blocks(blocks)
    assert blocks["mitigation_is_generic"] is True
    assert blocks["policy"] is None
    assert "review this clause" in blocks["mitigation"].lower()


def test_mapped_finding_is_not_marked_generic():
    hit = RiskHit(
        finding_type="unlimited_liability", severity="critical",
        score_rule=1.0, score_nlp=0.0, score_llm=0.0, title="t",
        description="d", evidence="e", recommendation="r",
        source_excerpt="s", source_page=1,
    )
    risk_playbook.ensure_blocks(hit)
    blocks = risk_playbook.finding_blocks(hit)
    _three_blocks(blocks)
    assert blocks["mitigation_is_generic"] is False
    assert blocks["policy"]["key"] == "P1"
