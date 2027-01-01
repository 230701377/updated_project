"""Unit tests for AI-assisted role review reports.

These tests use lightweight contract/clause stand-ins and the same pure role
packet + draft builders that the orchestrator persists, so they run without a
database. They cover role relevance, evidence/page provenance, missing vs
unclear clauses, low confidence, no invented financial values, stable finding
keys, RBAC, and the guarantee that AI review code has no approval action.
"""
import inspect
import os
import sys
import unittest
from datetime import date
from types import SimpleNamespace

from fastapi import HTTPException
from pydantic import ValidationError

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.api.v1 import ai_reviews
from app.core.rbac import can_view_contract
from app.schemas.schemas import AIReviewFindingUpdate
from app.services.ai_review.compliance_review import build_draft as compliance_draft
from app.services.ai_review.finance_review import build_draft as finance_draft
from app.services.ai_review.legal_review import build_draft as legal_draft
from app.services.ai_review.manager_review import build_draft as manager_draft
from app.services.ai_review.orchestrator import generate_contract_reviews
from app.services.role_reviews import REVIEW_ROLES, build_packet

BUILDERS = {
    "legal": legal_draft,
    "manager": manager_draft,
    "finance": finance_draft,
    "compliance_security": compliance_draft,
}


class _User:
    def __init__(self, role, uid="user-1"):
        self.role = role
        self.id = uid


