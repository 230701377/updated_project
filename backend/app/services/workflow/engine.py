"""
Configurable multi-level approval workflow engine.

A workflow definition is a JSON document:
{
    "steps": [
        {"name": "Legal Review", "role": "legal", "sla_hours": 48},
        {"name": "Finance Review", "role": "finance", "sla_hours": 24, "condition": {"min_value": 10000}},
        ...
    ],
    "parallel": false
}

When a contract is submitted for review, the engine creates one Approval
record per step with an SLA deadline. Decisions advance the workflow:
- Approved step → activate the next step (or finalize the contract).
- Rejected step → stop the workflow and mark the contract rejected.
- Changes requested → stop and notify the owner.
- Delegated → reassign to another user (recorded as a separate approval).
"""
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional

from sqlalchemy.orm import Session
from sqlalchemy import select

from app.models.models import (
    Contract, Approval, ApprovalWorkflow, User, ApprovalDecision,
    ContractStatus, Notification
)
from app.core.rbac import can_decide_step


class WorkflowError(Exception):
    pass


class RoleForbiddenError(WorkflowError):
    """User does not have the required role to decide this step (HTTP 403)."""
    def __init__(self, message: str, required_role: str, user_role: str):
        super().__init__(message)
        self.required_role = required_role
        self.user_role = user_role


class StepNotActiveError(WorkflowError):
    """Approval step is locked or waiting for previous steps (HTTP 409)."""
    def __init__(self, message: str, step_name: str, prev_step_name: Optional[str] = None):
        super().__init__(message)
        self.step_name = step_name
        self.prev_step_name = prev_step_name


class AlreadyDecidedError(WorkflowError):
    """Approval step has already been completed (HTTP 400)."""
    def __init__(self, message: str = "Approval step has already been completed."):
        super().__init__(message)


class CommentRequiredError(WorkflowError):
    """Reason or comment is mandatory for rejection / change request (HTTP 400)."""
    def __init__(self, message: str = "Reason or comment is required."):
        super().__init__(message)


class SeparationOfDutiesError(WorkflowError):
    """The same person already decided another step of this contract (HTTP 409).

    Enforced twice: here, and by the partial unique index
    ``uq_approvals_contract_decider`` added in migration 0015.
    """
    def __init__(self, message: str = "The same user cannot decide two steps of one contract."):
        super().__init__(message)


DEFAULT_WORKFLOW = {
    "name": "Default Approval Flow",
    "description": "Standard sequential multi-level approval: Legal -> Manager -> Finance -> Security/Compliance.",
    "definition": {
        "steps": [
            {"name": "Legal Review", "role": "legal", "sla_hours": 48},
            {"name": "Manager Review", "role": "manager", "sla_hours": 48},
            {"name": "Finance Review", "role": "finance", "sla_hours": 24},
            {"name": "Security & Compliance Review", "role": "compliance_security", "sla_hours": 24},
        ],
        "parallel": False,
    },
    "is_default": True,
}


HIGH_VALUE_WORKFLOW = {
    "name": "High-Value Approval Flow",
    "description": "Four-step flow for contracts at or above 100,000.",
    "definition": {
        "match": {"min_value": 100000},
        "steps": [
            {"name": "Legal Review", "role": "legal", "sla_hours": 48},
            {"name": "Manager Review", "role": "manager", "sla_hours": 48},
            {"name": "Finance Review", "role": "finance", "sla_hours": 24},
            {"name": "Security & Compliance Review", "role": "compliance_security", "sla_hours": 24},
        ],
        "parallel": False,
    },
}


LOW_RISK_WORKFLOW = {
    "name": "Lightweight Flow",
    "description": "Two-step flow (Legal -> Manager) for low-risk contracts up to 25,000.",
    "definition": {
        "match": {"max_value": 25000, "risk_levels": ["low"]},
        "steps": [
            {"name": "Legal Review", "role": "legal", "sla_hours": 48},
            {"name": "Manager Review", "role": "manager", "sla_hours": 48},
        ],
        "parallel": False,
    },
}


def _rule_ok(rule: Dict, contract: Contract) -> bool:
    """Evaluate a condition or workflow match rule against one contract."""
    if not isinstance(rule, dict) or not rule:
        return True
    value = float(getattr(contract, "value_amount", None) or 0)
    if rule.get("min_value") is not None:
        try:
            if value < float(rule["min_value"]):
                return False
        except (TypeError, ValueError):
            return False
    if rule.get("max_value") is not None:
        try:
            if value > float(rule["max_value"]):
                return False
        except (TypeError, ValueError):
            return False
    risk_levels = rule.get("risk_levels")
    if risk_levels:
        if (getattr(contract, "risk_level", None) or "") not in risk_levels:
            return False
    contract_types = rule.get("contract_types")
    if contract_types:
        if (getattr(contract, "contract_type", None) or "") not in contract_types:
            return False
    return True


