"""Regression tests for the Live Tracking "fully approved" count.

The tracker counted every timeline milestone in the progress denominator,
including execution and activation. An approved-but-not-yet-executed contract
therefore never reached 100%, so the Live Tracking tile showed 0 fully approved
contracts while the dashboard showed 5.

These tests pin the rule: only stages the contract has reached count, and a
contract whose approval chain is complete reports 100%.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.tracking import applicable_progress_milestones


def _milestone(key, status):
    return {"key": key, "status": status, "label": key, "description": None}


def _chain(approval_statuses, contract_status="approved"):
    """Timeline as build_timeline emits it for a seeded contract."""
    milestones = [
        _milestone("uploaded", "completed"),
        _milestone("document_processing", "completed"),
        _milestone("analysis_started", "completed"),
        _milestone("analysis_completed", "completed"),
        _milestone("duplicate_verified", "completed"),
    ]
    for index, status in enumerate(approval_statuses):
        milestones.append(_milestone(f"approval_step_{index}", status))
    milestones += [
        _milestone("final_approval", "completed"),
        _milestone("contract_executed", "upcoming"),
        _milestone("active_contract", "upcoming"),
        _milestone("renewal_pending", "upcoming"),
        _milestone("expired", "upcoming"),
    ]
    return milestones


class ProgressScopeTests(unittest.TestCase):
    def test_approved_contract_reaches_100_percent(self):
        milestones = _chain(["completed"] * 4, "approved")
        counted = applicable_progress_milestones(milestones, "approved")
        completed = sum(1 for m in counted if m["status"] == "completed")
        self.assertEqual(completed, len(counted), "an approved contract must show 100%")
        self.assertEqual(completed, 10)

    def test_future_stages_are_excluded_before_execution(self):
        counted = applicable_progress_milestones(_chain(["completed"] * 4), "approved")
        keys = {m["key"] for m in counted}
        for key in ("contract_executed", "active_contract", "renewal_pending", "expired"):
            self.assertNotIn(key, keys)
        self.assertIn("final_approval", keys)

    def test_active_contract_counts_execution_and_activation(self):
        milestones = _chain(["completed"] * 4, "active")
        for m in milestones:
            if m["key"] in {"contract_executed", "active_contract"}:
                m["status"] = "completed"
        counted = applicable_progress_milestones(milestones, "active")
        keys = {m["key"] for m in counted}
        self.assertIn("contract_executed", keys)
        self.assertIn("active_contract", keys)
        self.assertNotIn("renewal_pending", keys)

    def test_rejected_contract_does_not_report_complete(self):
        milestones = _chain(["completed", "rejected", "upcoming", "upcoming"], "rejected")
        milestones.append(_milestone("rejected", "rejected"))
        counted = applicable_progress_milestones(milestones, "rejected")
        completed = sum(1 for m in counted if m["status"] == "completed")
        self.assertLess(completed, len(counted))

    def test_pending_contract_progress_is_partial(self):
        milestones = _chain(["active", "upcoming", "upcoming", "upcoming"], "pending_approval")
        for milestone in milestones:
            if milestone["key"] == "final_approval":
                milestone["status"] = "upcoming"
        counted = applicable_progress_milestones(milestones, "pending_approval")
        completed = sum(1 for m in counted if m["status"] == "completed")
        self.assertLess(completed, len(counted))
        self.assertGreater(completed, 0)

    def test_unknown_status_still_returns_a_usable_denominator(self):
        counted = applicable_progress_milestones(_chain(["active"]), "draft")
        self.assertTrue(counted, "progress must never divide by an empty list")


if __name__ == "__main__":
    unittest.main()
