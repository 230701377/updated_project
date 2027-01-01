"""
Clause extraction and classification.

Extraction uses regex-driven heading detection across multiple contract styles
(NDA, MSA, SOW, vendor agreements, etc.) and groups paragraph blocks under
each heading. Classification compares each clause's body against curated
prototype texts for the canonical CUAD-style categories using cosine
similarity over the local TF-IDF embedding space, yielding a confidence
score per assignment.

When the CUAD-trained artifact from ``scripts/train_cuad_clause_model.py`` is
present, ``classify_clause`` prefers that supervised model for the 29
categories CUAD covers. Everything else - a low-confidence ``other``, a
checkout without the artifact - goes to the fused rule + prototype classifier
(``classify_clause_hybrid``), which is the training-free configuration the
paper describes. The return value is always one of ``CATEGORIES``.
"""
import re
from typing import Dict, List, Tuple

import numpy as np

from app.services.ai.clause_rules import rule_scores
from app.services.ai.embeddings import encode, cosine


# Canonical clause categories inspired by CUAD + commercial-contract review
CATEGORIES = [
    "definitions",
    "term",
    "payment_terms",
    "termination",
    "confidentiality",
    "intellectual_property",
    "indemnification",
    "limitation_of_liability",
    "warranty",
    "disclaimer",
    "governing_law",
    "jurisdiction",
    "dispute_resolution",
    "force_majeure",
    "assignment",
    "notices",
    "entire_agreement",
    "amendment",
    "severability",
    "waiver",
    "counterparts",
    "non_compete",
    "non_solicitation",
    "exclusivity",
    "data_protection",
    "audit_rights",
    "insurance",
    "compliance",
    "renewal",
    "auto_renewal",
    "service_levels",
    "acceptance",
    "deliverables",
    "milestones",
    "change_control",
    "pricing",
    "taxes",
    "expenses",
    "signatures",
    "boilerplate",
]


