"""Atomic approval finalization with optional contract-version binding.

This module is the experimental "improved" implementation used by the r8
evaluation. It is deliberately separate from the served decision path so the
existing application behaviour stays intact.

What it adds relative to the legacy path:

* one transaction for the final approval, contract status update, status
  history, audit entry and tracking events, with an explicit rollback on any
  error;
* an optional binding check: an approval is tied to the contract version it
  was created on, and a decision is refused if a newer version exists;
* an optional blocking-risk check: the final approval is refused while the
  current version has open Critical/High findings;
* deterministic failure hooks for injected-failure tests.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy.orm import Session

from app.models.models import (
    Approval, Contract, ContractVersion, RiskFinding, User,
)
from app.models.experimental import ApprovalVersionBinding
from app.services.workflow.engine import decide  # re-exported for callers
from app.services.audit.chain import append as audit_append
from app.services.tracking import record_event


class StaleApprovalVersionError(Exception):
    """The approval chain is bound to a version that is no longer current."""


class BlockingRiskError(Exception):
    """The current contract version has open blocking risk findings."""


def latest_version(db: Session, contract: Contract) -> Optional[ContractVersion]:
    return (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == contract.id)
        .order_by(ContractVersion.version_number.desc())
        .first()
    )


def bind_approvals_to_current_version(db: Session, contract: Contract,
                                      approvals: list[Approval]) -> Optional[ApprovalVersionBinding]:
    version = latest_version(db, contract)
    if version is None:
        return None
    from app.models.experimental import ApprovalVersionBinding as Binding
    first = None
    for ap in approvals:
        existing = db.query(Binding).filter(Binding.approval_id == ap.id).first()
        if existing is not None:
            existing.version_id = version.id
            existing.version_number = version.version_number
            existing.version_sha256 = version.sha256_hash
            existing.contract_id = contract.id
            if first is None:
                first = existing
            continue
        row = Binding(
            approval_id=ap.id,
            contract_id=contract.id,
            version_id=version.id,
            version_number=version.version_number,
            version_sha256=version.sha256_hash,
        )
        db.add(row)
        if first is None:
            first = row
    db.flush()
    return first


def binding_for(db: Session, approval_id) -> Optional[ApprovalVersionBinding]:
    return (
        db.query(ApprovalVersionBinding)
        .filter(ApprovalVersionBinding.approval_id == approval_id)
        .first()
    )


def open_blocking_findings(db: Session, contract_id, version_id) -> list[RiskFinding]:
    """Open Critical/High findings scoped to one contract version."""
    return (
        db.query(RiskFinding)
        .filter(
            RiskFinding.contract_id == contract_id,
            RiskFinding.version_id == version_id,
            RiskFinding.review_status == "open",
            RiskFinding.severity.in_(["critical", "high"]),
        )
        .all()
    )


def check_binding(db: Session, approval: Approval, contract: Contract) -> None:
    binding = binding_for(db, approval.id)
    if binding is None:
        return
    current = latest_version(db, contract)
    if current is None:
        raise StaleApprovalVersionError("Contract has no version for the bound approval.")
    if str(binding.version_id) != str(current.id):
        raise StaleApprovalVersionError(
            f"Approval {approval.id} is bound to version {binding.version_number} "
            f"but the current version is {current.version_number}."
        )


def _record_tracking(db: Session, ap: Approval, contract: Contract,
                     actor: User, decision: str, comments) -> None:
    """Same tracking events as the API path; imported lazily to avoid cycles."""
    try:
        from app.api.v1.approvals import _record_approval_tracking

        _record_approval_tracking(db, ap, contract, actor, decision, comments)
    except Exception:
        # Tracking is auxiliary; the decision transaction must not fail because
        # of a presenter/notification helper in this experimental path.
        role_stage = ap.required_role
        record_event(
            db, contract, "approval_decision_recorded", stage=None,
            description=f"{decision} at step '{ap.step_name}'.",
            actor=actor, comments=comments,
        )


def decide_atomic(
    db: Session,
    approval: Approval,
    actor: User,
    decision: str,
    comments: Optional[str],
    *,
    check_version_binding: bool = False,
    block_on_current_risks: bool = False,
    record_tracking: bool = True,
    failure_hook: Optional[Callable[[str], None]] = None,
) -> Contract:
    """Apply one decision and commit all side effects in one transaction.

    ``failure_hook(stage)`` is called at ``after_decide``, ``after_audit``,
    ``after_tracking`` and ``before_commit`` so failure injection is
    deterministic. Any exception rolls the whole transaction back.
    """
    approval_id = approval.id
    contract_id = approval.contract_id
    try:
        # Pre-checks that must not leave a partial decision in the session.
        if check_version_binding:
            fresh_ap = db.query(Approval).filter(Approval.id == approval_id).first()
            contract = db.query(Contract).filter(Contract.id == contract_id).first()
            check_binding(db, fresh_ap or approval, contract)

        contract = decide(db, approval, actor, decision, comments)
        if failure_hook:
            failure_hook("after_decide")

        if block_on_current_risks and decision == "approved":
            binding = binding_for(db, approval_id)
            version_id = binding.version_id if binding is not None else (
                latest_version(db, contract).id if latest_version(db, contract) else None
            )
            if version_id is not None:
                blocking = open_blocking_findings(db, contract.id, version_id)
                if blocking:
                    raise BlockingRiskError(
                        f"{len(blocking)} open Critical/High finding(s) on the current version."
                    )

        audit_append(
            db, actor=actor, action=f"approval.{decision}", resource_type="approval",
            resource_id=str(approval_id),
            payload={"decision": decision, "comments": comments,
                     "contract_id": str(contract_id)},
            commit=False,
        )
        if failure_hook:
            failure_hook("after_audit")

        if record_tracking:
            fresh_ap = db.query(Approval).filter(Approval.id == approval_id).first()
            _record_tracking(db, fresh_ap or approval, contract, actor, decision, comments)
        if failure_hook:
            failure_hook("after_tracking")

        if failure_hook:
            failure_hook("before_commit")
        db.commit()
        return contract
    except Exception:
        db.rollback()
        raise


def decide_legacy(
    db: Session,
    approval: Approval,
    actor: User,
    decision: str,
    comments: Optional[str],
    *,
    record_tracking: bool = True,
    failure_hook: Optional[Callable[[str], None]] = None,
) -> Contract:
    """Reproduce the pre-fix path: audit_append commits before tracking.

    Kept only for the controlled comparison. The served endpoint now uses one
    transaction (see approvals.py).
    """
    approval_id = approval.id
    contract_id = approval.contract_id
    contract = decide(db, approval, actor, decision, comments)
    if failure_hook:
        failure_hook("after_decide")
    audit_append(
        db, actor=actor, action=f"approval.{decision}", resource_type="approval",
        resource_id=str(approval_id),
        payload={"decision": decision, "comments": comments,
                 "contract_id": str(contract_id)},
        commit=True,
    )
    if failure_hook:
        failure_hook("after_audit")
    if record_tracking:
        fresh_ap = db.query(Approval).filter(Approval.id == approval_id).first()
        _record_tracking(db, fresh_ap or approval, contract, actor, decision, comments)
    if failure_hook:
        failure_hook("after_tracking")
    db.commit()
    return contract
