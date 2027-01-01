from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy import select, func

from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.models import (
    User, Contract, Approval, ApprovalDecision, ContractStatus, ApprovalWorkflow,
    ApprovalDelegation, Notification,
)
from app.schemas.schemas import (
    ApprovalOut, ApprovalDecisionRequest, WorkflowCreate, WorkflowOut,
    WorkflowUpdate, DelegationCreate,
)
from app.services.workflow.engine import (
    decide, start_workflow, select_workflow_for, _matches_condition,
    RoleForbiddenError, StepNotActiveError, AlreadyDecidedError, CommentRequiredError,
    SeparationOfDutiesError, DEFAULT_WORKFLOW, HIGH_VALUE_WORKFLOW, LOW_RISK_WORKFLOW
)
from app.services.audit.chain import append as audit_append
from app.services.tracking import record_event, notify as tracking_notify
from app.core.rbac import visible_approvals_query, can_decide_step
from app.services.workflow.risk_gate import (
    check_r10_preconditions, StaleApprovalVersionError, BlockingRiskError,
)

router = APIRouter(prefix="/approvals", tags=["approvals"])

APPROVAL_ROLES = frozenset({"legal", "manager", "finance", "compliance_security"})
ALLOWED_RULE_KEYS = frozenset({"min_value", "max_value", "risk_levels", "contract_types"})
RISK_LEVELS = frozenset({"low", "medium", "high", "critical", "not_assessed"})


def _utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _validate_rule(rule, label: str, errors: List[str]) -> dict:
    if not isinstance(rule, dict):
        errors.append(f"{label} must be an object")
        return {}
    cleaned: dict = {}
    for key, value in rule.items():
        if key not in ALLOWED_RULE_KEYS:
            errors.append(f"{label}: unknown key '{key}'")
            continue
        if key in ("min_value", "max_value"):
            try:
                number = float(value)
            except (TypeError, ValueError):
                errors.append(f"{label}.{key} must be a number")
                continue
            if number < 0:
                errors.append(f"{label}.{key} must be zero or more")
            cleaned[key] = number
        elif key == "risk_levels":
            if not isinstance(value, list) or not value:
                errors.append(f"{label}.risk_levels must be a non-empty list")
                continue
            bad = [str(v) for v in value if str(v) not in RISK_LEVELS]
            if bad:
                errors.append(f"{label}.risk_levels has unknown values: {', '.join(bad)}")
            cleaned[key] = [str(v) for v in value]
        elif key == "contract_types":
            if not isinstance(value, list) or not value:
                errors.append(f"{label}.contract_types must be a non-empty list")
                continue
            cleaned[key] = [str(v).strip() for v in value if str(v).strip()]
    if ("min_value" in cleaned and "max_value" in cleaned
            and cleaned["min_value"] > cleaned["max_value"]):
        errors.append(f"{label}: min_value must not be greater than max_value")
    return cleaned


def _validate_definition(definition) -> dict:
    """Validate a workflow definition and return the cleaned form.

    Invariants kept by the engine and database triggers: sequential steps only,
    known approval roles, no duplicate role, at least one step, bounded SLA.
    Conditions and match rules are optional and only narrow applicability.
    """
    errors: List[str] = []
    if not isinstance(definition, dict):
        raise HTTPException(status_code=400, detail="Workflow definition must be an object")
    if definition.get("parallel"):
        errors.append("Parallel steps are not supported; approval steps must be sequential")
    cleaned: dict = {"parallel": False}
    if definition.get("match") is not None:
        match = _validate_rule(definition.get("match"), "match", errors)
        if not match:
            errors.append("match must contain at least one condition")
        else:
            cleaned["match"] = match
    steps = definition.get("steps")
    if not isinstance(steps, list) or not steps:
        errors.append("steps must be a non-empty list")
        steps = []
    if len(steps) > 10:
        errors.append("steps cannot have more than 10 entries")
    cleaned_steps: List[dict] = []
    seen_roles = set()
    for index, step in enumerate(steps):
        label = f"steps[{index}]"
        if not isinstance(step, dict):
            errors.append(f"{label} must be an object")
            continue
        name = str(step.get("name") or "").strip()
        if len(name) < 2 or len(name) > 120:
            errors.append(f"{label}.name must be 2 to 120 characters")
        role = str(step.get("role") or "").strip()
        if role not in APPROVAL_ROLES:
            errors.append(
                f"{label}.role must be one of {', '.join(sorted(APPROVAL_ROLES))}"
            )
        elif role in seen_roles:
            errors.append(f"{label}.role '{role}' appears more than once")
        seen_roles.add(role)
        try:
            sla = int(step.get("sla_hours", 48))
        except (TypeError, ValueError):
            sla = 0
        if sla < 1 or sla > 720:
            errors.append(f"{label}.sla_hours must be between 1 and 720")
        item = {"name": name, "role": role, "sla_hours": sla}
        if step.get("condition") is not None:
            condition = _validate_rule(step.get("condition"), f"{label}.condition", errors)
            if not condition:
                errors.append(f"{label}.condition must contain at least one condition")
            else:
                item["condition"] = condition
        cleaned_steps.append(item)
    if errors:
        raise HTTPException(status_code=400, detail={
            "error": "INVALID_WORKFLOW",
            "message": "; ".join(errors[:12]),
        })
    cleaned["steps"] = cleaned_steps
    return cleaned