CATEGORY_PROTOTYPES: Dict[str, List[str]] = {
    "definitions": [
        "For the purposes of this Agreement the following terms shall have the meanings set forth below.",
        "Definitions: means and includes the following capitalized terms wherever used in this contract.",
    ],
    "term": [
        "The term of this Agreement shall commence on the Effective Date and continue for a period of twelve months.",
        "This Agreement begins on the Effective Date and shall remain in effect until terminated in accordance with its terms.",
    ],
    "payment_terms": [
        "Customer shall pay all undisputed invoices within thirty days of receipt.",
        "Fees are payable Net 30 from the invoice date. Late payments accrue interest.",
    ],
    "termination": [
        "Either party may terminate this Agreement for material breach upon thirty days written notice.",
        "The Company may terminate this Agreement immediately upon written notice for cause.",
    ],
    "confidentiality": [
        "Each party agrees to maintain the confidentiality of all Confidential Information disclosed by the other party.",
        "Recipient shall protect Confidential Information using the same degree of care it uses for its own confidential information.",
    ],
    "intellectual_property": [
        "All intellectual property rights in the Deliverables shall be owned by the Customer upon full payment.",
        "Provider retains all right, title and interest in and to its pre-existing intellectual property.",
    ],
    "indemnification": [
        "Vendor shall indemnify, defend and hold harmless Customer from any third party claims arising from Vendor's negligence.",
        "Each party shall indemnify the other against losses caused by its breach of this Agreement.",
    ],
    "limitation_of_liability": [
        "In no event shall either party's liability exceed the fees paid in the twelve months preceding the claim.",
        "Neither party shall be liable for any indirect, incidental, special or consequential damages.",
    ],
    "warranty": [
        "Vendor warrants that the Services will be performed in a professional and workmanlike manner.",
        "Provider represents and warrants that the Software will materially conform to the Documentation.",
    ],
    "disclaimer": [
        "Except as expressly set forth herein, the Services are provided 'as is' without any warranty of any kind.",
        "All other warranties, express or implied, are hereby disclaimed to the maximum extent permitted by law.",
    ],
    "governing_law": [
        "This Agreement shall be governed by and construed in accordance with the laws of the State of New York.",
        "The laws of Delaware govern this Agreement without regard to its conflict of laws principles.",
    ],
    "jurisdiction": [
        "The parties consent to the exclusive jurisdiction of the courts located in New York County.",
        "Any action arising under this Agreement shall be brought in the state or federal courts of California.",
    ],
    "dispute_resolution": [
        "Any dispute arising out of this Agreement shall be resolved by binding arbitration administered by JAMS.",
        "The parties shall attempt to resolve disputes through good faith negotiation before commencing litigation.",
    ],
    "force_majeure": [
        "Neither party shall be liable for any failure or delay due to causes beyond its reasonable control.",
        "Force majeure events include acts of God, war, terrorism, pandemic and governmental action.",
    ],
    "assignment": [
        "Neither party may assign this Agreement without the prior written consent of the other party.",
        "Either party may assign this Agreement to an affiliate or in connection with a merger or acquisition.",
    ],
    "notices": [
        "All notices under this Agreement shall be in writing and sent to the addresses set forth above.",
        "Notices shall be delivered by hand, certified mail or recognized overnight courier.",
    ],
    "entire_agreement": [
        "This Agreement constitutes the entire agreement between the parties and supersedes all prior understandings.",
        "This document is the complete and exclusive statement of the agreement between the parties.",
    ],
    "amendment": [
        "No amendment to this Agreement is effective unless made in writing and signed by both parties.",
        "Any modification of this Agreement must be executed by an authorized representative of each party.",
    ],
    "severability": [
        "If any provision of this Agreement is held unenforceable the remaining provisions shall remain in effect.",
        "The invalidity of any provision shall not affect the validity of the remaining provisions.",
    ],
    "waiver": [
        "No failure or delay in exercising any right under this Agreement shall operate as a waiver thereof.",
        "A waiver of any breach shall not constitute a waiver of any subsequent breach.",
    ],
    "counterparts": [
        "This Agreement may be executed in counterparts each of which shall be deemed an original.",
        "This Agreement may be executed in one or more counterparts and by electronic signature.",
    ],
    "non_compete": [
        "During the term and for twelve months thereafter, Vendor shall not compete with the Customer.",
        "The Consultant agrees not to engage in any business that competes with the Company.",
    ],
    "non_solicitation": [
        "Neither party shall solicit the employees of the other during the term and for one year thereafter.",
        "For a period of twelve months, each party agrees not to hire or solicit employees of the other.",
    ],
    "exclusivity": [
        "During the term, Provider shall be the exclusive supplier of the Services to Customer.",
        "Vendor is appointed as the exclusive distributor in the Territory for the term of this Agreement.",
    ],
    "data_protection": [
        "Processor shall implement appropriate technical and organizational measures to protect Personal Data.",
        "The parties shall comply with all applicable data protection laws including GDPR and CCPA.",
    ],
    "audit_rights": [
        "Customer may audit Vendor's books and records relating to this Agreement once per year.",
        "Upon reasonable notice, Customer may inspect Vendor's compliance with security requirements.",
    ],
    "insurance": [
        "Vendor shall maintain commercial general liability insurance with limits not less than $1,000,000.",
        "The Supplier shall carry professional indemnity insurance throughout the term.",
    ],
    "compliance": [
        "Each party shall comply with all applicable laws and regulations in performing under this Agreement.",
        "Vendor represents that it complies with anti-bribery and export control laws.",
    ],
    "renewal": [
        "This Agreement shall automatically renew for successive twelve month terms unless either party gives notice.",
        "Upon expiration the parties may renew this Agreement by mutual written agreement.",
    ],
    "auto_renewal": [
        "This Agreement will automatically renew for additional one-year terms unless terminated in writing.",
        "Failure to provide written notice of non-renewal at least sixty days prior shall result in automatic renewal.",
    ],
    "service_levels": [
        "Vendor shall maintain a monthly uptime of 99.9 percent for the hosted service.",
        "Service level credits shall be issued for failure to meet the agreed service levels.",
    ],
    "acceptance": [
        "Customer shall have thirty days to accept or reject the Deliverables following delivery.",
        "Deliverables are deemed accepted unless Customer provides written notice of rejection within the review period.",
    ],
    "deliverables": [
        "Vendor shall deliver the items specified in Schedule A in accordance with the milestones set forth herein.",
        "The Deliverables include all software, documentation and training materials described in this Agreement.",
    ],
    "milestones": [
        "The project shall be completed according to the milestones set forth in Schedule B.",
        "Each milestone has an associated due date and acceptance criteria.",
    ],
    "change_control": [
        "Any change to the scope of work must be documented in a signed change order.",
        "Changes to the Services require a written change request approved by both parties.",
    ],
    "pricing": [
        "Customer shall pay the fees set forth in Schedule A.",
        "Pricing is subject to an annual increase not to exceed the Consumer Price Index.",
    ],
    "taxes": [
        "Customer is responsible for all sales, use and value added taxes associated with the Services.",
        "Each party shall bear its own taxes except as required by law.",
    ],
    "expenses": [
        "Pre-approved reasonable out of pocket expenses shall be reimbursed by Customer.",
        "Travel and lodging expenses shall be reimbursed at cost without markup.",
    ],
    "signatures": [
        "IN WITNESS WHEREOF the parties have executed this Agreement as of the Effective Date.",
        "Signed by the duly authorized representatives of the parties.",
    ],
    "boilerplate": [
        "Headings are for convenience only and shall not affect interpretation.",
        "This Agreement may be executed in counterparts and by electronic signature.",
    ],
}


