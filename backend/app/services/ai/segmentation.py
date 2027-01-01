"""Segmentation v2: nested items, multiple categories, ambiguous headings.

The existing extractor is line based. It handles numbered sections well and has
the guards that keep SEC line numbers and running headers out of the clauses.
It does not do four things that long commercial agreements need:

1. **Nested items.** ``(a)``, ``(b)``, ``(i)``, ``(ii)`` inside one clause are
   kept in one body, so a conditional obligation and its exception become one
   text that a classifier calls one category.
2. **Multiple categories per segment.** One segment can govern liability *and*
   indemnity. The extractor stores one ``category`` per clause.
3. **Ambiguous headings.** A heading that is really body text, or a heading that
   repeats the previous one, is marked, not silently trusted.
4. **Section identifiers.** A stable hierarchical id (``4.2(a)``) is kept with
   the page number and character offsets, so a citation points to the exact
   place.

This module adds that information as extra fields. It never edits the body
text of a clause and never changes an existing field, so the served analysis is
unchanged unless ``FEATURE_SEGMENTATION_V2=1``.
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Sequence, Tuple

#: Marker at the start of a nested item.
_NESTED_MARKER = re.compile(
    r"^\s*(?:\((?P<paren>[a-z]|[ivxl]{1,5}|\d{1,2})\)|(?P<plain>[a-z]\.|[ivxl]{1,5}\.))\s+(?=\S)",
    re.I,
)
#: Marker in the middle of a paragraph, used when one line holds several items.
_INLINE_MARKER = re.compile(r"\s+\((?P<marker>[a-z]|[ivxl]{1,5}|\d{1,2})\)\s+(?=[A-Z])")

EXCEPTION_MARKERS = re.compile(
    r"\b(?:provided that|except (?:as|for|that)|excluding|other than|"
    r"notwithstanding|subject to)\b", re.I)
CONDITIONAL_MARKERS = re.compile(
    r"\b(?:if|unless|in the event (?:that|of)|upon (?:written )?notice|"
    r"condition(?:ed)? (?:up)?on)\b", re.I)
OBLIGATION_MARKERS = re.compile(r"\b(?:shall|must|is required to|agrees to)\b", re.I)

#: Category keywords for the multi-label vote. They are the same words the
#: rule classifier uses, kept local so this module does not import the model.
_CATEGORY_HINTS: Dict[str, Tuple[str, ...]] = {
    "limitation_of_liability": ("liability", "shall not exceed", "cap", "consequential"),
    "indemnification": ("indemnif", "hold harmless", "defend"),
    "termination": ("terminat", "notice period", "for cause", "for convenience"),
    "confidentiality": ("confidential", "non-disclosure", "proprietary"),
    "intellectual_property": ("intellectual property", "ownership", "assigns", "license"),
    "payment_terms": ("invoice", "payment", "net ", "fees"),
    "governing_law": ("governed by", "laws of", "jurisdiction"),
    "force_majeure": ("force majeure", "beyond its reasonable control"),
    "warranty": ("warrant", "represents and warrants"),
    "assignment": ("assign", "consent to assign"),
    "data_protection": ("personal data", "gdpr", "ccpa", "processor"),
    "renewal": ("renew", "renewal term"),
    "exclusivity": ("exclusive", "exclusively"),
}

#: Above this size a clause is split at nested markers if that keeps the pieces
#: above the meaningful minimum.
SPLIT_THRESHOLD_CHARS = 2600
MIN_PIECE_CHARS = 120
MAX_SECONDARY_CATEGORIES = 3


def is_enabled() -> bool:
    return os.environ.get("FEATURE_SEGMENTATION_V2", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }


def split_nested(body: str) -> List[Dict]:
    """Split a body into nested items, keeping offsets into the original body.

    Items are found only at a marker that starts a line (or follows a sentence
    end), so a citation such as "Section (a)" mid-sentence is not treated as a
    new item.
    """
    text = body or ""
    starts: List[Tuple[int, str]] = []
    for match in re.finditer(r"(?:^|\n)\s*", text):
        tail = text[match.end():]
        marker = _NESTED_MARKER.match(tail)
        if marker:
            starts.append((match.end(), (marker.group("paren") or marker.group("plain")).lower()))
    if len(starts) < 2:
        return []
    items = []
    for index, (start, marker) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(text)
        piece = text[start:end].strip()
        if len(piece) < 20:
            continue
        items.append({
            "marker": marker,
            "body": piece,
            "start": start,
            "end": end,
            "level": 1 if marker.isdigit() else (2 if len(marker) <= 2 else 3),
        })
    return items if len(items) >= 2 else []


def marker_spans(body: str) -> Dict[str, List[Dict]]:
    """Return exception, conditional and obligation spans with offsets."""
    out: Dict[str, List[Dict]] = {"exception": [], "conditional": [], "obligation": []}
    for kind, pattern in (("exception", EXCEPTION_MARKERS),
                          ("conditional", CONDITIONAL_MARKERS),
                          ("obligation", OBLIGATION_MARKERS)):
        for match in pattern.finditer(body or ""):
            out[kind].append({
                "quote": (body or "")[match.start():match.start() + 80].strip(),
                "start": match.start(),
                "end": match.end(),
            })
    return out


def _category_votes(body: str) -> List[Tuple[str, int]]:
    text = (body or "").lower()
    votes = []
    for category, hints in _CATEGORY_HINTS.items():
        hits = sum(1 for hint in hints if hint in text)
        if hits:
            votes.append((category, hits))
    votes.sort(key=lambda item: item[1], reverse=True)
    return votes


def detect_categories(body: str, primary: Optional[str] = None) -> Dict:
    """Return the primary category plus up to three secondary ones.

    The primary label is kept as given (the classifier's answer). Secondary
    labels are keyword votes, so they are marked as weak evidence and are never
    used to change the primary label or a stored severity.
    """
    votes = _category_votes(body)
    secondary = [
        {"category": category, "keyword_hits": hits, "evidence": "keyword vote"}
        for category, hits in votes
        if category != primary and hits >= 2
    ][:MAX_SECONDARY_CATEGORIES]
    return {
        "primary": primary,
        "secondary": secondary,
        "multi_category": bool(secondary),
    }


def heading_quality(heading: str, body: str, previous_heading: Optional[str]) -> Dict:
    """Flag a heading that is probably not a heading, or that repeats.

    A heading longer than 90 characters, ending in a full stop, or that reads as
    a sentence is marked ``ambiguous``. A repeat of the previous heading is
    marked ``inherited``. Both are kept; the reviewer is told to check them.
    """
    clean = (heading or "").strip()
    if not clean:
        return {"heading_source": "none", "heading_confidence": 0.0}
    if previous_heading and clean.lower() == previous_heading.strip().lower():
        return {"heading_source": "inherited", "heading_confidence": 0.4}
    sentence_like = bool(re.search(r"[.!?]\s*$", clean)) or len(clean.split()) > 14
    if sentence_like or len(clean) > 90:
        return {"heading_source": "ambiguous", "heading_confidence": 0.35}
    return {"heading_source": "explicit", "heading_confidence": 0.9}


def _section_prefix(clause: Dict, running: Optional[str]) -> str:
    """Return the clause's own number when it already has one.

    Numbered clauses carry their own hierarchy (``4.2``), so prefixing them with
    the previous number produced identifiers such as ``1.1`` for a clause that
    is itself ``1.1``. Only an unnumbered clause inherits the running number.
    """
    number = (clause.get("clause_number") or "").strip().rstrip(".")
    if number and re.match(r"^\d+(?:\.\d+)*$", number):
        return number
    if number and re.match(r"^\d", number):
        return number
    return running or ""


def refine_segments(clauses: Sequence[Dict],
                    pages: Optional[Sequence[Tuple[int, str]]] = None) -> List[Dict]:
    """Add v2 fields to each clause, and split oversized ones.

    Existing keys are preserved. Offsets stay relative to the page text of the
    clause, which is what the citation layer and the viewer use.
    """
    pages = pages or []
    out: List[Dict] = []
    previous_heading: Optional[str] = None
    running_section: Optional[str] = None

    for clause in clauses:
        body = clause.get("body") or ""
        heading = clause.get("heading") or ""
        running_section = _section_prefix(clause, running_section)

        enriched = dict(clause)
        enriched.update(heading_quality(heading, body, previous_heading))
        own_number = (clause.get("clause_number") or "").strip().rstrip(".")
        if own_number and re.match(r"^\d+(?:\.\d+)*$", own_number):
            enriched["section_id"] = own_number
        elif running_section:
            enriched["section_id"] = (
                f"{running_section}.{own_number}" if own_number else running_section
            )
        else:
            enriched["section_id"] = own_number or ""
        enriched["markers"] = marker_spans(body)
        enriched["categories"] = detect_categories(body, clause.get("category"))
        nested = split_nested(body)
        enriched["subclauses"] = nested
        enriched["nested_item_count"] = len(nested)
        enriched["page_number"] = clause.get("page_number")
        enriched["char_range"] = {
            "start": clause.get("start_offset"),
            "end": clause.get("end_offset"),
        }

        if len(body) > SPLIT_THRESHOLD_CHARS and nested:
            keep_parent = len(body) - sum(len(item["body"]) for item in nested) >= MIN_PIECE_CHARS
            if keep_parent:
                out.append(enriched)
            for item in nested:
                child = dict(enriched)
                child.update({
                    "body": item["body"],
                    "heading": heading,
                    "section_id": f"{enriched['section_id']}({item['marker']})".strip("."),
                    "start_offset": (clause.get("start_offset") or 0) + item["start"],
                    "end_offset": (clause.get("start_offset") or 0) + item["end"],
                    "parent_clause_number": clause.get("clause_number"),
                })
                out.append(child)
        else:
            out.append(enriched)

        if heading:
            previous_heading = heading

    return out


def locate_page(pages: Sequence[Tuple[int, str]], body: str) -> Optional[int]:
    """Page number of the page that contains ``body``.

    Used when a caller builds clauses without page attribution: the page is
    recovered from the text, not guessed.
    """
    probe = (body or "").strip()[:120]
    if not probe:
        return None
    for page_number, page_text in pages:
        if probe in (page_text or ""):
            return page_number
    return None