_ROLE_STAGE = {
    "legal": "legal",
    "manager": "manager",
    "finance": "finance",
    "compliance_security": "compliance",
}

_ROLE_LABEL = {
    "legal": "Legal",
    "manager": "Manager",
    "finance": "Finance",
    "compliance_security": "Compliance",
}


def _record_approval_tracking(db: Session, ap: Approval, contract: Contract,
                              actor: User, decision: str, comments) -> None:
    """Append tracking events for a decision that has already been applied."""
    stage_prefix = _ROLE_STAGE.get(ap.required_role, ap.required_role)
    role_label = _ROLE_LABEL.get(ap.required_role, ap.required_role)
    if decision == "approved":
        record_event(
            db, contract, f"{stage_prefix}_approved", stage=f"{stage_prefix}_approved",
            description=f"{role_label} approved step '{ap.step_name}'.",
            actor=actor, comments=comments,
            notify_assignee=contract.owner_id != actor.id,
            notification_title=f"{role_label} approved: {contract.title}",
            notification_level="success",
        )
        next_pending = (
            db.query(Approval)
            .filter(
                Approval.contract_id == contract.id,
                Approval.superseded_at.is_(None),
                Approval.step_index > ap.step_index,
                Approval.decision == "pending",
            )
            .order_by(Approval.step_index.asc())
            .first()
        )
        if next_pending is not None:
            next_prefix = _ROLE_STAGE.get(next_pending.required_role, next_pending.required_role)
            next_label = _ROLE_LABEL.get(next_pending.required_role, next_pending.required_role)
            record_event(
                db, contract, f"{next_prefix}_review_pending",
                stage=f"{next_prefix}_review_pending",
                description=f"Waiting for {next_label} review.",
                actor=actor,
                notify_assignee=contract.owner_id != actor.id,
                notification_title=f"Sent to {next_label} review: {contract.title}",
            )
        elif contract.status == "approved":
            record_event(
                db, contract, "final_approval", stage="final_approval",
                description="All approval stages completed.",
                actor=actor,
                notify_assignee=contract.owner_id != actor.id,
                notification_title=f"Contract fully approved: {contract.title}",
                notification_level="success",
            )
    elif decision == "rejected":
        record_event(
            db, contract, "approval_rejected", stage="rejected",
            description=f"Rejected by {role_label} at step '{ap.step_name}'.",
            actor=actor, comments=comments,
            notify_assignee=contract.owner_id != actor.id,
            notification_title=f"Contract rejected: {contract.title}",
            notification_level="error",
        )
    elif decision == "changes_requested":
        record_event(
            db, contract, "changes_requested", stage="changes_requested",
            description=f"{role_label} requested changes at step '{ap.step_name}'.",
            actor=actor, comments=comments,
            notify_assignee=contract.owner_id != actor.id,
            notification_title=f"Changes requested: {contract.title}",
            notification_level="warning",
        )


