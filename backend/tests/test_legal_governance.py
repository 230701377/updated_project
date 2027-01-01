"""Tests for the risk guards, cross-clause conflicts, playbook and feedback logic."""
from types import SimpleNamespace

from app.services.ai.clauses import CATEGORIES, classify_clause_detailed
from app.services.ai.compare import diff_risks
from app.services.ai.conflicts import detect_conflicts
from app.services.ai.missing_clauses import detect_missing_clauses, requirements_for
from app.services.ai.playbook import (
    DEFAULT_POLICIES,
    PROHIBITED_TERMS,
    REQUIRED,
    evaluate_policies_with,
    required_requirements_from,
)
from app.services.ai.risk import detect_risks
from app.services.ai.risk_signals import has_liability_cap, states_unlimited_liability


def clause(body, heading="Clause", category=None, page=1):
    return {
        "clause_number": "1",
        "heading": heading,
        "body": body,
        "category": category,
        "page_number": page,
        "risk_level": "low",
    }


SAFE_CLAUSES = [
    clause(
        "Each party's aggregate liability under this Agreement shall not exceed the "
        "total fees paid in the twelve (12) months preceding the claim. Neither party "
        "shall be liable for indirect, incidental, special or consequential damages.",
        "Limitation of Liability",
        "limitation_of_liability",
        3,
    ),
    clause(
        "Each party shall indemnify and hold harmless the other party from third-party "
        "claims to the extent caused by the indemnifying party's breach of this Agreement.",
        "Indemnification",
        "indemnification",
        4,
    ),
    clause(
        "Either party may terminate this Agreement for material breach upon thirty (30) "
        "days prior written notice and an opportunity to cure.",
        "Termination",
        "termination",
        2,
    ),
    clause(
        "This Agreement shall be governed by and construed in accordance with the laws "
        "of the State of Delaware, without regard to conflict of laws principles.",
        "Governing Law",
        "governing_law",
        5,
    ),
    clause(
        "All notices under this Agreement shall be in writing and delivered to the "
        "addresses set forth on the signature page.",
        "Notices",
        "notices",
        6,
    ),
]


class TestRiskGuard:
    def test_protective_contract_has_no_liability_false_positives(self):
        findings = detect_risks(SAFE_CLAUSES)
        types = {f.finding_type for f in findings}
        for bad in (
            "unlimited_liability",
            "uncapped_damages",
            "missing_limitation_of_liability",
            "broad_indemnification",
            "unilateral_termination",
        ):
            assert bad not in types, f"{bad} flagged on a protective clause"

    def test_cap_negation_is_read_correctly(self):
        assert has_liability_cap("Liability shall not exceed the fees paid.")
        assert not states_unlimited_liability("Liability shall not exceed the fees paid.")

    def test_affirmative_unlimited_is_still_flagged(self):
        body = "Vendor's liability under this Agreement shall be unlimited and uncapped."
        findings = detect_risks([clause(body, "Liability", "limitation_of_liability")])
        assert any(f.finding_type == "unlimited_liability" for f in findings)

    def test_exception_suppresses_missing_cap_finding(self):
        body = (
            "No limitation of liability shall apply to claims, except to the extent "
            "caused by the indemnifying party's gross negligence."
        )
        findings = detect_risks([clause(body, "Liability", "limitation_of_liability")])
        assert not any(f.finding_type == "missing_limitation_of_liability" for f in findings)

    def test_mutual_indemnity_is_not_broad(self):
        body = (
            "Each party shall indemnify the other against all losses arising from that "
            "party's breach, subject to the limitations in Section 8."
        )
        findings = detect_risks([clause(body, "Indemnity", "indemnification")])
        assert not any(f.finding_type == "broad_indemnification" for f in findings)

    def test_bilateral_termination_is_not_unilateral(self):
        body = "Either party may terminate this Agreement immediately upon written notice of breach."
        findings = detect_risks([clause(body, "Termination", "termination")])
        assert not any(f.finding_type == "unilateral_termination" for f in findings)

    def test_confidence_is_separate_from_severity(self):
        body = "Vendor's liability shall be unlimited and uncapped in all circumstances."
        findings = detect_risks([clause(body, "Liability", "limitation_of_liability")])
        assert findings
        for finding in findings:
            assert 0.0 <= finding.confidence <= 1.0
            assert finding.severity in {"low", "medium", "high", "critical"}


