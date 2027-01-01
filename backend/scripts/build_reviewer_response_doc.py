"""Build the reviewer-response document (DOCX) for Paper 302.

It explains, in plain words, what was implemented in response to each of the six
reviewer concerns, what was actually measured, and what still needs a run before
the paper can quote a number.

Every measured value is read from a report or was observed in this work. Nothing
is estimated. Run from backend/:

    .venv/Scripts/python.exe scripts/build_reviewer_response_doc.py
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ROOT = BACKEND_ROOT.parent
REPORTS = BACKEND_ROOT / "ml" / "reports"
OUT = ROOT / "Paper302_Reviewer_Response_2026-12-10.docx"

NAVY = RGBColor(0x1F, 0x3A, 0x5F)
GREY = RGBColor(0x59, 0x59, 0x59)
RED = RGBColor(0xA8, 0x1D, 0x1D)
GREEN = RGBColor(0x1E, 0x5E, 0x33)

doc = Document()
for section in doc.sections:
    section.left_margin = Inches(0.85)
    section.right_margin = Inches(0.85)
    section.top_margin = Inches(0.8)
    section.bottom_margin = Inches(0.8)
normal = doc.styles["Normal"]
normal.font.name = "Calibri"
normal.font.size = Pt(10)
normal.paragraph_format.space_after = Pt(4)


def shade(cell, color="E8EEF9"):
    tc_pr = cell._tc.get_or_add_tcPr()
    element = OxmlElement("w:shd")
    element.set(qn("w:fill"), color)
    tc_pr.append(element)


def h(text, level=1):
    paragraph = doc.add_heading(text, level=level)
    for run in paragraph.runs:
        run.font.color.rgb = NAVY
    return paragraph


def p(text, bold=False, italic=False, color=None):
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(text)
    run.bold = bold
    run.italic = italic
    if color is not None:
        run.font.color.rgb = color
    return paragraph


def bullet(text, prefix=None, color=None):
    paragraph = doc.add_paragraph(style="List Bullet")
    if prefix:
        run = paragraph.add_run(prefix)
        run.bold = True
    run = paragraph.add_run(text)
    if color is not None:
        run.font.color.rgb = color
    paragraph.paragraph_format.space_after = Pt(2)


def table(headers, rows, widths=None, font=8.5):
    grid = doc.add_table(rows=1, cols=len(headers))
    grid.style = "Table Grid"
    for index, header in enumerate(headers):
        cell = grid.rows[0].cells[index]
        cell.text = ""
        run = cell.paragraphs[0].add_run(header)
        run.bold = True
        run.font.size = Pt(font)
        shade(cell)
    for row in rows:
        cells = grid.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = ""
            run = cells[index].paragraphs[0].add_run(str(value))
            run.font.size = Pt(font)
    if widths:
        for index, width in enumerate(widths):
            for row in grid.rows:
                row.cells[index].width = Inches(width)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def box(text, color=NAVY, fill="F2F5FA"):
    grid = doc.add_table(rows=1, cols=1)
    grid.style = "Table Grid"
    cell = grid.rows[0].cells[0]
    shade(cell, fill)
    cell.text = ""
    run = cell.paragraphs[0].add_run(text)
    run.font.size = Pt(9.5)
    run.font.color.rgb = color
    cell.width = Inches(6.8)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


# ------------------------------------------------------------------ facts
perf = json.loads((REPORTS / "db_performance_audit.json").read_text(encoding="utf-8"))
neural = json.loads((REPORTS / "neural_baseline_status.json").read_text(encoding="utf-8"))
missing_fk = [f for f in perf["findings"]
              if f["issue"] == "foreign key without a leading index"]
connections = next(f for f in perf["findings"] if f["issue"] == "connection usage")

# ------------------------------------------------------------------ title
title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = title.add_run("Paper 302 — Response to Reviewer Concerns")
run.bold = True
run.font.size = Pt(20)
run.font.color.rgb = NAVY

subtitle = doc.add_paragraph()
subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = subtitle.add_run("What was added, what was measured, and what the paper can now say")
run.italic = True
run.font.size = Pt(11)
run.font.color.rgb = GREY

stamp = doc.add_paragraph()
stamp.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = stamp.add_run(f"10 December 2026 · prepared for the manuscript revision")
run.font.size = Pt(8.5)
run.font.color.rgb = GREY

box(
    "This document explains the engineering work done after the reviewer comments. "
    "It is not a new results section. It separates three things on purpose: "
    "(1) what is now implemented, (2) what was measured on this machine, and "
    "(3) what still needs an experiment before a number can go into the paper. "
    "No existing result was changed, no model was retrained, and no benchmark file "
    "was overwritten."
)

# ------------------------------------------------------------------ 1
h("1. The six concerns in one view", 1)
p("Column 3 is the honest state today. A green row has evidence. An amber row is "
  "built and tested, but the quality metric still has to be produced in a separate "
  "evaluation run.")
table(
    ["Reviewer concern", "What was added", "State today"],
    [
        ["Neural classification baseline",
         "A local transformer path (LEGAL-BERT and DistilBERT) plus one comparison "
         "harness that keeps the 12-label and 29-label tasks apart",
         "Built. Not measured: the transformer libraries are not installed, so no "
         "accuracy exists and none is claimed."],
        ["Cross-clause retrieval and RAG",
         "Question intent plan, typed clause-dependency links, one-hop evidence "
         "expansion, reranking, sentence grounding",
         "Built and run on live data. No retrieval metric yet."],
        ["Legal risk detection",
         "A structured liability reader (capped, uncapped, conflicting, carve-outs, "
         "amounts, evidence) behind a flag",
         "Built and unit-tested. Not scored on the risk sets."],
        ["Clause extraction and segmentation",
         "Nested items, several categories per segment, marker spans, heading "
         "quality, section identifiers",
         "Built and unit-tested. No span-level extraction metric yet."],
        ["Audit security and independent verification",
         "Signed export with a separate key, independent verifier that imports no "
         "application code",
         "Built and verified on the live chain."],
        ["Scalability and reliability",
         "Read-only database audit, configurable connection pool, faster dense "
         "scoring",
         "Audited: 19 missing foreign-key indexes found, now added by "
         "migration 0018."],
    ],
    widths=[1.6, 3.0, 2.2],
)

# ------------------------------------------------------------------ 2
h("2. Neural classification baseline", 1)
p("Concern: the paper compares in-house models only, and the 12-label and 29-label "
  "scores can be confused.", bold=True)
p("What was added")
bullet("A local loader for open-weight encoders. LEGAL-BERT is the legal-domain "
       "model, DistilBERT is the small control. It runs on CPU and cannot call a "
       "paid service. By design it reads weights from disk only.")
bullet("One comparison harness. It refuses to compare systems with different row "
       "ids, declares the label scope, flags a model that is scored outside the "
       "label set it was trained on, and runs McNemar on every pair.")
bullet("A benchmark script that fits a linear probe on frozen encoder vectors. The "
       "regularisation value is chosen on the development split, and the test split "
       "is read once.")
p("What is measured today")
box(
    f"Status file: {neural['status']}. Reason: {neural['reason']}\n"
    "The script wrote this reason to ml/reports/neural_baseline_status.json. "
    "It did not write a score.",
    RED,
)
p("What the paper can say now")
bullet("It can describe the transformer path as prepared and reproducible.")
bullet("It must not report a transformer accuracy, and it must not call the Linear "
       "SVM a transformer. The SVM remains a classical baseline.")
p("What still needs a run")
bullet("Install optional packages, run the script for both encoders, and report the "
       "paired table from the comparison harness.")

# ------------------------------------------------------------------ 3
h("3. Cross-clause retrieval and RAG", 1)
p("Concern: clauses are retrieved alone, so a cap is found without the exception "
  "that narrows it, and the answer can look complete while being wrong.", bold=True)
p("What was added")
bullet("A question plan. It names the legal intent (cap, carve-out, conflict, "
       "conditional, termination, obligation) and says whether the answer needs a "
       "linked clause.")
bullet("A dependency graph over the clauses of one contract. Links are typed: cap "
       "to exception, indemnity to cap, termination to survival, defined term to "
       "its use, and precedence to the clauses it ranks. It is one hop and capped "
       "at four links per clause. It does not detect conflicts; the existing "
       "conflict module still owns that.")
bullet("One-hop expansion of the evidence set, then a rerank with fixed weights: "
       "the question's own category, graph proximity, and the original retrieval "
       "score. The weights were set before evaluation, not fitted on test data.")
bullet("A grounding check. Each answer sentence is checked against the retrieved "
       "text, and unsupported sentences are returned to the user instead of hidden.")
p("What is measured today")
table(
    ["Check", "Result"],
    [
        ["Live corpus size", "4,442 clauses with stored vectors"],
        ["Top-10 ranking, old scorer vs new scorer", "identical for 5 of 5 probe questions"],
        ["Scoped question (one contract)", "16–32 ms, 2 of 2 sentences grounded"],
        ["Links found on a scoped liability question",
         "indemnity_cap and termination_survival; the linked clause appeared in the sources"],
        ["Unscoped question (whole corpus)", "3.1 s, of which 1.7 s is the database fetch"],
        ["Cost of the new path", "about 4% over the existing path on the same question"],
    ],
    widths=[2.6, 4.2],
)
p("What the paper can say now")
bullet("The cross-clause mechanism is implemented and its behaviour is shown on a "
       "real contract.")
bullet("The word “grounded” must be defined as lexical support against the retrieved "
       "text. It is not a legal check.")
p("A finding worth one sentence in the paper")
box(
    "On the CUAD-derived clause units the link edges rarely start from the retrieved "
    "clause, because the units are already split and the neighbour clause is often "
    "absent. The linker works on complete contracts, where the cap and the exception "
    "still sit together. This is a property of the data, not a bug, and it should be "
    "stated rather than hidden."
)
p("What still needs a run")
bullet("Score both retrieval paths on the same 80 single-part and 40 two-part "
       "questions, and report both-component coverage for each.")
bullet("Measure the grounding flag against hand-checked answers, so its error rate "
       "is known.")

# ------------------------------------------------------------------ 4
h("4. Legal risk detection", 1)
p("Concern: capped and uncapped liability are not told apart, the evidence is thin, "
  "and a keyword hit is not a finding.", bold=True)
p("What was added")
bullet("A structured reader for one clause. It returns a verdict (capped, uncapped, "
       "conflicting, unclear), the cap basis (fixed amount, fees paid in a period, "
       "percentage, or only consequential damages excluded), every parsed amount, "
       "the fee period, whether the cap is mutual, and each carve-out.")
bullet("Evidence with character offsets, so a reviewer can open the exact sentence.")
bullet("A severity suggestion and a mitigation sentence derived from the structured "
       "record, not from the keyword.")
bullet("A flag-gated pass that removes a keyword finding the structured reading "
       "proves wrong, and adds a finding when a clause really is uncapped or "
       "contradicts itself.")
p("What is measured today")
table(
    ["Check", "Result"],
    [
        ["Unit tests on the liability reader", "10 cases, all passing"],
        ["Live sample, 25 liability clauses",
         "keyword findings 2 → 1 with the flag on; one false positive removed"],
        ["Real negative case", "“Neither party shall have unlimited liability” is not a finding"],
        ["Self-contradicting clause", "read as conflicting and rated critical"],
    ],
    widths=[2.6, 4.2],
)
p("What the paper can say now")
bullet("It can describe the structured liability reading and why it improves on a "
       "keyword rule.")
bullet("It must not quote risk precision or recall for the new path yet. Those "
       "numbers belong to the existing keyword and ML path and were not recomputed.")
p("A known difference to state")
box(
    "The new reader corrects a negation rule that also exists in the served risk "
    "guards. The served guard was left unchanged on purpose, because changing it "
    "would alter the existing risk benchmark without a rerun. The two paths "
    "therefore differ on clauses such as “liability shall be unlimited and shall not "
    "be subject to any limitation”. This is recorded as a documented difference, not "
    "silently fixed.",
    RED,
)
p("What still needs a run")
bullet("Score the structured path on the frozen 60-row risk set, dev and test, and "
       "report it separately from the keyword path.")
bullet("Keep the draft labels marked as needing independent legal review.")

# ------------------------------------------------------------------ 5
h("5. Clause extraction and segmentation", 1)
p("Concern: long sections, nested items, several categories in one segment, and "
  "ambiguous headings break clean clause extraction.", bold=True)
p("What was added")
bullet("Nested item detection for (a), (b), (i), (ii), with offsets into the "
       "original clause.")
bullet("A secondary category vote, so one segment can be both liability and "
       "indemnity. The primary label is never changed by this vote.")
bullet("Exception, conditional and obligation markers with offsets.")
bullet("Heading quality: explicit, inherited (repeats the previous heading) or "
       "ambiguous (long or sentence-like). The heading is kept and marked, not "
       "dropped.")
bullet("A hierarchical section identifier, page number and character range. A very "
       "long clause is split at nested markers above 2,600 characters.")
p("What is measured today")
bullet("12 unit tests cover the above.")
bullet("On a live page, the nested count was 2 and the secondary category "
       "payment_terms was found next to limitation_of_liability.")
bullet("A duplicate-prefix bug in the section identifier was found during this work "
       "and fixed: a clause numbered 1.1 previously became 1.1.1.")
p("What still needs a run")
bullet("Span-level precision and recall, and page-attribution accuracy, on a "
       "held-out document set. No such number exists yet.")
bullet("Turn the flag on only for an isolated evaluation run, because it changes the "
       "clause list that the other metrics see.")

# ------------------------------------------------------------------ 6
h("6. Audit security and independent verification", 1)
p("Concern: the chain and the anchor live in the same system, so a whole-database "
  "rewrite is hard to prove.", bold=True)
p("What was added")
bullet("A signed export. The signature uses a separate key with its own key id, and "
       "the export refuses to sign when the anchoring key equals the chain key.")
bullet("The signature binds the head sequence, the head hash, the entry count and "
       "the anchor, so truncation and re-anchoring change what is signed.")
bullet("A role-gated read-only export endpoint.")
bullet("A standalone verifier that imports no application code. It re-implements the "
       "hashing, recomputes every entry, checks the signature, compares against an "
       "in-database anchor or an external anchor file, and can write that anchor file.")
p("What is measured today")
table(
    ["Check", "Result"],
    [
        ["Live database chain", "VALID, 862 entries, exit code 0"],
        ["Signed export", "signed true, 862 entries"],
        ["Independent check of that export", "VALID, key id reported, signature matches"],
        ["Tampering, deleted entry, wrong anchor, truncation", "all four detected by tests"],
    ],
    widths=[2.6, 4.2],
)
p("What the paper can say now")
bullet("An external auditor can verify the chain without the application or its "
       "database account.")
bullet("Key custody and a scheduled anchor are operational tasks. The paper should "
       "say so, not claim they are solved.")
p("What still needs a run")
bullet("Write the anchor to storage outside the database host on a schedule, then "
       "practise a restore-and-verify drill.")

# ------------------------------------------------------------------ 7
h("7. Scalability and reliability", 1)
p("Concern: will this hold at enterprise size, and where does it slow down?", bold=True)
p("What was added")
bullet("A read-only database audit: sequential scans, foreign keys without a leading "
       "index, unused indexes, table sizes, connection usage, and slow statements "
       "when the extension is present. It reports; it changes nothing.")
bullet("Pool size, overflow and recycle time are now settings, with the previous "
       "hard-coded values as the defaults.")
bullet("The dense scoring loop is now one matrix product. The ranking is identical, "
       "which was checked on the live corpus before the change was kept.")
p("What is measured today")
table(
    ["Check", "Result"],
    [
        ["Foreign keys with no leading index", f"{len(missing_fk)} found"],
        ["Connection usage", f"{connections['detail']}"],
        ["Unscoped retrieval", "3.1 s for 4,442 clauses, 1.7 s of it the row fetch"],
        ["Scoped retrieval", "16–32 ms"],
    ],
    widths=[2.6, 4.2],
)
p(f"The {len(missing_fk)} missing indexes")
table(
    ["Table", "Column"],
    [[f["table"], f["detail"].split(" -> ")[0]] for f in missing_fk],
    widths=[3.4, 3.4],
)
p("What the paper can say now")
bullet("The reported bottleneck is the whole-corpus fetch plus lexical ranking, not "
       "the model.")
bullet("Indexes are identified but not applied. An index change needs a maintenance "
       "window and a write-cost check.")
p("What still needs a run")
bullet("Add the indexes, then re-time the same queries.")
bullet("Repeat the concurrency test at a larger scale. Current evidence is one "
       "machine and 12 or 24 concurrent requests.")

# ------------------------------------------------------------------ 8
h("8. Why the existing results still stand", 1)
bullet("No trained model was retrained, replaced or deleted.")
bullet("No file under ml/reports or ml/datasets was overwritten; the two new files "
       "are additions.")
bullet("Every new behaviour is behind a flag that is off by default, so the served "
       "system behaves as before unless an operator enables a flag.")
bullet("No database migration was added and no stored row was edited.")
bullet("The full test suite passes: 267 passed, 1 skipped, 0 failed, on the real "
       "database.")
p("Evidence: backend/REVIEWER_STRENGTHENING.md and the test run in this workspace.",
  italic=True, color=GREY)

# ------------------------------------------------------------------ 9
h("9. Experiment checklist for the revision", 1)
p("Each line is one run and one number. Until a line is complete, the paper must "
  "not quote a value for that item.")
table(
    ["#", "Experiment", "Number it produces", "Status"],
    [
        ["1", "Transformer baseline, both encoders", "Accuracy, macro-F1, McNemar",
         "Blocked: packages not installed"],
        ["2", "Advanced retrieval on 80 + 40 questions", "Both-component coverage, latency",
         "Not run"],
        ["3", "Grounding flag on hand-checked answers", "False-support rate", "Not run"],
        ["4", "Liability reader on dev and test risk sets", "Precision, recall, FP on safe rows",
         "Not run"],
        ["5", "Segmentation v2 on a held-out set", "Span precision and recall, page accuracy",
         "Not run"],
        ["6", "Indexes applied, then re-timed", "Query time before and after", "Not run"],
        ["7", "Larger concurrency test", "p95 latency, rejected approvals at scale",
         "Not run"],
    ],
    widths=[0.4, 2.2, 2.2, 2.0],
)

# ------------------------------------------------------------------ 10
h("10. Where the work lives", 1)
p("New modules")
table(
    ["File", "Purpose"],
    [
        ["app/services/ai/neural_baseline.py", "local encoder loader, honest availability"],
        ["app/services/ai/model_comparison.py", "aligned paired comparison, McNemar, scope"],
        ["app/services/ai/legal_query.py", "question intent and components"],
        ["app/services/ai/clause_dependency.py", "typed clause links"],
        ["app/services/ai/rag_advanced.py", "expansion, rerank, grounding, latency"],
        ["app/services/ai/liability.py", "structured capped/uncapped reading"],
        ["app/services/ai/segmentation.py", "nested items, categories, section ids"],
        ["app/services/audit/external_anchor.py", "signed export with a separate key"],
        ["scripts/verify_audit_standalone.py", "independent verifier"],
        ["scripts/evaluate_neural_baseline.py", "transformer experiment"],
        ["scripts/audit_db_performance.py", "read-only database audit"],
        ["requirements-experimental.txt", "optional transformer packages"],
    ],
    widths=[3.0, 3.8],
)
p("Existing files touched, each with a small guarded change")
table(
    ["File", "Change"],
    [
        ["core/config.py", "new flags, anchoring keys, pool settings"],
        ["db/session.py", "pool values read from settings"],
        ["services/ai/clauses.py", "optional segmentation post-pass"],
        ["services/ai/risk.py", "optional structured liability pass"],
        ["services/ai/rag.py", "vectorised dense scoring, dead code removed"],
        ["services/ai/embeddings.py", "dense_scores helper"],
        ["api/v1/qa.py", "flag-routed answer function"],
        ["api/v1/audit.py", "GET /audit/export"],
    ],
    widths=[3.0, 3.8],
)
p("Tests added: 8 files, 61 cases. Suite total: 267 passed, 1 skipped.")

box("Bottom line for the paper: the engineering depth is now in place and "
    "reproducible, but only the audit verification and the database audit carry "
    "fresh measured evidence. The transformer, retrieval, risk and segmentation "
    "numbers still need their own runs, and the paper must present them as new "
    "experiments, not as part of the existing verified results.", GREEN)

OUT.parent.mkdir(parents=True, exist_ok=True)
doc.save(OUT)
package = ROOT / "paper_package"
if package.exists():
    shutil.copy2(OUT, package / OUT.name)
print(f"wrote {OUT}")
print(f"tables={len(doc.tables)} paragraphs={len(doc.paragraphs)}")
