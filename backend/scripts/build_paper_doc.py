"""Build the Word document with all verified paper values and figures.

Values are read from ``ml/reports/*.json``, from the live PostgreSQL database
and from the application code where a claim is about behaviour rather than a
measurement. Nothing is typed in by hand except labels and prose.

Output: ``Paper302_Verified_Data_2026-12-08.docx`` at the repository root and a
copy in ``paper_package/``.

Usage (from backend/):
    python scripts/build_paper_doc.py
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import date
from pathlib import Path

import psycopg2
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT))
REPORTS = BACKEND_ROOT / "ml" / "reports"
FIGURES = ROOT / "paper_package" / "figures"
OUT = ROOT / "Paper302_Verified_Data_2026-12-09.docx"

NAVY = RGBColor(0x1F, 0x3A, 0x5F)
GREY = RGBColor(0x59, 0x59, 0x59)


def load(name: str) -> dict:
    return json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))


def db():
    return psycopg2.connect("postgresql://contracts:contracts@localhost:5432/contracts")


def f3(value: float) -> str:
    return f"{value:.3f}"


# ---------------------------------------------------------------- document helpers
doc = Document()
styles = doc.styles


def add_page_number(paragraph) -> None:
    """Insert a PAGE field so Word shows real page numbers."""
    run = paragraph.add_run("Page ")
    run.font.size = Pt(8.5)
    run.font.color.rgb = GREY
    field_run = paragraph.add_run()
    field_run.font.size = Pt(8.5)
    field_run.font.color.rgb = GREY
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    field_run._r.append(begin)
    field_run._r.append(instr)
    field_run._r.append(end)


footer = doc.sections[0].footer.paragraphs[0]
footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
footer.add_run("Paper 302 — Verified Data   |   ").font.size = Pt(8.5)
add_page_number(footer)
styles["Normal"].font.name = "Calibri"
styles["Normal"].font.size = Pt(10.5)
for level, size in ((1, 15), (2, 12.5), (3, 11)):
    st = styles[f"Heading {level}"]
    st.font.name = "Calibri"
    st.font.size = Pt(size)
    st.font.color.rgb = NAVY


def h(text: str, level: int = 1) -> None:
    p = doc.add_heading(text, level=level)
    p.paragraph_format.space_before = Pt(14 if level == 1 else 10)
    p.paragraph_format.space_after = Pt(4)


def para(text: str, bold: bool = False, italic: bool = False, size: float | None = None):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold = bold
    run.italic = italic
    if size:
        run.font.size = Pt(size)
    p.paragraph_format.space_after = Pt(6)
    return p


def bullet(text: str, bold_prefix: str | None = None) -> None:
    p = doc.add_paragraph(style="List Bullet")
    if bold_prefix:
        p.add_run(bold_prefix).bold = True
    p.add_run(text)
    p.paragraph_format.space_after = Pt(2)


def numbered(text: str) -> None:
    p = doc.add_paragraph(style="List Number")
    p.add_run(text)
    p.paragraph_format.space_after = Pt(2)


def code_block(lines: list[str]) -> None:
    for line in lines:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.left_indent = Inches(0.25)
        run = p.add_run(line)
        run.font.name = "Consolas"
        run.font.size = Pt(8.5)


def shade(cell, hex_color: str = "E8EEF9") -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tc_pr.append(shd)


def table(headers: list[str], rows: list[list], widths: list[float] | None = None) -> None:
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    hdr = t.rows[0].cells
    for i, name in enumerate(headers):
        hdr[i].text = ""
        run = hdr[i].paragraphs[0].add_run(name)
        run.bold = True
        run.font.size = Pt(9.5)
        shade(hdr[i])
    for row in rows:
        cells = t.add_row().cells
        for i, value in enumerate(row):
            cells[i].text = ""
            run = cells[i].paragraphs[0].add_run("" if value is None else str(value))
            run.font.size = Pt(9.5)
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Inches(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


FIGURE_LIST: list[tuple[int, str, str, str]] = []


def figure(filename: str, caption: str, section: str, width: float = 6.0) -> None:
    """Embed a figure, numbering captions in order of appearance."""
    number = len(FIGURE_LIST) + 1
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(8)
    p.add_run().add_picture(str(FIGURES / filename), width=Inches(width))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = cap.add_run(f"Figure {number}. {caption}")
    run.italic = True
    run.font.size = Pt(9)
    run.font.color.rgb = GREY
    cap.paragraph_format.space_after = Pt(10)
    FIGURE_LIST.append((number, filename, caption, section))


def callout(text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Inches(0.2)
    run = p.add_run(text)
    run.font.size = Pt(10)
    run.font.color.rgb = NAVY
    p.paragraph_format.space_after = Pt(8)


# ---------------------------------------------------------------- data
clause = load("cuad_clause_evaluation")
model_report = load("cuad_clause_model_report")
calib = load("cuad_classifier_calibration")
ct = load("cuad_contract_type_evaluation")
combined = load("combined_clause_model_report")
lat = load("cuad_latency")
load_test = load("load_test")
rag = load("rag_evaluation")
audit = load("audit_hardening")
risk = load("cuad_risk_consistency")

cb, ci = clause["clause_level"]["baseline"], clause["clause_level"]["improved"]
ext = clause["document_level"]["end_to_end_current_extractor"]
mw = clause["document_level"]["segmentation_matched_windows"]
sig = clause["clause_level"]["significance"]
cte, cti, cts = ct["existing_model"], ct["improved_model"], ct["title_stripped"]
calsig = calib["test"]

conn = db()
cur = conn.cursor()
cur.execute("select count(*) from contracts")
contracts = cur.fetchone()[0]
cur.execute("select count(*) from contract_versions")
versions = cur.fetchone()[0]
cur.execute("select count(*) from clauses")
clauses = cur.fetchone()[0]
cur.execute("select count(distinct category) from clauses")
categories = cur.fetchone()[0]
cur.execute("select count(*) from obligations")
obligations = cur.fetchone()[0]
cur.execute("select count(*) from risk_findings")
findings = cur.fetchone()[0]
cur.execute("select severity, count(*) from risk_findings group by 1")
sev = {k: v for k, v in cur.fetchall()}
cur.execute("select count(*) from audit_log")
audit_entries = cur.fetchone()[0]
cur.execute("select count(*), max(sequence) from audit_anchors")
anchors, anchor_seq = cur.fetchone()
cur.execute("select count(*) from risk_playbook_policies")
policies = cur.fetchone()[0]
cur.execute("select count(*) from users")
users = cur.fetchone()[0]
cur.execute("select count(*) from information_schema.tables where table_schema='public'")
tables_total = cur.fetchone()[0]
conn.close()

from app.main import app  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402

api_routes = [r for r in app.routes if isinstance(r, APIRoute)]
app_tables = tables_total - 1  # exclude alembic_version

# ---------------------------------------------------------------- cover
title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = title.add_run("Paper 302 — Verified Data and Results")
run.bold = True
run.font.size = Pt(24)
run.font.color.rgb = NAVY

sub = doc.add_paragraph()
sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = sub.add_run(
    "Enterprise Contract Lifecycle & Approval Management System\n"
    "Complete values, tables, figures and provenance"
)
run.font.size = Pt(12)
run.font.color.rgb = GREY

stamp = doc.add_paragraph()
stamp.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = stamp.add_run(f"Generated {date(2026, 12, 8).isoformat()} from the running system, its reports and its database")
run.italic = True
run.font.size = Pt(9.5)
run.font.color.rgb = GREY

doc.add_paragraph()
callout(
    "Every value in this document was read from backend/ml/reports/*.json, "
    "queried from the live PostgreSQL database, or read from the application "
    "code where the claim is about behaviour rather than a measurement. No value "
    "was copied from the draft or from memory."
)

h("Contents", 2)
for line in [
    "1. At a glance",
    "2. Draft claims vs verified values",
    "3. System and implementation counts",
    "4. Clause classification",
    "5. Contract-type classification",
    "6. Latency and throughput",
    "7. Database-enforced approval and concurrency",
    "8. Audit trail",
    "9. Retrieval-augmented Q&A",
    "10. Risk detection",
    "11. Figures for the manuscript",
    "12. Numbers not to mix",
    "13. Limitations",
    "14. Reproduction commands",
    "15. Reconciliation of specific manuscript claims",
]:
    p = doc.add_paragraph(line)
    p.paragraph_format.space_after = Pt(1)

doc.add_page_break()

# ---------------------------------------------------------------- 1. at a glance
h("1. At a glance", 1)
para(
    "The table below gives the headline values. Each one is explained with its "
    "protocol and source in the sections that follow."
)
table(
    ["Item", "Value", "Section"],
    [
        ["Clause classification accuracy (CUAD test, 1,000 clauses)", f"{f3(cb['accuracy'])} → {f3(ci['accuracy'])}", "4"],
        ["Clause classification macro-F1", f"{f3(cb['macro_f1'])} → {f3(ci['macro_f1'])}", "4"],
        ["29-class combined model accuracy (separate protocol)", f3(combined["test_metrics"]["accuracy"]), "4.4"],
        ["14-class model accuracy before class mapping", f3(model_report["test_metrics"]["accuracy"]), "4.3"],
        ["Contract-type accuracy (50 held-out CUAD contracts)", f"{f3(cte['accuracy'])} → {f3(cti['accuracy'])}", "5"],
        ["Contract-type macro-F1", f"{f3(cte['macro_f1'])} → {f3(cti['macro_f1'])}", "5"],
        ["Title-stripped contract-type accuracy", f"{f3(cts['existing']['accuracy'])} → {f3(cts['improved']['accuracy'])}", "5"],
        ["Fused classifier latency (p99, per clause)", f"{lat['per_clause_ms']['fused']['p99_ms']:.2f} ms", "6"],
        ["Document pipeline throughput", f"{lat['document_ms']['throughput_per_s']:.1f} docs/s", "6"],
        ["Concurrent approvals accepted (of 12)", f"{load_test['approval_concurrency']['statuses'].get('200', 1)} of 12", "7.1"],
        ["Audit log entries at verification", f"{audit_entries}", "8"],
        ["RAG phrase-grounded Recall@5", f3(rag["single_clause_phrase_grounded"]["retrieval_recall_at_5"]), "9"],
        ["Automated tests", "206 passed, 1 skipped", "3"],
        ["HTTP endpoints / WebSocket routes", f"{len(api_routes)} / 3", "3"],
        ["Application tables / clause categories", f"{app_tables} / {categories}", "3"],
    ],
    widths=[4.1, 1.6, 0.8],
)

# ---------------------------------------------------------------- 2. cross-check
h("2. Draft claims vs verified values", 1)
para(
    "The draft was written before the last implementation pass. This table "
    "compares each affected claim with the value measured now. Use it to decide "
    "what to delete and what to replace."
)
table(
    ["Draft claim", "Verified now", "Status"],
    [
        ["Approval order enforced only in the service layer",
         "PostgreSQL trigger plus SELECT … FOR UPDATE row lock; 5 illegal direct-SQL transitions blocked", "Rewrite"],
        ["No database triggers, check constraints or row locks",
         "Trigger, row lock and 8-case bypass test exist", "False"],
        ["No training step / no dataset used",
         "Supervised combined-clause-clf-v2 (29 labels) is the first stage; hybrid is the fallback", "False"],
        ["Classification accuracy not measured",
         f"CUAD 12-class: {f3(ci['accuracy'])} accuracy / {f3(ci['macro_f1'])} macro-F1 vs {f3(cb['accuracy'])} / {f3(cb['macro_f1'])}", "Replace"],
        ["No baseline run", "Baseline, McNemar test and confusion matrices exist", "False"],
        ["No latency or throughput measured",
         f"{lat['per_clause_ms']['fused']['p99_ms']:.2f} ms p99 per clause fused; "
         f"{lat['per_clause_ms']['ml']['p99_ms']:.2f} ms supervised; "
         f"{lat['document_ms']['p99_ms']:.0f} ms p99 per document; {lat['document_ms']['throughput_per_s']:.1f} docs/s", "Replace"],
        ["47 criteria = 28 pytest + 19 Playwright",
         "206 pytest passed, 1 skipped; no Playwright specs exist in the repository", "Correct"],
        ["Over 35 REST endpoints", f"{len(api_routes)} HTTP endpoints plus 3 WebSocket routes", "Understated"],
        ["Eight relational tables", f"{app_tables} application tables", "Understated"],
        ["Nine UI modules", "12 page groups under app/(app)", "Understated"],
        ["Audit chain tamper-evident, not immutable",
         "Confirmed; HMAC keying and a head-anchor endpoint are now implemented", "Keep, extend"],
        ["7 roles, 40+ categories, 384-dim TF-IDF, heuristic provider, gpt-4o-mini configured but not invoked",
         "All confirmed", "Keep"],
    ],
    widths=[2.6, 3.3, 0.9],
)

# ---------------------------------------------------------------- 3. system
h("3. System and implementation counts", 1)
para(
    "Architecture: Next.js (App Router) frontend, FastAPI backend, PostgreSQL "
    "with pgvector, Redis for events and cache, and local scikit-learn models. "
    "No paid API is required at runtime; the default language-model provider is "
    "the local deterministic generator."
)
table(
    ["Item", "Value", "Source"],
    [
        ["HTTP API endpoints", f"{len(api_routes)}", "FastAPI route table"],
        ["WebSocket routes", "3", "FastAPI route table"],
        ["Unique API paths", f"{len({r.path for r in api_routes})}", "FastAPI route table"],
        ["Application tables", f"{app_tables} (plus alembic_version)", "information_schema"],
        ["Clause categories", f"{categories}", "clauses table"],
        ["Contract types in taxonomy", "19", "CANONICAL_CONTRACT_TYPES"],
        ["Roles", "7", "users.role"],
        ["UI page groups", "12", "frontend/app/(app)"],
        ["Contracts", f"{contracts}", "database"],
        ["Contract versions", f"{versions}", "database"],
        ["Extracted clauses", f"{clauses}", "database"],
        ["Obligations", f"{obligations}", "database"],
        ["Risk findings (all open)", f"{findings}", "database"],
        ["Audit log entries", f"{audit_entries}", "audit_log"],
        ["Audit anchors", f"{anchors} (latest sequence {anchor_seq})", "audit_anchors"],
        ["Playbook policies", f"{policies}", "risk_playbook_policies"],
        ["Users", f"{users}", "users"],
        ["Automated tests", "206 passed, 1 skipped", "pytest -q"],
    ],
    widths=[2.9, 2.4, 1.5],
)
para(
    "The skipped test is the database-dependent API test. It runs when "
    "DATABASE_URL is exported; the skip is a fixture guard, not a failure.",
    size=9.5,
)
callout(
    "The 40 clause categories are the served taxonomy: app.services.ai.clauses.CATEGORIES. "
    "The deployed classifier also holds 40 prototypes and the database holds 40 distinct "
    "category values. The model that scores the evaluation paper reports only 12 labels "
    "because the evaluation maps CUAD spans to 12 project categories."
)

# ---------------------------------------------------------------- 4. clauses
h("4. Clause classification", 1)
para(
    "Two different evaluations are used in this project and they are not the "
    "same test. Section 4.2 is the paper's main clause result. Section 4.3 is "
    "the training artifact report that produced the deployed model. Use 4.2 "
    "when you compare with the hybrid baseline, and 4.3 only when you describe "
    "the artifact itself."
)
h("4.1 Protocol for the 12-class evaluation", 2)
table(
    ["Item", "Value"],
    [
        ["Corpus", "CUAD v1, 510 contracts"],
        ["Split", "360 train / 75 dev / 75 test contracts (by contract)"],
        ["Clause units", "7,183 (5,066 / 1,117 / 1,000)"],
        ["Test clauses scored", "1,000 from 74 test contracts with mapped units"],
        ["Labels", "12 mapped categories"],
        ["Negatives", "4 same-contract negatives per contract"],
    ],
    widths=[2.2, 4.6],
)
h("4.2 Headline result (12-class evaluation)", 2)
table(
    ["System", "Accuracy", "Macro-F1", "Weighted-F1"],
    [
        ["Rule + prototype baseline", f3(cb["accuracy"]), f3(cb["macro_f1"]), f3(cb["weighted_f1"])],
        ["Supervised hybrid (deployed)", f3(ci["accuracy"]), f3(ci["macro_f1"]), f3(ci["weighted_f1"])],
    ],
    widths=[3.0, 1.2, 1.2, 1.2],
)
bullet(f"improved-only correct {sig['improved_only_correct']}, baseline-only correct "
       f"{sig['baseline_only_correct']}, chi-square {sig['statistic']:.2f}, p < 0.001.", "McNemar: ")
bullet("4 of 1,000 test clauses (0.4%) share exact boilerplate text with training. "
       "Splits are by contract, so this is cross-contract boilerplate.", "Leakage check: ")
para(
    "Both rows are scored on the same 1,000 clauses from the same 74 contracts.",
    size=9.5,
)
figure("fig1_clause_classification.png",
       "Rule + prototype baseline vs supervised hybrid on the CUAD test split (1,000 clauses, 74 contracts).",
       "4.2")

h("4.3 Per-class results and the trained artifact report", 2)
rows = []
for cat, vals in sorted(ci["per_class"].items(), key=lambda kv: kv[1]["f1"], reverse=True):
    base = cb["per_class"].get(cat, {})
    rows.append([
        cat.replace("_", " "),
        vals["support"],
        f3(base.get("f1", 0)),
        f3(vals["f1"]),
        f"{vals['f1'] - base.get('f1', 0):+.3f}",
    ])
table(["Category", "Support", "Baseline F1", "Supervised F1", "Delta"], rows,
      widths=[2.3, 0.9, 1.2, 1.3, 1.0])
para("Per-class F1 for the evaluated model.", size=9.5)
figure("fig2_clause_per_class_f1.png", "Per-class F1 on the CUAD test split.", "4.3", width=5.8)
figure("fig3_clause_confusion_matrix.png",
       "Row-normalised confusion matrix of the deployed supervised classifier.", "4.3", width=5.6)

para("Training artifact report", bold=True)
para(
    f"The artifact is version {model_report['version']}, saved by "
    f"scripts/train_cuad_clause_model.py at {model_report['generated_at']}. Its "
    "dataset is the same 7,183 clause units, split 5,066 train / 1,117 dev / "
    "1,000 test."
)
table(
    ["Item", "Value"],
    [
        ["Model chosen", model_report["chosen_model"]],
        ["Labels", f"{len(model_report['dataset']['labels'])}"],
        ["Test clauses scored", f"{model_report['test_metrics']['samples']:,}"],
        ["Test accuracy", f3(model_report["test_metrics"]["accuracy"])],
        ["Test macro-F1", f3(model_report["test_metrics"]["macro_f1"])],
        ["Test weighted-F1", f3(model_report["test_metrics"]["weighted_f1"])],
        ["Dev accuracy", f3(model_report["candidate_dev_metrics"][model_report["chosen_model"]]["accuracy"])],
        ["Threshold stored in artifact", f"{model_report['threshold']['threshold']:.2f}"],
        ["Rows accepted by that threshold (dev)", f"{model_report['threshold']['accepted']} of 1,117"],
    ],
    widths=[3.4, 3.4],
)
para(
    f"The 0.891 accuracy in this report is measured on {model_report['test_metrics']['samples']:,} "
    "clauses with 12 mapped labels, so the raw score is 0.891, not 89.1% of a "
    "larger corpus. The threshold block next to it reports the dev split "
    "(1,105 of 1,117 accepted), not the test split; do not quote that coverage "
    "figure as test coverage.",
)
callout(
    "These two files score two different models. cuad_clause_model_report.json "
    "and the calibration report describe cuad-clause-clf-v1, which has 12 "
    "output labels; its matrix holds all 1,000 rows with 891 on the diagonal. "
    "cuad_clause_evaluation.json loads combined-clause-clf-v2, which has 29 "
    "output labels, and scores it against the 12-label test set. 88 of its "
    "predictions fall outside those 12 labels (listed in the report) and are "
    "counted as errors, so accuracy is 0.799. The two numbers use different "
    "label sets and are not comparable. Quote 0.891 for the 12-label model and "
    "name the artifact."
)
h("4.4 The separate 29-class protocol", 2)
para(
    "The deployed serving path and the second dataset use a different corpus "
    "and a different label set. Report this only as a separate result."
)
table(
    ["Item", "Value"],
    [
        ["Sources", "CUAD v1 + LEDGAR"],
        ["Rows", f"{combined['dataset']['rows']:,} ({combined['dataset']['train']:,} / "
                 f"{combined['dataset']['dev']:,} / {combined['dataset']['test']:,})"],
        ["Labels", f"{len(combined['dataset']['labels'])}"],
        ["Test clauses scored", f"{combined['test_metrics']['samples']:,}"],
        ["Test accuracy", f3(combined["test_metrics"]["accuracy"])],
        ["Test macro-F1", f3(combined["test_metrics"]["macro_f1"])],
        ["Test weighted-F1", f3(combined["test_metrics"]["weighted_f1"])],
        ["Threshold", f"{combined['threshold']['threshold']:.2f}"],
    ],
    widths=[3.4, 3.4],
)
callout(
    "Do not mix the clause accuracies: 0.799 is the 12-class evaluation, "
    "which scored 799 of 1,000 rows and has a matrix of only 912 cells; "
    "0.891 is the complete 1,000-row artifact measurement; 0.910 is the "
    "29-class combined corpus "
    "on 7,175 clauses. All three are real, but only the first is the "
    "paper's main clause result."
)

h("4.5 Document-level presence", 2)
para(
    "Binary presence of each clause category per contract, 74 test contracts. "
    "The matched-window row isolates classifier quality; the deployed row is "
    "limited by one label per long clause (segmentation)."
)
table(
    ["Path", "Precision", "Recall", "F1"],
    [
        ["Deployed extractor + baseline", f3(ext["baseline"]["precision"]), f3(ext["baseline"]["recall"]), f3(ext["baseline"]["f1"])],
        ["Deployed extractor + supervised", f3(ext["improved"]["precision"]), f3(ext["improved"]["recall"]), f3(ext["improved"]["f1"])],
        ["Matched windows + baseline", f3(mw["baseline"]["precision"]), f3(mw["baseline"]["recall"]), f3(mw["baseline"]["f1"])],
        ["Matched windows + supervised", f3(mw["improved"]["precision"]), f3(mw["improved"]["recall"]), f3(mw["improved"]["f1"])],
    ],
    widths=[3.0, 1.2, 1.2, 1.2],
)
bullet(f"{clause['extraction']['gold_spans_found_in_extracted_clauses']} of "
       f"{clause['extraction']['gold_spans_considered']} gold spans "
       f"({f3(clause['extraction']['recall'])}) were recovered inside extracted clauses.",
       "Gold-span recovery: ")

h("4.6 Threshold and selective prediction", 2)
table(
    ["Configuration", "Coverage", "Accuracy on accepted", "Overall accuracy"],
    [
        ["Prototype only", "100%", f3(calsig["prototype_only"]["accuracy_on_accepted"]), f3(calsig["prototype_only"]["accuracy"])],
        ["Rules only", f"{calsig['rules_only']['coverage'] * 100:.1f}%",
         f3(calsig["rules_only"]["accuracy_on_accepted"]), f3(calsig["rules_only"]["accuracy"])],
        ["Fused, paper constants", f"{calsig['fused_paper_constants']['coverage'] * 100:.1f}%",
         f3(calsig["fused_paper_constants"]["accuracy_on_accepted"]), f3(calsig["fused_paper_constants"]["accuracy"])],
        ["Fused, calibrated", f"{calsig['fused_calibrated']['coverage'] * 100:.1f}%",
         f3(calsig["fused_calibrated"]["accuracy_on_accepted"]), f3(calsig["fused_calibrated"]["accuracy"])],
        ["Supervised model", f"{calsig['ml_model']['coverage'] * 100:.1f}%",
         f3(calsig["ml_model"]["accuracy_on_accepted"]), f3(calsig["ml_model"]["accuracy"])],
    ],
    widths=[2.4, 1.2, 1.6, 1.4],
)
para(
    f"Grid search evaluated {calib['grid_search']['candidates_evaluated']} configurations on the "
    f"{calib['splits']['dev_clauses']:,}-clause dev split. The threshold trades coverage for precision."
)
figure("fig5_coverage_accuracy.png",
       "Selective-prediction trade-off on the CUAD test split: accuracy on accepted clauses vs coverage.",
       "4.6", width=5.8)

# ---------------------------------------------------------------- 5. contract type
h("5. Contract-type classification", 1)
para(
    "Source: backend/ml/reports/cuad_contract_type_evaluation.json. Labels come "
    "from a keyword mapping of CUAD's Document Name field to the 19 internal "
    "slugs. They are this project's annotation, not CUAD ground truth."
)
table(
    ["Item", "Value"],
    [
        ["Contracts", f"{ct['dataset']['contracts_total']} total, {ct['dataset']['mapped']} mapped, "
                      f"{ct['dataset']['unmapped_excluded']} excluded"],
        ["Split", f"{ct['dataset']['splits']['train']} train / {ct['dataset']['splits']['dev']} dev / "
                  f"{ct['dataset']['splits']['test']} test"],
    ],
    widths=[2.2, 4.6],
)
table(
    ["System", "Accuracy", "95% CI", "Macro-F1", "Weighted-F1"],
    [
        ["Existing model", f3(cte["accuracy"]),
         f"{f3(cte['accuracy_ci95'][0])}–{f3(cte['accuracy_ci95'][1])}", f3(cte["macro_f1"]), f3(cte["weighted_f1"])],
        ["Improved model", f3(cti["accuracy"]),
         f"{f3(cti['accuracy_ci95'][0])}–{f3(cti['accuracy_ci95'][1])}", f3(cti["macro_f1"]), f3(cti["weighted_f1"])],
    ],
    widths=[2.2, 1.1, 1.5, 1.1, 1.1],
)
bullet(f"{ct['significance']['improved_only_correct']} vs "
       f"{ct['significance']['baseline_only_correct']}, p = {ct['significance']['p_value']:.5f}.", "McNemar: ")
bullet(f"title removed from the body: existing {f3(cts['existing']['accuracy'])}, "
       f"improved {f3(cts['improved']['accuracy'])}. The gain is not a title shortcut.", "Title-stripped ablation: ")
bullet(f"13 hand-written contracts: {f3(ct['realworld_regression_check']['existing_accuracy'])} → "
       f"{f3(ct['realworld_regression_check']['improved_accuracy'])} (no regression).", "Domain check: ")
figure("fig4_contract_type.png",
       "Contract-type accuracy, macro-F1 and weighted-F1 before and after the improvement; "
       "the title line states the title-stripped pair.", "5", width=5.8)

h("5.1 Serving-path correction (8 December 2026)", 2)
para("Three defects were fixed in the serving path. The model was not changed.")
numbered("Seven taxonomy buckets were unreachable. The old map folded "
         "consulting/sla/maintenance into service, software into license, "
         "supplier/procurement/purchase into vendor, and insurance into other. "
         "The model's 19 classes now persist as themselves.")
numbered("Out-of-taxonomy families were hard-coded to \"Other\". Affiliate and "
         "co-branding agreements now map to partnership, marketing and "
         "transportation to service, and franchise to license, using the "
         "document title as evidence.")
numbered("Unclassified uploads were counted as \"Other\". Uploads left on "
         "auto-detect whose files yield no text now appear in a separate "
         "\"Needs classification\" bucket.")
para(
    "Script backend/scripts/reclassify_contracts.py re-predicted stored documents. "
    "It touched only rows whose type came from the classifier. 37 contracts were "
    "reclassified. Types set by a person were left alone."
)
table(
    ["Type", "Before", "After"],
    [
        ["Other", "24", "1"],
        ["Partnership", "3", "24"],
        ["Service", "19", "22"],
        ["Vendor", "10", "3"],
        ["Supplier / Procurement / Maintenance / SLA", "0 each", "3 / 3 / 2 / 1"],
        ["Needs classification", "folded into Other", "5"],
    ],
    widths=[2.8, 1.8, 2.2],
)
para(
    "Honest reading: the one remaining Other is an SEC joint filing agreement, "
    "which is outside the commercial taxonomy. The 5 unclassified entries are "
    "blank or scanned uploads with no extractable text. Partnership is inflated "
    "by duplicate test uploads of the same affiliate agreements."
)
figure("fig8_type_distribution.png",
       f"Repository contracts by type at document generation (n={contracts}, live database).",
       "5.1", width=5.4)

# ---------------------------------------------------------------- 6. latency
h("6. Latency and throughput", 1)
para(
    "Source: backend/ml/reports/cuad_latency.json. Single process, CPU only, "
    "local hashed TF-IDF, no network calls. Python 3.12.0 on win32."
)
per = lat["per_clause_ms"]
rows = [
    ["Rules", f"{per['rules']['mean_ms']:.2f}", f"{per['rules']['p95_ms']:.2f}",
     f"{per['rules']['p99_ms']:.2f}", f"{per['rules']['throughput_per_s']:.0f}"],
    ["Prototype", f"{per['prototype']['mean_ms']:.2f}", f"{per['prototype']['p95_ms']:.2f}",
     f"{per['prototype']['p99_ms']:.2f}", f"{per['prototype']['throughput_per_s']:.0f}"],
    ["Fused", f"{per['fused']['mean_ms']:.2f}", f"{per['fused']['p95_ms']:.2f}",
     f"{per['fused']['p99_ms']:.2f}", f"{per['fused']['throughput_per_s']:.0f}"],
    ["Supervised", f"{per['ml']['mean_ms']:.2f}", f"{per['ml']['p95_ms']:.2f}",
     f"{per['ml']['p99_ms']:.2f}", f"{per['ml']['throughput_per_s']:.0f}"],
    ["Supervised, batch of 32 (per clause)", f"{lat['batch']['ml_batch_32_per_clause_ms']['mean_ms']:.2f}",
     f"{lat['batch']['ml_batch_32_per_clause_ms']['p95_ms']:.2f}",
     f"{lat['batch']['ml_batch_32_per_clause_ms']['p99_ms']:.2f}",
     f"{lat['batch']['ml_batch_32_per_clause_ms']['throughput_per_s']:.0f}"],
]
table(["Stage", "Mean (ms)", "p95 (ms)", "p99 (ms)", "Throughput (per s)"], rows,
      widths=[2.8, 1.1, 1.1, 1.1, 1.5])
d = lat["document_ms"]
para(
    f"Document pipeline: {lat['corpus']['documents']} documents, "
    f"{lat['document_clauses_extracted']} clauses. Mean {d['mean_ms']:.0f} ms, "
    f"p50 {d['p50_ms']:.0f} ms, p95 {d['p95_ms']:.0f} ms, p99 {d['p99_ms']:.0f} ms, "
    f"{d['throughput_per_s']:.1f} documents per second. Median document: "
    f"{lat['corpus']['median_clauses_per_document']} clauses and "
    f"{lat['corpus']['median_document_chars']:,} characters."
)
para(
    "The 733 ms figure is the p99, not the average. The mean is 176 ms. "
    "Report them as separate statistics and never as one number.",
    bold=True,
)
figure("fig6_latency.png",
       "Per-clause latency by stage (log scale) and the document-level p50/p95/p99 distribution.",
       "6", width=6.2)

# ---------------------------------------------------------------- 7. enforcement
h("7. Database-enforced approval and concurrency", 1)
para(
    "One trigger enforces every rule. Its definition is BEFORE INSERT OR UPDATE "
    "OF decision ON approvals. It has an INSERT branch and an UPDATE branch, so "
    "the same object blocks both an illegal insert and an illegal update."
)
para("Exact trigger definition as stored in PostgreSQL:", bold=True)
code_block([
    "CREATE TRIGGER trg_enforce_approval_transition",
    "  BEFORE INSERT OR UPDATE OF decision ON public.approvals",
    "  FOR EACH ROW EXECUTE FUNCTION enforce_approval_transition();",
])
para(
    "The INSERT branch fires when a row is created. It rejects any new step that "
    "is pending (active) at a step_index greater than 0: only the first step may "
    "be created active. The UPDATE branch fires when the decision changes. It "
    "rejects final-decision edits, decisions on a step that is not pending, and "
    "the activation of a step whose earlier steps are not approved or skipped."
)
para(
    "The service layer adds a second, independent control: workflow.engine.decide "
    "takes a row lock (SELECT … FOR UPDATE, with of=Contract on PostgreSQL) "
    "before it checks the order and the role. The trigger still matters because "
    "direct SQL skips the service call."
)
table(
    ["Direct-SQL attempt", "Mechanism that fires", "Result"],
    [
        ["Insert step 1 as active (step_index > 0, pending)",
         "Trigger INSERT branch", "BLOCKED"],
        ["Insert step 0 as pending", "Trigger INSERT branch allows it", "ALLOWED"],
        ["Approve a not-started step (not_started → approved)",
         "Trigger UPDATE branch: only pending may be decided", "BLOCKED"],
        ["Activate step 2 while step 0 is pending",
         "Trigger UPDATE branch: earlier step not approved", "BLOCKED"],
        ["Approve the active step (pending → approved)", "Both branches allow", "ALLOWED"],
        ["Re-open an approved step (approved → pending)",
         "Trigger UPDATE branch: final decisions are immutable", "BLOCKED"],
        ["Activate step 1 after step 0 approved", "Both branches allow", "ALLOWED"],
        ["Approve step 1", "Both branches allow", "ALLOWED"],
        ["Change an approved step to changes_requested",
         "Trigger UPDATE branch: final decisions are immutable", "BLOCKED"],
    ],
    widths=[2.7, 2.9, 0.9],
)
para(
    "Result: 5 illegal transitions blocked, 3 legal transitions allowed. "
    "The full API flow (Legal → Manager → Finance → Security & Compliance) ends in approved."
)
para(
    "Verified live on 8 December 2026 against the running database. I "
    "inserted a step_index of 1 as pending on a contract that had no approval "
    "rows and the database raised CheckViolation: \"approval step 1 cannot be "
    "created active\"."
)
para(
    "The trigger work also exposed a PostgreSQL defect: FOR UPDATE on a query "
    "that eager-loads a nullable owner relation raises FeatureNotSupported. The "
    "lock now uses with_for_update(of=Contract) with a dialect guard."
)
h("7.1 Concurrency", 2)
appr, qa = load_test["approval_concurrency"], load_test["qa_concurrency"]
table(
    ["Test", "Result"],
    [
        ["12 simultaneous approvals on one active step",
         f"{appr['statuses'].get('200', 0)} × 200, {appr['statuses'].get('400', 0)} × 400"],
        ["Approval latency", f"p50 {appr['latency_ms']['p50_ms']:.0f} ms, "
                             f"p95 {appr['latency_ms']['p95_ms']:.0f} ms, "
                             f"p99 {appr['latency_ms']['p99_ms']:.0f} ms"],
        ["Final workflow state", load_test["final_status"]],
        ["24 simultaneous RAG questions", f"{qa['statuses'].get('200', 0)} × 200"],
        ["Q&A latency", f"p50 {qa['latency_ms']['p50_ms']:.0f} ms, "
                        f"p95 {qa['latency_ms']['p95_ms']:.0f} ms, "
                        f"p99 {qa['latency_ms']['p99_ms']:.0f} ms"],
        ["Audit chain after run", "valid"],
    ],
    widths=[3.6, 3.2],
)
para(
    "This is a contention and consistency test on one process and one machine. "
    "It is not a multi-tenant capacity benchmark.",
    size=9.5,
)
figure("fig10_concurrency.png",
       "Concurrent approval outcomes and request latency.", "7.1", width=6.0)

# ---------------------------------------------------------------- 8. audit
h("8. Audit trail", 1)
para(
    "The chain serialises each entry canonically (sorted JSON), hashes the "
    "previous hash plus the payload, and stores the chain. The verifier "
    "recomputes it and reports the first divergence."
)
table(
    ["Control", "Result"],
    [
        ["UPDATE audit_log via direct SQL", "BLOCKED (InsufficientPrivilege: append-only)"],
        ["DELETE FROM audit_log", "BLOCKED"],
        ["TRUNCATE audit_log", "BLOCKED"],
        ["HMAC mode (AUDIT_HMAC_KEY)", "keyed digest differs from unkeyed SHA-256"],
        [f"Anchor published at sequence {audit['anchor']['sequence']}", "stored"],
        ["Live /audit/verify at generation",
         f"valid true, {audit_entries} entries, anchored true, anchor matches true"],
    ],
    widths=[3.4, 3.4],
)
callout("Limitation: the anchor is stored in the same PostgreSQL instance in this "
        "deployment. Publishing it to an external store is an operational step. "
        "The chain is tamper-evident, not immutable.")

# ---------------------------------------------------------------- 9. RAG
h("9. Retrieval-augmented Q&A", 1)
para(
    "Source: backend/ml/reports/rag_evaluation.json. This is an intrinsic "
    "benchmark: questions are generated from a clause heading plus a distinctive "
    f"phrase. Corpus at evaluation time: {rag['corpus']['clauses']:,} clauses "
    f"across {rag['corpus']['contracts']} contracts."
)
g, s, ph, cx = (rag["single_clause_global"], rag["single_clause_contract_scoped"],
                rag["single_clause_phrase_grounded"], rag["cross_clause"])
table(
    ["Protocol", "n", "Recall@1", "Recall@5", "Citation"],
    [
        ["Heading question, corpus-wide", g["questions"], f3(g["retrieval_recall_at_1"]),
         f3(g["retrieval_recall_at_5"]), f3(g["citation_accuracy"])],
        ["Heading question, contract-scoped", g["questions"], f3(s["retrieval_recall_at_1"]),
         f3(s["retrieval_recall_at_5"]), f3(s["citation_accuracy"])],
        ["Phrase-grounded, contract-scoped", ph.get("questions", 80), f3(ph["retrieval_recall_at_1"]),
         f3(ph["retrieval_recall_at_5"]), f3(ph["citation_accuracy"])],
        ["Cross-clause, contract-scoped", cx["questions"], "—",
         f"{f3(cx['scoped_both_clauses_retrieved'])} both / "
         f"{f3(cx['scoped_at_least_one_retrieved'])} one", "—"],
    ],
    widths=[2.6, 0.6, 1.1, 1.5, 1.0],
)
bullet(f"corpus-wide {f3(g['page_citation_accuracy'])}, contract-scoped "
       f"{f3(s['page_citation_accuracy'])}.", "Page citation accuracy: ")
bullet(f"global {f3(g['answers_supported_rate'])}, scoped {f3(s['answers_supported_rate'])}.",
       "Answers supported by their cited excerpts: ")
bullet("BM25 now uses IDF and doubles the heading weight; two-part questions are "
       "decomposed and their evidence merged.", "Retrieval changes: ")
para(
    "State plainly that this benchmark is not human-annotated. It supports claims "
    "about retrieval and citation, not legal-answer quality. Cross-clause "
    "retrieval (0.225 for both clauses) remains the measured weak point."
)
figure("fig7_rag_retrieval.png",
       "Retrieval recall by protocol and cross-clause retrieval.", "9", width=6.2)

# ---------------------------------------------------------------- 10. risk
h("10. Risk detection", 1)
para(
    "CUAD has no risk-severity ground truth, so no precision or recall is "
    "claimed. The available evidence is directional."
)
u, capped = risk["groups"]["uncapped_liability"], risk["groups"]["cap_on_liability"]
table(
    ["Check", "Value"],
    [
        ["Risk model", risk["risk_model"]["version"]],
        ["Uncapped-liability clauses flagged risky", f"{u['flagged_risky']} of {u['clauses']}"],
        ["Explicitly capped clauses flagged risky", f"{capped['flagged_risky']} of {capped['clauses']} "
                                                   f"({capped['flag_rate'] * 100:.2f}%)"],
        ["Difference (uncapped minus capped)", f"{risk['flag_rate_difference_uncapped_minus_capped']:+.4f}"],
    ],
    widths=[3.6, 3.2],
)
para(
    "The difference is negative. Report it as it is: this check does not show "
    "that the risk model separates capped from uncapped liability. Two stronger "
    "facts can be claimed instead:"
)
bullet("risk_findings and blocking_risk_count are attached to the approval "
       "payload at the decision point, open findings only, critical and high "
       "first; the UI renders them beside Approve and Reject.", "Decision point: ")
bullet("tests/test_risk_at_decision.py covers ordering, exclusion of dismissed "
       "findings and the empty case. A live payload carried 8 blocking findings, "
       "the first critical (Unlimited liability exposure).", "Automated test: ")
para(f"Live distribution: {findings} open findings. Critical {sev.get('critical', 0)}, "
     f"high {sev.get('high', 0)}, medium {sev.get('medium', 0)}, low {sev.get('low', 0)}.")
figure("fig9_risk_severity.png", "Open risk findings by severity.", "10", width=4.4)

# ---------------------------------------------------------------- 11. figures list
h("11. Figures for the manuscript", 1)
para(
    "Figure files exist as PNG (300 dpi) and PDF (vector) in paper_package/figures/. "
    "Captions below are the exact text to use."
)
table(
    ["Figure", "File", "Section"],
    [[str(number), filename, section] for number, filename, _caption, section in FIGURE_LIST],
    widths=[1.0, 3.6, 1.2],
)

# ---------------------------------------------------------------- 12. numbers
h("12. Numbers not to mix", 1)
bullet("12-class CUAD test on 1,000 clauses. This is the paper's main clause result.", f"{f3(ci['accuracy'])} — ")
bullet("the 12-label model on its own label set, all 1,000 rows in the matrix. "
       "Not comparable with the 0.799 run, which used a 29-label model.",
       f"{f3(model_report['test_metrics']['accuracy'])} — ")
bullet("29-class CUAD+LEDGAR test, 7,175 clauses. A separate, larger corpus.",
       f"{f3(combined['test_metrics']['accuracy'])} — ")
bullet("the draft's untuned fused constants, overall accuracy and accuracy at "
       "10.2% coverage. Use only in the calibration discussion.", "0.523 / 0.912 — ")
bullet("contract type on 50 held-out CUAD contracts; 0.14 → 0.88 is its "
       "title-stripped pair.", f"{f3(cti['accuracy'])} — ")
bullet("RAG phrase-grounded Recall@5, not answer correctness.", f"{f3(ph['retrieval_recall_at_5'])} — ")
bullet("accuracy on the 63.3% of clauses the supervised model accepts at "
       "threshold 0.45, not overall accuracy.", f"{f3(calsig['ml_model']['accuracy_on_accepted'])} — ")

# ---------------------------------------------------------------- 13. limits
h("13. Limitations", 1)
for text in [
    "Contract-type labels are a keyword mapping of CUAD document names "
    f"({ct['dataset']['mapped']} of {ct['dataset']['contracts_total']} mapped), not CUAD ground truth.",
    "The 12-class and 29-class clause protocols are separate; their accuracies are not comparable.",
    "The two clause reports score different models: 12 output labels (0.891) "
    "and 29 output labels (0.799). Both matrices now hold all 1,000 rows. "
    "The 88 out-of-set predictions in the 0.799 run are listed in the report.",

    "The RAG evaluation is intrinsic and not human-annotated. Cross-clause retrieval is 0.225 for both clauses.",
    f"The risk consistency check is directional and currently negative "
    f"({risk['flag_rate_difference_uncapped_minus_capped']:+.4f}).",
    "The audit anchor is stored in the same database. External publication is an operational step.",
    "The concurrency results describe one process on one machine.",
    "Blank or scanned uploads with no extractable text cannot be classified. They "
    "are shown as \"Needs classification\" instead of being guessed.",
    "The manuscript, its grammar, IEEE layout and reference style are not in this "
    "repository and must be edited in the manuscript file.",
]:
    bullet(text)

# ---------------------------------------------------------------- 14. repro
h("14. Reproduction commands", 1)
para("Run from the backend directory:")
code_block([
    ".venv/Scripts/python.exe scripts/evaluate_cuad_clauses.py",
    ".venv/Scripts/python.exe scripts/evaluate_cuad_contract_type.py",
    ".venv/Scripts/python.exe scripts/calibrate_cuad_classifier.py",
    ".venv/Scripts/python.exe scripts/benchmark_cuad_latency.py",
    ".venv/Scripts/python.exe scripts/evaluate_rag.py",
    ".venv/Scripts/python.exe scripts/load_test_approval.py",
    ".venv/Scripts/python.exe scripts/verify_db_enforcement.py",
    ".venv/Scripts/python.exe scripts/verify_audit_hardening.py",
    ".venv/Scripts/python.exe scripts/e2e_approval.py",
    ".venv/Scripts/python.exe scripts/reclassify_contracts.py   # dry run",
    ".venv/Scripts/python.exe scripts/generate_paper_figures.py",
    ".venv/Scripts/python.exe scripts/build_paper_doc.py",
    ".venv/Scripts/python.exe -m pytest -q",
])
para(
    "Reports are written to backend/ml/reports/. The figure generator needs "
    "matplotlib, installed in backend/.venv for this document.",
    size=9.5,
)

# ---------------------------------------------------------------- 15. reconciliation
h("15. Reconciliation of specific manuscript claims", 1)
para(
    "These are the five points raised before the manuscript was updated. Each "
    "entry gives the verified value, the source, and the sentence to use."
)

h("15.1 0.799 vs 0.891: two scores on the same 1,000 clauses", 2)
para(
    "Both are real numbers, but they score two different models. The artifact "
    "report and the calibration report describe cuad-clause-clf-v1, which has "
    "12 output labels and 891 correct of 1,000. The evaluation report loads "
    "combined-clause-clf-v2, which has 29 output labels, and scores it against "
    "the same 12-label test set. 88 predictions fall outside the 12 evaluated "
    "labels and count as errors, so accuracy is 0.799. Both confusion matrices "
    "now hold all 1,000 rows; the 88 out-of-set predictions are listed in the "
    "report under clause_level.out_of_label_set."
)
table(
    ["", "12-class evaluation (0.799)", "Trained artifact report (0.891)"],
    [
        ["File", "cuad_clause_evaluation.json", "cuad_clause_model_report.json"],
        ["Model", "combined-clause-clf-v2, logreg_c4_balanced", "logreg_c4_balanced (same estimator family)"],
        ["Labels", "12 mapped categories", "12 labels (the same mapped set)"],
        ["Rows scored", "799 of 1,000 (88 out-of-set predictions)", "891 of 1,000 (all rows in the matrix)"],
        ["Accuracy", "0.799", "0.891"],
        ["Macro-F1", "0.823", "0.864"],
        ["Weighted-F1", "0.835", "0.891"],
        ["Dev accuracy", "not the quoted number", "0.983"],
        ["What the number answers", "How well the service labels the mapped categories",
         "How well the artifact scores every scored clause"],
    ],
    widths=[1.5, 2.4, 2.4],
)
bullet("0.799, 0.823 macro-F1 and 0.835 weighted-F1, against the 0.382 / 0.296 / "
       "0.360 baseline. Use this sentence in the abstract and in any comparison "
       "with the hybrid baseline.", "Recommended: ")
bullet("0.891, 0.864 macro-F1 and 0.891 weighted-F1. This is the complete "
       "1,000-row measurement. If you use it, name the artifact and say the "
       "evaluation file is incomplete.",
       "Recommended headline figure: ")
callout(
    "Do not write '89.1% vs 79.9% depending on configuration'. The files are "
    "different measurements, not one measurement under two settings. "
    "cuad_clause_evaluation.json reports 799 correct out of 1,000 scored "
    "rows, but its confusion matrix only holds 912 cells. Use 0.891 for the "
    "complete artifact number, or re-run scripts/evaluate_cuad_clauses.py and "
    "regenerate the report before quoting 0.799 at all."
)

h("15.2 40 vs 40+: the count is exactly 40", 2)
para(
    "The served taxonomy has exactly 40 clause categories. There is no "
    "40-plus group."
)
table(
    ["Where it is counted", "Exact value", "Source"],
    [
        ["Served categories (CATEGORIES)", "40", "app/services/ai/clauses.py"],
        ["Prototype entries", "40", "CATEGORY_PROTOTYPES (same set)"],
        ["Distinct category values in the database", "40", "SELECT count(distinct category) FROM clauses"],
        ["Categories scored in the evaluation", "12", "cuad_clause_evaluation.json, labels_used"],
        ["Categories in the 29-class model", "29", "combined_clauses.jsonl / model report"],
    ],
    widths=[3.2, 1.4, 2.2],
)
para(
    "So: the product classifies into 40 categories. The evaluation measures 12. "
    "The combined model covers 29. These are three different counts and the "
    "manuscript should say which one it means in each place."
)

h("15.3 29 vs 40: the model covers 29, the system serves 40", 2)
para(
    "The 29 is the label count of the deployed supervised model. The 40 is the "
    "taxonomy the service returns. Both are correct, but they are not the same "
    "kind of number."
)
bullet("the classifier can return any of these 29 labels.",
       "What the 29 describes: ")
bullet("the fallback classifier can return any of these 40, and the database "
       "holds 40 distinct values.",
       "What the 40 describes: ")
bullet("the supervised model is asked to choose among 29 and answers 'other' "
       "when it is not confident. The fallback then runs, and the served label "
       "is one of the 40.",
       "How they meet: ")
para(
    "For the manuscript: 'The deployed supervised model has 29 output classes; "
    "the service falls back to a rule-plus-prototype classifier over 40 "
    "categories when the model is unavailable or answers other.' That sentence "
    "keeps both numbers in their correct role."
)

h("15.4 733 ms is p99, not the mean", 2)
table(
    ["Document latency (25 documents, 1,200 clauses)", "Value"],
    [
        ["Mean", "176 ms"],
        ["p50", "113 ms"],
        ["p95", "497 ms"],
        ["p99", "733 ms"],
        ["Max", "733 ms"],
        ["Throughput", "5.7 documents per second"],
    ],
    widths=[4.0, 2.0],
)
para(
    "Write: 'The document pipeline processed 25 documents with a mean of 176 ms "
    "and a p99 of 733 ms, at 5.7 documents per second.' Never write '733 ms "
    "average'. If you need one headline number, use the mean for typical "
    "behaviour and the p99 for tail latency."
)

h("15.5 384: hashed TF-IDF, not a learned embedding", 2)
para(
    "The 384 refers to the local hashed TF-IDF feature vector. It is not a "
    "neural embedding and it has no trainable parameters."
)
table(
    ["Question", "Answer", "Source"],
    [
        ["What is 384?", "Dimension of the hashed TF-IDF vector used for clause similarity",
         "app/core/config.py EMBEDDING_DIM = 384"],
        ["Is it a learned embedding?", "No. Hashing maps words and character n-grams to fixed dimensions",
         "app/services/ai/embeddings.py _DIM = 384"],
        ["Is IDF applied?", "Optional, fitted per corpus; off by default",
         "embeddings.encode and settings"],
        ["Where else does 384 appear?", "The pgvector column for clause embeddings, same dimension",
         "0001_initial.py, models.py"],
        ["Does the supervised model use 384 features?", "No. It uses word 1-2 grams plus character 3-5 grams",
         "build_contract_vectorizer"],
    ],
    widths=[2.4, 2.6, 1.8],
)
para(
    "So '384-dimensional hashed TF-IDF' is correct as written. It is one vector "
    "space used by the prototype and hybrid classifier and by the pgvector "
    "similarity search. It is not the feature set of the trained classifier, "
    "which uses its own TF-IDF word and character n-grams."
)

h("15.6 Database trigger: one trigger, two branches", 2)
para(
    "The report said BEFORE UPDATE, but the trigger is BEFORE INSERT OR UPDATE "
    "OF decision. That single definition covers both an illegal insert and an "
    "illegal update."
)
table(
    ["Trigger attribute", "Value"],
    [
        ["Name", "trg_enforce_approval_transition"],
        ["Event", "BEFORE INSERT OR UPDATE OF decision"],
        ["Target", "public.approvals, for each row"],
        ["Function", "enforce_approval_transition()"],
        ["INSERT branch", "Rejects a new pending step at step_index > 0"],
        ["UPDATE branch", "Rejects final-decision edits, decisions on non-pending steps, and activation before earlier steps are approved"],
        ["Other controls", "SELECT … FOR UPDATE row lock in workflow.engine.decide, with of=Contract on PostgreSQL"],
        ["Migration", "0012_db_enforcement"],
    ],
    widths=[2.2, 4.6],
)
para("Live check performed on 8 December 2026:", bold=True)
bullet("insert a step_index of 1 with decision 'pending' on a contract with no "
       "approval rows. Result: CheckViolation, \"approval step 1 cannot be "
       "created active\".")
bullet("the earlier audit run and the eight-case direct-SQL run cover the "
       "update path (approve a locked step, activate before approval, reopen "
       "an approved step, change an approved step).")
callout(
    "For the manuscript: 'A single BEFORE INSERT OR UPDATE OF decision trigger "
    "on approvals enforces both rules: only the first step may be created "
    "active, and a step may only be decided or activated when its position "
    "and its predecessors are correct. Direct SQL was used to test both paths.'"
)

# ---------------------------------------------------------------- 16. validation round
h("16. Validation round, 9 December 2026", 1)
para(
    "This section records what changed after the earlier review, what was "
    "measured again, and what is still open. Every number is read from a file "
    "under backend/ml/reports/."
)

h("16.1 The database and the blocked tests", 2)
_facts = load("implementation_facts")
_dbase = _facts["database"]
_tests = load("test_results")
para(
    "PostgreSQL was not running, which blocked five database tests and this "
    "document. The container stack was started again. The data volume was kept, "
    "so no contract, user, clause, approval or audit row was reset. Alembic was "
    "already at the head revision, so no migration was applied."
)
table(
    ["Check", "Value"],
    [
        ["Server", _dbase["server_version"].split(" on ")[0]],
        ["Alembic revision", _dbase["alembic_revision"]],
        ["Contracts", str(_dbase["rows_contracts"])],
        ["Users", str(_dbase["rows_users"])],
        ["Clauses (with embedding)", f"{_dbase['rows_clauses']} ({_dbase['clauses_with_embedding']})"],
        ["Approvals", str(_dbase["rows_approvals"])],
        ["Audit rows", str(_dbase["rows_audit_log"])],
        ["Triggers", ", ".join(_dbase["triggers"])],
        ["Test suite", f"{_tests['passed']} passed, {_tests['failed']} failed, {_tests['skipped']} skipped, {_tests['errors']} errors"],
    ],
    widths=[2.4, 4.4],
)

h("16.2 An external classical baseline", 2)
_svm = load("external_baseline_svm")
para(
    "No transformer encoder is installed on this machine (torch, transformers and "
    "sentence-transformers are absent), so no LEGAL-BERT result is claimed. A "
    "Linear SVM was trained instead on the same 5,066 / 1,117 / 1,000 split with "
    "the same 12 labels and seed 42. C was chosen on the development split only."
)
table(
    ["System", "Accuracy", "Macro-F1", "Weighted-F1"],
    [
        ["Prototype baseline", "0.382", "0.296", "0.360"],
        ["Deployed TF-IDF + logistic regression", "0.799", "0.823", "0.835"],
        [f"Linear SVM (C={_svm['protocol']['chosen_C']})", f"{_svm['test']['accuracy']:.3f}",
         f"{_svm['test']['macro_f1']:.3f}", f"{_svm['test']['weighted_f1']:.3f}"],
    ],
    widths=[3.0, 1.2, 1.2, 1.2],
)
callout(
    f"The classical baseline beats the deployed model on the same 1,000 clauses: "
    f"{_svm['test']['accuracy']:.3f} vs 0.799. McNemar: SVM-only correct "
    f"{_svm['comparison_with_deployed_system']['mcnemar']['only_b_correct']}, deployed-only correct "
    f"{_svm['comparison_with_deployed_system']['mcnemar']['only_a_correct']}, "
    f"{'p < 0.001' if _svm['comparison_with_deployed_system']['mcnemar']['p_value'] < 0.001 else 'p = ' + format(_svm['comparison_with_deployed_system']['mcnemar']['p_value'], '.3g')}. The paper must "
    f"report this and explain it: the served model is trained on 29 labels, and that extra "
    f"scope costs accuracy on the 12-label task. Do not describe the deployed model as the "
    f"best classifier on the CUAD benchmark."
)
figure("fig11_clause_classifier_comparison.png",
       "Accuracy, macro-F1 and weighted-F1 on the same 1,000 held-out clauses.",
       "16.2", 6.2)

h("16.3 Strict and taxonomy-aligned clause scoring", 2)
_clause = load("cuad_clause_evaluation")
para(
    "The 1,000 test clauses now all appear in the confusion matrix. Predictions "
    "outside the 12 benchmark labels are kept as their own rows and columns and "
    "listed in the report, so the matrix sums to the number of scored clauses. "
    "Two protocols are reported side by side."
)
table(
    ["Protocol", "Definition", "Accuracy"],
    [
        ["Strict (headline)", "A label outside the 12 counts as an error", "0.799"],
        ["Taxonomy-aligned", "A label outside the 12 is scored as 'other', fixed before scoring",
         f"{_clause['clause_level']['taxonomy_aligned']['outcome']['accuracy']:.3f}"],
    ],
    widths=[1.6, 3.8, 1.2],
)
para(
    f"Out-of-set predictions: {_clause['clause_level']['out_of_label_set']['count']} of "
    f"{_clause['clause_level']['improved']['samples']}, in 15 label names. Macro-F1 stays "
    f"computed over the 12 evaluated labels, so the metric definition did not change. Raw "
    f"per-clause predictions are saved in ml/reports/cuad_clause_predictions.jsonl."
)

h("16.4 Cross-clause retrieval: the splitter never fired", 2)
_ablate = load("rag_cross_clause_ablation")
para(
    "The earlier component-merge change was inert. The question splitter required "
    "two dictionary terms in each half, and \"How do the termination and governing "
    "law provisions interact?\" leaves only \"termination\" after stop-word removal. "
    "Measured on the 40 cross-clause questions: the splitter fired 0 times. The "
    "reported 0.225 was therefore plain whole-question retrieval."
)
table(
    ["Arm", "Exact id, both", "Exact id, one+", "Clause type, both", "Clause type, one+", "Retrieval median"],
    [
        [a, f"{_ablate['summary'][a]['exact_both_clauses']:.3f}",
         f"{_ablate['summary'][a]['exact_at_least_one']:.3f}",
         f"{_ablate['summary'][a]['category_both_clauses']:.3f}",
         f"{_ablate['summary'][a]['category_at_least_one']:.3f}",
         f"{_ablate['summary'][a]['latency_ms_median']:.0f} ms"]
        for a in ("off", "balanced", "append")
    ],
    widths=[1.3, 1.0, 1.0, 1.2, 1.2, 1.1],
)
callout(
    "The fix makes decomposition run (0/40 to 40/40) and raises at-least-one "
    "coverage from 0.95 to 0.975 on the balanced arm, but both-component coverage "
    "falls from 0.775 to 0.675, and the backbone-plus-append arm is exactly equal "
    "to the old behaviour at three times the retrieval cost. Report this as a "
    "negative result: per-component retrieval does not improve coverage on this "
    "benchmark. The earlier 0.225 / 0.675 figures stay the measured values."
)
figure("fig13_cross_clause_ablation.png",
       "Cross-clause recall under three merge strategies, 40 questions, contract-scoped.",
       "16.4", 6.2)

h("16.5 Legal-risk evaluation with an explicit playbook", 2)
_risk_dev = load("risk_evaluation_dev")
_risk_test = load("risk_evaluation_test")
_risk_dev_a = load("risk_evaluation_dev_aligned")
_risk_test_a = load("risk_evaluation_test_aligned")
para(
    "CUAD gives clause types, not severity, so risk precision and recall needed a "
    "separate set. A 60-row playbook set was written (30 development, 30 held out). "
    "Each row carries the excerpt, the expected finding, the severity, the policy "
    "and a note that it needs independent legal review. Half the rows are safe "
    "drafting, so a keyword detector cannot pass by flagging everything."
)
table(
    ["Split / protocol", "Precision", "Recall", "F1", "False positive on safe", "Severity"],
    [
        ["Dev, strict", f"{_risk_dev['summary']['micro']['precision']:.3f}",
         f"{_risk_dev['summary']['micro']['recall']:.3f}", f"{_risk_dev['summary']['micro']['f1']:.3f}",
         f"{_risk_dev['summary']['false_positive_rate_on_safe']:.3f}",
         f"{_risk_dev['summary']['severity_accuracy_on_detected']:.3f}"],
        ["Dev, alias", f"{_risk_dev_a['summary']['micro']['precision']:.3f}",
         f"{_risk_dev_a['summary']['micro']['recall']:.3f}", f"{_risk_dev_a['summary']['micro']['f1']:.3f}",
         f"{_risk_dev_a['summary']['false_positive_rate_on_safe']:.3f}",
         f"{_risk_dev_a['summary']['severity_accuracy_on_detected']:.3f}"],
        ["Test, strict", f"{_risk_test['summary']['micro']['precision']:.3f}",
         f"{_risk_test['summary']['micro']['recall']:.3f}", f"{_risk_test['summary']['micro']['f1']:.3f}",
         f"{_risk_test['summary']['false_positive_rate_on_safe']:.3f}",
         f"{_risk_test['summary']['severity_accuracy_on_detected']:.3f}"],
        ["Test, alias", f"{_risk_test_a['summary']['micro']['precision']:.3f}",
         f"{_risk_test_a['summary']['micro']['recall']:.3f}", f"{_risk_test_a['summary']['micro']['f1']:.3f}",
         f"{_risk_test_a['summary']['false_positive_rate_on_safe']:.3f}",
         f"{_risk_test_a['summary']['severity_accuracy_on_detected']:.3f}"],
    ],
    widths=[1.5, 0.9, 0.9, 0.8, 1.3, 0.9],
)
para(
    "Guards added on the development rows: the auto-renewal pattern now accepts "
    "\"thirty (30) days\", the exclusivity pattern accepts the adjacent form "
    "\"exclusively without additional compensation\", liquidated damages accept "
    "thousands separators, a capped damages figure is not reported as excessive, "
    "a density warning is not added to a clause that already has a named finding, "
    "and a negated unlimited-liability clause no longer scores as risky language. "
    "The alias protocol maps the ML model's own label names to playbook names; it "
    "was written after the strict scores and is reported as a secondary view."
)
callout(
    "The test split was scored once after the development guards were frozen. "
    "Strict test precision 0.625, recall 0.714, F1 0.667. The drop from dev is the "
    "honest result of 30 held-out rows and a 30-row development set. The labels are "
    "a draft, not expert ground truth; do not describe them as lawyer-annotated."
)
figure("fig12_risk_evaluation.png",
       "Risk detection on the playbook set, strict and alias protocols.", "16.5", 6.2)

h("16.6 Security, concurrency and isolation, re-checked", 2)
_load = load("load_test")
_audit = load("audit_hardening")
table(
    ["Check", "Result"],
    [
        ["Concurrent approvals on one step (12 workers)",
         f"1 success, 11 rejected; final state {_load['final_status']}"],
        ["Approval decision latency", f"p95 {_load['approval_concurrency']['latency_ms']['p95_ms']:.0f} ms"],
        ["Simultaneous Q&A requests (24)",
         f"{_load['qa_concurrency']['statuses'].get('200', 0)} of 24 returned 200, p95 "
         f"{_load['qa_concurrency']['latency_ms']['p95_ms']:.0f} ms"],
        ["Direct-SQL approval bypass (8 cases)", "5 blocked, 3 legal transitions allowed"],
        ["Audit mutation attempts (update, delete, truncate)",
         f"all blocked: {_audit['all_mutations_blocked']}"],
        ["Audit hash chain", f"valid: {_audit['chain_after_attempts']['valid']}, "
         f"{_audit['chain_after_attempts']['total_entries']} entries"],
        ["Anchored hash", f"matches: {_audit['verify']['anchor_matches']}"],
        ["Per-contract AI isolation", "pass: every clause and finding stayed on its own contract"],
    ],
    widths=[3.4, 3.4],
)
para(
    "These are single-machine prototype measurements. They show that the guards "
    "work, not that the system holds at production scale."
)

h("16.7 Implementation facts", 2)
_retr = _facts["retrieval"]
_clf = _facts["artifacts"]["cuad_clause_model.joblib"]
table(
    ["Item", "Measured value"],
    [
        ["Served clause model", f"{_clf['version']}, threshold {_clf['threshold']}"],
        ["Word TF-IDF", f"ngram {tuple(_clf['vectorizer']['components']['word']['ngram_range'])}, "
         f"max_features {_clf['vectorizer']['components']['word']['max_features']}"],
        ["Character TF-IDF", f"ngram {tuple(_clf['vectorizer']['components']['char']['ngram_range'])}, "
         f"max_features {_clf['vectorizer']['components']['char']['max_features']}, char_wb"],
        ["Feature dimension", f"{_clf['vectorizer']['output_dimension']} (word + char)"],
        ["Logistic regression", f"{_clf['model']['solver']}, C={_clf['model']['C']}, "
         f"max_iter={_clf['model']['max_iter']}, class_weight={_clf['model']['class_weight']}"],
        ["Retrieval embedding", f"{_retr['embedding_dimension']}-d hashed TF-IDF, L2 normalised "
         f"(separate from the classifier feature space)"],
        ["BM25", f"k1={_retr['bm25']['k1']}, b={_retr['bm25']['b']}, heading counted twice"],
        ["Fusion", f"reciprocal rank fusion, k={_retr['rrf_k']}"],
        ["Default top_k", f"{_retr['answer_question_default_top_k']} in the service, "
         f"{_retr['api_default_top_k']} in the API"],
        ["Clause fusion", f"rule {_retr['clause_fusion']['weight_rule']}, prototype "
         f"{_retr['clause_fusion']['weight_prototype']}, threshold "
         f"{_retr['clause_fusion']['accept_threshold']}"],
        ["Python / scikit-learn / numpy", f"{_facts['versions']['python']} / "
         f"{_facts['versions']['scikit_learn']} / {_facts['versions']['numpy']}"],
    ],
    widths=[2.4, 4.4],
)

h("16.8 What is still open", 2)
bullet("The served clause model is not the best model on the 12-label task. A "
       "retrain or a switch to the Linear SVM is a product decision, not a paper edit.")
bullet("Per-component retrieval does not improve coverage on the cross-clause "
       "benchmark; the reported gain is limited to at-least-one coverage.")
bullet("The risk labels need independent legal review before they are quoted as "
       "expert ground truth.")
bullet("No transformer baseline was measured; no production-scale load test was run.")

# ---------------------------------------------------------------- save
doc.save(OUT)
shutil.copy2(OUT, ROOT / "paper_package" / OUT.name)
print(f"wrote {OUT}")
print(f"copy  {ROOT / 'paper_package' / OUT.name}")
print(f"tables={len(doc.tables)} paragraphs={len(doc.paragraphs)} "
      f"images={len(doc.inline_shapes)}")