class TestConflict:
    def test_cap_contradicted_by_uncapped_clause(self):
        findings = detect_conflicts([
            clause("Each party's liability shall not exceed the fees paid.", "Liability", "limitation_of_liability", 3),
            clause("Supplier's liability under this Agreement shall be unlimited.", "Unlimited", "limitation_of_liability", 7),
        ])
        assert any(f.finding_type == "conflict:liability_cap_vs_unlimited" for f in findings)

    def test_termination_convenience_contradiction(self):
        findings = detect_conflicts([
            clause("Customer may terminate this Agreement at any time without cause.", "Termination", "termination", 2),
            clause("Company shall not terminate this Agreement for convenience.", "No convenience", "termination", 5),
        ])
        assert any(f.finding_type == "conflict:termination_convenience" for f in findings)

    def test_payment_terms_conflict(self):
        findings = detect_conflicts([
            clause("Customer shall pay all invoices Net 30 from receipt.", "Payment", "payment_terms", 2),
            clause("Fees are payable Net 60 from the invoice date.", "Fees", "pricing", 4),
        ])
        assert any(f.finding_type == "conflict:payment_terms" for f in findings)

    def test_renewal_conflict(self):
        findings = detect_conflicts([
            clause("This Agreement shall automatically renew for successive twelve month terms.", "Renewal", "renewal", 2),
            clause("This Agreement shall not automatically renew.", "No renewal", "renewal", 6),
        ])
        assert any(f.finding_type == "conflict:renewal" for f in findings)

    def test_indemnity_promise_vs_disclaimer(self):
        findings = detect_conflicts([
            clause("Supplier shall indemnify Customer against third-party claims.", "Indemnity", "indemnification", 3),
            clause("Supplier shall have no indemnification obligation for such claims.", "Disclaimer", "indemnification", 8),
        ])
        assert any(f.finding_type == "conflict:indemnification" for f in findings)

    def test_termination_notice_mismatch(self):
        findings = detect_conflicts([
            clause("Either party may terminate for breach upon thirty (30) days notice.", "Termination", "termination", 2),
            clause("Termination for convenience requires sixty (60) days prior written notice.", "Convenience", "termination", 5),
        ])
        assert any(f.finding_type == "conflict:termination_notice" for f in findings)


class TestMissingClause:
    def test_msa_missing_required_clauses(self):
        findings = detect_missing_clauses(
            [clause("Confidential information shall be protected.", "Confidentiality", "confidentiality")],
            "msa",
        )
        types = {f.finding_type for f in findings}
        assert "missing_clause:payment_terms" in types
        assert "missing_clause:limitation_of_liability" in types
        assert "missing_clause:confidentiality" not in types

    def test_nda_with_required_clauses_has_no_findings(self):
        findings = detect_missing_clauses(
            [
                clause("Confidential information shall be protected.", "Confidentiality", "confidentiality"),
                clause("The term is two years.", "Term", "term"),
            ],
            "nda",
            {"confidentiality": "required", "term": "required"},
        )
        assert findings == []

    def test_unknown_type_produces_no_findings(self):
        assert detect_missing_clauses(SAFE_CLAUSES, "unmapped-type") == []

    def test_requirements_are_type_specific(self):
        assert "payment_terms" in requirements_for("msa")
        assert "payment_terms" not in requirements_for("nda")