# Heading regex patterns - covers most common legal styles
HEADING_PATTERNS = [
    re.compile(r"^(?P<num>(?:\d+\.)+\d*|\d+\)|\d+|Section\s+\d+|Article\s+[IVXLCDM]+)\s*[\.\):\-]?\s*(?P<title>[A-Z][A-Za-z ,\-\(\)\&\.]{2,80})$"),
    re.compile(r"^(?P<title>(?:Definitions|Term|Payment\s+Terms?|Termination|Confidentiality|Intellectual\s+Property|Indemnification|Limitation\s+of\s+Liability|Warrant(y|ies)|Disclaimer|Governing\s+Law|Jurisdiction|Dispute\s+Resolution|Force\s+Majeure|Assignment|Notices|Entire\s+Agreement|Amendment|Severability|Waiver|Counterparts|Non[- ]Compete|Non[- ]Solicitation|Exclusivity|Data\s+Protection|Audit\s+Rights?|Insurance|Compliance|Renewal|Auto[- ]?Renewal|Service\s+Levels?|Acceptance|Deliverables|Milestones?|Change\s+Control|Pricing|Taxes|Expenses|Signatures?|Notices?|Boilerplate))\s*[\.\:]?$", re.IGNORECASE),
    re.compile(r"^(?P<title>[A-Z][A-Z0-9 ,\-/\(\)\&]{4,80})\s*[\.\:]?$"),
    re.compile(r"^(?P<title>\d+\.\s+[A-Z][A-Za-z ,\-\&\.]{2,80})$"),
]


# Shortest body either classifier will label; below this a clause is boilerplate.
MIN_PROTOTYPE_CHARS = 20

# Fusion constants of the rule + prototype classifier (paper Sec. IV-A, Table IV).
# These are the defaults the paper reports; ``scripts/calibrate_cuad_classifier.py``
# fits them on a development split and writes the tuned values to
# ``ml/reports/cuad_classifier_calibration.json``.
HYBRID_WEIGHT_RULE = 0.60
HYBRID_WEIGHT_PROTOTYPE = 0.40
HYBRID_THRESHOLD = 0.65

# Pre-compute prototype embeddings once
_PROTO_VECS: Dict[str, np.ndarray] = {}


def _ensure_prototypes():
    global _PROTO_VECS
    if _PROTO_VECS:
        return
    for cat, texts in CATEGORY_PROTOTYPES.items():
        vecs = encode(texts)
        mean = vecs.mean(axis=0)
        n = np.linalg.norm(mean)
        if n > 0:
            mean /= n
        _PROTO_VECS[cat] = mean


def _is_heading(line: str) -> Tuple[bool, str]:
    line = line.strip()
    if not line or len(line) > 120:
        return False, ""
    # Bullet / list items are never headings.
    if re.match(r"^[•\-\*–—]\s", line):
        return False, ""
    if line.startswith(("•", "–", "—")):
        return False, ""
    # Reject a bare single token that is a common list/brand item (short,
    # no sentence punctuation, not a known keyword).
    for pat in HEADING_PATTERNS:
        m = pat.match(line)
        if m:
            title = m.group("title") if "title" in m.groupdict() else line
            title = title.strip()
            # Conservative all-caps guard: a single short token (brand name,
            # state, etc.) is not a section heading.
            if pat is HEADING_PATTERNS[2]:  # all-caps pattern
                words = title.split()
                if len(words) < 2 and len(title) < 8:
                    return False, ""
                # Reject long all-caps sentences (not headings).
                if len(words) > 6:
                    return False, ""
                stop = {"IS", "TO", "BE", "YOUR", "THAT", "WILL", "SHALL", "THE", "AND", "OR", "OF", "IN", "A", "AN", "FOR", "ON", "IF", "WHEN", "BY", "CONSTITUTE", "INDIRECTLY", "SOLICIT"}
                if len(words) >= 4 and (set(w.strip(".,:") for w in words) & stop):
                    return False, ""
                # Reject two-word all-caps junk headings.
                if len(words) == 2 and any(w in stop for w in words):
                    return False, ""
            # Reject single-word headings that are not recognised clause
            # keywords (brand names, states, etc.).
            if len(title.split()) == 1:
                kw = {k.lower() for k in (
                    "Definitions Term Payment Termination Confidentiality Indemnification "
                    "Warranty Disclaimer Governing Jurisdiction Dispute Force Assignment "
                    "Notices Entire Amendment Severability Waiver Counterparts "
                    "Compliance Renewal Acceptance Deliverables Pricing Taxes Expenses "
                    "Signatures Boilerplate"
                ).split()}
                if title.lower().strip(".,:") not in kw:
                    # allow numbered sections like "1. Term" handled elsewhere;
                    # for bare single words, reject unless keyword
                    if not re.match(r"^\d", line):
                        return False, ""
            return True, title
    return False, ""


