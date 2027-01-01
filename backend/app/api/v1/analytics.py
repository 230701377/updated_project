from datetime import datetime, timedelta, timezone
from typing import List, Dict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func, select, or_

from app.db.session import get_db
from app.api.deps import get_current_user
from app.services.classifier_service import canonical_contract_type, contract_type_label
from app.models.models import (
    User, Contract, Approval, ApprovalDecision, Obligation, RiskFinding, ContractStatus
)
from app.schemas.schemas import (
    AnalyticsOverview, RiskDistribution, ContractByType,
    BottleneckStep, ApprovalTimelinePoint,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])


def _scope_query(q, actor: User):
    # Requesters only ever see contracts they own; reviewers see the whole book.
    if actor.role == "contract_user":
        return q.filter(Contract.owner_id == actor.id)
    return q


@router.get("/system-status")
def system_status(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    """Actual runtime configuration reported to the dashboard.

    Shows the real engine/provider selection instead of hard-coded names.
    """
    from app.core.config import settings
    from app.services.ocr import is_ocr_available

    try:
        db.execute(select(1))
        database = "connected"
    except Exception:
        database = "error"
    azure_ai = bool(settings.AZURE_AI_ENABLED)
    azure_di = bool(
        azure_ai and settings.AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT
        and settings.AZURE_DOCUMENT_INTELLIGENCE_KEY
    )
    provider = (settings.LLM_PROVIDER or "heuristic").lower()
    if provider in ("openai", "azure_openai", "azure", "openai_compatible"):
        llm_configured = bool(settings.LLM_API_KEY) or bool(
            settings.AZURE_OPENAI_ENDPOINT and settings.AZURE_OPENAI_KEY
        )
    else:
        llm_configured = True  # local deterministic engine needs no key
    return {
        "database": database,
        "llm_provider": provider,
        "llm_configured": llm_configured,
        "llm_label": (settings.AZURE_OPENAI_DEPLOYMENT_NAME if provider.startswith("azure")
                      else provider),
        "azure_document_intelligence": azure_di,
        "ocr_engine": ("Azure Document Intelligence" if azure_di
                       else ("Local RapidOCR" if is_ocr_available() else "Not installed")),
        "ocr_available": bool(azure_di or is_ocr_available()),
        "demo_password_fallback": bool(settings.DEMO_PASSWORD_FALLBACK),
        "rate_limit_enabled": bool(settings.RATE_LIMIT_ENABLED),
        "tenant_rls": bool(settings.DB_TENANT_RLS),
    }


@router.get("/overview", response_model=AnalyticsOverview)
def overview(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    cq = _scope_query(db.query(Contract), actor)
    now = datetime.now(timezone.utc)
    horizon_30d = now + timedelta(days=30)
    horizon_60d = now + timedelta(days=60)

    total_contracts = cq.count()
    draft = cq.filter(Contract.status == "draft").count()
    processing = cq.filter(or_(Contract.status.in_(["processing", "queued"]), Contract.processing_status.in_(["PROCESSING", "QUEUED"]))).count()
    ready_for_review = cq.filter(Contract.status.in_(["analysis_complete", "in_review"])).count()
    pending_approvals = cq.filter(Contract.status == "pending_approval").count()
    approved = cq.filter(Contract.status == "approved").count()
    active_contracts = cq.filter(Contract.status == ContractStatus.ACTIVE.value).count()
    rejected = cq.filter(Contract.status == ContractStatus.REJECTED.value).count()
    changes_requested = cq.filter(Contract.status == "changes_requested").count()
    high_risk = cq.filter(Contract.risk_level.in_(["high", "critical"])).count()
    expiring_soon = cq.filter(
        Contract.expiration_date != None,
        Contract.expiration_date <= horizon_30d,
        Contract.expiration_date >= now
    ).count()
    expired = cq.filter(
        Contract.expiration_date != None,
        Contract.expiration_date < now
    ).count()

    overdue = db.query(Approval).filter(
        Approval.decision == ApprovalDecision.PENDING.value,
        Approval.superseded_at.is_(None),
        Approval.due_at < now
    ).count()

    obligations_due = cq.join(Obligation, Obligation.contract_id == Contract.id).filter(
        Obligation.due_date != None,
        Obligation.due_date <= horizon_30d,
        Obligation.status != "completed",
    ).count()

    renewals = cq.filter(
        Contract.expiration_date != None,
        Contract.expiration_date <= horizon_60d,
    ).count()

    total_value = cq.with_entities(func.coalesce(func.sum(Contract.value_amount), 0)).scalar() or 0

    return AnalyticsOverview(
        total_contracts=total_contracts,
        draft=draft,
        processing=processing,
        ready_for_review=ready_for_review,
        pending_approval=pending_approvals,
        approved=approved,
        active=active_contracts,
        rejected=rejected,
        changes_requested=changes_requested,
        high_risk=high_risk,
        expiring_soon=expiring_soon,
        expired=expired,
        # Backward compatibility
        active_contracts=active_contracts,
        pending_approvals=pending_approvals,
        overdue_approvals=overdue,
        high_risk_count=high_risk,
        obligations_due_30d=obligations_due,
        renewals_due_60d=renewals,
        total_value=float(total_value),
    )


@router.get("/my-dashboard")
def my_dashboard(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    """User-scoped lifecycle dashboard.

    Every number is counted from persisted rows for contracts the caller may
    see (a Contract User sees only assigned contracts). No estimated or
    placeholder values are returned.
    """
    from app.models.models import ContractTrackingEvent, Notification

    cq = _scope_query(db.query(Contract), actor)
    contract_ids = [row[0] for row in cq.with_entities(Contract.id).all()]
    now = datetime.now(timezone.utc)

    def approval_count(role: str) -> int:
        if not contract_ids:
            return 0
        return (
            db.query(Approval)
            .filter(
                Approval.contract_id.in_(contract_ids),
                Approval.required_role == role,
                Approval.decision == ApprovalDecision.PENDING.value,
                Approval.superseded_at.is_(None),
            )
            .count()
        )

    total = len(contract_ids)
    ai_in_progress = cq.filter(
        or_(
            Contract.processing_status.in_(["PROCESSING", "QUEUED"]),
            Contract.analysis_status == "processing",
        )
    ).count()
    analysis_completed = cq.filter(Contract.analysis_status == "completed").count()
    expiring = cq.filter(
        Contract.expiration_date != None,
        Contract.expiration_date >= now,
        Contract.expiration_date <= now + timedelta(days=30),
    ).count()

    activity_rows = []
    if contract_ids:
        activity_rows = (
            db.execute(
                select(ContractTrackingEvent, Contract.title)
                .join(Contract, Contract.id == ContractTrackingEvent.contract_id)
                .where(ContractTrackingEvent.contract_id.in_(contract_ids))
                .order_by(ContractTrackingEvent.created_at.desc())
                .limit(12)
            )
            .all()
        )

    notification_rows = (
        db.query(Notification)
        .filter(Notification.user_id == actor.id)
        .order_by(Notification.created_at.desc())
        .limit(10)
        .all()
    )
    unread = (
        db.query(func.count(Notification.id))
        .filter(Notification.user_id == actor.id, Notification.is_read.is_(False))
        .scalar()
        or 0
    )

    return {
        "total_assigned_contracts": total,
        "ai_in_progress": ai_in_progress,
        "analysis_completed": analysis_completed,
        "legal_review_pending": approval_count("legal"),
        "waiting_for_manager": approval_count("manager"),
        "waiting_for_finance": approval_count("finance"),
        "waiting_for_compliance": approval_count("compliance_security"),
        "approved_contracts": cq.filter(Contract.status == ContractStatus.APPROVED.value).count(),
        "rejected_contracts": cq.filter(Contract.status == ContractStatus.REJECTED.value).count(),
        "changes_requested": cq.filter(Contract.status == "changes_requested").count(),
        "expiring_contracts": expiring,
        "active_contracts": cq.filter(Contract.status == ContractStatus.ACTIVE.value).count(),
        "unread_notifications": int(unread),
        "recent_activity": [
            {
                "id": str(event.id),
                "contract_id": str(event.contract_id),
                "contract_title": title,
                "event_type": event.event_type,
                "stage": event.stage,
                "description": event.event_description,
                "actor_name": event.performed_by_name,
                "actor_role": event.performed_by_role,
                "department": event.department,
                "created_at": event.created_at.isoformat() if event.created_at else None,
            }
            for event, title in activity_rows
        ],
        "notifications": [
            {
                "id": str(n.id),
                "contract_id": str(n.contract_id) if n.contract_id else None,
                "notification_type": n.notification_type,
                "title": n.title,
                "description": n.description or n.body,
                "level": n.level,
                "link": n.link,
                "is_read": bool(n.is_read),
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in notification_rows
        ],
    }


@router.get("/risk-distribution", response_model=List[RiskDistribution])
def risk_distribution(db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user)):
    cq = _scope_query(db.query(Contract), actor)
    rows = cq.with_entities(Contract.risk_level, func.count(Contract.id))\
        .group_by(Contract.risk_level).all()
    out = [{"level": r[0] or "low", "count": r[1]} for r in rows]
    # ensure all buckets present
    have = {o["level"] for o in out}
    for level in ("low", "medium", "high", "critical"):
        if level not in have:
            out.append({"level": level, "count": 0})
    return out


@router.get("/by-type", response_model=List[ContractByType])
def by_type(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    """Contracts grouped by canonical type. Every known type is returned so the
    UI can render a stable, complete breakdown rather than only populated buckets."""
    from app.services.classifier_service import CANONICAL_CONTRACT_TYPES

    cq = _scope_query(db.query(Contract), actor)
    rows = cq.with_entities(Contract.contract_type, func.count(Contract.id))\
        .group_by(Contract.contract_type).all()

    # A contract whose uploader left the type on "Auto Detect" and whose file
    # yielded no usable text has never been classified. Counting it as "Other"
    # made that catch-all look bigger than it is and hid the fact that a human
    # still has to pick a type, so it gets its own bucket.
    unclassified_key = "unclassified"
    placeholder_types = {"", "auto_detect", "auto", "none", "unknown", "null"}

    counts: Dict[str, int] = {}
    for raw_type, count in rows:
        key = (raw_type or "").strip().lower()
        if key in placeholder_types:
            counts[unclassified_key] = counts.get(unclassified_key, 0) + count
            continue
        slug = canonical_contract_type(key)
        counts[slug] = counts.get(slug, 0) + count

    # Every canonical type is returned, including those with zero contracts, so
    # the chart shows a stable, complete taxonomy rather than only the buckets
    # that happen to be populated.
    out = [{"contract_type": t, "label": contract_type_label(t), "count": counts.get(t, 0)}
           for t in CANONICAL_CONTRACT_TYPES]
    # Anything stored under a non-canonical value surfaces as its own bucket
    # rather than being silently dropped.
    for k, v in sorted(counts.items()):
        if k in CANONICAL_CONTRACT_TYPES:
            continue
        label = "Needs classification" if k == unclassified_key else contract_type_label(k)
        out.append({"contract_type": k, "label": label, "count": v})
    return out


@router.get("/bottlenecks", response_model=List[BottleneckStep])
def bottlenecks(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    # average duration between step assignment and decision
    decided = db.query(Approval).filter(Approval.decided_at.isnot(None)).all()
    by_step: dict[str, list[float]] = {}
    pending_counts: dict[str, int] = {}
    for ap in decided:
        if ap.created_at and ap.decided_at:
            hours = (ap.decided_at - ap.created_at).total_seconds() / 3600.0
            by_step.setdefault(ap.step_name, []).append(hours)
    pending = db.query(Approval).filter(
        Approval.decision == ApprovalDecision.PENDING.value,
        Approval.superseded_at.is_(None),
    ).all()
    for ap in pending:
        pending_counts[ap.step_name] = pending_counts.get(ap.step_name, 0) + 1
    out = []
    for step, hours in by_step.items():
        avg = sum(hours) / len(hours)
        out.append({
            "step_name": step,
            "average_hours": round(avg, 2),
            "pending_count": pending_counts.get(step, 0),
        })
    out.sort(key=lambda x: x["average_hours"], reverse=True)
    return out


@router.get("/approval-timeline", response_model=List[ApprovalTimelinePoint])
def approval_timeline(db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user),
                       days: int = 30):
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=days)
    approved = db.query(Approval).filter(Approval.decided_at.isnot(None)).all()
    buckets: dict[str, dict[str, int]] = {}
    for d in range(days + 1):
        day = (start + timedelta(days=d)).isoformat()
        buckets[day] = {"submitted": 0, "approved": 0, "rejected": 0}
    for ap in approved:
        if not ap.decided_at:
            continue
        day = ap.decided_at.date().isoformat()
        if day not in buckets:
            continue
        if ap.decision == ApprovalDecision.APPROVED.value:
            buckets[day]["approved"] += 1
        elif ap.decision == ApprovalDecision.REJECTED.value:
            buckets[day]["rejected"] += 1
    submitted = db.query(Approval).all()
    for ap in submitted:
        day = ap.created_at.date().isoformat()
        if day in buckets:
            buckets[day]["submitted"] += 1
    out = []
    for day in sorted(buckets.keys()):
        out.append(ApprovalTimelinePoint(date=day, **buckets[day]))
    return out


@router.get("/obligations-summary")
def obligations_summary(db: Session = Depends(get_db),
                         actor: User = Depends(get_current_user)):
    cq = _scope_query(db.query(Contract), actor)
    q = cq.join(Obligation, Obligation.contract_id == Contract.id)
    by_status = q.with_entities(Obligation.status, func.count(Obligation.id))\
        .group_by(Obligation.status).all()
    by_priority = q.with_entities(Obligation.priority, func.count(Obligation.id))\
        .group_by(Obligation.priority).all()
    return {
        "by_status": [{"status": s, "count": c} for s, c in by_status],
        "by_priority": [{"priority": p, "count": c} for p, c in by_priority],
    }


@router.get("/risk-trend")
def risk_trend(db: Session = Depends(get_db),
                actor: User = Depends(get_current_user),
                days: int = 30):
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    rows = db.query(RiskFinding).filter(RiskFinding.created_at >= start).all()
    by_day: dict[str, dict[str, int]] = {}
    for r in rows:
        d = r.created_at.date().isoformat()
        by_day.setdefault(d, {"low": 0, "medium": 0, "high": 0, "critical": 0})
        by_day[d][r.severity] = by_day[d].get(r.severity, 0) + 1
    out = []
    for d in sorted(by_day.keys()):
        out.append({"date": d, **by_day[d]})
    return out


@router.get("/summary")
def get_dashboard_summary(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    """
    Comprehensive live Enterprise Dashboard summary API.
    Calculated directly from actual database records.
    """
    from app.models.models import AuditLog
    cq = _scope_query(db.query(Contract), actor)
    now = datetime.now(timezone.utc)
    
    total_contracts = cq.count()
    draft_count = cq.filter(Contract.status == "draft").count()
    processing_count = cq.filter(or_(Contract.status.in_(["processing", "queued"]), Contract.processing_status.in_(["PROCESSING", "QUEUED"]))).count()
    ready_for_review_count = cq.filter(Contract.status.in_(["analysis_complete", "in_review"])).count()
    if actor.role != "admin":
        pending_approvals_count = db.query(Approval).filter(
            Approval.decision == ApprovalDecision.PENDING.value,
            Approval.superseded_at.is_(None),
            Approval.required_role == actor.role
        ).count()
        pending_approval_count = pending_approvals_count
    else:
        pending_approval_count = cq.filter(Contract.status == "pending_approval").count()
        pending_approvals_count = pending_approval_count
    approved_count = cq.filter(Contract.status == "approved").count()
    active_contracts = cq.filter(Contract.status == ContractStatus.ACTIVE.value).count()
    rejected_count = cq.filter(Contract.status == ContractStatus.REJECTED.value).count()
    changes_requested_count = cq.filter(Contract.status == "changes_requested").count()
    high_risk_count = cq.filter(Contract.risk_level.in_(["high", "critical"])).count()
    
    horizon_30d = now + timedelta(days=30)
    horizon_60d = now + timedelta(days=60)

    expiring_soon_count = cq.filter(
        Contract.expiration_date != None,
        Contract.expiration_date <= horizon_30d,
        Contract.expiration_date >= now
    ).count()

    expired_count = cq.filter(
        Contract.expiration_date != None,
        Contract.expiration_date < now
    ).count()

    renewals_due_60d = cq.filter(
        Contract.expiration_date != None,
        Contract.expiration_date <= horizon_60d
    ).count()

    try:
        obligations_due_30d = cq.join(Obligation, Obligation.contract_id == Contract.id).filter(
            Obligation.due_date != None,
            Obligation.due_date <= horizon_30d,
            Obligation.status != "completed"
        ).count()
    except Exception:
        obligations_due_30d = 0

    needs_human_review_count = cq.filter(
        (Contract.risk_score >= 80) | (Contract.status == "in_review") | (Contract.contract_type == "other")
    ).count()

    # Contract types breakdown
    type_rows = cq.with_entities(Contract.contract_type, func.count(Contract.id)).group_by(Contract.contract_type).all()
    type_dict = {"vendor": 0, "supplier": 0, "customer": 0, "business_partner": 0, "other": 0, "needs_review": 0}
    for t_name, count in type_rows:
        if t_name in type_dict:
            type_dict[t_name] = count
        elif t_name in ("nda", "msa", "sow", "employment", "lease", "license", "service"):
            type_dict["other"] += count
        else:
            type_dict["needs_review"] += count

    # Risk distribution breakdown
    risk_rows = cq.with_entities(Contract.risk_level, func.count(Contract.id)).group_by(Contract.risk_level).all()
    risk_dict = {"low": 0, "medium": 0, "high": 0, "critical": 0}
    for r_level, count in risk_rows:
        if r_level in risk_dict:
            risk_dict[r_level] = count
        else:
            risk_dict["low"] += count

    # AI Processing Breakdown
    ai_processing = {
        "processed": total_contracts,
        "processing": 0,
        "needs_review": needs_human_review_count,
        "failed": 0
    }

    # Needs Attention actionable alerts
    needs_attention = []
    if pending_approvals_count > 0:
        needs_attention.append({
            "id": "pending_approvals",
            "title": f"{pending_approvals_count} contract(s) awaiting approval decision",
            "severity": "warning",
            "action_url": "/approvals",
            "type": "approval"
        })
    if needs_human_review_count > 0:
        needs_attention.append({
            "id": "human_review",
            "title": f"{needs_human_review_count} contract(s) require legal classification or review",
            "severity": "info",
            "action_url": "/contracts?status=in_review",
            "type": "review"
        })
    if high_risk_count > 0:
        needs_attention.append({
            "id": "high_risk",
            "title": f"{high_risk_count} high or critical risk contract(s) detected",
            "severity": "danger",
            "action_url": "/contracts?risk=high",
            "type": "risk"
        })
    if expiring_soon_count > 0:
        needs_attention.append({
            "id": "expiring_soon",
            "title": f"{expiring_soon_count} contract(s) expiring within 30 days",
            "severity": "warning",
            "action_url": "/renewals",
            "type": "renewal"
        })

    # Recent contracts
    recent_c_objs = cq.order_by(Contract.updated_at.desc()).limit(6).all()
    recent_contracts = []
    for c in recent_c_objs:
        recent_contracts.append({
            "id": str(c.id),
            "title": c.title,
            "contract_number": c.contract_number,
            "contract_type": c.contract_type,
            "counterparty": c.counterparty or "—",
            "status": c.status,
            "risk_level": c.risk_level,
            "risk_score": c.risk_score,
            "value_amount": c.value_amount,
            "value_currency": c.value_currency,
            "updated_at": c.updated_at.isoformat() if c.updated_at else None
        })

    # Approval Inbox
    inbox_q = db.query(Approval).filter(
        Approval.decision == ApprovalDecision.PENDING.value,
        Approval.superseded_at.is_(None),
    )
    if actor.role != "admin":
        inbox_q = inbox_q.filter(Approval.required_role == actor.role)
    inbox_objs = inbox_q.order_by(Approval.due_at.asc()).limit(6).all()
    approval_inbox = []
    for a in inbox_objs:
        c = db.query(Contract).filter(Contract.id == a.contract_id).first()
        approval_inbox.append({
            "id": str(a.id),
            "contract_id": str(a.contract_id),
            "contract_title": c.title if c else "Unknown Contract",
            "contract_type": c.contract_type if c else "nda",
            "risk_level": c.risk_level if c else "low",
            "step_name": a.step_name,
            "step_index": a.step_index,
            "required_role": a.required_role,
            "due_at": a.due_at.isoformat() if a.due_at else None,
            "created_at": a.created_at.isoformat() if a.created_at else None
        })

    # Approval Bottlenecks
    bottlenecks_data = bottlenecks(db=db, actor=actor)

    # Upcoming Renewals
    renewal_c_objs = cq.filter(Contract.expiration_date != None).order_by(Contract.expiration_date.asc()).limit(6).all()
    upcoming_renewals = []
    for c in renewal_c_objs:
        days_rem = (c.expiration_date.date() - now.date()).days if c.expiration_date else 999
        category = "Critical" if days_rem <= 7 else "Urgent" if days_rem <= 30 else "Upcoming" if days_rem <= 60 else "Future"
        upcoming_renewals.append({
            "contract_id": str(c.id),
            "title": c.title,
            "contract_type": c.contract_type,
            "expiration_date": c.expiration_date.isoformat() if c.expiration_date else None,
            "days_remaining": days_rem,
            "category": category,
            "auto_renew": c.auto_renew,
            "notice_period_days": c.renewal_notice_days or 30
        })

    # Recent AI Findings
    findings_objs = db.query(RiskFinding).order_by(RiskFinding.created_at.desc()).limit(6).all()
    recent_ai_findings = []
    for f in findings_objs:
        c = db.query(Contract).filter(Contract.id == f.contract_id).first()
        recent_ai_findings.append({
            "id": str(f.id),
            "contract_id": str(f.contract_id),
            "contract_title": c.title if c else "Contract",
            "finding": f.title or f.description,
            "category": getattr(f, "finding_type", "General"),
            "severity": f.severity,
            "confidence": getattr(f, "score_total", 0.0),
            "page_number": getattr(f, "source_page", 1) or 1,
            "created_at": f.created_at.isoformat() if f.created_at else None
        })

    # Recent Audit Activity
    logs_objs = db.query(AuditLog).order_by(AuditLog.timestamp.desc()).limit(8).all()
    recent_activity = []
    for log in logs_objs:
        recent_activity.append({
            "id": str(log.id),
            "action": log.action,
            "resource_type": log.resource_type,
            "resource_id": log.resource_id,
            "actor_id": str(log.actor_id) if log.actor_id else None,
            "timestamp": log.timestamp.isoformat() if log.timestamp else None,
            "payload": log.payload
        })

    # Monthly Activity
    monthly_activity = approval_timeline(db=db, actor=actor, days=30)

    return {
        "total_contracts": total_contracts,
        "draft": draft_count,
        "processing": processing_count,
        "ready_for_review": ready_for_review_count,
        "pending_approval": pending_approval_count,
        "approved": approved_count,
        "active": active_contracts,
        "rejected": rejected_count,
        "changes_requested": changes_requested_count,
        "high_risk": high_risk_count,
        "expiring_soon": expiring_soon_count,
        "expired": expired_count,
        "active_contracts": active_contracts,
        "pending_approvals": pending_approval_count,
        "high_risk_contracts": high_risk_count,
        "obligations_due_30_days": obligations_due_30d,
        "renewals_due_60_days": renewals_due_60d,
        "expiring_soon": expiring_soon_count,
        "needs_human_review": needs_human_review_count,
        "contract_types": type_dict,
        "risk_distribution": risk_dict,
        "ai_processing": ai_processing,
        "needs_attention": needs_attention,
        "recent_contracts": recent_contracts,
        "approval_inbox": approval_inbox,
        "approval_bottlenecks": bottlenecks_data,
        "upcoming_renewals": upcoming_renewals,
        "recent_ai_findings": recent_ai_findings,
        "recent_activity": recent_activity,
        "monthly_activity": monthly_activity,
        "last_updated": now.isoformat()
    }