def _policy(**overrides):
    base = {
        "name": "Test policy",
        "clause_category": "limitation_of_liability",
        "requirement": PROHIBITED_TERMS,
        "applies_to_types": [],
        "prohibited_patterns": [r"\bunlimited liability\b"],
        "severity": "critical",
        "guidance": "Cap liability.",
        "is_active": True,
        "updated_at": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class TestPlaybook:
    def test_prohibited_term_is_flagged(self):
        findings = evaluate_policies_with(
            [_policy()],
            "msa",
            [clause("Supplier's unlimited liability applies.", "Liability", "limitation_of_liability", 3)],
        )
        assert len(findings) == 1
        assert findings[0].finding_type.startswith("playbook:")
        assert findings[0].severity == "critical"

    def test_capped_clause_satisfies_liability_policy(self):
        findings = evaluate_policies_with(
            [_policy()],
            "msa",
            [clause("Liability shall not exceed the fees paid.", "Liability", "limitation_of_liability", 3)],
        )
        assert findings == []

    def test_mutual_termination_is_not_a_playbook_breach(self):
        policy = _policy(
            name="No unilateral termination for convenience",
            clause_category="termination",
            prohibited_patterns=[r"\b(?:may|can)\s+terminate[^.]{0,80}(?:for convenience|at any time|without cause)\b"],
            severity="high",
        )
        findings = evaluate_policies_with(
            [policy],
            "service",
            [clause(
                "Either party may terminate this Agreement without cause upon thirty (30) days prior written notice.",
                "Termination",
                "termination",
            )],
        )
        assert findings == []

    def test_one_sided_convenience_termination_is_a_breach(self):
        policy = _policy(
            name="No unilateral termination for convenience",
            clause_category="termination",
            prohibited_patterns=[r"\b(?:may|can)\s+terminate[^.]{0,80}(?:for convenience|at any time|without cause)\b"],
            severity="high",
        )
        findings = evaluate_policies_with(
            [policy],
            "service",
            [clause(
                "The Company may terminate this Agreement at any time without cause.",
                "Termination",
                "termination",
            )],
        )
        assert len(findings) == 1

    def test_type_scope_is_respected(self):
        scoped = _policy(applies_to_types=["vendor"])
        findings = evaluate_policies_with(
            [scoped],
            "nda",
            [clause("Supplier's unlimited liability applies.", "Liability", "limitation_of_liability")],
        )
        assert findings == []

    def test_required_policies_build_requirement_map(self):
        policies = [_policy(requirement=REQUIRED, prohibited_patterns=[], clause_category="insurance")]
        assert required_requirements_from(policies, "msa") == {"insurance": REQUIRED}
        assert required_requirements_from(policies, "nda") == {"insurance": REQUIRED}

    def test_default_policies_cover_core_areas(self):
        categories = {p["clause_category"] for p in DEFAULT_POLICIES}
        for expected in {"limitation_of_liability", "payment_terms", "termination", "auto_renewal"}:
            assert expected in categories


class TestRiskDiff:
    def test_new_resolved_and_escalated(self):
        prev = [
            {"finding_type": "unlimited_liability", "severity": "medium", "score_total": 2.0},
            {"finding_type": "short_payment_terms", "severity": "medium", "score_total": 2.0},
        ]
        curr = [
            {"finding_type": "unlimited_liability", "severity": "critical", "score_total": 4.0},
            {"finding_type": "conflict:payment_terms", "severity": "medium", "score_total": 2.0},
        ]
        diff = diff_risks(prev, curr)
        assert [r["finding_type"] for r in diff["new_risks"]] == ["conflict:payment_terms"]
        assert [r["finding_type"] for r in diff["resolved_risks"]] == ["short_payment_terms"]
        assert [r["finding_type"] for r in diff["escalated_risks"]] == ["unlimited_liability"]
        assert "introduced" in diff["risk_summary"]


class TestClassificationProvenance:
    def test_governing_law_comes_from_model(self):
        result = classify_clause_detailed(
            "This Agreement shall be governed by and construed in accordance with the "
            "laws of the State of New York."
        )
        assert result["category"] == "governing_law"
        assert result["source"] in {"ml", "hybrid"}
        assert result["category"] in CATEGORIES
        assert isinstance(result["needs_review"], bool)

    def test_short_text_is_flagged_for_review(self):
        result = classify_clause_detailed("Section 1.")
        assert result["needs_review"] is True
        assert result["category"] == "boilerplate"
