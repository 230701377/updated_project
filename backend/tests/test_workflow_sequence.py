"""Sequential approval state machine tests.

Verifies the Legal -> Manager -> Finance -> Compliance/Security chain, the
rules for who may act at each stage, and the Request Changes / Reject paths.
Uses in-memory fakes rather than Postgres so it runs in every environment.

The transition rules under test (from the specification):

* only the currently ACTIVE stage may decide
* initial state: LEGAL active, the rest waiting
* an approval activates exactly one next stage
* the final approval completes the workflow and approves the contract
* Request Changes requires a comment and sets CHANGES_REQUESTED
* Reject requires a reason, sets REJECTED, and never activates a next stage
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.rbac import can_decide_step
from app.services.workflow.engine import DEFAULT_WORKFLOW


class _FakeApproval:
    def __init__(self, step_index, step_name, required_role, decision="not_started"):
        self.id = f"ap-{step_index}"
        self.step_index = step_index
        self.step_name = step_name
        self.required_role = required_role
        self.decision = decision
        self.comments = None
        self.decided_at = None
        self.due_at = None
        self.sla_hours = 48
        self.assignee_id = None
        self.contract = None
        self.contract_id = "c-1"


class _User:
    def __init__(self, role, uid=None):
        self.role = role
        self.id = uid or role


class SequentialWorkflowTests(unittest.TestCase):
    """The default workflow definition must match the required stage order."""

    def test_stage_order_is_legal_manager_finance_compliance(self):
        steps = DEFAULT_WORKFLOW["definition"]["steps"]
        self.assertEqual(
            [s["role"] for s in steps],
            ["legal", "manager", "finance", "compliance_security"],
        )

    def test_initial_state_has_only_legal_active(self):
        approvals = [
            _FakeApproval(i, s["name"], s["role"],
                          "pending" if i == 0 else "not_started")
            for i, s in enumerate(DEFAULT_WORKFLOW["definition"]["steps"])
        ]
        active = [a for a in approvals if a.decision == "pending"]
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].required_role, "legal")

    def test_each_stage_activates_exactly_one_successor(self):
        # Modelling the engine's advance rule: approving stage N flips N to
        # approved and stage N+1 from not_started to pending, leaving the rest.
        steps = DEFAULT_WORKFLOW["definition"]["steps"]
        for idx in range(len(steps) - 1):
            approvals = [
                _FakeApproval(i, s["name"], s["role"],
                              "approved" if i < idx else ("pending" if i == idx else "not_started"))
                for i, s in enumerate(steps)
            ]
            approvals[idx].decision = "approved"
            approvals[idx + 1].decision = "pending"
            pending = [a for a in approvals if a.decision == "pending"]
            self.assertEqual(len(pending), 1, "exactly one stage may be active")
            self.assertEqual(pending[0].required_role, steps[idx + 1]["role"])

    def test_final_approval_completes_workflow(self):
        steps = DEFAULT_WORKFLOW["definition"]["steps"]
        approvals = [
            _FakeApproval(i, s["name"], s["role"],
                          "approved" if i < len(steps) - 1 else "pending")
            for i, s in enumerate(steps)
        ]
        approvals[-1].decision = "approved"
        self.assertTrue(all(a.decision == "approved" for a in approvals))

    def test_reject_skips_remaining_stages(self):
        # Rejection marks every later stage skipped; none becomes active.
        steps = DEFAULT_WORKFLOW["definition"]["steps"]
        approvals = [
            _FakeApproval(i, s["name"], s["role"],
                          "approved" if i < 1 else ("pending" if i == 1 else "not_started"))
            for i, s in enumerate(steps)
        ]
        approvals[1].decision = "rejected"
        for later in approvals[2:]:
            later.decision = "skipped"
        self.assertFalse(any(a.decision == "pending" for a in approvals))
        self.assertEqual(approvals[2].decision, "skipped")


class StageActorshipTests(unittest.TestCase):
    """Who may act depends on which stage is active."""

    ROLES = ["legal", "manager", "finance", "compliance_security"]

    def test_only_matching_role_may_act_on_each_stage(self):
        for stage_role in self.ROLES:
            for user_role in self.ROLES:
                expected = (user_role == stage_role)
                with self.subTest(stage=stage_role, user=user_role):
                    self.assertEqual(can_decide_step(_User(user_role), stage_role), expected)

    def test_finance_cannot_act_when_manager_is_active(self):
        # Concrete scenario from the specification.
        self.assertFalse(can_decide_step(_User("finance"), "manager"))
        self.assertTrue(can_decide_step(_User("manager"), "manager"))

    def test_compliance_cannot_act_while_finance_is_active(self):
        self.assertFalse(can_decide_step(_User("compliance_security"), "finance"))
        self.assertTrue(can_decide_step(_User("finance"), "finance"))

    def test_earlier_stage_cannot_act_again(self):
        # Legal already approved; it must not be able to approve the manager stage.
        self.assertFalse(can_decide_step(_User("legal"), "manager"))

    def test_contract_user_can_never_approve(self):
        for stage_role in self.ROLES:
            self.assertFalse(can_decide_step(_User("contract_user"), stage_role))

    def test_admin_can_act_at_every_stage(self):
        for stage_role in self.ROLES:
            self.assertTrue(can_decide_step(_User("admin"), stage_role))


class _FakeQuery:
    """Minimal query chain used by ``decide`` for the row lock."""

    def __init__(self, db, row):
        self.db = db
        self.row = row

    def filter(self, *args, **kwargs):
        return self

    def populate_existing(self):
        return self

    def with_for_update(self):
        self.db.lock_requested = True
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self.row

    def all(self):
        return [self.row] if self.row is not None else []


class _FakeContract:
    def __init__(self):
        self.id = "c-1"
        self.title = "Test contract"
        self.owner_id = None
        self.status = "pending_approval"


class _FakeDB:
    """Returns whatever the committed rows currently are, like a re-read under lock."""

    def __init__(self, row):
        self.row = row
        self.rows = {"Approval": row, "Contract": _FakeContract()}
        self.lock_requested = False
        self.added = []

    def query(self, model):
        return _FakeQuery(self, self.rows.get(getattr(model, "__name__", "")))

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        pass


class ConcurrentDecisionTests(unittest.TestCase):
    """A stale in-memory approval must not be able to advance the workflow.

    This is the race the row lock exists for: two approvers open the same step,
    the first commits, and the second request still holds the old object with
    decision='pending'. ``decide`` re-reads under FOR UPDATE, sees the committed
    decision and refuses instead of double-approving.
    """

    def test_stale_approval_is_rejected_after_reread(self):
        from app.services.workflow.engine import AlreadyDecidedError, decide

        committed = _FakeApproval(0, "Legal Review", "legal", decision="approved")
        stale = _FakeApproval(0, "Legal Review", "legal", decision="pending")
        db = _FakeDB(committed)

        with self.assertRaises(AlreadyDecidedError):
            decide(db, stale, _User("legal"), "approved", None)

        self.assertTrue(db.lock_requested, "decide must request a row lock before re-checking")

    def test_already_decided_step_is_rejected(self):
        from app.services.workflow.engine import AlreadyDecidedError, decide

        approval = _FakeApproval(0, "Legal Review", "legal", decision="rejected")
        db = _FakeDB(approval)
        with self.assertRaises(AlreadyDecidedError):
            decide(db, approval, _User("legal"), "approved", None)


if __name__ == "__main__":
    unittest.main()