def _contract(**overrides):
    values = {
        "id": "contract-1",
        "title": "Vendor Services Agreement",
        "contract_number": "C-1001",
        "contract_type": "msa",
        "status": "analysis_complete",
        "risk_level": "medium",
        "risk_score": 48.0,
        "value_amount": 120000,
        "value_currency": "USD",
        "effective_date": date(2026, 1, 1),
        "expiration_date": date(2027, 1, 1),
        "auto_renew": False,
        "renewal_notice_days": None,
        "owner_id": "owner-1",
        "department": "Procurement",
        "counterparty": "Globex",
        "description": "Annual support services.",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _clause(category, body, page=1, heading=None, clause_number="1"):
    return SimpleNamespace(
        id=f"clause-{category}-{page}",
        category=category,
        body=body,
        page_number=page,
        heading=heading or category.replace("_", " ").title(),
        clause_number=clause_number,
    )


def _comprehensive_clauses():
    return [
        _clause("limitation_of_liability",
                "Each party's aggregate liability is capped at the fees paid in the prior 12 months.",
                page=2),
        _clause("indemnification",
                "Each party shall indemnify the other against third-party claims caused by its breach.",
                page=3),
        _clause("termination",
                "Either party may terminate for material breach after a 30-day cure period.",
                page=4),
        _clause("governing_law",
                "This Agreement is governed by the laws of the State of Delaware.",
                page=5),
        _clause("intellectual_property",
                "Each party retains its background intellectual property; deliverables are licensed to Customer.",
                page=6),
        _clause("confidentiality",
                "Each party shall protect the other's confidential information for three years.",
                page=7),
        _clause("payment_terms",
                "Customer shall pay undisputed invoices within Net 30 days of receipt.",
                page=8),
        _clause("taxes",
                "Each party is responsible for its own taxes; applicable GST/VAT will be itemised.",
                page=9),
        _clause("deliverables",
                "Supplier will deliver the implementation milestones and acceptance criteria in Schedule A.",
                page=10),
        _clause("service_levels",
                "Supplier will meet the service levels and service credits defined in Schedule B.",
                page=11),
        _clause("data_protection",
                "Supplier processes personal data only under the DPA and will notify breaches without undue delay.",
                page=12),
        _clause("audit_rights",
                "Customer may audit Supplier's security controls once per year on reasonable notice.",
                page=13),
        _clause("compliance",
                "Supplier will comply with applicable anti-bribery, sanctions and export-control laws.",
                page=14),
    ]


def _drafts(contract=None, clauses=None, risks=None, obligations=None, analysis_ready=True):
    contract = contract or _contract()
    clauses = clauses if clauses is not None else _comprehensive_clauses()
    risks = risks or []
    obligations = obligations or []
    out = {}
    for role in REVIEW_ROLES:
        packet = build_packet(contract, role, clauses, risks, obligations, analysis_ready)
        out[role] = BUILDERS[role](contract, packet, "Annual support services.")
    return out


class RoleRelevanceTests(unittest.TestCase):
    def test_all_four_reports_are_produced(self):
        drafts = _drafts()
        self.assertEqual(set(drafts), set(REVIEW_ROLES))
        self.assertEqual(len(drafts), 4)
        for draft in drafts.values():
            self.assertTrue(draft["findings"])
            self.assertIn(draft["risk_level"], {"low", "medium", "high", "critical"})
            self.assertGreaterEqual(draft["confidence"], 0)
            self.assertLessEqual(draft["confidence"], 1)

    def test_each_role_gets_its_own_relevant_findings(self):
        drafts = _drafts()
        legal_keys = {f["finding_key"] for f in drafts["legal"]["findings"]}
        manager_keys = {f["finding_key"] for f in drafts["manager"]["findings"]}
        finance_keys = {f["finding_key"] for f in drafts["finance"]["findings"]}
        compliance_keys = {f["finding_key"] for f in drafts["compliance_security"]["findings"]}

        self.assertIn("check:liability", legal_keys)
        self.assertIn("check:indemnity", legal_keys)
        self.assertIn("check:scope", manager_keys)
        self.assertIn("check:value", finance_keys)
        self.assertIn("check:payment_terms", finance_keys)
        self.assertIn("check:data_protection", compliance_keys)
        self.assertIn("check:security", compliance_keys)

        # Role packets are not copies of one another.
        self.assertNotEqual(legal_keys, manager_keys)
        self.assertNotEqual(finance_keys, compliance_keys)
        self.assertNotIn("check:value", legal_keys)
        self.assertNotIn("check:liability", compliance_keys)

    def test_finding_keys_are_stable_and_unique(self):
        first = _drafts()
        second = _drafts()
        for role in REVIEW_ROLES:
            keys = [f["finding_key"] for f in first[role]["findings"]]
            self.assertEqual(len(keys), len(set(keys)), f"duplicate keys for {role}")
            self.assertEqual(
                keys,
                [f["finding_key"] for f in second[role]["findings"]],
                "regeneration must reuse stable keys so reports are upserted, not duplicated",
            )


class EvidenceTests(unittest.TestCase):
    def test_evidence_and_page_refer_to_the_clause(self):
        clauses = [
            _clause(
                "termination",
                "Either party may terminate for material breach after a 30-day cure period.",
                page=7,
                heading="Termination and Cure",
            )
        ]
        draft = _drafts(clauses=clauses)["legal"]
        finding = next(f for f in draft["findings"] if f["finding_key"] == "check:termination")
        self.assertEqual(finding["result"], "pass")
        self.assertEqual(finding["page_number"], 7)
        self.assertIn("30-day cure period", finding["evidence_text"])
        self.assertIn("Termination and Cure", finding["evidence_text"])

    def test_missing_clause_is_reported_as_missing(self):
        draft = _drafts(clauses=[], analysis_ready=True)["legal"]
        finding = next(f for f in draft["findings"] if f["finding_key"] == "check:termination")
        self.assertEqual(finding["result"], "warning")
        self.assertEqual(finding["clause_name"], "Not specified")
        self.assertIn("No termination clause was found", finding["description"])
        self.assertIn("Not specified in the contract", finding["evidence_text"])
        self.assertNotIn("present, but", finding["description"].lower())

    def test_present_but_unclear_clause_is_distinguished_from_missing(self):
        clauses = [
            _clause(
                "termination",
                "The termination notice period shall be as mutually agreed from time to time.",
                page=4,
                heading="Termination",
            )
        ]
        draft = _drafts(clauses=clauses)["legal"]
        finding = next(f for f in draft["findings"] if f["finding_key"] == "check:termination")
        self.assertEqual(finding["result"], "warning")
        self.assertIn("clause is present", finding["description"].lower())
        self.assertIn("unclear", finding["description"].lower())
        self.assertIn("as mutually agreed", finding["evidence_text"])
        self.assertNotIn("Not specified in the contract", finding["evidence_text"])
        self.assertIn("Clarify", finding["recommendation"])

    def test_low_confidence_findings_have_no_evidence(self):
        draft = _drafts(clauses=[], analysis_ready=True)["legal"]
        low = [f for f in draft["findings"] if f["confidence"] < 0.6]
        self.assertTrue(low, "missing-evidence checks should be low confidence")
        for finding in low:
            self.assertIn("Not specified in the contract", finding["evidence_text"])

    def test_unanalysed_contract_is_not_evaluated(self):
        draft = _drafts(clauses=[], analysis_ready=False)["compliance_security"]
        results = {f["result"] for f in draft["findings"]}
        self.assertIn("not_evaluated", results)
        finding = next(f for f in draft["findings"] if f["finding_key"] == "check:data_protection")
        self.assertEqual(finding["result"], "not_evaluated")
        self.assertIn("has not produced", finding["description"].lower())


class MissingDataTests(unittest.TestCase):
    def test_missing_contract_value_is_not_invented(self):
        contract = _contract(value_amount=None, value_currency=None)
        draft = _drafts(contract=contract)["finance"]
        finding = next(f for f in draft["findings"] if f["finding_key"] == "check:value")
        self.assertEqual(finding["result"], "fail")
        self.assertIn("not recorded", finding["description"].lower())
        self.assertIn("Not recorded", finding["evidence_text"])
        self.assertIn("not recorded", draft["summary"].lower())
        self.assertNotIn("USD 0", draft["summary"])
        self.assertNotIn("0.00", draft["summary"])

    def test_missing_expiry_is_reported_without_a_date(self):
        contract = _contract(expiration_date=None)
        draft = _drafts(contract=contract)["manager"]
        finding = next(f for f in draft["findings"] if f["finding_key"] == "check:term_dates")
        self.assertEqual(finding["result"], "fail")
        self.assertIn("No expiration date is recorded", finding["description"])
        self.assertIsNone(finding["page_number"])
        self.assertIn("Not recorded", finding["evidence_text"])

    def test_missing_payment_terms_is_flagged(self):
        clauses = [c for c in _comprehensive_clauses() if c.category not in {"payment_terms", "pricing"}]
        draft = _drafts(clauses=clauses)["finance"]
        finding = next(f for f in draft["findings"] if f["finding_key"] == "check:payment_terms")
        self.assertEqual(finding["result"], "warning")
        self.assertIn("No payment or invoicing terms", finding["description"])


class PermissionAndBoundaryTests(unittest.TestCase):
    def test_report_view_is_scoped_to_contract_ownership(self):
        contract = _contract(owner_id="owner-1")
        self.assertTrue(can_view_contract(_User("contract_user", "owner-1"), contract))
        self.assertFalse(can_view_contract(_User("contract_user", "someone-else"), contract))
        for role in ["admin", "legal", "manager", "finance", "compliance_security", "executive"]:
            self.assertTrue(can_view_contract(_User(role), contract), role)

    def test_only_the_matching_role_or_admin_can_action_a_report(self):
        ai_reviews._require_action(_User("legal"), "legal")
        ai_reviews._require_action(_User("admin"), "finance")
        with self.assertRaises(HTTPException) as ctx:
            ai_reviews._require_action(_User("legal"), "manager")
        self.assertEqual(ctx.exception.status_code, 403)
        with self.assertRaises(HTTPException):
            ai_reviews._require_action(_User("contract_user"), "legal")
        with self.assertRaises(HTTPException):
            ai_reviews._require_action(_User("executive"), "compliance_security")

    def test_ai_review_api_has_no_approval_or_rejection_endpoint(self):
        paths = [getattr(route, "path", "") for route in ai_reviews.router.routes]
        self.assertFalse(
            any(word in path for path in paths for word in ("approve", "reject", "decide")),
            paths,
        )
        self.assertIn("/ai-review/{contract_id}/generate", paths)
        self.assertIn("/ai-review/{contract_id}/{role}/mark-reviewed", paths)

    def test_generation_service_does_not_write_approvals(self):
        source = inspect.getsource(generate_contract_reviews)
        self.assertNotIn("Approval(", source)
        self.assertNotIn("from app.models.models import Approval", source)
        self.assertNotIn("db.add(approval", source.lower())

    def test_finding_update_requires_a_status(self):
        with self.assertRaises(ValidationError):
            AIReviewFindingUpdate(reviewer_comment="missing status")

    def test_database_uniqueness_prevents_duplicate_reports_and_findings(self):
        from app.models.models import AIReviewFinding, AIReviewReport

        report_constraints = {c.name for c in AIReviewReport.__table__.constraints}
        finding_constraints = {c.name for c in AIReviewFinding.__table__.constraints}
        self.assertIn("uq_ai_review_contract_role", report_constraints)
        self.assertIn("uq_ai_review_finding_key", finding_constraints)


if __name__ == "__main__":
    unittest.main()
