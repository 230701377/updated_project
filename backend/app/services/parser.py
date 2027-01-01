"""Document parsing - PDF, DOCX, DOC, TXT/MD, RTF, HTML, CSV, images.
Page-level extraction for source attribution."""
import io
import re
from typing import List, Tuple, Optional


# Extensions accepted for contract upload. Kept in sync with the parser
# implementations below and with the frontend file pickers.
ALLOWED_UPLOAD_EXTENSIONS = {
    "pdf", "docx", "doc", "txt", "md", "markdown",
    "rtf", "html", "htm", "csv", "xml", "json",
    "png", "jpg", "jpeg", "tif", "tiff", "bmp",
}

# Extensions that can be parsed to text with no extra dependency.
PLAIN_TEXT_EXTENSIONS = {"txt", "md", "markdown", "csv", "json", "xml"}

IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "tif", "tiff", "bmp"}

IMAGE_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "bmp": "image/bmp",
}


def file_extension(filename: Optional[str]) -> str:
    """Return the lowercased extension of a filename, without the dot."""
    if not filename:
        return ""
    name = filename.lower().rsplit("/", 1)[-1]
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[-1]


def is_allowed_extension(filename: Optional[str]) -> bool:
    return file_extension(filename) in ALLOWED_UPLOAD_EXTENSIONS


def detect_mime(filename: str, content: bytes) -> str:
    fn = (filename or "").lower()
    ext = file_extension(filename)
    if ext == "pdf" or content.startswith(b"%PDF"):
        return "application/pdf"
    if ext == "docx" or content.startswith(b"PK\x03\x04"):
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if ext == "doc":
        return "application/msword"
    if ext == "rtf" or content.startswith(b"{\\rtf"):
        return "application/rtf"
    if ext in {"html", "htm"}:
        return "text/html"
    if ext in IMAGE_EXTENSIONS:
        return IMAGE_MIME.get(ext, "image/png")
    if ext in PLAIN_TEXT_EXTENSIONS:
        return "text/plain"
    return "application/octet-stream"


def meaningful_char_count(text: str) -> int:
    """Count alphanumeric characters - a robust proxy for real content."""
    return sum(1 for ch in (text or "") if ch.isalnum())


def has_meaningful_text(text: str, min_chars: int = 40) -> bool:
    """True when extracted text contains enough real content to analyse."""
    return meaningful_char_count(text) >= min_chars


def _extract_with_fitz(data: bytes) -> Tuple[str, int, List[Tuple[int, str]]]:
    import fitz
    doc = fitz.open(stream=data, filetype="pdf")
    pages: List[Tuple[int, str]] = []
    parts: List[str] = []
    for i, page in enumerate(doc, start=1):
        text = (page.get_text("text") or "").strip()
        pages.append((i, text))
        parts.append(text)
    doc.close()
    return "\n\n".join(parts), len(pages), pages


def _extract_with_pypdf(data: bytes) -> Tuple[str, int, List[Tuple[int, str]]]:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data), strict=False)
    pages: List[Tuple[int, str]] = []
    parts: List[str] = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            t = page.extract_text() or ""
        except Exception:
            t = ""
        pages.append((i, t))
        parts.append(t)
    return "\n\n".join(parts), len(pages), pages


def _extract_with_pdfminer(data: bytes) -> Tuple[str, int, List[Tuple[int, str]]]:
    """Fallback extractor that tolerates PDFs pypdf cannot decode."""
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTTextContainer

    pages: List[Tuple[int, str]] = []
    parts: List[str] = []
    for i, layout in enumerate(extract_pages(io.BytesIO(data)), start=1):
        buf: List[str] = []
        for element in layout:
            if isinstance(element, LTTextContainer):
                try:
                    buf.append(element.get_text())
                except Exception:
                    continue
        t = "".join(buf)
        pages.append((i, t))
        parts.append(t)
    return "\n\n".join(parts), len(pages), pages


def extract_pdf_pages(data: bytes) -> Tuple[str, int, List[Tuple[int, str]]]:
    """Extract PDF text with engine fallbacks, keeping the richest result.

    Some real-world filings defeat a single library (broken xref tables,
    object streams, encodings). We try every available engine and keep the
    output with the most alphanumeric content instead of trusting whichever
    engine happened to return first.
    """
    best: Tuple[str, int, List[Tuple[int, str]]] = ("", 0, [])
    for extractor in (_extract_with_fitz, _extract_with_pypdf, _extract_with_pdfminer):
        try:
            result = extractor(data)
        except Exception:
            continue
        if meaningful_char_count(result[0]) > meaningful_char_count(best[0]):
            best = result
        if meaningful_char_count(best[0]) >= 400:
            break
    return best


def extract_docx(data: bytes) -> Tuple[str, int, List[Tuple[int, str]]]:
    try:
        from docx import Document
        doc = Document(io.BytesIO(data))
        paras = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
        text = "\n\n".join(paras)
        # treat as single page; paginate heuristically by ~3000 chars
        pages = []
        chunk = 3000
        for i in range(0, len(text), chunk):
            pages.append((len(pages) + 1, text[i:i + chunk]))
        return text, len(pages), pages
    except Exception:
        return "", 0, []