def _strip_line_number(line: str) -> str:
    """Remove a leading SEC-filing line number when it is clearly not part of
    the clause. A leading bare integer followed by a capitalised remainder is
    a line number, not a clause number (clause numbers contain a dot)."""
    m = re.match(r"^(\d{1,4})\s+(.+)$", line)
    if not m:
        return line
    num = int(m.group(1))
    rest = m.group(2)
    if num > 5000 or not rest or not rest[0].isupper():
        return line
    if re.match(r"^\d", rest):
        return line
    return rest


_KEYWORD_HEADINGS = (
    r"Definitions|Term|Payment\s+Terms?|Termination|Confidentiality|Intellectual\s+Property|"
    r"Indemnification|Limitation\s+of\s+Liability|Warrant(?:y|ies)|Disclaimer|Governing\s+Law|"
    r"Jurisdiction|Dispute\s+Resolution|Force\s+Majeure|Assignment|Notices|Entire\s+Agreement|"
    r"Amendment|Severability|Waiver|Counterparts|Non[- ]Compete|Non[- ]Solicitation|Exclusivity|"
    r"Data\s+Protection|Audit\s+Rights?|Insurance|Compliance|Renewal|Auto[- ]?Renewal|"
    r"Service\s+Levels?|Acceptance|Deliverables|Milestones?|Change\s+Control|Pricing|Taxes|"
    r"Expenses|Signatures?|Boilerplate"
)

_INLINE_HEADING_RE = re.compile(
    r"^(?P<head>"
    r"\d+(?:\.\d+)*\.?\s+[A-Z][A-Za-z ,\-()&.]{2,50}"
    r"|(?:Article|Section|Clause)\s+[IVXLCDM\d]+\.?\s*[A-Z][A-Za-z ,\-()&.]{0,50}"
    r"|" + _KEYWORD_HEADINGS + r"\.?"
    r"|[A-Z][A-Z0-9 ,\-/()&]{4,50}"
    r")"
    r"\s*[\.:-]?\s+"
    r"(?P<rest>[A-Z].{30,})$",
    re.IGNORECASE,
)


def _split_inline_heading(line: str):
    """If ``line`` begins with a heading followed by body text on the same
    line, return (heading_title, body_remainder); otherwise (None, line)."""
    line = line.strip()
    if re.match(r"^[•\-\*–—]\s", line):
        return None, line
    m = _INLINE_HEADING_RE.match(line)
    if not m:
        return None, line
    head = m.group("head").strip()
    rest = m.group("rest").strip()
    if len(head) > 80 or not rest:
        return None, line
    # Reject heads that look like list items rather than section titles.
    if "," in head:
        return None, line
    # Reject sentence-like inline headings that start with a preposition/verb.
    first_word = head.split()[0].lower().strip(".,:") if head.split() else ""
    if first_word in {"in", "for", "to", "by", "on", "at", "with", "from", "if", "when", "materials", "no", "chase", "affiliate", "the", "will", "approved", "continental", "commercial", "indirectly"}:
        return None, line
    # Reject all-caps inline headings that are sentence-like.
    if head.isupper():
        words = head.split()
        stop = {"IS", "TO", "BE", "YOUR", "THAT", "WILL", "SHALL", "THE", "AND", "OR", "OF", "IN", "A", "AN", "FOR", "ON", "IF", "WHEN", "BY", "CONSTITUTE", "INDIRECTLY", "SOLICIT", "APPROVED"}
        if len(words) >= 2 and (set(w.strip(".,:") for w in words) & stop):
            return None, line
    if head and head[0].islower():
        return None, line
    if all(w.islower() for w in head.split()):
        return None, line
    # Reject all-caps sentence-like inline headings.
    if head.isupper():
        words = head.split()
        stop = {"IS", "TO", "BE", "YOUR", "THAT", "WILL", "SHALL", "THE", "AND", "OR", "OF", "IN", "A", "AN", "FOR", "IF", "WHEN", "BY"}
        if len(words) >= 4 and (set(w.strip(".,:") for w in words) & stop):
            return None, line
    # A single-word inline heading is only acceptable when it is a recognised
    # clause keyword; brand names, states and other tokens are never headings.
    if len(head.split()) == 1:
        kw = {k.lower() for k in (
            "Definitions Term Payment Termination Confidentiality Indemnification "
            "Warranty Disclaimer Governing Jurisdiction Dispute Force Assignment "
            "Notices Entire Amendment Severability Waiver Counterparts "
            "Compliance Renewal Acceptance Deliverables Pricing Taxes Expenses "
            "Signatures Boilerplate Acceptance"
        ).split()}
        if head.lower().strip(".,:") not in kw:
            return None, line
    return head, rest


def _repeated_page_lines(pages: List[Tuple[int, str]]) -> set:
    """Lines that recur on most pages - running headers/footers, filing stamps.

    They are not clauses. Removing them stops page furniture such as "Exhibit
    10.1" or the counterparty's address from becoming a clause boundary.
    """
    if len(pages) < 4:
        return set()
    from collections import Counter

    counts: Counter = Counter()
    for _, text in pages:
        seen = set()
        for line in (text or "").splitlines():
            s = line.strip()
            if 3 <= len(s) <= 80:
                seen.add(s)
        for s in seen:
            counts[s] += 1
    threshold = max(4, int(len(pages) * 0.6))
    return {s for s, n in counts.items() if n >= threshold}


