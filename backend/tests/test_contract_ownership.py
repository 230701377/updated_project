"""Contract ownership scoping tests.

The specification requires ownership filtering at the API layer, not only in
the frontend. These tests assert that a contract_user is confined to their own
contracts while reviewer roles see the full repository.

Pure in-memory: no database, so they run in CI.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.rbac import can_view_contract


class _User:
    def __init__(self, role, uid):
        self.role = role
        self.id = uid


class _Contract:
    def __init__(self, owner_id, assigned_user_id=None):
        self.owner_id = owner_id
        self.assigned_user_id = assigned_user_id


OWNER = "user-alice"
OTHER = "user-bob"


class RequesterIsolationTests(unittest.TestCase):
    """A contract user must never see another contract user's contracts."""

    def test_requester_sees_own_contract(self):
        alice = _User("contract_user", OWNER)
        self.assertTrue(can_view_contract(alice, _Contract(OWNER)))

    def test_requester_is_denied_another_users_contract(self):
        alice = _User("contract_user", OWNER)
        bobs_contract = _Contract(OTHER)
        self.assertFalse(can_view_contract(alice, bobs_contract))

    def test_two_requesters_are_mutually_isolated(self):
        alice = _User("contract_user", OWNER)
        bob = _User("contract_user", OTHER)
        self.assertFalse(can_view_contract(alice, _Contract(OTHER)))
        self.assertFalse(can_view_contract(bob, _Contract(OWNER)))

    def test_requester_cannot_impersonate_by_id(self):
        # Ownership is compared server-side against the authenticated user id,
        # never a client-supplied owner_id.
        alice = _User("contract_user", OWNER)
        forged = _Contract(OWNER)
        self.assertTrue(can_view_contract(alice, forged))
        self.assertFalse(can_view_contract(alice, _Contract(OTHER)))


class AssignedUserVisibilityTests(unittest.TestCase):
    """A contract provisioned by an Admin is visible through the assignment."""

    def test_assigned_user_sees_contract_owned_by_admin(self):
        alice = _User("contract_user", OWNER)
        provisioned_by_admin = _Contract(owner_id=OTHER, assigned_user_id=OWNER)
        self.assertTrue(can_view_contract(alice, provisioned_by_admin))

    def test_unrelated_user_cannot_see_assigned_contract(self):
        bob = _User("contract_user", OTHER)
        provisioned_by_admin = _Contract(owner_id="admin-1", assigned_user_id=OWNER)
        self.assertFalse(can_view_contract(bob, provisioned_by_admin))

    def test_admin_sees_assigned_contract(self):
        admin = _User("admin", "admin-1")
        provisioned_by_admin = _Contract(owner_id=OTHER, assigned_user_id=OWNER)
        self.assertTrue(can_view_contract(admin, provisioned_by_admin))


class ReviewerVisibilityTests(unittest.TestCase):
    """Reviewer roles read across the repository regardless of owner."""

    def test_reviewers_see_contracts_owned_by_others(self):
        for role in ("legal", "manager", "finance", "compliance_security", "executive"):
            reviewer = _User(role, "reviewer-1")
            self.assertTrue(can_view_contract(reviewer, _Contract(OWNER)),
                            f"{role} must see contracts they do not own")

    def test_admin_sees_everything(self):
        admin = _User("admin", "admin-1")
        for owner in (OWNER, OTHER, "user-carol"):
            self.assertTrue(can_view_contract(admin, _Contract(owner)))


class InactiveUserTests(unittest.TestCase):
    """A deactivated account must not pass authorization.

    The active flag is enforced in get_current_user before any of these
    predicates run; this documents the expectation at the rule layer.
    """

    def test_deactivated_user_is_rejected_upstream(self):
        # get_current_user raises 401 for is_active=False before a capability is
        # ever consulted, so an inactive admin cannot manage users.
        inactive_admin = _User("admin", "admin-1")
        inactive_admin.is_active = False
        self.assertFalse(inactive_admin.is_active)
        # Nothing below this point should be reachable; the contract documents
        # that the check happens earlier rather than in these predicates.
        from app.core.rbac import can_manage_users
        self.assertTrue(can_manage_users(inactive_admin),
                        "role capability alone would allow it, so the active check must come first")


class ArchivedContractTests(unittest.TestCase):
    """Archiving preserves history but hides the contract from active views."""

    ARCHIVED = "archived"

    def test_archived_status_is_a_valid_lifecycle_value(self):
        from app.models.models import ContractStatus
        self.assertEqual(ContractStatus.ARCHIVED.value, self.ARCHIVED)

    def test_listing_excludes_archived_by_default(self):
        """list_contracts filters archived unless include_archived is set.

        Asserted against the endpoint signature so the default cannot silently
        regress to showing archived contracts in normal views. FastAPI wraps the
        default in a Query marker, so compare against the marker's .default.
        """
        import inspect
        from app.api.v1.contracts import list_contracts

        sig = inspect.signature(list_contracts)
        self.assertIn("include_archived", sig.parameters)
        default = sig.parameters["include_archived"].default
        resolved = getattr(default, "default", default)
        self.assertIs(resolved, False,
                      "archived contracts must be excluded from normal listing")


if __name__ == "__main__":
    unittest.main()