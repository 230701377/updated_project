"""Local OCR for scanned PDFs and images.

Uses RapidOCR (PaddleOCR models running on ONNXRuntime) when the optional
package is installed. No network or paid service is needed. All functions
return empty text when the package is absent, so callers keep the old honest
"no extractable text" failure path.
"""
from __future__ import annotations

import io
from typing import List, Tuple

_ENGINE = None
_ENGINE_CHECKED = False

MAX_OCR_PAGES = 20


def _get_engine():
    global _ENGINE, _ENGINE_CHECKED
    if _ENGINE_CHECKED:
        return _ENGINE
    _ENGINE_CHECKED = True
    try:
        from rapidocr_onnxruntime import RapidOCR
        _ENGINE = RapidOCR()
    except Exception:
        _ENGINE = None
    return _ENGINE


def is_ocr_available() -> bool:
    return _get_engine() is not None


def ocr_image_bytes(data: bytes) -> str:
    engine = _get_engine()
    if engine is None or not data:
        return ""
    try:
        result, _ = engine(data)
    except Exception:
        return ""
    if not result:
        return ""
    lines = []
    for item in result:
        # RapidOCR returns [box, text, confidence]
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            text = str(item[1]).strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def ocr_pdf_pages(data: bytes) -> Tuple[str, int, List[Tuple[int, str]]]:
    """Render PDF pages to images and OCR them, with a page cap."""
    engine = _get_engine()
    if engine is None or not data:
        return "", 0, []
    try:
        import fitz
    except Exception:
        return "", 0, []
    pages: List[Tuple[int, str]] = []
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        return "", 0, []
    try:
        for index, page in enumerate(doc, start=1):
            if index > MAX_OCR_PAGES:
                break
            try:
                pix = page.get_pixmap(dpi=150)
                text = ocr_image_bytes(pix.tobytes("png"))
            except Exception:
                text = ""
            pages.append((index, text))
    finally:
        doc.close()
    text = "\n\n".join(t for _, t in pages)
    return text, len(pages), pages