def _merge_noise_clauses(clauses: List[Dict]) -> List[Dict]:
    """Fold fragments with almost no content into the preceding clause.

    Over-segmentation produced hundreds of 1-3 word "clauses" (list items,
    address lines). Keeping only units with real content makes the classifier
    and the reviewer see meaningful provisions.
    """
    merged: List[Dict] = []
    for clause in clauses:
        alnum = sum(1 for ch in clause.get("body", "") if ch.isalnum())
        if alnum < 25 and merged:
            prev = merged[-1]
            prev["body"] = (prev["body"] + "\n" + clause["body"]).strip()
            prev["end_offset"] = max(
                prev.get("end_offset") or 0, clause.get("end_offset") or 0
            )
            if not prev.get("heading") and clause.get("heading"):
                prev["heading"] = clause["heading"]
            continue
        merged.append(clause)
    return merged


def extract_clauses(pages: List[Tuple[int, str]]) -> List[Dict]:
    """Split a document into clauses using heading detection + page attribution.

    Handles real-world contracts (including CUAD/SEC filings) where a single
    line can contain a numbered heading followed by its body text, and where
    SEC filing line numbers prefix the actual content.
    """
    # Nothing meaningful to segment (empty / scanned / corrupt document).
    # Returning a single fabricated "Document" clause here used to make a
    # failed extraction look like a successful analysis, so refuse instead.
    meaningful = sum(
        1 for _, text in pages for ch in (text or "") if ch.isalnum()
    )
    if meaningful < 40:
        return []

    repeated_lines = _repeated_page_lines(pages)
    clauses: List[Dict] = []
    current = {"clause_number": "", "heading": "", "body": "", "page_number": 1,
               "start_offset": 0, "end_offset": 0}
    char_offset = 0

    def flush():
        if current["body"].strip():
            clauses.append({
                "clause_number": current["clause_number"],
                "heading": current["heading"],
                "body": current["body"].strip(),
                "page_number": current["page_number"],
                "start_offset": current["start_offset"],
                "end_offset": current["end_offset"],
            })

    for page_num, page_text in pages:
        if not page_text:
            continue
        # Pre-split any line that embeds multiple section markers (common in
        # CUAD/SEC filings) so each section becomes its own clause candidate.
        raw_lines = page_text.split("\n")
        lines = []
        for rl in raw_lines:
            pieces = re.split(
                r"(?=\s+(?:Article|Section|Clause)\s+[IVXLCDM\d]+)",
                rl,
            )
            # Also split on numbered subsections embedded mid-line
            more = []
            for pc in pieces:
                sub = re.split(r"(?=\s+\d+\.\d+(?:\.\d+)?\.?\s+[A-Z])", pc)
                more.extend(sub)
            pieces = more
            for pc in pieces:
                if pc.strip() and pc.strip() not in repeated_lines:
                    lines.append(pc)

        page_start = char_offset
        page_offset = 0
        n_lines = len(lines)
        for li, raw in enumerate(lines):
            line = _strip_line_number(raw.strip())
            is_head, title = _is_heading(line)
            # Demote a heading candidate that is immediately followed by another
            # heading candidate with no body in between: this is a run of list
            # items (e.g. brand names in a SEC filing), not section headings.
            if is_head and li + 1 < n_lines:
                nxt = _strip_line_number(lines[li + 1].strip())
                nxt_head, _ = _is_heading(nxt)
                if nxt_head and not current["body"].strip():
                    is_head = False
                    title = ""
            inline_title, inline_rest = None, line
            if not is_head:
                inline_title, inline_rest = _split_inline_heading(line)
                if inline_title is not None:
                    is_head = True
                    title = inline_title

            if is_head and len(current["body"].strip()) > 80:
                flush()
                current = {
                    "clause_number": "",
                    "heading": title,
                    "body": inline_rest if inline_title is not None else "",
                    "page_number": page_num,
                    "start_offset": page_start + page_offset,
                    "end_offset": page_start + page_offset,
                }
                if inline_title is not None and inline_rest:
                    current["end_offset"] = page_start + page_offset + len(line)
                page_offset += len(raw) + 1
                continue

            if is_head and current["body"].strip() == "":
                if not current["heading"]:
                    current["heading"] = title
                    if inline_title is not None and inline_rest:
                        current["body"] = inline_rest
                        current["end_offset"] = page_start + page_offset + len(line)
                    page_offset += len(raw) + 1
                    continue

            if current["body"] == "" and not is_head and line:
                if page_num == 1 and len(line) < 120:
                    h, _ = _is_heading(line)
                    if h:
                        current["heading"] = line
            if line:
                if current["body"]:
                    current["body"] += "\n"
                current["body"] += line
            current["end_offset"] = page_start + page_offset + len(line)
            page_offset += len(raw) + 1
        char_offset = page_start + len(page_text)
    flush()

    # Fallback: if everything collapsed into one giant clause, try to split it
    # on inline numbered headings so the downstream classifier and risk engine
    # operate on clause-sized units instead of the whole contract.
    if len(clauses) <= 1 and pages:
        full_text = "\n\n".join(p[1] for p in pages)
        parts = re.split(
            r"(?=\n\s*(?:\d+(?:\.\d+)*\.?\s+[A-Z][A-Za-z].{0,60}\.\s))",
            full_text,
        )
        parts = [p.strip() for p in parts if p.strip() and len(p.strip()) > 80]
        if len(parts) > 1:
            clauses = []
            for i, part in enumerate(parts, start=1):
                first_line = part.split("\n", 1)[0].strip()
                first_line = _strip_line_number(first_line)
                h, _ = _is_heading(first_line)
                if not h:
                    it, _ = _split_inline_heading(first_line)
                    if it is not None:
                        h = True
                        first_line = it
                clauses.append({
                    "clause_number": str(i),
                    "heading": (first_line if h else "")[:120],
                    "body": part,
                    "page_number": 1,
                    "start_offset": 0,
                    "end_offset": len(part),
                })

    clauses = _merge_noise_clauses(clauses)
    for i, c in enumerate(clauses, start=1):
        if not c["clause_number"]:
            c["clause_number"] = f"{i}"
    # Optional second segmenter (default "heading" keeps the current paper
    # numbers; "fine" splits long sections into ~400-character pieces).
    if segmenter_mode() == "fine":
        clauses = split_clauses_fine(clauses)
    # Experimental post-pass (off by default). It adds nested items, secondary
    # categories, marker spans and section ids; it does not change existing
    # fields or the body text.
    if _segmentation_v2_enabled():
        try:
            from app.services.ai.segmentation import refine_segments

            clauses = refine_segments(clauses, pages)
        except Exception:  # never break extraction because of an experiment
            pass
    return clauses