def _enrich_approval(ap: Approval) -> dict:
    d = {
        "id": str(ap.id),
        "contract_id": str(ap.contract_id),
        "workflow_id": str(ap.workflow_id),
        "step_index": ap.step_index,
        "step_name": ap.step_name,
        "required_role": ap.required_role,
        "assignee_id": str(ap.assignee_id) if ap.assignee_id else None,
        "decision": ap.decision,
        "comments": ap.comments,
        "sla_hours": ap.sla_hours,
        "due_at": ap.due_at,
        "decided_at": ap.decided_at,
        "created_at": ap.created_at,
    }
    if ap.contract:
        c = ap.contract
        severity_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        open_risks = [r for r in (getattr(c, "risks", None) or [])
                      if getattr(r, "review_status", "open") == "open"]
        open_risks.sort(key=lambda r: severity_rank.get(getattr(r, "severity", "low"), 9))
        d["risk_findings"] = [
            {
                "id": str(getattr(r, "id", "")),
                "severity": getattr(r, "severity", None),
                "title": getattr(r, "title", None),
                "page_number": getattr(r, "source_page", None),
                "clause_id": str(r.clause_id) if getattr(r, "clause_id", None) else None,
            }
            for r in open_risks[:5]
        ]
        d["blocking_risk_count"] = sum(
            1 for r in open_risks if getattr(r, "severity", None) in ("critical", "high")
        )
        d.update({
            "contract_title": c.title,
            "contract_number": c.contract_number,
            "counterparty": c.counterparty,
            "contract_type": c.contract_type,
            "value_amount": c.value_amount,
            "value_currency": c.value_currency,
            "risk_level": c.risk_level,
            "risk_score": c.risk_score,
        })
    return d


