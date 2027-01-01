from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.db.session import get_db
from app.api.deps import get_current_user, get_current_user_optional
from app.core.rbac import can_view_contract
from app.models.models import (
    User, Contract, ContractVersion, Clause, RiskFinding, ContractMetadata,
    ContractTemplate, Obligation,
)
from app.schemas.schemas import (
    AnalysisOut, ClauseOut, RiskOut, VersionDiffOut
)
from app.services.parser import parse_document, validate_upload, has_meaningful_text
from app.services.ai.clauses import (
    classify_clauses_batch,
    classify_clauses_detailed_batch,
    extract_clauses,
)
from app.services.ai.embeddings import encode, fit_corpus
from app.services.ai.finding_store import analyze_clauses, persist_findings
from app.services.ai.risk import detect_risks, overall_risk_score
from app.services.ai.llm import summarize_heuristic, extract_metadata_heuristic
from app.services.ai.compare import compare_versions
from app.services.obligations import extract_obligations_from_clauses
from app.services.storage import get_storage, sha256_bytes
from app.services.audit.chain import append as audit_append
from app.services import company_scope
from app.services.chunker_service import chunker_service
from app.services.classifier_service import classifier_service, contract_type_label
from app.services.ai.ml_contract_type import ml_contract_type_engine
from app.services.ai.contract_classification_service import (
    apply_classification_to_contract,
    contract_classification_service,
)
from app.services.duplicate_service import duplicate_service
from app.services.tracking import record_event
from app.api.v1.websockets import dispatch_global_event

router = APIRouter(prefix="/ai", tags=["ai"])


def _user_can_view(user: User, contract: Contract) -> bool:
    return can_view_contract(user, contract)