def _segmentation_v2_enabled() -> bool:
    import os

    return os.environ.get("FEATURE_SEGMENTATION_V2", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }


# ---------------------------------------------------------------------------
# Second segmenter: SEGMENTER=heading (default) | fine
# ---------------------------------------------------------------------------

FINE_TARGET_CHARS = 400
FINE_HARD_MAX_CHARS = 800


def segmenter_mode() -> str:
    """Return the configured segmenter, ``heading`` (default) or ``fine``."""
    import os

    value = os.environ.get("SEGMENTER", "heading").strip().lower()
    return "fine" if value == "fine" else "heading"


def _fine_boundaries(text: str) -> List[int]:
    """Candidate cut positions: blank lines, numbered sub-items, sentences."""
    bounds: set = set()
    # Blank-line paragraphs (cut after the newline run).
    for match in re.finditer(r"\n\s*\n+", text):
        bounds.add(match.end())
    # Numbered or lettered sub-items at the start of a line (1.1, (a), (i), 2)).
    for match in re.finditer(
        r"(?:^|\n)[ \t]*(?=(?:\d+(?:\.\d+)+|\d+\)|\([a-z0-9]{1,4}\)|[a-z]\))[ \t]+\S)",
        text,
    ):
        pos = match.end()
        # Skip the leading newline/spaces so the marker starts the new piece.
        bounds.add(pos)
    # Sentence boundaries: after . ! ? followed by whitespace.
    for match in re.finditer(r"[.!?][\"')\]]*\s+", text):
        bounds.add(match.end())
    # Clause-list semicolons at end of line or followed by a space.
    for match in re.finditer(r";\s+", text):
        bounds.add(match.end())
    return sorted(b for b in bounds if 0 < b < len(text))


def split_text_fine(text: str, target: int = FINE_TARGET_CHARS,
                    hard_max: int = FINE_HARD_MAX_CHARS) -> List[Tuple[int, int]]:
    """Partition ``text`` into contiguous ``(start, end)`` pieces.

    Pieces cover the text exactly (``text[a:b]`` joined in order equals
    ``text``). Each piece is at most ``hard_max`` characters; pieces are packed
    toward ``target``. The function is deterministic; a piece of at most
    ``target`` characters is returned unchanged by a second pass.
    """
    if not text:
        return []
    bounds = _fine_boundaries(text)
    pieces: List[Tuple[int, int]] = []
    start = 0
    n = len(text)
    while start < n:
        remaining = n - start
        if remaining <= target:
            pieces.append((start, n))
            break
        # Largest boundary that fits within the target.
        in_target = [b for b in bounds if start < b <= start + target]
        if in_target:
            cut = max(in_target)
        else:
            # No natural boundary: allow a slightly longer piece up to hard_max.
            in_hard = [b for b in bounds if start + target < b <= start + hard_max]
            if in_hard:
                cut = min(in_hard)
            else:
                cut = text.rfind(" ", start + 1, start + target + 1)
                if cut <= start:
                    cut = min(start + target, n)
        if cut <= start:
            cut = min(start + target, n)
        pieces.append((start, cut))
        start = cut
    return pieces


