"""Role-based approval authorization tests.

These exercise the pure authorization rules without needing Postgres, so they
run in every environment. The rules under test are the ones that make the
multi-level approval chain meaningful:

- a reviewer may decide only steps requiring their own role
- an admin may decide any step
- an executive holds read access but no approval authority

The integration suite in test_api.py is skipped unless DATABASE_URL is set,
so without these the approval rules would ship untested in CI.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.rbac import can_decide_step, can_view_contract


class _User:
    def __init__(self, role, uid="u1"):
        self.role = role
        self.id = uid


class _Contract:
    def __init__(self, owner_id="u1"):
        self.owner_id = owner_id


class StepAuthorizationTests(unittest.TestCase):
    """can_decide_step gates who may approve which tier."""

    def test_legal_may_decide_legal_step(self):
        self.assertTrue(can_decide_step(_User("legal"), "legal"))

    def test_legal_may_not_decide_manager_step(self):
        self.assertFalse(can_decide_step(_User("legal"), "manager"))

    def test_legal_may_not_decide_finance_step(self):
        self.assertFalse(can_decide_step(_User("legal"), "finance"))

    def test_manager_may_not_decide_legal_step(self):
        self.assertFalse(can_decide_step(_User("manager"), "legal"))

    def test_finance_may_not_decide_compliance_step(self):
        self.assertFalse(can_decide_step(_User("finance"), "compliance_security"))

    def test_admin_may_decide_any_step(self):
        for role in ("legal", "manager", "finance", "compliance_security"):
            self.assertTrue(can_decide_step(_User("admin"), role))

    def test_requester_may_decide_nothing(self):
        # A requester has no approval tier, so every step must be closed to them.
        for role in ("legal", "manager", "finance", "compliance_security"):
            self.assertFalse(can_decide_step(_User("contract_user"), role))

    def test_executive_may_not_decide_anything(self):
        # Executives are read-only observers in the approval flow.
        for role in ("legal", "manager", "finance", "compliance_security"):
            self.assertFalse(can_decide_step(_User("executive"), role))

    def test_role_mismatch_is_denied_not_defaulted(self):
        self.assertFalse(can_decide_step(_User("legal"), ""))
        self.assertFalse(can_decide_step(_User(None), "legal"))


class ContractVisibilityTests(unittest.TestCase):
    """can_view_contract governs repository-wide read access."""

    def test_all_reviewer_roles_read_the_whole_book(self):
        for role in ("legal", "finance", "manager", "compliance_security", "executive"):
            self.assertTrue(can_view_contract(_User(role, "u9"), _Contract("someone_else")),
                            f"{role} should be able to view any contract")

    def test_admin_reads_everything(self):
        self.assertTrue(can_view_contract(_User("admin", "u9"), _Contract("someone_else")))

    def test_requester_sees_only_own_contracts(self):
        self.assertTrue(can_view_contract(_User("contract_user", "u1"), _Contract("u1")))

    def test_requester_cannot_see_another_users_contract(self):
        self.assertFalse(can_view_contract(_User("contract_user", "u2"), _Contract("u1")))

    def test_executive_is_not_locked_out(self):
        # Regression guard: the duplicated _user_can_view helpers omitted the
        # executive role, so every contract 403'd for that user.
        self.assertTrue(can_view_contract(_User("executive", "u9"), _Contract("someone_else")))


class WorkflowStepCoverageTests(unittest.TestCase):
    """The default workflow's tiers must all be decidable by a real role."""

    def test_every_default_step_role_is_a_known_role(self):
        from app.services.workflow.engine import DEFAULT_WORKFLOW

        for step in DEFAULT_WORKFLOW["definition"]["steps"]:
            role = step["role"]
            with self.subTest(step=step["name"]):
                # Some role other than admin must be able to act on this tier.
                self.assertTrue(
                    can_decide_step(_User(role), role),
                    f"No user can decide the '{step['name']}' tier ({role})",
                )


if __name__ == "__main__":
    unittest.main()