def _matches_condition(step: Dict, contract: Contract) -> bool:
    """Return True when a step's optional condition applies to this contract."""
    return _rule_ok(step.get("condition") or {}, contract)


def _matches_workflow(workflow: ApprovalWorkflow, contract: Contract) -> bool:
    definition = workflow.definition or {}
    match = definition.get("match") or {}
    if not match:
        return False
    return _rule_ok(match, contract)


def _pick_assignee(db: Session, role: str) -> Optional[User]:
    return db.execute(
        select(User).where(User.role == role, User.is_active == True).order_by(User.created_at.asc()).limit(1)
    ).scalar_one_or_none()


def select_workflow_for(db: Session, contract: Contract) -> Optional[ApprovalWorkflow]:
    """Pick the most specific matching workflow, else the default workflow.

    A workflow can declare ``definition.match`` with min_value, max_value,
    risk_levels and/or contract_types. Workflows without a match rule are
    fallbacks only, so existing rows keep their old behaviour.
    """
    workflows = db.execute(select(ApprovalWorkflow)).scalars().all()
    matches = []
    for wf in workflows:
        definition = wf.definition or {}
        match = definition.get("match") or {}
        if match and _rule_ok(match, contract):
            matches.append((len(match), wf.name or "", wf))
    if matches:
        matches.sort(key=lambda item: (-item[0], item[1]))
        return matches[0][2]
    wf = db.execute(
        select(ApprovalWorkflow).where(ApprovalWorkflow.name == DEFAULT_WORKFLOW["name"])
    ).scalar_one_or_none()
    if not wf:
        wf = db.execute(
            select(ApprovalWorkflow).where(ApprovalWorkflow.is_default == True)
        ).scalar_one_or_none()
    return wf


def start_workflow(db: Session, contract: Contract, actor, workflow: Optional[ApprovalWorkflow] = None) -> List[Approval]:
    if not workflow:
        workflow = select_workflow_for(db, contract)
    if not workflow:
        # Create default workflow if missing
        wf = ApprovalWorkflow(**DEFAULT_WORKFLOW)
        db.add(wf)
        db.flush()
        workflow = wf

    # Resubmission keeps the old chain as history. The rows are marked
    # superseded, never deleted: a DELETE would erase who decided what, and a
    # raw DELETE is refused by the database trigger (migration 0017).
    now = datetime.now(timezone.utc)
    db.query(Approval).filter(
        Approval.contract_id == contract.id,
        Approval.superseded_at.is_(None),
    ).update({Approval.superseded_at: now}, synchronize_session=False)

    steps: List[Dict] = workflow.definition.get("steps", [])
    if not steps:
        steps = DEFAULT_WORKFLOW["definition"]["steps"]
    # Step-level conditions let a workflow skip a stage for this contract
    # (for example Finance below a value threshold). A condition can never
    # remove every step: that would leave a contract with no decision path.
    applicable = [s for s in steps if _matches_condition(s, contract)]
    if applicable:
        steps = applicable

    approvals: List[Approval] = []

    for step_counter, step in enumerate(steps):
        assignee = _pick_assignee(db, step["role"])
        due = now + timedelta(hours=int(step.get("sla_hours", 48)))

        # Step 0 is PENDING (ACTIVE), all subsequent steps are NOT_STARTED (LOCKED)
        initial_decision = ApprovalDecision.PENDING.value if step_counter == 0 else ApprovalDecision.NOT_STARTED.value

        ap = Approval(
            contract_id=contract.id,
            workflow_id=workflow.id,
            step_index=step_counter,
            step_name=step["name"],
            required_role=step["role"],
            assignee_id=assignee.id if assignee else None,
            decision=initial_decision,
            sla_hours=int(step.get("sla_hours", 48)),
            due_at=due,
        )
        db.add(ap)
        approvals.append(ap)

        if step_counter == 0:
            notify_users = [assignee] if assignee else db.query(User).filter(User.role == step["role"], User.is_active == True).all()
            for u in notify_users:
                db.add(Notification(
                    user_id=u.id,
                    title=f"Approval required: {contract.title}",
                    body=f"You have been assigned step '{step['name']}' for contract '{contract.title}'. SLA: {step.get('sla_hours', 48)} hours.",
                    level="info",
                    link=f"/contracts/{contract.id}",
                ))

    contract.status = "pending_approval"
    
    from app.services.status_service import record_status_change
    record_status_change(db, str(contract.id), contract.status, "pending_approval", str(actor.id), "Submitted for approval review")
    db.flush()

    # Every current step is bound to the contract version it reviews. The
    # database trigger (migration 0030) refuses to approve a step without a
    # binding to the current version.
    from app.services.workflow.risk_gate import bind_current_version
    bind_current_version(db, contract, approvals)
    return approvals