def split_clauses_fine(clauses: List[Dict]) -> List[Dict]:
    """Split long coarse clauses into pieces of near 400 characters.

    Parent heading, page and offsets are kept on every piece. A piece keeps
    ``start_offset + local_start`` and ``start_offset + local_end`` so a finding
    still cites the parent clause and page. Clauses already produced by this
    segmenter (``segmenter == "fine"``) are not split again, which makes the
    pass idempotent. Pathological bodies (for example a single 150,000-character
    run with no punctuation) are cut at the hard maximum.
    """
    out: List[Dict] = []
    for clause in clauses:
        body = clause.get("body") or ""
        if clause.get("segmenter") == "fine" or len(body) <= FINE_TARGET_CHARS:
            out.append(clause)
            continue
        parent_number = clause.get("clause_number") or ""
        parent_start = clause.get("start_offset")
        pieces = split_text_fine(body)
        for index, (a, b) in enumerate(pieces, start=1):
            piece = dict(clause)
            piece["body"] = body[a:b]
            piece["clause_number"] = (
                f"{parent_number}.{index}" if parent_number else f"{index}"
            )
            piece["heading"] = clause.get("heading") or ""
            piece["parent_heading"] = clause.get("heading") or ""
            piece["parent_clause_number"] = parent_number or None
            piece["segmenter"] = "fine"
            if parent_start is not None:
                piece["start_offset"] = int(parent_start) + a
                piece["end_offset"] = int(parent_start) + b
            out.append(piece)
    return out


_ML_ENGINE = None


def _ml_clause_engine():
    """Load the optional CUAD-trained classifier once, or return ``None``.

    Imported lazily so a checkout without the artifact (and without scikit-learn
    serving dependencies) behaves exactly as before.
    """
    global _ML_ENGINE
    if _ML_ENGINE is None:
        try:
            from app.services.ai.ml_clause_classifier import ml_clause_classifier

            _ML_ENGINE = ml_clause_classifier
        except Exception:
            _ML_ENGINE = False
    return _ML_ENGINE or None


def prototype_scores(body: str) -> Dict[str, float]:
    """Return ``t(c)`` for every prototype category.

    ``t`` is the cosine similarity between the hashed TF-IDF vector of the body
    and the category prototype, rescaled from [-1, 1] to [0, 1] so it can be
    fused with the rule score.  Keeping the per-category scores (rather than
    only the argmax) is what the fused classifier in Eq. 1 needs.
    """
    _ensure_prototypes()
    if not body or len(body.strip()) < MIN_PROTOTYPE_CHARS:
        return {cat: 0.0 for cat in CATEGORY_PROTOTYPES}
    vec = encode([body])[0]
    scores: Dict[str, float] = {}
    for cat, pvec in _PROTO_VECS.items():
        cos = float(np.dot(vec, pvec))
        scores[cat] = max(0.0, min(1.0, (cos + 1.0) / 2.0))
    return scores


def classify_clause_hybrid(
    body: str,
    weight_rule: float = HYBRID_WEIGHT_RULE,
    weight_prototype: float = HYBRID_WEIGHT_PROTOTYPE,
    threshold: float = HYBRID_THRESHOLD,
) -> Tuple[str, float, bool]:
    """Fused rule + prototype classifier, ``S(c) = wr*r(c) + wt*t(c)``.

    Returns ``(category, score, flagged)``.  ``flagged`` means the best fused
    score fell below ``threshold``, i.e. the clause would be sent to a human
    reviewer instead of being auto-labelled.  The category is still returned
    (its argmax) so callers and evaluation can inspect the forced choice; the
    flag is what carries the abstention.

    This is the classifier configuration the paper describes.  It is measured
    by ``scripts/calibrate_cuad_classifier.py``; the CUAD-trained model remains
    the served default because it scores higher on the same test split.
    """
    stripped = body.strip() if body else ""
    if len(stripped) < MIN_PROTOTYPE_CHARS:
        return "boilerplate", 0.0, True

    rules = rule_scores(stripped)
    protos = prototype_scores(stripped)

    best_cat = "boilerplate"
    best_score = -1.0
    for cat in CATEGORY_PROTOTYPES:
        score = weight_rule * rules.get(cat, 0.0) + weight_prototype * protos.get(cat, 0.0)
        if score > best_score:
            best_score = score
            best_cat = cat
    return best_cat, float(best_score), bool(best_score < threshold)


def classify_rules_only(body: str) -> Tuple[str, float]:
    """Ablation: the rule signal on its own, no prototypes and no model."""
    stripped = body.strip() if body else ""
    if len(stripped) < MIN_PROTOTYPE_CHARS:
        return "boilerplate", 0.0
    rules = rule_scores(stripped)
    best_cat = max(rules, key=lambda c: (rules[c], c))
    return best_cat, rules[best_cat]


