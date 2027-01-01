"""The decision payload must carry the contract's open risk findings.

This is the automated check behind the paper's coupling claim: an approver's
step payload is not just workflow state, it also names the Critical/High
findings so the interface can show them beside Approve/Reject.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.api.v1.approvals import _enrich_approval


class _Risk:
    def __init__(self, severity, title, page, review_status="open", rid=None):
        self.id = rid or f"r-{title}"
        self.severity = severity
        self.title = title
        self.source_page = page
        self.review_status = review_status
        self.clause_id = None


class _Contract:
    def __init__(self, risks):
        self.id = "c-1"
        self.title = "Vendor Agreement"
        self.contract_number = "C-001"
        self.counterparty = "Acme"
        self.contract_type = "vendor"
        self.value_amount = 1000
        self.value_currency = "USD"
        self.risk_level = "critical"
        self.risk_score = 92
        self.risks = risks


class _Approval:
    def __init__(self, contract):
        self.id = "ap-1"
        self.contract_id = "c-1"
        self.workflow_id = "wf-1"
        self.step_index = 0
        self.step_name = "Legal Review"
        self.required_role = "legal"
        self.assignee_id = None
        self.decision = "pending"
        self.comments = None
        self.sla_hours = 48
        self.due_at = None
        self.decided_at = None
        self.created_at = None
        self.contract = contract


class RiskAtDecisionTests(unittest.TestCase):
    def test_payload_lists_blocking_findings_first(self):
        contract = _Contract([
            _Risk("medium", "Short notice period", 3),
            _Risk("critical", "Unlimited liability", 4),
            _Risk("high", "Auto-renewal", 5),
            _Risk("critical", "Dismissed issue", 6, review_status="dismissed"),
        ])
        payload = _enrich_approval(_Approval(contract))

        severities = [f["severity"] for f in payload["risk_findings"]]
        self.assertEqual(severities[:2], ["critical", "high"])
        self.assertIn("Unlimited liability", [f["title"] for f in payload["risk_findings"]])
        self.assertNotIn("Dismissed issue", [f["title"] for f in payload["risk_findings"]])
        self.assertEqual(payload["blocking_risk_count"], 2)
        self.assertEqual(payload["risk_findings"][0]["page_number"], 4)

    def test_contract_without_findings_is_empty_not_null(self):
        payload = _enrich_approval(_Approval(_Contract([])))
        self.assertEqual(payload["risk_findings"], [])
        self.assertEqual(payload["blocking_risk_count"], 0)


if __name__ == "__main__":
    unittest.main()
