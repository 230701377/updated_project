"""Task I-2: SEGMENTER=heading (default) | fine."""
from app.services.ai.clauses import (
    FINE_HARD_MAX_CHARS,
    FINE_TARGET_CHARS,
    extract_clauses,
    segmenter_mode,
    split_clauses_fine,
)
from app.services.ai.risk import detect_risks


def _coarse():
    body = (
        "1.1 The Supplier shall provide the services with reasonable care and skill. "
        "1.2 Customer shall pay each invoice within thirty days. "
        "1.3 Vendor's liability under this Agreement shall be unlimited and uncapped. "
        "1.4 Each party shall keep the other party's information confidential. "
    ) * 20
    return [{
        "clause_number": "1", "heading": "General Terms", "body": body,
        "page_number": 7, "start_offset": 100, "end_offset": 100 + len(body),
    }]


def test_default_segmenter_is_heading(monkeypatch):
    monkeypatch.delenv("SEGMENTER", raising=False)
    assert segmenter_mode() == "heading"
    clauses = extract_clauses([(1, "MASTER SERVICES AGREEMENT\n\n" + "The parties agree as follows. " * 40)])
    assert all(not c.get("segmenter") for c in clauses)


def test_fine_keeps_parent_page_heading_and_offsets(monkeypatch):
    monkeypatch.setenv("SEGMENTER", "fine")
    clauses = [{
        "clause_number": "1", "heading": "General Terms",
        "body": "A sentence about the services. " * 60,
        "page_number": 7, "start_offset": 100, "end_offset": 100 + 32 * 60,
    }]
    out = split_clauses_fine(clauses)
    assert len(out) > 1
    for piece in out:
        assert piece["page_number"] == 7
        assert piece["heading"] == "General Terms"
        assert piece["parent_heading"] == "General Terms"
        assert piece["parent_clause_number"] == "1"
        assert piece["segmenter"] == "fine"
        assert piece["start_offset"] >= 100
        assert piece["end_offset"] <= clauses[0]["end_offset"]
        assert piece["end_offset"] - piece["start_offset"] == len(piece["body"])
        assert len(piece["body"]) <= FINE_HARD_MAX_CHARS
    assert "".join(p["body"] for p in out) == clauses[0]["body"]


def test_fine_does_not_lose_or_duplicate_text():
    text = (
        "Section 1.1 First item has a sentence here. (a) sub item one; (b) sub item two.\n\n"
        "Second paragraph with more words and a clause. " * 25
    )
    pieces = split_clauses_fine([{
        "clause_number": "2", "heading": "X", "body": text,
        "page_number": 1, "start_offset": 0, "end_offset": len(text),
    }])
    assert "".join(p["body"] for p in pieces) == text
    assert len(pieces) > 1


def test_fine_caps_pathological_clause():
    # A 158,831-character run with no spaces or punctuation (the Task H worst case).
    body = "x" * 158831
    pieces = split_clauses_fine([{
        "clause_number": "9", "heading": "Giant", "body": body,
        "page_number": 1, "start_offset": 0, "end_offset": len(body),
    }])
    assert len(pieces) == (158831 + FINE_HARD_MAX_CHARS - 1) // FINE_HARD_MAX_CHARS or all(
        len(p["body"]) <= FINE_HARD_MAX_CHARS for p in pieces)
    assert all(len(p["body"]) <= FINE_HARD_MAX_CHARS for p in pieces)
    assert "".join(p["body"] for p in pieces) == body


def test_fine_is_idempotent(monkeypatch):
    clauses = _coarse()
    once = split_clauses_fine(clauses)
    twice = split_clauses_fine(once)
    assert once == twice
    assert all(len(p["body"]) <= FINE_TARGET_CHARS or p.get("segmenter") == "fine" for p in once)
    # extract_clauses is deterministic under the same setting
    monkeypatch.setenv("SEGMENTER", "fine")
    text = ("MASTER SERVICES AGREEMENT\n\n1. GENERAL\n" + "The parties agree as follows. " * 80)
    assert extract_clauses([(1, text), (2, text)]) == extract_clauses([(1, text), (2, text)])


def test_findings_still_cite_the_right_clause_text_and_page():
    body = ("Introductory words about the parties. " * 20 +
            "Vendor's liability under this Agreement shall be unlimited and uncapped. " +
            "Closing words about notices. " * 20)
    clauses = split_clauses_fine([{
        "clause_number": "4", "heading": "Liability", "body": body,
        "page_number": 12, "start_offset": 0, "end_offset": len(body),
    }])
    clause_dicts = [dict(c, category="limitation_of_liability") for c in clauses]
    findings = detect_risks(clause_dicts)
    unlimited = [f for f in findings if f.finding_type == "unlimited_liability"]
    assert unlimited
    finding = unlimited[0]
    assert finding.source_page == 12
    snippet = (finding.source_excerpt or "")[:40]
    assert snippet
    assert any(snippet in c["body"] and c["page_number"] == finding.source_page for c in clauses)
    ev = finding.clause_evidence
    assert ev and ev["page"] == 12 and ev["heading"] == "Liability"
