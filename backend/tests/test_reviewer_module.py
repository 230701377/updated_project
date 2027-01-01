"""Tests for the department reviewer workbench.

These run without a database: they cover the role gate that makes the four
modules independent, the route surface, the deterministic risk score and the
guarantee that analysing a contract never records an approval decision.
"""
import inspect
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.api.v1 import reviewer
from app.api.v1.reviewer import (
    _stats,
    analyze_for_reviewer,
    reviewer_role,
)
from app.services.ai_review.report_service import compute_risk_score

REVIEWER_ROLES = ["legal", "manager", "finance", "compliance_security"]


class ReviewerModuleAccessTests(unittest.TestCase):
    def test_each_department_may_enter_its_own_module(self):
        for role in REVIEWER_ROLES:
            with self.subTest(role=role):
                self.assertEqual(reviewer_role(SimpleNamespace(role=role)), role)

    def test_admin_may_not_enter_any_department_module(self):
        with self.assertRaises(HTTPException) as ctx:
            reviewer_role(SimpleNamespace(role="admin"))
        self.assertEqual(ctx.exception.status_code, 403)

    def test_other_roles_are_denied(self):
        for role in ["contract_user", "executive", None, "", "unknown"]:
            with self.subTest(role=role):
                with self.assertRaises(HTTPException) as ctx:
                    reviewer_role(SimpleNamespace(role=role))
                self.assertEqual(ctx.exception.status_code, 403)

    def test_route_surface_is_role_scoped(self):
        paths = [getattr(route, "path", "") for route in reviewer.router.routes]
        self.assertIn("/reviews/queue", paths)
        self.assertIn("/reviews/dashboard/stats", paths)
        self.assertIn("/reviews/{contract_id}/analyze", paths)
        # No route accepts a department from the caller.
        self.assertFalse(
            any("{role}" in path for path in paths),
            "the department must come from the authenticated user, not the URL",
        )

    def test_analysis_does_not_decide_approvals(self):
        source = inspect.getsource(analyze_for_reviewer)
        self.assertNotIn("decide(", source)
        self.assertNotIn("status_code=200", source)
        self.assertIn("generate_contract_reviews", source)


class RiskScoreTests(unittest.TestCase):
    def _finding(self, result, severity):
        return SimpleNamespace(result=result, severity=severity)

    def test_no_findings_scores_zero(self):
        self.assertEqual(compute_risk_score([]), 0.0)

    def test_blocking_findings_outrank_passed_checks(self):
        risky = compute_risk_score([self._finding("fail", "critical") for _ in range(4)])
        clean = compute_risk_score([self._finding("pass", "low") for _ in range(4)])
        mixed = compute_risk_score(
            [self._finding("pass", "low") for _ in range(3)]
            + [self._finding("fail", "critical")]
        )
        self.assertGreater(risky, clean)
        self.assertGreater(mixed, clean)
        self.assertLess(mixed, risky)

    def test_score_is_bounded(self):
        self.assertLessEqual(
            compute_risk_score([self._finding("fail", "critical") for _ in range(50)]), 100
        )
        self.assertGreaterEqual(compute_risk_score([self._finding("pass", "low")]), 0)


class QueueStatsTests(unittest.TestCase):
    def test_stats_count_the_dashboard_metrics(self):
        now = datetime.now(timezone.utc)
        items = [
            {"decision": "pending", "risk_level": "high", "submitted_at": now},
            {"decision": "pending", "risk_level": "low", "submitted_at": now - timedelta(days=1)},
            {"decision": "approved", "risk_level": "critical", "submitted_at": now - timedelta(days=30)},
            {"decision": "rejected", "risk_level": "medium", "submitted_at": None},
        ]
        stats = _stats(items)
        self.assertEqual(stats["total_assigned"], 4)
        self.assertEqual(stats["pending"], 2)
        self.assertEqual(stats["reviewed"], 2)
        self.assertEqual(stats["high_risk"], 2)
        self.assertEqual(stats["recent"], 2)

    def test_locked_steps_are_not_part_of_the_queue(self):
        # The query excludes not_started and skipped; this guards the constants
        # that the query uses being kept in sync with the dashboard stats.
        self.assertNotIn("not_started", reviewer.DECIDED)
        self.assertNotIn("skipped", reviewer.DECIDED)


if __name__ == "__main__":
    unittest.main()