@router.get("/role-counts")
def role_counts(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    """Database-driven counts of active (pending) approval steps per role."""
    counts = {
        "all": 0,
        "legal": 0,
        "manager": 0,
        "finance": 0,
        "compliance_security": 0,
    }
    rows = (
        db.query(Approval.required_role, func.count(Approval.id))
        .filter(Approval.decision == ApprovalDecision.PENDING.value,
                Approval.superseded_at.is_(None))
        .group_by(Approval.required_role)
        .all()
    )
    for role, count in rows:
        if role in counts:
            counts[role] = count
    counts["all"] = sum(v for k, v in counts.items() if k != "all")
    return counts


@router.get("/inbox", response_model=List[ApprovalOut])
def inbox(
    role: str = None,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    """Pending approvals assigned to or actionable by the current user."""
    q = db.query(Approval).filter(Approval.decision == ApprovalDecision.PENDING.value,
                                   Approval.superseded_at.is_(None))
    q = visible_approvals_query(q, actor)
    if actor.role == "admin" and role and role != "all":
        q = q.filter(Approval.required_role == role)

    approvals = q.order_by(Approval.due_at.asc()).all()
    return [_enrich_approval(a) for a in approvals]


@router.get("/contract/{contract_id}", response_model=List[ApprovalOut])
def contract_approvals(contract_id: str, db: Session = Depends(get_db),
                        actor: User = Depends(get_current_user)):
    approvals = db.query(Approval).filter(
        Approval.contract_id == contract_id,
        Approval.superseded_at.is_(None),
    ).order_by(Approval.step_index.asc()).all()
    if approvals:
        return [_enrich_approval(a) for a in approvals]

    # If no approval rows in DB yet, return expected workflow definition steps
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        return []

    wf = select_workflow_for(db, c)
    steps = wf.definition.get("steps", []) if (wf and wf.definition) else DEFAULT_WORKFLOW["definition"]["steps"]
    planned = [s for s in steps if _matches_condition(s, c)]
    if planned:
        steps = planned
    results = []
    step_counter = 0
    for s in steps:
        results.append({
            "id": f"step-{c.id}-{step_counter}",
            "contract_id": str(c.id),
            "workflow_id": str(wf.id) if wf else "default-wf",
            "step_index": step_counter,
            "step_name": s.get("name", "Review Step"),
            "required_role": s.get("role", "legal"),
            "assignee_id": None,
            "decision": "not_started",
            "comments": None,
            "sla_hours": int(s.get("sla_hours", 48)),
            "due_at": None,
            "decided_at": None,
            "created_at": None,
            "contract_title": c.title,
            "contract_number": c.contract_number,
            "counterparty": c.counterparty,
            "contract_type": c.contract_type,
            "value_amount": c.value_amount,
            "value_currency": c.value_currency,
            "risk_level": c.risk_level,
            "risk_score": c.risk_score,
        })
        step_counter += 1
    return results


@router.post("/{approval_id}/decide", response_model=ApprovalOut)
@router.post("/{approval_id}/approve")
@router.post("/{approval_id}/reject")
@router.post("/{approval_id}/request-changes")
def decide_approval(
    approval_id: str,
    request: Request,
    payload: ApprovalDecisionRequest = None,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    ap = db.query(Approval).filter(
        Approval.id == approval_id,
        Approval.superseded_at.is_(None),
    ).first()
    if not ap:
        raise HTTPException(status_code=404, detail="Approval not found")

    path = request.url.path
    if path.endswith("/approve"):
        decision_val = ApprovalDecision.APPROVED.value
    elif path.endswith("/reject"):
        decision_val = ApprovalDecision.REJECTED.value
    elif path.endswith("/request-changes"):
        decision_val = ApprovalDecision.CHANGES_REQUESTED.value
    elif payload and payload.decision:
        decision_val = payload.decision
    else:
        decision_val = ApprovalDecision.APPROVED.value

    comments_val = payload.comments if payload else None

    # Version binding (R1) and risk gate (R2). Run only when this actor could
    # decide the step, so role and step-order errors keep their own status
    # codes. The same rules are also enforced by the PostgreSQL trigger
    # (migration 0030).
    if (
        decision_val == ApprovalDecision.APPROVED.value
        and ap.decision == ApprovalDecision.PENDING.value
        and can_decide_step(actor, ap.required_role)
    ):
        try:
            check_r10_preconditions(db, ap, decision_val)
        except StaleApprovalVersionError as sve:
            raise HTTPException(status_code=409, detail={
                "success": False,
                "error": "STALE_VERSION",
                "message": str(sve),
            })
        except BlockingRiskError as bre:
            raise HTTPException(status_code=409, detail={
                "success": False,
                "error": "BLOCKING_RISK",
                "message": str(bre),
            })

    try:
        contract = decide(db, ap, actor, decision_val, comments_val)
    except RoleForbiddenError as rfe:
        raise HTTPException(status_code=403, detail={
            "success": False,
            "error": "FORBIDDEN",
            "message": str(rfe),
        })
    except StepNotActiveError as sne:
        raise HTTPException(status_code=409, detail={
            "success": False,
            "error": "STEP_NOT_ACTIVE",
            "message": str(sne),
        })
    except AlreadyDecidedError as ade:
        raise HTTPException(status_code=400, detail={
            "success": False,
            "error": "ALREADY_DECIDED",
            "message": str(ade),
        })
    except CommentRequiredError as cre:
        raise HTTPException(status_code=400, detail={
            "success": False,
            "error": "COMMENT_REQUIRED",
            "message": str(cre),
        })
    except SeparationOfDutiesError as sode:
        raise HTTPException(status_code=409, detail={
            "success": False,
            "error": "SEPARATION_OF_DUTIES",
            "message": str(sode),
        })
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    audit_payload = {"decision": decision_val, "comments": comments_val,
                     "contract_id": str(ap.contract_id)}
    # The database trigger lets an admin decide a step outside their own role.
    # Record that override (with the stated reason) in the audit entry, so the
    # exception is attributable instead of invisible.
    if getattr(actor, "role", None) == "admin" and ap.required_role != "admin":
        audit_payload.update({
            "override": True,
            "override_reason": comments_val,
            "required_role": ap.required_role,
            "admin_email": getattr(actor, "email", None),
        })
    # One transaction for the decision row, the contract status / history and
    # the audit entry (and tracking events). audit_append(commit=False) joins
    # the current transaction; any error rolls all of it back.
    try:
        audit_append(db, actor=actor, action=f"approval.{decision_val}", resource_type="approval",
                     resource_id=str(ap.id), payload=audit_payload, commit=False)
        _record_approval_tracking(db, ap, contract, actor, decision_val, comments_val)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(ap)

    try:
        from sqlalchemy.orm import selectinload
        from app.api.v1.contracts import _enrich_contract_out
        from app.api.v1.websockets import dispatch_global_event
        c = db.query(Contract).options(selectinload(Contract.approvals)).filter(Contract.id == ap.contract_id).first()
        if c:
            enriched = _enrich_contract_out(c)
            contract_dict = enriched.model_dump(mode="json")
            dispatch_global_event({
                "event": "approval_updated",
                "table": "approvals",
                "type": "UPDATE",
                "contract_id": str(c.id),
                "approval_id": str(ap.id),
                "step_name": ap.step_name,
                "decision": decision_val,
                "contract": contract_dict,
            })
            dispatch_global_event({
                "event": "contract_updated",
                "table": "contracts",
                "type": "UPDATE",
                "data": contract_dict,
                "contract_id": str(c.id),
            })
    except Exception:
        pass

    return _enrich_approval(ap)


@router.get("/workflows", response_model=List[WorkflowOut])
def list_workflows(db: Session = Depends(get_db),
                    actor: User = Depends(get_current_user)):
    return db.query(ApprovalWorkflow).order_by(ApprovalWorkflow.name.asc()).all()


@router.post("/workflows", response_model=WorkflowOut)
def create_workflow(payload: WorkflowCreate, db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    if actor.role not in {"admin", "legal"}:
        raise HTTPException(status_code=403, detail="Admin or legal only")
    name = (payload.name or "").strip()
    if len(name) < 2 or len(name) > 150:
        raise HTTPException(status_code=400, detail="Workflow name must be 2 to 150 characters")
    if db.query(ApprovalWorkflow).filter(ApprovalWorkflow.name.ilike(name)).first():
        raise HTTPException(status_code=409, detail="A workflow with this name already exists")
    definition = _validate_definition(payload.definition)
    if payload.is_default:
        db.query(ApprovalWorkflow).filter(ApprovalWorkflow.is_default == True).update(
            {ApprovalWorkflow.is_default: False}, synchronize_session=False)
    wf = ApprovalWorkflow(name=name, description=payload.description,
                          definition=definition, is_default=payload.is_default or False)
    db.add(wf)
    db.flush()
    audit_append(db, actor=actor, action="workflow.create", resource_type="workflow",
                 resource_id=str(wf.id), payload={"name": wf.name})
    db.commit()
    db.refresh(wf)
    return wf


@router.patch("/workflows/{workflow_id}", response_model=WorkflowOut)
def update_workflow(workflow_id: str, payload: WorkflowUpdate,
                    db: Session = Depends(get_db),
                    actor: User = Depends(get_current_user)):
    if actor.role not in {"admin", "legal"}:
        raise HTTPException(status_code=403, detail="Admin or legal only")
    wf = db.query(ApprovalWorkflow).filter(ApprovalWorkflow.id == workflow_id).first()
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    changed = []
    if payload.name is not None:
        name = payload.name.strip()
        if len(name) < 2 or len(name) > 150:
            raise HTTPException(status_code=400, detail="Workflow name must be 2 to 150 characters")
        dup = (db.query(ApprovalWorkflow)
               .filter(ApprovalWorkflow.name.ilike(name), ApprovalWorkflow.id != wf.id)
               .first())
        if dup:
            raise HTTPException(status_code=409, detail="A workflow with this name already exists")
        wf.name = name
        changed.append("name")
    if payload.description is not None:
        wf.description = payload.description
        changed.append("description")
    if payload.definition is not None:
        wf.definition = _validate_definition(payload.definition)
        changed.append("definition")
    if payload.is_default is not None:
        if payload.is_default:
            db.query(ApprovalWorkflow).filter(
                ApprovalWorkflow.id != wf.id
            ).update({ApprovalWorkflow.is_default: False}, synchronize_session=False)
        wf.is_default = payload.is_default
        changed.append("is_default")
    if payload.is_active is not None:
        wf.is_active = payload.is_active
        changed.append("is_active")
    db.flush()
    audit_append(db, actor=actor, action="workflow.update", resource_type="workflow",
                 resource_id=str(wf.id), payload={"name": wf.name, "fields": changed})
    db.commit()
    db.refresh(wf)
    return wf


# ---------------------------------------------------------------------------
# Reviewer delegation (out-of-office substitute)
# ---------------------------------------------------------------------------

def _delegation_dict(row: ApprovalDelegation, delegator: Optional[User] = None,
                     delegatee: Optional[User] = None) -> dict:
    return {
        "id": str(row.id),
        "delegator_id": str(row.delegator_id),
        "delegator_name": (delegator.full_name or delegator.email) if delegator else None,
        "delegatee_id": str(row.delegatee_id),
        "delegatee_name": (delegatee.full_name or delegatee.email) if delegatee else None,
        "reason": row.reason,
        "starts_at": row.starts_at.isoformat() if row.starts_at else None,
        "ends_at": row.ends_at.isoformat() if row.ends_at else None,
        "is_active": bool(row.is_active),
        "reassigned_count": len(row.reassigned_approval_ids or []),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _restore_delegated_approvals(db: Session, row: ApprovalDelegation) -> int:
    """Give approvals still open back to the delegator."""
    ids = list(row.reassigned_approval_ids or [])
    if not ids:
        return 0
    restored = 0
    for ap in db.query(Approval).filter(Approval.id.in_(ids)).all():
        if (ap.superseded_at is None
                and ap.decision in (ApprovalDecision.PENDING.value,
                                    ApprovalDecision.NOT_STARTED.value)
                and str(ap.assignee_id) == str(row.delegatee_id)):
            ap.assignee_id = row.delegator_id
            restored += 1
    row.reassigned_approval_ids = []
    return restored


@router.get("/delegation-candidates")
def delegation_candidates(role: Optional[str] = None,
                          db: Session = Depends(get_db),
                          actor: User = Depends(get_current_user)):
    """Active colleagues with the same approval role who can take over."""
    from app.services import company_scope

    target_role = actor.role
    if actor.role == "admin":
        target_role = role or ""
    if actor.role not in APPROVAL_ROLES and actor.role != "admin":
        return []
    q = db.query(User).filter(User.is_active == True, User.id != actor.id)
    if target_role:
        q = q.filter(User.role == target_role)
    elif actor.role == "admin":
        q = q.filter(User.role.in_(list(APPROVAL_ROLES)))
    company_id = str(company_scope.company_id_for(db, actor))
    users = [u for u in q.order_by(User.full_name.asc()).all()
             if str(u.company_id or company_scope.DEFAULT_COMPANY_ID) == company_id]
    return [
        {"id": str(u.id), "full_name": u.full_name, "email": u.email, "role": u.role}
        for u in users
    ]


@router.get("/delegations")
def list_delegations(db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    q = db.query(ApprovalDelegation)
    if actor.role != "admin":
        q = q.filter((ApprovalDelegation.delegator_id == actor.id)
                     | (ApprovalDelegation.delegatee_id == actor.id))
    rows = q.order_by(ApprovalDelegation.created_at.desc()).limit(50).all()
    out = []
    for row in rows:
        out.append(_delegation_dict(row, row.delegator, row.delegatee))
    return out


@router.post("/delegations", status_code=201)
def create_delegation(payload: DelegationCreate, db: Session = Depends(get_db),
                      actor: User = Depends(get_current_user)):
    from app.services import company_scope

    delegator = actor
    if payload.delegator_id and str(payload.delegator_id) != str(actor.id):
        if actor.role != "admin":
            raise HTTPException(status_code=403, detail="Only an admin may delegate for another user")
        delegator = db.query(User).filter(User.id == payload.delegator_id).first()
        if not delegator:
            raise HTTPException(status_code=404, detail="Delegator not found")
    if delegator.role not in APPROVAL_ROLES:
        raise HTTPException(status_code=400, detail="Only approval reviewers can delegate their steps")
    delegatee = db.query(User).filter(User.id == payload.delegatee_id).first()
    if not delegatee:
        raise HTTPException(status_code=404, detail="Delegate not found")
    if not delegatee.is_active:
        raise HTTPException(status_code=400, detail="Delegate account is not active")
    if str(delegatee.id) == str(delegator.id):
        raise HTTPException(status_code=400, detail="A reviewer cannot delegate to themselves")
    if delegatee.role != delegator.role:
        raise HTTPException(
            status_code=400,
            detail=("The delegate must have the same approval role ("
                    f"{delegator.role}) so decider-role and separation-of-duty "
                    "rules stay in force"),
        )
    if (str(company_scope.company_id_for(db, delegatee))
            != str(company_scope.company_id_for(db, delegator))):
        raise HTTPException(status_code=400, detail="The delegate must be in the same company")
    now = datetime.now(timezone.utc)
    starts = _utc(payload.starts_at) or now
    if starts > now + timedelta(minutes=1):
        raise HTTPException(status_code=400, detail="Delegation must start now or in the past")
    ends = _utc(payload.ends_at)
    if ends is not None and ends <= max(now, starts):
        raise HTTPException(status_code=400, detail="Delegation end must be after the start")
    active_existing = (
        db.query(ApprovalDelegation)
        .filter(ApprovalDelegation.delegator_id == delegator.id,
                ApprovalDelegation.is_active == True)
        .all()
    )
    for row in active_existing:
        if _utc(row.ends_at) is None or _utc(row.ends_at) > now:
            raise HTTPException(
                status_code=409,
                detail="An active delegation already exists for this reviewer. Cancel it first.",
            )
    row = ApprovalDelegation(
        delegator_id=delegator.id, delegatee_id=delegatee.id,
        reason=(payload.reason or "").strip() or None,
        starts_at=starts, ends_at=ends, is_active=True, created_by=actor.id,
        reassigned_approval_ids=[],
    )
    db.add(row)
    db.flush()
    pending = (
        db.query(Approval)
        .filter(
            Approval.superseded_at.is_(None),
            Approval.assignee_id == delegator.id,
            Approval.decision.in_((ApprovalDecision.PENDING.value,
                                   ApprovalDecision.NOT_STARTED.value)),
        )
        .all()
    )
    ids = []
    for ap in pending:
        ap.assignee_id = delegatee.id
        ids.append(str(ap.id))
    row.reassigned_approval_ids = ids
    if pending:
        db.add(Notification(
            user_id=delegatee.id,
            title=f"Approval delegation from {delegator.full_name or delegator.email}",
            body=(f"You are now the substitute for {len(pending)} open approval "
                  f"step(s). Reason: {row.reason or 'not stated'}."),
            level="info",
            link="/approvals",
        ))
    audit_append(db, actor=actor, action="delegation.create",
                 resource_type="approval_delegation", resource_id=str(row.id),
                 payload={"delegator_id": str(delegator.id),
                          "delegatee_id": str(delegatee.id),
                          "reassigned": len(ids), "ends_at": row.ends_at.isoformat() if ends else None})
    db.commit()
    db.refresh(row)
    return {**_delegation_dict(row, row.delegator, row.delegatee), "reassigned": len(ids)}


@router.post("/delegations/{delegation_id}/cancel")
def cancel_delegation(delegation_id: str, db: Session = Depends(get_db),
                      actor: User = Depends(get_current_user)):
    row = db.query(ApprovalDelegation).filter(ApprovalDelegation.id == delegation_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Delegation not found")
    if (actor.role != "admin" and str(row.delegator_id) != str(actor.id)
            and str(row.delegatee_id) != str(actor.id)):
        raise HTTPException(status_code=403, detail="Not authorized to cancel this delegation")
    restored = _restore_delegated_approvals(db, row)
    row.is_active = False
    if row.ends_at is None or _utc(row.ends_at) > datetime.now(timezone.utc):
        row.ends_at = datetime.now(timezone.utc)
    audit_append(db, actor=actor, action="delegation.cancel",
                 resource_type="approval_delegation", resource_id=str(row.id),
                 payload={"restored": restored})
    db.commit()
    return {"id": str(row.id), "is_active": False, "restored": restored}


@router.post("/workflows/seed-defaults")
def seed_defaults(db: Session = Depends(get_db),
                   actor: User = Depends(get_current_user)):
    if actor.role not in {"admin", "legal"}:
        raise HTTPException(status_code=403, detail="Admin or legal only")
    added = []
    for cfg in [DEFAULT_WORKFLOW, HIGH_VALUE_WORKFLOW, LOW_RISK_WORKFLOW]:
        if not db.query(ApprovalWorkflow).filter(ApprovalWorkflow.name == cfg["name"]).first():
            wf = ApprovalWorkflow(**cfg)
            db.add(wf)
            db.flush()
            added.append(wf.name)
    audit_append(db, actor=actor, action="workflow.seed", payload={"added": added})
    db.commit()
    return {"added": added}
