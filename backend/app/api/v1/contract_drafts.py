"""Structured contract draft API.

Deterministic template choice and draft generation for five contract types:
NDA, MSA, SOW, Vendor Agreement and Service Agreement. No ML and no LLM are
used here. The existing upload path (``POST /contracts/upload``) is unchanged.

Endpoints:
* ``GET  /contract-drafts/templates`` - templates + field schema + choice.
* ``POST /contract-drafts/preview``   - validate fields, return draft text.
* ``POST /contract-drafts``           - create draft Contract + version + clauses.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.v1.contracts import (
    _enrich_contract_out,
    _gen_contract_number,
    _resolve_owner,
)
from app.api.v1.websockets import dispatch_global_event
from app.core.rbac import has_capability
from app.db.session import get_db
from app.models.models import Clause, Contract, ContractStatus, ContractVersion, User
from app.schemas.schemas import ContractOut
from app.services import company_policy, company_scope, template_drafts
from app.services.ai.clauses import (
    classify_clauses_detailed_batch,
    extract_clauses,
)
from app.services.audit.chain import append as audit_append
from app.services.parser import has_meaningful_text, parse_document
from app.services.storage import get_storage, sha256_bytes
from app.services.tracking import record_event

router = APIRouter(prefix="/contract-drafts", tags=["contract-drafts"])

MAX_EDITED_TEXT = 200_000


class DraftPreviewRequest(BaseModel):
    template_key: Optional[str] = None
    contract_type: Optional[str] = None
    company_role: Optional[str] = None
    fields: Dict[str, Any] = Field(default_factory=dict)


class DraftCreateRequest(DraftPreviewRequest):
    title: Optional[str] = None
    department: Optional[str] = None
    auto_renew: Optional[bool] = None
    renewal_notice_days: Optional[int] = None
    owner_id: Optional[str] = None
    document_text: Optional[str] = None


@router.get("/templates")
def list_draft_templates(
    contract_type: Optional[str] = None,
    company_role: Optional[str] = None,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    if company_role and not company_policy.validate_company_role(company_role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"company_role must be one of {list(company_policy.COMPANY_ROLES)}",
        )
    if contract_type and template_drafts.resolve_type(contract_type) is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Unsupported contract_type '{contract_type}'. "
                f"Supported types: {template_drafts.supported_contract_types()}"
            ),
        )
    chosen = template_drafts.choose_template(contract_type, company_role) if contract_type else None
    return {
        "templates": template_drafts.list_templates(contract_type, company_role),
        "selected_template_key": chosen["template_key"] if chosen else None,
        "contract_types": template_drafts.supported_contract_types(),
        "company_roles": template_drafts.company_roles(),
        "default_company_role": template_drafts.default_company_role(),
    }


@router.post("/preview")
def preview_draft(
    payload: DraftPreviewRequest,
    actor: User = Depends(get_current_user),
):
    role = payload.company_role or template_drafts.default_company_role()
    if not company_policy.validate_company_role(role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"company_role must be one of {list(company_policy.COMPANY_ROLES)}",
        )
    try:
        result = template_drafts.preview(
            payload.template_key, payload.contract_type, role, payload.fields
        )
    except template_drafts.TemplateDraftError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    result.pop("paragraphs", None)
    return result


def _parse_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_draft(
    payload: DraftCreateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    if not has_capability(actor, "contract:create"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only Admin and Contract User can create contracts.",
        )

    actor_company = company_scope.get_actor_company(db, actor)
    role = payload.company_role or actor_company.default_role
    if not company_policy.validate_company_role(role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"company_role must be one of {list(company_policy.COMPANY_ROLES)}",
        )

    try:
        tpl = template_drafts.template_for_request(
            payload.template_key, payload.contract_type, role
        )
        cleaned, errors = template_drafts.validate_fields(tpl, payload.fields, role)
        if errors:
            raise template_drafts.TemplateDraftError(errors)

        if payload.document_text is not None:
            edited_text = payload.document_text.strip()
            if not edited_text:
                raise template_drafts.TemplateDraftError(["document_text is empty"])
            if len(edited_text) > MAX_EDITED_TEXT:
                raise template_drafts.TemplateDraftError(
                    [f"document_text is longer than {MAX_EDITED_TEXT} characters"]
                )
            if not has_meaningful_text(edited_text):
                raise template_drafts.TemplateDraftError(
                    ["document_text has too little text to store as a contract"]
                )
            docx_bytes = template_drafts.text_to_docx(edited_text)
            edited = True
        else:
            docx_bytes = template_drafts.render_docx(tpl, cleaned, role)
            edited = False
    except template_drafts.TemplateDraftError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    title = (payload.title or "").strip() or (
        f"{tpl.get('document_title', tpl['name'])} - {cleaned.get('counterparty_name', 'Counterparty')}"
    )
    if len(title) > 500:
        raise HTTPException(status_code=400, detail="Title is longer than 500 characters")
    duplicate = (
        db.query(Contract)
        .filter(Contract.title == title, Contract.company_id == actor_company.id)
        .first()
    )
    if duplicate:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A contract with the title '{title}' already exists in your company.",
        )

    template_rows = template_drafts.ensure_template_rows(db)
    template_row = template_rows[tpl["template_key"]]

    owner_id = _resolve_owner(db, actor, payload.owner_id)

    parsed_effective = _parse_date(cleaned["effective_date"])
    parsed_expiration = (
        _parse_date(cleaned["expiration_date"]) if cleaned.get("expiration_date") else None
    )
    fees = cleaned.get("fees")
    auto_renew = payload.auto_renew if payload.auto_renew is not None else False
    renewal_days = payload.renewal_notice_days
    if renewal_days is None:
        renewal_days = int(cleaned.get("renewal_notice_days") or (60 if auto_renew else 60))

    contract = Contract(
        title=title,
        contract_number=_gen_contract_number(),
        contract_type=tpl["contract_type"],
        counterparty=cleaned.get("counterparty_name"),
        department=payload.department,
        value_amount=float(fees) if fees not in (None, "") else None,
        value_currency=cleaned.get("currency") or "USD",
        effective_date=parsed_effective,
        expiration_date=parsed_expiration,
        auto_renew=bool(auto_renew),
        renewal_notice_days=renewal_days,
        description=f"Generated from template '{tpl['name']}' ({tpl['template_key']}).",
        tags=["template_draft", tpl["contract_type"]],
        template_id=template_row.id,
        company_id=actor_company.id,
        company_role=role,
        uploaded_by_user_id=actor.id,
        owner_id=owner_id,
        assigned_user_id=owner_id,
        status=ContractStatus.DRAFT.value,
        processing_status="COMPLETED",
        processing_step="Draft generated from template",
        processing_progress=100,
    )
    db.add(contract)
    db.flush()

    text, pages, page_text, mime = parse_document("draft.docx", docx_bytes)
    if not page_text and text:
        page_text = [(1, text)]
    sha = sha256_bytes(docx_bytes)
    filename = f"{tpl['template_key']}_draft.docx"
    storage_key = f"contracts/{contract.id}/v1_{sha[:10]}_{filename}"
    get_storage().put(storage_key, docx_bytes)

    version = ContractVersion(
        contract_id=contract.id,
        version_number=1,
        version_label="v1.0",
        storage_key=storage_key,
        original_filename=filename,
        mime_type=mime,
        size_bytes=len(docx_bytes),
        sha256_hash=sha,
        page_count=pages,
        content_text=text,
        change_summary=f"Generated from template {tpl['template_key']}"
        + (" (edited before save)" if edited else ""),
        created_by=actor.id,
    )
    db.add(version)
    db.flush()

    clause_categories: List[str] = []
    clause_records: List[Clause] = []
    raw_clauses = extract_clauses(page_text)
    if raw_clauses:
        classifications = classify_clauses_detailed_batch(raw_clauses)
        for raw, result in zip(raw_clauses, classifications):
            row = Clause(
                contract_id=contract.id,
                version_id=version.id,
                clause_number=raw.get("clause_number"),
                heading=raw.get("heading"),
                body=raw["body"],
                category=result["category"],
                confidence=float(result["confidence"]),
                classification_source=result["source"],
                needs_review=bool(result["needs_review"]),
                page_number=raw.get("page_number"),
                start_offset=raw.get("start_offset"),
                end_offset=raw.get("end_offset"),
            )
            db.add(row)
            clause_records.append(row)
            clause_categories.append(result["category"])
    db.flush()

    audit_append(
        db,
        actor=actor,
        action="contract.draft_create",
        resource_type="contract",
        resource_id=str(contract.id),
        payload={
            "template_key": tpl["template_key"],
            "template_name": tpl["name"],
            "template_id": str(template_row.id),
            "contract_type": tpl["contract_type"],
            "company_id": str(actor_company.id),
            "company_role": role,
            "title": title,
            "edited_text": edited,
            "clause_count": len(clause_records),
            "clause_categories": sorted(set(clause_categories)),
        },
    )
    record_event(
        db,
        contract,
        "contract_created",
        stage="uploaded",
        description=f"Draft created from template '{tpl['name']}'.",
        actor=actor,
        previous_status=None,
        new_status=contract.status,
        notify_assignee=bool(owner_id and owner_id != actor.id),
        notification_title=f"Contract assigned: {contract.title}",
    )
    db.commit()
    db.refresh(contract)

    enriched = _enrich_contract_out(contract)
    dispatch_global_event(
        {
            "event": "contract_inserted",
            "table": "contracts",
            "type": "INSERT",
            "data": enriched.model_dump(mode="json"),
            "contract_id": str(contract.id),
        }
    )
    return {
        "contract": enriched.model_dump(mode="json"),
        "template_key": tpl["template_key"],
        "template_name": tpl["name"],
        "contract_type": tpl["contract_type"],
        "company_role": role,
        "edited_text": edited,
        "clause_count": len(clause_records),
        "clause_categories": sorted(set(clause_categories)),
        "rendered_text": text,
    }