def decide(db: Session, approval: Approval, actor, decision: str, comments: Optional[str]) -> Contract:
    # Serialize concurrent decisions. Two approvers acting on the same step at
    # the same time must not both pass the "not decided yet" check: the row lock
    # makes the second transaction wait, re-read the committed decision, and
    # fail the already-decided check below instead of double-advancing the
    # workflow. On SQLite (test configuration) FOR UPDATE is a no-op, so the
    # re-check is what protects the invariant there.
    locked = (
        db.query(Approval)
        .filter(Approval.id == approval.id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if locked is not None:
        approval = locked

    contract = approval.contract
    if not contract:
        contract = db.query(Contract).filter(Contract.id == approval.contract_id).first()
    if contract is not None:
        # ``Contract`` eager-loads its owner through an outer join, and
        # PostgreSQL rejects FOR UPDATE on the nullable side of that join, so
        # lock only the contracts row. Other engines ignore FOR UPDATE.
        dialect = getattr(getattr(db, "bind", None), "dialect", None)
        lock_kwargs = {"of": Contract} if getattr(dialect, "name", None) == "postgresql" else {}
        locked_contract = (
            db.query(Contract)
            .filter(Contract.id == contract.id)
            .populate_existing()
            .with_for_update(**lock_kwargs)
            .first()
        )
        if locked_contract is not None:
            contract = locked_contract

    if decision not in {d.value for d in ApprovalDecision}:
        raise ValueError(f"Unknown decision: {decision}")

    # 1. Enforce already decided check
    if approval.decision in {ApprovalDecision.APPROVED.value, ApprovalDecision.REJECTED.value, ApprovalDecision.CHANGES_REQUESTED.value}:
        raise AlreadyDecidedError("Approval step has already been completed.")

    # 2. Enforce sequential step order - verify all previous steps are APPROVED or SKIPPED
    prev_unapproved = db.query(Approval).filter(
        Approval.contract_id == contract.id,
        Approval.superseded_at.is_(None),
        Approval.step_index < approval.step_index,
        Approval.decision != ApprovalDecision.APPROVED.value,
        Approval.decision != ApprovalDecision.SKIPPED.value,
    ).order_by(Approval.step_index.asc()).first()

    if prev_unapproved:
        raise StepNotActiveError(
            f"Step '{prev_unapproved.step_name}' must be approved before '{approval.step_name}'.",
            step_name=approval.step_name,
            prev_step_name=prev_unapproved.step_name,
        )

    # 3. Enforce active step status
    if approval.decision == ApprovalDecision.NOT_STARTED.value:
        raise StepNotActiveError(
            f"Step '{approval.step_name}' is locked and waiting for previous steps.",
            step_name=approval.step_name,
        )

    # 4. Enforce user role authorization (Admin can approve all; reviewers can only approve their exact required_role)
    if not can_decide_step(actor, approval.required_role):
        raise RoleForbiddenError(
            f"Role '{actor.role}' is not authorized to decide '{approval.required_role}' step.",
            required_role=approval.required_role,
            user_role=actor.role,
        )

    # 5. Enforce comments for rejection or change request
    clean_comments = (comments or "").strip()
    if decision in {ApprovalDecision.REJECTED.value, ApprovalDecision.CHANGES_REQUESTED.value} and not clean_comments:
        raise CommentRequiredError(
            f"Reason or comment is required for {decision.replace('_', ' ')}."
        )

    # 6. Separation of duties: one person, one decision per contract.
    actor_id = getattr(actor, "id", None)
    if actor_id is not None:
        previous = (
            db.query(Approval)
            .filter(
                Approval.contract_id == contract.id,
                Approval.id != approval.id,
                Approval.decided_by == actor_id,
            )
            .first()
        )
        if previous is not None:
            raise SeparationOfDutiesError(
                f"{actor.full_name if getattr(actor, 'full_name', None) else 'This user'} "
                f"already decided '{previous.step_name}' on this contract."
            )

    now = datetime.now(timezone.utc)
    approval.decision = decision
    approval.comments = clean_comments if clean_comments else None
    approval.decided_by = actor_id
    approval.decided_at = now
    # Persist this decision before activating the next step. The database
    # trigger validates step order against committed/same-transaction rows, so
    # the earlier step must be written before the next one becomes active.
    db.flush()

    from app.services.status_service import record_status_change

    if decision == ApprovalDecision.REJECTED.value:
        contract.status = ContractStatus.REJECTED.value
        # Mark subsequent steps skipped
        subsequent_steps = db.query(Approval).filter(
            Approval.contract_id == contract.id,
            Approval.superseded_at.is_(None),
            Approval.step_index > approval.step_index
        ).all()
        for s in subsequent_steps:
            s.decision = ApprovalDecision.SKIPPED.value
            s.decided_at = now
            s.comments = f"Skipped due to rejection at step '{approval.step_name}'"

        record_status_change(db, str(contract.id), "pending_approval", ContractStatus.REJECTED.value, str(actor.id), f"Rejected at step '{approval.step_name}': {clean_comments}")
        if contract.owner_id:
            db.add(Notification(
                user_id=contract.owner_id,
                title=f"Contract Rejected: {contract.title}",
                body=f"Contract was rejected at step '{approval.step_name}'. Reason: {clean_comments}",
                level="error",
                link=f"/contracts/{contract.id}",
            ))
        db.flush()
        return contract

    if decision == ApprovalDecision.CHANGES_REQUESTED.value:
        contract.status = "changes_requested"
        record_status_change(db, str(contract.id), "pending_approval", "changes_requested", str(actor.id), f"Changes requested at step '{approval.step_name}': {clean_comments}")
        if contract.owner_id:
            db.add(Notification(
                user_id=contract.owner_id,
                title=f"Changes Requested: {contract.title}",
                body=f"Modifications requested at step '{approval.step_name}': {clean_comments}",
                level="warning",
                link=f"/contracts/{contract.id}",
            ))
        db.flush()
        return contract

    if decision in {ApprovalDecision.SKIPPED.value, ApprovalDecision.APPROVED.value}:
        # Find next locked step
        next_step = db.query(Approval).filter(
            Approval.contract_id == contract.id,
            Approval.superseded_at.is_(None),
            Approval.step_index > approval.step_index
        ).order_by(Approval.step_index.asc()).first()

        if next_step:
            # Activate next step
            next_step.decision = ApprovalDecision.PENDING.value
            next_step.due_at = now + timedelta(hours=next_step.sla_hours)
            notify_users = [next_step.assignee] if next_step.assignee else db.query(User).filter(User.role == next_step.required_role, User.is_active == True).all()
            for u in notify_users:
                db.add(Notification(
                    user_id=u.id,
                    title=f"Approval required: {contract.title}",
                    body=f"Step '{next_step.step_name}' is now active for contract '{contract.title}'.",
                    level="info",
                    link=f"/contracts/{contract.id}",
                ))
            db.flush()
            return contract

    # All steps completed!
    contract.status = ContractStatus.APPROVED.value
    record_status_change(db, str(contract.id), "pending_approval", ContractStatus.APPROVED.value, str(actor.id), "All approval steps completed successfully")
    if contract.owner_id:
        db.add(Notification(
            user_id=contract.owner_id,
            title=f"Contract Approved: {contract.title}",
            body=f"All approval stages have been completed successfully. Contract is now approved.",
            level="success",
            link=f"/contracts/{contract.id}",
        ))
    db.flush()
    return contract


def _find_next_pending(db: Session, contract: Contract, after_step_index: int) -> Optional[Approval]:
    return db.execute(
        select(Approval)
        .where(Approval.contract_id == contract.id,
               Approval.superseded_at.is_(None),
               Approval.step_index > after_step_index,
               Approval.decision == ApprovalDecision.PENDING.value)
        .order_by(Approval.step_index.asc())
        .limit(1)
    ).scalar_one_or_none()


def activate_after_approval(db: Session, contract: Contract):
    if contract.status == ContractStatus.APPROVED.value:
        old_status = contract.status
        contract.status = ContractStatus.ACTIVE.value
        from app.services.status_service import record_status_change
        record_status_change(db, str(contract.id), old_status, ContractStatus.ACTIVE.value, reason="Contract executed & activated")
        db.flush()
