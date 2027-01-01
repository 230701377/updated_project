"""Application-level version binding and risk gate (served approval path).

This module is called by the served endpoints. The same rules are also
enforced in PostgreSQL by migration ``0030_exp_risk_gate``:

* R1: an approval step can be approved only when its ``approval_version_bindings``
  row points at the contract's current (highest) version;
* R2: the last approval step cannot be approved while the contract has an open
  critical risk finding without a valid override;
* R3: an override needs an ``admin`` actor who is not the contract submitter
  and a non-empty reason, and it appends one audit entry in the same
  transaction.

When the binding or override table is absent (old SQLite test schema), the
checks that need that table are skipped here; production PostgreSQL always has
them after migration 0030.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models.models import Approval, Contract, ContractVersion, RiskFinding, User
from app.models.experimental import RiskGateOverride
from app.services.audit.chain import append as audit_append
from app.services.workflow.atomic_finalization import (  # noqa: F401
    BlockingRiskError,
    StaleApprovalVersionError,
)

AUTHORIZED_OVERRIDE_ROLE = "admin"


def _table_exists(db: Session, name: str) -> bool:
    try:
        return inspect(db.get_bind()).has_table(name)
    except Exception:
        return False


def current_version(db: Session, contract_id) -> Optional[ContractVersion]:
    return (
        db.query(ContractVersion)
        .filter(ContractVersion.contract_id == contract_id)
        .order_by(ContractVersion.version_number.desc())
        .first()
    )


def binding_version_id(db: Session, approval_id):
    if not _table_exists(db, "approval_version_bindings"):
        return None
    from app.models.experimental import ApprovalVersionBinding

    row = (
        db.query(ApprovalVersionBinding)
        .filter(ApprovalVersionBinding.approval_id == approval_id)
        .first()
    )
    return str(row.version_id) if row is not None else None


def bind_current_version(db: Session, contract: Contract, approvals) -> int:
    """Bind approval steps to the contract's current version (R1 support).

    Called when a workflow starts or restarts, so a new chain always reviews
    the current version. An existing binding row is moved to the current
    version; a new row is inserted otherwise.
    """
    if not _table_exists(db, "approval_version_bindings"):
        return 0
    version = current_version(db, contract.id)
    if version is None:
        return 0
    from app.models.experimental import ApprovalVersionBinding

    bound = 0
    for ap in approvals:
        row = (
            db.query(ApprovalVersionBinding)
            .filter(ApprovalVersionBinding.approval_id == ap.id)
            .first()
        )
        if row is None:
            db.add(ApprovalVersionBinding(
                approval_id=ap.id,
                contract_id=contract.id,
                version_id=version.id,
                version_number=version.version_number,
                version_sha256=version.sha256_hash,
            ))
        else:
            row.contract_id = contract.id
            row.version_id = version.id
            row.version_number = version.version_number
            row.version_sha256 = version.sha256_hash
        bound += 1
    db.flush()
    return bound


def check_version_binding(db: Session, approval: Approval) -> None:
    """R1: the step must be bound to the contract's current version."""
    if not _table_exists(db, "approval_version_bindings"):
        return
    current = current_version(db, approval.contract_id)
    bound = binding_version_id(db, approval.id)
    if current is None:
        raise StaleApprovalVersionError("Contract has no current version.")
    if bound is None:
        raise StaleApprovalVersionError("Approval step has no bound contract version.")
    if bound != str(current.id):
        raise StaleApprovalVersionError(
            f"Approval {approval.id} is bound to a stale contract version."
        )


def open_critical_findings(db: Session, contract_id) -> list[RiskFinding]:
    return (
        db.query(RiskFinding)
        .filter(
            RiskFinding.contract_id == contract_id,
            RiskFinding.severity == "critical",
            RiskFinding.review_status == "open",
        )
        .all()
    )


def is_last_step(db: Session, approval: Approval) -> bool:
    later = (
        db.query(Approval)
        .filter(
            Approval.contract_id == approval.contract_id,
            Approval.superseded_at.is_(None),
            Approval.step_index > approval.step_index,
            Approval.id != approval.id,
        )
        .first()
    )
    return later is None


def valid_override_exists(db: Session, contract: Contract, finding: RiskFinding) -> bool:
    if not _table_exists(db, "risk_gate_overrides"):
        return False
    submitter = contract.owner_id or contract.uploaded_by_user_id
    row = (
        db.query(RiskGateOverride)
        .join(User, User.id == RiskGateOverride.actor_id)
        .filter(
            RiskGateOverride.finding_id == finding.id,
            RiskGateOverride.contract_id == contract.id,
            User.role == AUTHORIZED_OVERRIDE_ROLE,
        )
        .first()
    )
    if row is None:
        return False
    if submitter is not None and str(row.actor_id) == str(submitter):
        return False
    return bool(row.reason and row.reason.strip())


def check_risk_gate(db: Session, approval: Approval, contract: Contract,
                    decision: str) -> None:
    """R2: block last-step approval with an open critical finding."""
    if decision != "approved":
        return
    if not is_last_step(db, approval):
        return
    findings = open_critical_findings(db, contract.id)
    missing = [f for f in findings if not valid_override_exists(db, contract, f)]
    if missing:
        raise BlockingRiskError(
            f"{len(missing)} open critical finding(s) need a valid override."
        )


def check_r10_preconditions(db: Session, approval: Approval, decision: str) -> None:
    contract = db.query(Contract).filter(Contract.id == approval.contract_id).first()
    # R1 only restricts marking a step approved; reject/change decisions do
    # not need the binding to be current.
    if decision == "approved":
        check_version_binding(db, approval)
    if contract is not None:
        check_risk_gate(db, approval, contract, decision)


def create_override(db: Session, actor: User, finding_id, reason: Optional[str]):
    """R3 application path: validate, insert override, append one audit entry.

    The audit entry is flushed before the override insert so the database
    audit trigger sees it and does not append a duplicate when both layers
    are enabled.
    """
    finding = db.query(RiskFinding).filter(RiskFinding.id == finding_id).first()
    if finding is None:
        raise ValueError("Finding does not exist.")
    contract = db.query(Contract).filter(Contract.id == finding.contract_id).first()
    if contract is None:
        raise ValueError("Contract does not exist.")
    if actor is None or actor.role != AUTHORIZED_OVERRIDE_ROLE:
        raise PermissionError("Risk override needs an authorized admin role.")
    submitter = contract.owner_id or contract.uploaded_by_user_id
    if submitter is not None and str(actor.id) == str(submitter):
        raise PermissionError("The contract submitter cannot override a finding.")
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValueError("Risk override needs a non-empty reason.")

    override_id = str(uuid.uuid4())
    payload = {
        "actor_id": str(actor.id),
        "contract_id": str(contract.id),
        "finding_id": str(finding.id),
        "override_id": override_id,
        "reason": reason,
    }
    audit_append(
        db, actor=actor, action="risk_override.created",
        resource_type="risk_finding", resource_id=str(finding.id),
        payload=payload, commit=False,
    )
    db.flush()
    row = RiskGateOverride(
        id=override_id,
        finding_id=finding.id,
        contract_id=contract.id,
        actor_id=actor.id,
        reason=reason,
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    return row