def process_contract_background(contract_id: str, version_id: str, company_id: str | None = None):
    """
    Asynchronous background processing worker for contract documents.
    Executes Document Extraction, AI Classification, Metadata & Party Extraction,
    Clause Embeddings, Risk Analysis, Obligations, and Approval Generation.
    Guarantees resilient partial success processing without failing entire contract.

    ``company_id`` is required when DB_TENANT_RLS is on: this worker uses its
    own Session and runs after the request, so it must bind the contract's
    company before the first query or RLS hides the rows.
    """
    from app.db.session import SessionLocal, bind_company
    from app.core.config import settings

    db = SessionLocal()
    try:
        if settings.DB_TENANT_RLS and company_id:
            bind_company(db, company_id)
        contract = db.query(Contract).filter(Contract.id == contract_id).first()
        version = db.query(ContractVersion).filter(ContractVersion.id == version_id).first()
        if not contract or not version:
            return

        failed_steps = []

        # Step 1: Document Text Extraction (25%)
        from app.services.status_service import record_status_change
        old_proc_status = contract.processing_status
        contract.processing_status = "PROCESSING"
        contract.processing_step = "Document Extraction"
        contract.processing_progress = 25
        contract.processing_error = None
        record_status_change(db, str(contract.id), old_proc_status, "PROCESSING", reason="AI pipeline started")
        record_event(
            db, contract, "document_processing_started", stage="document_processing",
            description="Document processing started.",
            notify_assignee=True,
            notification_title=f"AI analysis started: {contract.title}",
        )
        record_event(
            db, contract, "analysis_started", stage="analysis_started",
            description="AI analysis pipeline started.",
        )
        db.commit()
        dispatch_global_event({"event": "tracking_updated", "contract_id": str(contract.id)})

        storage = get_storage()
        text = version.content_text or ""
        page_text = []
        if not text and version.storage_key and storage.exists(version.storage_key):
            data = storage.get(version.storage_key)
            text, _, page_text, _ = parse_document(version.original_filename or "file", data)
            version.content_text = text
            db.commit()
        if not page_text and text:
            page_text = [(1, text)]

        # Hard stop when no real text could be extracted. Previously an empty
        # document silently produced one placeholder clause, a default risk
        # score of 5 and status COMPLETED - a fake "success". Surface it as a
        # failure with an actionable message instead.
        if not has_meaningful_text(text):
            contract.processing_status = "FAILED"
            contract.processing_step = "Document Extraction"
            contract.processing_progress = 100
            contract.processing_error = (
                "No extractable text found in the uploaded document. It may be "
                "an image-only/scanned PDF, a corrupt file, or a format whose "
                "text layer is empty. Upload a text-based PDF or DOCX, or a "
                "readable text file."
            )
            contract.risk_score = None
            contract.risk_level = "not_assessed"
            # Remove any analysis rows left by an earlier (pre-fix) run so the
            # UI cannot keep showing a fabricated placeholder clause for a
            # document we cannot read. Findings are recreated on re-scan.
            db.query(Clause).filter(Clause.version_id == version.id).delete()
            db.query(RiskFinding).filter(RiskFinding.version_id == version.id).delete()
            record_event(
                db, contract, "analysis_failed", stage="document_processing",
                description=contract.processing_error,
                notify_assignee=True,
                notification_title=f"AI analysis could not start: {contract.title}",
                notification_level="error",
            )
            db.commit()
            dispatch_global_event({"event": "tracking_updated", "contract_id": str(contract.id)})
            dispatch_global_event({"event": "notifications_updated"})
            return

        # Step 2: Comprehensive Metadata & Party Extraction (45%)
        contract.processing_step = "Metadata & Party Extraction"
        contract.processing_progress = 45
        db.commit()

        try:
            from app.services.ai.metadata_extractor import extract_contract_metadata_complete
            meta = extract_contract_metadata_complete(text, filename=version.original_filename or "")

            if meta.get("counterparty"):
                contract.counterparty = meta["counterparty"]
            if meta.get("value_amount") is not None:
                contract.value_amount = meta["value_amount"]
            if meta.get("value_currency"):
                contract.value_currency = meta["value_currency"]
            if meta.get("effective_date"):
                contract.effective_date = meta["effective_date"]
            if meta.get("expiration_date"):
                contract.expiration_date = meta["expiration_date"]
            if meta.get("auto_renew") is not None:
                contract.auto_renew = meta["auto_renew"]
            if meta.get("renewal_notice_days") is not None:
                contract.renewal_notice_days = meta["renewal_notice_days"]
            
            # Contract type comes from the trained model, never from keyword
            # rules. The prediction and its confidence are always stored; the
            # user-confirmed type is only replaced when the uploader left the
            # form on auto-detect.
            classification = contract_classification_service.classify_text(
                text, filename=version.original_filename or contract.title or ""
            )
            apply_classification_to_contract(contract, classification)

            db.commit()
        except Exception as meta_err:
            db.rollback()
            failed_steps.append("metadata")

        # Step 3: Clause Extraction & Vector Embeddings (65%)
        contract.processing_step = "Clause Extraction & Vector Embeddings"
        contract.processing_progress = 65
        db.commit()

        clause_records = []
        try:
            raw_clauses = extract_clauses(page_text)
            # Detailed classification keeps the source of every label (ml /
            # hybrid / prototype), whether the category is CUAD-supported, and
            # whether a human should confirm it. The category confidence is a
            # classification score only - it is never used as a risk score.
            classifications = classify_clauses_detailed_batch(raw_clauses)
            db.query(Clause).filter(Clause.version_id == version.id).delete()

            clause_bodies = [raw["body"] for raw in raw_clauses]
            all_embs = encode(clause_bodies) if clause_bodies else []

            for idx, (raw, result) in enumerate(zip(raw_clauses, classifications)):
                emb = all_embs[idx] if idx < len(all_embs) else None
                c = Clause(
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
                if emb is not None:
                    c.embedding = emb.tolist()
                db.add(c)
                clause_records.append(c)
            db.flush()

            if clause_records:
                embs = [c.embedding for c in clause_records if c.embedding is not None]
                if embs:
                    import numpy as np
                    mean = np.mean(np.array(embs, dtype=np.float32), axis=0)
                    norm = np.linalg.norm(mean)
                    if norm > 0:
                        mean = mean / norm
                    version.embedding = mean.astype(np.float32).tolist()
            db.commit()
        except Exception as clause_err:
            db.rollback()
            failed_steps.append("clauses")
        if not clause_records and "clauses" not in failed_steps:
            failed_steps.append("clauses_empty")

        # Step 4: Risk Analysis (85%)
        contract.processing_step = "Risk Analysis"
        contract.processing_progress = 85
        db.commit()

        try:
            if clause_records:
                clause_dicts = [
                    {"clause_number": c.clause_number, "heading": c.heading, "body": c.body,
                     "category": c.category, "confidence": c.confidence,
                     "page_number": c.page_number, "risk_level": c.risk_level}
                    for c in clause_records
                ]
                # Single-clause risks + cross-clause conflicts + missing clauses for
                # this contract type + organisation playbook breaches, persisted
                # through one path so a re-scan cannot produce a different set.
                company_role, policy_settings = company_scope.contract_policy_context(db, contract)
                hits = analyze_clauses(
                    db, contract.contract_type, clause_dicts,
                    company_role=company_role, settings=policy_settings,
                )
                persist_findings(db, contract, version, hits, clause_records)

                risk_score, risk_level = overall_risk_score(hits)
                contract.risk_score = risk_score
                contract.risk_level = risk_level

                summary = summarize_heuristic(text, max_sentences=5)
                # Always replace the placeholder change_summary created at upload
                # ("Initial contract upload") with the extractive executive
                # summary grounded in the document's own text.
                if summary:
                    version.change_summary = summary
            else:
                # Text existed but no clause could be segmented; do not report a
                # low-risk default as if the contract had been assessed.
                contract.risk_score = None
                contract.risk_level = "not_assessed"
            db.commit()
        except Exception as risk_err:
            db.rollback()
            contract.risk_score = None
            contract.risk_level = "not_assessed"
            failed_steps.append("risk")

        # Step 5: Obligations & Approval Workflow (95%)
        contract.processing_step = "Approval Workflow & Obligations"
        contract.processing_progress = 95
        db.commit()

        try:
            if clause_records:
                obligations = extract_obligations_from_clauses(clause_records)
                db.query(Obligation).filter(Obligation.contract_id == contract.id).delete()
                for ob in obligations:
                    o = Obligation(
                        contract_id=contract.id,
                        title=ob["title"][:200],
                        description=ob["description"],
                        responsible_role="legal" if ob.get("category") in {"indemnification", "compliance"} else None,
                        priority=ob["priority"],
                        source_clause_id=ob.get("source_clause_id"),
                    )
                    db.add(o)

            # Approvals are generated manually via submit-for-review API
            db.commit()
        except Exception as wf_err:
            db.rollback()
            failed_steps.append("obligations")

        # Step 6: Final Completion (100%)
        if failed_steps:
            contract.processing_status = "PARTIALLY_COMPLETED"
            contract.processing_step = "Completed with errors: " + ", ".join(failed_steps)
            contract.processing_progress = 100
            contract.processing_error = "Failed stages: " + ", ".join(failed_steps)
        else:
            contract.processing_status = "COMPLETED"
            contract.processing_step = "Completed"
            contract.processing_progress = 100
            contract.processing_error = None
        
        # Ensure contract is READY_FOR_REVIEW and not auto-submitted
        old_status = contract.status
        contract.status = "analysis_complete"
        
        record_status_change(db, str(contract.id), old_status, "analysis_complete", reason="AI pipeline completed successfully")
        record_event(db, contract, "document_processed", stage="document_processing",
                     description="Document text extracted and processed.")
        record_event(
            db, contract, "analysis_completed", stage="analysis_completed",
            description="AI analysis completed successfully.",
            notify_assignee=True,
            notification_title=f"AI analysis completed: {contract.title}",
            notification_level="success",
        )
        db.commit()
        dispatch_global_event({"event": "tracking_updated", "contract_id": str(contract.id)})
        dispatch_global_event({"event": "notifications_updated"})

        # Step 7: Role-specific AI review reports (decision support only).
        # This runs after analysis is committed and in its own transaction, so a
        # report failure never marks the document pipeline as failed and never
        # touches the approval chain.
        try:
            from app.services.ai_review.orchestrator import (
                dispatch_review_update,
                generate_contract_reviews,
            )

            generate_contract_reviews(db, contract)
            db.commit()
            dispatch_review_update(str(contract.id))
        except Exception as review_err:
            db.rollback()
            try:
                audit_append(
                    db,
                    actor=None,
                    action="ai_review.failed",
                    resource_type="contract",
                    resource_id=str(contract_id),
                    payload={"stage": "post_analysis", "error": str(review_err)[:500]},
                )
                db.commit()
            except Exception:
                db.rollback()

    except Exception as exc:
        db.rollback()
        try:
            cnt = db.query(Contract).filter(Contract.id == contract_id).first()
            if cnt:
                cnt.processing_status = "FAILED"
                cnt.processing_step = "Failed"
                cnt.processing_error = str(exc)
                record_event(
                    db, cnt, "analysis_failed", stage="analysis_failed",
                    description=f"AI analysis failed: {str(exc)[:300]}",
                    notify_assignee=True,
                    notification_title=f"AI analysis failed: {cnt.title}",
                    notification_level="error",
                )
                db.commit()
                dispatch_global_event({"event": "tracking_updated", "contract_id": str(contract.id)})
        except Exception:
            pass
    finally:
        db.close()


@router.post("/analyze/{contract_id}/{version_id}", response_model=AnalysisOut)
def analyze_version(contract_id: str, version_id: str, db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not _user_can_view(actor, contract) or not company_scope.is_same_company(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized")
    version = db.query(ContractVersion).filter(
        ContractVersion.id == version_id,
        ContractVersion.contract_id == contract_id
    ).first()
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")

    process_contract_background(
        contract_id, version_id,
        str(contract.company_id) if contract.company_id else None,
    )
    db.refresh(contract)
    db.refresh(version)

    clauses = db.query(Clause).filter(Clause.version_id == version.id).all()
    risks = db.query(RiskFinding).filter(RiskFinding.version_id == version.id).all()

    return AnalysisOut(
        contract_id=str(contract.id),
        version_id=str(version.id),
        status=contract.processing_status,
        summary=version.change_summary,
        clauses=clauses,
        risks=risks,
        risk_score=contract.risk_score,
        risk_level=contract.risk_level,
    )


@router.get("/compare/{contract_id}", response_model=VersionDiffOut)
def compare_contract_versions(
    contract_id: str,
    from_version: int = Query(...),
    to_version: int = Query(...),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not _user_can_view(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized")
    v1 = db.query(ContractVersion).filter(
        ContractVersion.contract_id == contract_id,
        ContractVersion.version_number == from_version
    ).first()
    v2 = db.query(ContractVersion).filter(
        ContractVersion.contract_id == contract_id,
        ContractVersion.version_number == to_version
    ).first()
    if not v1 or not v2:
        raise HTTPException(status_code=404, detail="One or both versions not found")

    c1 = db.query(Clause).filter(Clause.version_id == v1.id).all()
    c2 = db.query(Clause).filter(Clause.version_id == v2.id).all()
    d1 = [{"clause_number": c.clause_number, "heading": c.heading, "body": c.body,
           "page_number": c.page_number, "risk_level": c.risk_level} for c in c1]
    d2 = [{"clause_number": c.clause_number, "heading": c.heading, "body": c.body,
           "page_number": c.page_number, "risk_level": c.risk_level} for c in c2]
    # risk delta and risk-specific diff from persisted findings
    from app.models.models import RiskFinding
    r1 = db.query(RiskFinding).filter(RiskFinding.version_id == v1.id).all()
    r2 = db.query(RiskFinding).filter(RiskFinding.version_id == v2.id).all()
    diff = compare_versions(d1, d2, prev_findings=r1, curr_findings=r2)
    s1 = sum(f.score_total for f in r1)
    s2 = sum(f.score_total for f in r2)
    diff["risk_delta"] = round(s2 - s1, 2)
    return VersionDiffOut(
        from_version=from_version,
        to_version=to_version,
        **diff,
    )


@router.get("/clauses/{contract_id}", response_model=List[ClauseOut])
def list_clauses(contract_id: str, version_id: Optional[str] = None,
                  db: Session = Depends(get_db),
                  actor: User = Depends(get_current_user)):
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract or not _user_can_view(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized")
    q = db.query(Clause).filter(Clause.contract_id == contract_id)
    if version_id:
        q = q.filter(Clause.version_id == version_id)
    rows = q.order_by(Clause.page_number.asc(), Clause.id.asc()).all()
    # Attach "why this clause needs review" and the risk-relevance priority so
    # the reviewer can filter and sort without a second request.
    from app.services.ai.metrics import (
        review_reason,
        clause_risk_relevance,
        clause_touches_policies,
    )
    from app.models.models import RiskFinding

    findings_q = db.query(RiskFinding).filter(RiskFinding.contract_id == contract_id)
    if version_id:
        findings_q = findings_q.filter(RiskFinding.version_id == version_id)
    keys_by_clause: dict = {}
    for f in findings_q.all():
        if f.clause_id:
            keys_by_clause.setdefault(str(f.clause_id), set())
            if f.policy_key:
                keys_by_clause[str(f.clause_id)].add(f.policy_key)
    out = []
    for c in rows:
        data = ClauseOut.model_validate(c).model_dump()
        keys = keys_by_clause.get(str(c.id), set())
        data["review_reason"] = review_reason(c)
        data["review_priority"] = clause_risk_relevance(c, keys)
        data["touches_policies"] = clause_touches_policies(c, keys)
        out.append(data)
    return out


@router.get("/risks/{contract_id}")
def list_risks(contract_id: str, version_id: Optional[str] = None,
                db: Session = Depends(get_db),
                actor: User = Depends(get_current_user)):
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if (not contract or not _user_can_view(actor, contract)
            or not company_scope.is_same_company(actor, contract)):
        raise HTTPException(status_code=403, detail="Not authorized")
    q = db.query(RiskFinding).filter(RiskFinding.contract_id == contract_id)
    if version_id:
        q = q.filter(RiskFinding.version_id == version_id)
    rows = q.order_by(RiskFinding.score_total.desc()).all()
    # Each finding carries the three reviewer blocks (model prediction,
    # policy violation, suggested mitigation) plus the legacy fields.
    from app.services.risk_playbook import finding_blocks
    return [finding_blocks(row) for row in rows]


@router.post("/classify")
def classify_contract_endpoint(payload: dict, actor: User = Depends(get_current_user)):
    """
    Contract Classifier Endpoint.

    Runs the trained contract-type model first and keeps the keyword scorer as
    the fallback, so the response always has a classification but tells the
    caller which signal produced it and whether it cleared the review
    threshold. A low-confidence prediction is flagged, never silently applied.
    """
    text = payload.get("text", "")
    parties = payload.get("parties", [])
    if not text and not parties:
        raise HTTPException(status_code=400, detail="Text or parties payload required for classification")
    result = classifier_service.classify_contract(text=text, parties=parties)

    ml_result = ml_contract_type_engine.predict(text)
    if ml_result is not None:
        threshold = ml_contract_type_engine.threshold
        needs_review = ml_result["confidence"] < threshold
        ml_result["threshold"] = threshold
        ml_result["needs_review"] = needs_review
        result["ml_classification"] = ml_result
        result["needs_review"] = needs_review
        if not needs_review:
            # The model is the primary signal: overwrite the keyword guess with
            # its canonical slug so stored types and analytics agree.
            result["canonical_contract_type"] = ml_result["contract_type"]
            result["suggested_contract_type"] = contract_type_label(
                ml_result["contract_type"]
            )
    else:
        # No model artifact, or too little text to judge.
        result["ml_classification"] = None
        result["needs_review"] = True
    return result


@router.post("/semantic-chunks")
def semantic_chunks_endpoint(payload: dict, actor: User = Depends(get_current_user)):
    """
    Semantic Chunker Service Endpoint.
    Generates contextual clause/section chunks with pgvector metadata.
    """
    text = payload.get("text", "")
    contract_id = payload.get("contract_id", "temp_doc")
    if not text:
        raise HTTPException(status_code=400, detail="Text payload required for semantic chunking")
    chunks = chunker_service.chunk_contract(contract_id=contract_id, raw_text=text)
    return {
        "contract_id": contract_id,
        "total_chunks": len(chunks),
        "chunks": chunks
    }


@router.post("/detect-duplicates")
def detect_duplicates_endpoint(payload: dict, db: Session = Depends(get_db), actor: Optional[User] = Depends(get_current_user_optional)):
    """
    AI Duplicate Contract Detection Endpoint (Text Payload).
    Compares uploaded contract text against repository documents.
    """
    text = payload.get("text", "")
    contract_id = payload.get("contract_id", "")
    threshold = float(payload.get("threshold", 0.45))
    result = duplicate_service.detect_duplicates_in_db(db=db, new_text=text, current_contract_id=contract_id, threshold=threshold)
    return result


@router.post("/detect-duplicates-file")
async def detect_duplicates_file_endpoint(
    file: UploadFile = File(...),
    threshold: float = Form(0.85),
    db: Session = Depends(get_db),
    actor: Optional[User] = Depends(get_current_user_optional)
):
    """
    AI Duplicate Contract Detection Endpoint (File Payload: PDF, DOCX, TXT).
    Parses file bytes, extracts text, computes SHA-256, and checks against database.
    """
    data = await file.read()
    if not data:
        return {"has_duplicate": False, "matches": [], "message": "File payload is empty"}

    try:
        validate_upload(file.filename, len(data))
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    from app.services.parser import parse_document
    from app.services.storage import sha256_bytes
    sha = sha256_bytes(data)
    text, pages, page_text, mime = parse_document(file.filename or "file", data)

    result = duplicate_service.detect_duplicates_in_db(
        db=db,
        new_text=text,
        new_filename=file.filename or "",
        sha256_hash=sha,
        threshold=threshold
    )
    return result