def extract_text(data: bytes) -> Tuple[str, int, List[Tuple[int, str]]]:
    text = data.decode("utf-8", errors="ignore")
    # Chunk on line boundaries so a single logical line (e.g. a CUAD/SEC clause
    # paragraph) is never split mid-sentence, which would defeat clause
    # segmentation downstream.
    pages = []
    chunk_lines = []
    chunk_len = 0
    for line in text.split("\n"):
        if chunk_len + len(line) + 1 > 3000 and chunk_lines:
            pages.append((len(pages) + 1, "\n".join(chunk_lines)))
            chunk_lines = []
            chunk_len = 0
        chunk_lines.append(line)
        chunk_len += len(line) + 1
    if chunk_lines:
        pages.append((len(pages) + 1, "\n".join(chunk_lines)))
    if not pages:
        pages = [(1, text)]
    return text, len(pages), pages


def extract_rtf(data: bytes) -> Tuple[str, int, List[Tuple[int, str]]]:
    """Best-effort RTF to text. Strips control words and brace groups."""
    try:
        raw = data.decode("utf-8", errors="ignore")
        # Drop the font/color/stylesheet header groups, then control words.
        raw = re.sub(r"\{\\\*\\[a-zA-Z]+[^{}]*\}", " ", raw)
        # Drop the font/color/stylesheet table entirely.
        raw = re.sub(r"\{\\fonttbl.*?\}", " ", raw, flags=re.DOTALL)
        raw = re.sub(r"\{\\colortbl.*?\}", " ", raw, flags=re.DOTALL)
        raw = re.sub(r"\{\\stylesheet.*?\}", " ", raw, flags=re.DOTALL)
        raw = raw.replace("\\par", "\n").replace("\\line", "\n").replace("\\tab", "\t")
        raw = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", raw)
        raw = raw.replace("{", " ").replace("}", " ")
        return extract_text(raw.encode("utf-8", errors="ignore"))
    except Exception:
        return "", 0, []


def extract_html(data: bytes) -> Tuple[str, int, List[Tuple[int, str]]]:
    """Strip tags/scripts from HTML, preserving block-level line breaks."""
    try:
        raw = data.decode("utf-8", errors="ignore")
        raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
        raw = re.sub(r"(?i)<br\s*/?>", "\n", raw)
        raw = re.sub(r"(?i)</(p|div|tr|li|h[1-6])>", "\n", raw)
        raw = re.sub(r"(?s)<[^>]+>", " ", raw)
        import html as _html
        raw = _html.unescape(raw)
        return extract_text(raw.encode("utf-8", errors="ignore"))
    except Exception:
        return "", 0, []


def validate_upload(filename: Optional[str], size_bytes: int) -> None:
    """Raise HTTPException-free ValueError on an unusable upload.

    Callers translate this into a 4xx response. Checks extension against the
    allowed set and enforces the configured MAX_UPLOAD_MB ceiling.
    """
    from app.core.config import settings

    ext = file_extension(filename)
    if not ext:
        raise ValueError("File has no extension. Cannot determine the document type.")
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise ValueError(
            f"Unsupported file type '.{ext}'. "
            f"Accepted types: {', '.join(sorted(ALLOWED_UPLOAD_EXTENSIONS))}."
        )
    max_bytes = int(settings.MAX_UPLOAD_MB) * 1024 * 1024
    if size_bytes > max_bytes:
        raise ValueError(
            f"File is {size_bytes / (1024 * 1024):.1f} MB which exceeds the "
            f"{settings.MAX_UPLOAD_MB} MB limit."
        )


def supported_upload_types() -> List[str]:
    """Human-readable list of accepted extensions, for API/UI messaging."""
    return sorted(ALLOWED_UPLOAD_EXTENSIONS)


def parse_document(filename: str, data: bytes) -> Tuple[str, int, List[Tuple[int, str]], str]:
    mime = detect_mime(filename, data)
    ext = file_extension(filename)
    from app.services.azure_doc_intel import azure_doc_intelligence_service
    if azure_doc_intelligence_service.is_available():
        text, pages, page_text, _ = azure_doc_intelligence_service.analyze_document_bytes(data, mime_type=mime)
    elif mime == "application/pdf":
        text, pages, page_text = extract_pdf_pages(data)
    elif "officedocument" in mime or mime == "application/msword":
        # Legacy .doc (OLE2) is not readable by python-docx; fall back to a
        # raw text scrape so the upload still yields something analysable.
        text, pages, page_text = extract_docx(data)
        if not text:
            text, pages, page_text = extract_text(data)
    elif mime == "application/rtf":
        text, pages, page_text = extract_rtf(data)
    elif mime == "text/html":
        text, pages, page_text = extract_html(data)
    elif ext in IMAGE_EXTENSIONS:
        # Scanned images: try local OCR when available, else stay empty.
        text, pages, page_text = "", 0, []
        if not azure_doc_intelligence_service.is_available():
            from app.services.ocr import ocr_image_bytes
            ocr_text = ocr_image_bytes(data)
            if ocr_text:
                text, pages, page_text = ocr_text, 1, [(1, ocr_text)]
    else:
        text, pages, page_text = extract_text(data)

    # Scanned PDFs have little or no text layer: fall back to local OCR.
    if (mime == "application/pdf"
            and not azure_doc_intelligence_service.is_available()
            and meaningful_char_count(text) < 40):
        from app.services.ocr import ocr_pdf_pages
        ocr_text, ocr_pages, ocr_page_text = ocr_pdf_pages(data)
        if meaningful_char_count(ocr_text) > meaningful_char_count(text):
            text, pages, page_text = ocr_text, ocr_pages, ocr_page_text

    text = _clean_text(text)
    page_text = [(i, _clean_text(t)) for i, t in page_text]
    return text, pages, page_text, mime


def _clean_text(t: str) -> str:
    if not t:
        return ""
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"\u00a0", " ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()
