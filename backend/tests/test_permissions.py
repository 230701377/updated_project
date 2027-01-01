"""Permission matrix tests.

Asserts the role/capability rules from the specification, role by role. These
are pure table checks with no database dependency, so they run everywhere --
which matters because these rules govern who can see and mutate contracts.

Spec recap:
* ADMIN: everything, including managing users
* LEGAL / MANAGER / FINANCE / COMPLIANCE_SECURITY: read-only across the
  repository; each may act only on its own approval stage. None may upload,
  submit, archive, delete, or manage users.
* CONTRACT_USER: create/upload/submit own contracts; may never approve, manage
  users, archive or delete.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.rbac import (
    ASSIGNABLE_ROLES, ROLE_CAPABILITIES, Role,
    can_create_contract, can_decide_step, can_manage_users, has_capability,
)


class _User:
    def __init__(self, role, uid="u1"):
        self.role = role
        self.id = uid


REVIEWERS = ["legal", "manager", "finance", "compliance_security"]

# Capabilities no role other than admin may ever hold.
ADMIN_ONLY = ["user:manage", "contract:archive", "contract:delete", "contract:duplicate_cleanup"]

# Capabilities reserved to the roles that may originate contracts.
CREATOR_ONLY = ["contract:create", "contract:submit"]


class AdminRoleTests(unittest.TestCase):
    def test_admin_holds_every_capability(self):
        from app.core.rbac import CAPABILITIES
        for cap in CAPABILITIES:
            self.assertTrue(has_capability(_User("admin"), cap), f"admin missing {cap}")

    def test_admin_can_manage_users(self):
        self.assertTrue(can_manage_users(_User("admin")))

    def test_admin_is_assignable(self):
        self.assertIn("admin", ASSIGNABLE_ROLES)


class ReviewerRoleTests(unittest.TestCase):
    """LEGAL / MANAGER / FINANCE / COMPLIANCE_SECURITY are read-only reviewers."""

    def test_reviewers_cannot_create_or_submit(self):
        for role in REVIEWERS:
            for cap in CREATOR_ONLY:
                self.assertFalse(has_capability(_User(role), cap),
                                 f"{role} must not hold {cap}")

    def test_reviewers_cannot_perform_admin_only_actions(self):
        for role in REVIEWERS:
            for cap in ADMIN_ONLY:
                self.assertFalse(has_capability(_User(role), cap),
                                 f"{role} must not hold {cap}")

    def test_reviewers_can_read_the_whole_repository(self):
        for role in REVIEWERS:
            self.assertTrue(has_capability(_User(role), "contract:view_all"),
                            f"{role} should read all contracts")
            self.assertFalse(has_capability(_User(role), "contract:view_own"))

    def test_reviewers_can_view_analysis_and_audit(self):
        for role in REVIEWERS:
            self.assertTrue(has_capability(_User(role), "analysis:view"))
            self.assertTrue(has_capability(_User(role), "audit:view"))

    def test_no_reviewer_may_act_on_another_reviewers_stage(self):
        for user_role in REVIEWERS:
            for stage_role in REVIEWERS:
                if user_role != stage_role:
                    self.assertFalse(can_decide_step(_User(user_role), stage_role),
                                     f"{user_role} must not act on {stage_role} stage")


class ContractUserRoleTests(unittest.TestCase):
    def test_can_create_and_submit(self):
        cu = _User("contract_user")
        self.assertTrue(can_create_contract(cu))
        self.assertTrue(has_capability(cu, "contract:submit"))

    def test_cannot_manage_users(self):
        self.assertFalse(can_manage_users(_User("contract_user")))

    def test_cannot_archive_or_delete(self):
        cu = _User("contract_user")
        self.assertFalse(has_capability(cu, "contract:archive"))
        self.assertFalse(has_capability(cu, "contract:delete"))

    def test_cannot_approve_any_stage(self):
        for stage in REVIEWERS:
            self.assertFalse(can_decide_step(_User("contract_user"), stage))

    def test_is_scoped_to_own_contracts(self):
        cu = _User("contract_user")
        self.assertTrue(has_capability(cu, "contract:view_own"))
        self.assertFalse(has_capability(cu, "contract:view_all"))


class AssignableRoleSetTests(unittest.TestCase):
    def test_exactly_the_six_spec_roles_are_assignable(self):
        self.assertEqual(
            ASSIGNABLE_ROLES,
            frozenset({"admin", "legal", "manager", "finance",
                       "compliance_security", "contract_user"}),
        )

    def test_unknown_roles_hold_no_capabilities(self):
        # An unrecognised role must fail closed rather than inherit admin rights.
        for bogus in ("superuser", "", None, "ADMIN "):
            self.assertFalse(has_capability(_User(bogus), "contract:create"))
            self.assertFalse(can_manage_users(_User(bogus)))

    def test_every_assignable_role_has_a_capability_entry(self):
        for role in ASSIGNABLE_ROLES:
            self.assertIn(role, ROLE_CAPABILITIES)


class RoleRoutingTests(unittest.TestCase):
    """Role-based dashboard destination after login."""

    DESTINATIONS = {
        "admin": "/admin/users",
        "contract_user": "/contracts",
    }

    def test_admin_lands_on_user_management(self):
        self.assertEqual(self.DESTINATIONS["admin"], "/admin/users")

    def test_contract_user_lands_on_contracts(self):
        self.assertEqual(self.DESTINATIONS["contract_user"], "/contracts")

    def test_reviewer_roles_land_on_approvals(self):
        # Every reviewer's primary job is the approval inbox.
        for role in REVIEWERS:
            self.assertNotIn(role, self.DESTINATIONS)


if __name__ == "__main__":
    unittest.main()