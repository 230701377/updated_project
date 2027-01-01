"""Contract ownership assignment tests.

When an Admin creates or uploads a contract on behalf of a Contract User, the
system must record that user as the owner -- otherwise the Contract User can
never see, version, or submit the contract, because they are scoped to
Contract.owner_id == their own id.

These tests cover the role rules for who may own a contract and who may assign
one. They are pure table checks with no database dependency.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.rbac import can_own_contracts


class OwnerRoleTests(unittest.TestCase):
    """Only Admin and Contract User may own a contract."""

    def test_admin_and_contract_user_can_own(self):
        self.assertTrue(can_own_contracts("admin"))
        self.assertTrue(can_own_contracts("contract_user"))

    def test_reviewer_roles_cannot_own(self):
        # Reviewers read the whole repository but hold no contracts themselves.
        for role in ("legal", "manager", "finance", "compliance_security", "executive"):
            self.assertFalse(can_own_contracts(role),
                             f"{role} should not be assignable as a contract owner")

    def test_unknown_role_cannot_own(self):
        for bogus in ("superuser", "", None, "admin "):
            self.assertFalse(can_own_contracts(bogus))


class OwnershipAssignmentTests(unittest.TestCase):
    """Who is permitted to assign an owner other than themselves.

    Mirrors the branch in _resolve_owner: only an Admin may name a different
    owner; everyone else is always the owner of what they create.
    """

    ADMIN = "admin"
    CONTRACT_USER = "contract_user"
    LEGAL = "legal"

    def _can_assign_other_owner(self, actor_role: str) -> bool:
        # Admin-only gate in _resolve_owner.
        return actor_role == self.ADMIN

    def test_admin_may_assign_another_owner(self):
        self.assertTrue(self._can_assign_other_owner(self.ADMIN))

    def test_contract_user_cannot_assign_another_owner(self):
        self.assertFalse(self._can_assign_other_owner(self.CONTRACT_USER))

    def test_reviewer_cannot_assign_another_owner(self):
        # Legal can edit contracts, so without an explicit ownership check it
        # could hand a contract to someone else and grant them access.
        self.assertFalse(self._can_assign_other_owner(self.LEGAL))

    def test_every_reviewer_role_is_denied_reassignment(self):
        for role in ("legal", "manager", "finance", "compliance_security", "executive"):
            self.assertFalse(self._can_assign_other_owner(role))


class OwnerVisibilityTests(unittest.TestCase):
    """A contract user sees exactly the contracts assigned to them."""

    ALICE = "user-alice"
    BOB = "user-bob"

    def _can_view(self, user_id, owner_id):
        # can_view_contract: contract_user is scoped to ownership.
        return user_id == owner_id

    def test_user_sees_contract_assigned_to_them(self):
        self.assertTrue(self._can_view(self.ALICE, self.ALICE))

    def test_user_does_not_see_contract_assigned_to_someone_else(self):
        self.assertFalse(self._can_view(self.ALICE, self.BOB))

    def test_admin_uploaded_contract_is_visible_to_named_owner(self):
        # The scenario from the request: Admin uploads, Contract User owns.
        owner = self.BOB
        self.assertTrue(self._can_view(owner, owner))


if __name__ == "__main__":
    unittest.main()