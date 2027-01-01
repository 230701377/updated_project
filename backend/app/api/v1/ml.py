"""ML contract-type classification API.

Two entry points share one service and one artifact:

  * ``POST /ml/classify-contract`` takes text the client already extracted;
  * ``POST /ml/classify-contract-file`` takes the uploaded file and runs the
    same parser the contract upload endpoint uses.

Both return the predicted class, confidence, review status and (when the model
supports it) class-wise probabilities. The model is loaded once at import time
inside ``ml_contract_type_engine``; nothing here trains or patches it.
"""
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.api.deps import get_current_user
from app.models.models import User
from app.services.ai.contract_classification_service import (
    STATUS_MODEL_UNAVAILABLE,
    EmptyDocumentError,
    UnsupportedDocumentError,
    contract_classification_service,
)
from app.services.parser import file_extension, is_allowed_extension

router = APIRouter(prefix="/ml", tags=["ml"])


@router.get("/contract-types")
def list_contract_types(actor: User = Depends(get_current_user)):
    """Advertise the model version, its real classes and the review threshold."""
    return contract_classification_service.describe()


@router.post("/classify-contract")
def classify_contract(payload: dict, actor: User = Depends(get_current_user)):
    """Classify already-extracted contract text."""
    text = (payload.get("text") or "").strip()
    filename = payload.get("filename")

    if filename and not is_allowed_extension(filename):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=(
                f"Unsupported document format "
                f"'{file_extension(filename) or '<none>'}'. "
                "Upload a PDF, DOCX, DOC, TXT, MD, RTF, HTML or image file."
            ),
        )
    if not text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Extracted contract text is required for classification.",
        )

    result = contract_classification_service.classify_text(text)
    if result["status"] == STATUS_MODEL_UNAVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The contract type model artifact is not available. Run the trainer.",
        )
    return result


@router.post("/classify-contract-file")
async def classify_contract_file(
    file: UploadFile = File(...), actor: User = Depends(get_current_user)
):
    """Extract text from an uploaded document and classify it."""
    data = await file.read()
    try:
        result = contract_classification_service.classify_document(file.filename, data)
    except EmptyDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except UnsupportedDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
        ) from exc

    if result["status"] == STATUS_MODEL_UNAVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The contract type model artifact is not available. Run the trainer.",
        )
    return result