def classify_clause_prototype(body: str) -> Tuple[str, float]:
    """Classify using only the hand-written prototype sentences.

    Kept as a separate entry point because it is the ablation baseline: the
    CUAD evaluation scores this function against the trained model, and the
    comparison is only valid if the baseline cannot see the trained model.
    """
    _ensure_prototypes()
    if not body or len(body.strip()) < 20:
        return "boilerplate", 0.0
    vec = encode([body])[0]
    best_cat = "boilerplate"
    best_score = -1.0
    for cat, pvec in _PROTO_VECS.items():
        s = float(np.dot(vec, pvec))
        if s > best_score:
            best_score = s
            best_cat = cat
    confidence = max(0.0, min(1.0, (best_score + 1.0) / 2.0))
    return best_cat, confidence


def classify_clause(body: str) -> Tuple[str, float]:
    """Classify a clause body, preferring the CUAD-trained model when present.

    The supervised model only covers the categories CUAD annotates; anything it
    confidently calls ``other`` falls through to the prototype classifier, so
    the return value is always one of ``CATEGORIES``.
    """
    engine = _ml_clause_engine()
    if engine is not None and engine.is_available and body and len(body.strip()) >= MIN_PROTOTYPE_CHARS:
        prediction = engine.predict(body)
        if prediction is not None:
            category, probability = prediction
            if (
                category != "other"
                and category in CATEGORY_PROTOTYPES
                and probability >= engine.threshold
            ):
                return category, probability
    # Training-free path: fused rule + prototype score, or, when the fusion
    # itself abstains, the prototype label it was built from.
    fused_category, fused_score, _flagged = classify_clause_hybrid(body)
    if fused_category != "boilerplate" and fused_score > 0.0:
        return fused_category, fused_score
    return classify_clause_prototype(body)


def classify_clause_detailed(body: str) -> Dict:
    """Classify a clause and report *where the label came from*.

    The extra fields are what the review workflow needs and what a bare
    ``(category, confidence)`` tuple cannot express:

    * ``source`` - ``ml`` (supervised CUAD model), ``hybrid`` (rule + prototype
      fusion, used when the model is unavailable or answers ``other``) or
      ``prototype`` (last-resort cosine label);
    * ``supported`` - True when the category is one CUAD actually annotates;
      a label outside that set is a taxonomy fallback, not a model prediction;
    * ``needs_review`` - low confidence, an unsupported model answer, or a
      flagged fusion, i.e. the cases a human should confirm;
    * ``model_category`` - what the supervised model would have said, kept for
      feedback even when the served label came from the fallback.

    ``confidence`` is the classifier's own score. It says nothing about legal
    risk severity; that is decided by the risk engine from the clause text.
    """
    stripped = body.strip() if body else ""
    if len(stripped) < MIN_PROTOTYPE_CHARS:
        return {
            "category": "boilerplate",
            "confidence": 0.0,
            "source": "prototype",
            "supported": False,
            "needs_review": True,
            "model_category": None,
            "model_confidence": None,
        }

    engine = _ml_clause_engine()
    model_category = None
    model_confidence = None

    if engine is not None and engine.is_available and len(stripped) >= MIN_PROTOTYPE_CHARS:
        prediction = engine.predict(stripped)
        if prediction is not None:
            model_category, model_confidence = prediction
            supported = model_category != "other" and model_category in CATEGORY_PROTOTYPES
            if supported and model_confidence >= engine.threshold:
                return {
                    "category": model_category,
                    "confidence": float(model_confidence),
                    "source": "ml",
                    "supported": True,
                    "needs_review": float(model_confidence) < 0.60,
                    "model_category": model_category,
                    "model_confidence": float(model_confidence),
                }

    fused_category, fused_score, flagged = classify_clause_hybrid(stripped)
    if fused_score > 0.0:
        return {
            "category": fused_category,
            "confidence": float(fused_score),
            "source": "hybrid",
            "supported": fused_category in CATEGORY_PROTOTYPES
            and fused_category not in {"boilerplate"},
            "needs_review": bool(flagged) or fused_score < 0.45 or model_category == "other",
            "model_category": model_category,
            "model_confidence": model_confidence,
        }

    category, confidence = classify_clause_prototype(stripped)
    return {
        "category": category,
        "confidence": confidence,
        "source": "prototype",
        "supported": False,
        "needs_review": True,
        "model_category": model_category,
        "model_confidence": model_confidence,
    }


def classify_clauses_detailed_batch(clauses: List[Dict]) -> List[Dict]:
    return [classify_clause_detailed(c["body"]) for c in clauses]


def classify_clauses_batch(clauses: List[Dict]) -> List[Tuple[str, float]]:
    return [classify_clause(c["body"]) for c in clauses]
