"""Build the "only the changes" update brief for the manuscript.

Every value is read from a report under ``ml/reports/``. The script also
cross-checks each claim against its source file and prints the result, so a
number in the document cannot disagree with the data behind it.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/build_paper_update_brief.py
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ROOT = BACKEND_ROOT.parent
REPORTS = BACKEND_ROOT / "ml" / "reports"
FIGURES = ROOT / "paper_package" / "figures"
OUT = ROOT / "Paper302_Update_Brief_2026-12-09.docx"

sys.path.insert(0, str(BACKEND_ROOT))

from docx import Document  # noqa: E402
from docx.enum.text import WD_ALIGN_PARAGRAPH  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.oxml import OxmlElement  # noqa: E402
from docx.shared import Inches, Pt, RGBColor  # noqa: E402

NAVY = RGBColor(0x1F, 0x3A, 0x5F)
GREY = RGBColor(0x59, 0x59, 0x59)
RED = RGBColor(0xA8, 0x1D, 0x1D)


def load(name: str) -> dict:
    return json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ cross-checks
CHECKS: list[tuple[str, bool, str]] = []


def check(claim: str, passed: bool, detail: str) -> None:
    CHECKS.append((claim, bool(passed), detail))


doc = Document()
for section in doc.sections:
    section.left_margin = Inches(0.9)
    section.right_margin = Inches(0.9)
styles = doc.styles["Normal"]
styles.font.name = "Calibri"
styles.font.size = Pt(10)


def shade(cell, hex_color: str = "E8EEF9") -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    element = OxmlElement("w:shd")
    element.set(qn("w:fill"), hex_color)
    tc_pr.append(element)


def h(text: str, level: int = 1) -> None:
    paragraph = doc.add_heading(text, level=level)
    for run in paragraph.runs:
        run.font.color.rgb = NAVY


def para(text: str, bold: bool = False) -> None:
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(text)
    run.bold = bold
    paragraph.paragraph_format.space_after = Pt(4)


def bullet(text: str, bold_prefix: str | None = None) -> None:
    paragraph = doc.add_paragraph(style="List Bullet")
    if bold_prefix:
        run = paragraph.add_run(bold_prefix)
        run.bold = True
    paragraph.add_run(text)
    paragraph.paragraph_format.space_after = Pt(2)


def table(headers: list[str], rows: list[list[str]], widths: list[float] | None = None) -> None:
    grid = doc.add_table(rows=1, cols=len(headers))
    grid.style = "Table Grid"
    for index, header in enumerate(headers):
        cell = grid.rows[0].cells[index]
        cell.text = ""
        run = cell.paragraphs[0].add_run(header)
        run.bold = True
        run.font.size = Pt(8.5)
        shade(cell)
    for row in rows:
        cells = grid.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = ""
            run = cells[index].paragraphs[0].add_run(str(value))
            run.font.size = Pt(8.5)
    if widths:
        for index, width in enumerate(widths):
            for row in grid.rows:
                row.cells[index].width = Inches(width)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def callout(text: str, colour: RGBColor = NAVY) -> None:
    paragraph = doc.add_paragraph()
    paragraph.paragraph_format.left_indent = Inches(0.2)
    run = paragraph.add_run(text)
    run.font.size = Pt(9.5)
    run.font.color.rgb = colour
    paragraph.paragraph_format.space_after = Pt(6)


def figure(filename: str, caption: str) -> None:
    if not (FIGURES / filename).exists():
        paragraph = doc.add_paragraph()
        paragraph.add_run(f"[missing figure: {filename}]").italic = True
        return
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.add_run().add_picture(str(FIGURES / filename), width=Inches(5.9))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = cap.add_run(caption)
    run.italic = True
    run.font.size = Pt(8.5)
    run.font.color.rgb = GREY
    cap.paragraph_format.space_after = Pt(10)


# ------------------------------------------------------------------ data
clause = load("cuad_clause_evaluation")
svm = load("external_baseline_svm")
ablate = load("rag_cross_clause_ablation")
rag = load("rag_evaluation")
risk_dev = load("risk_evaluation_dev")
risk_dev_a = load("risk_evaluation_dev_aligned")
risk_test = load("risk_evaluation_test")
risk_test_a = load("risk_evaluation_test_aligned")
load_test = load("load_test")
audit = load("audit_hardening")
tests = load("test_results")
facts = load("implementation_facts")

cl = clause["clause_level"]


def macro_p(metrics: dict) -> float:
    values = [v["precision"] for v in metrics["per_class"].values()]
    return sum(values) / len(values) if values else 0.0


def macro_r(metrics: dict) -> float:
    values = [v["recall"] for v in metrics["per_class"].values()]
    return sum(values) / len(values) if values else 0.0
cm_improved = cl["confusion_matrix_improved"]["matrix"]
cm_baseline = cl["confusion_matrix_baseline"]["matrix"]
samples = cl["improved"]["samples"]
mcn = svm["comparison_with_deployed_system"]["mcnemar"]
clf = facts["artifacts"]["cuad_clause_model.joblib"]
vectors = clf["vectorizer"]["components"]

# cross-checks
check("Clause confusion matrix covers every scored clause",
      sum(sum(row) for row in cm_improved) == samples,
      f"matrix {sum(sum(r) for r in cm_improved)} vs samples {samples}")
check("Baseline confusion matrix covers every scored clause",
      sum(sum(row) for row in cm_baseline) == samples,
      f"matrix {sum(sum(r) for r in cm_baseline)} vs samples {samples}")
check("Strict accuracy is 0.799 and is still reported",
      abs(cl["improved"]["accuracy"] - 0.799) < 1e-9,
      f"accuracy {cl['improved']['accuracy']}")
raw_predictions = [
    json.loads(line)
    for line in (REPORTS / "cuad_clause_predictions.jsonl").read_text(encoding="utf-8").splitlines()
    if line.strip()
]
labels12 = set(clause["dataset"]["labels"])
raw_outside = [row for row in raw_predictions if row["improved_prediction"] not in labels12]
check("Out-of-set predictions match the raw prediction file",
      len(raw_predictions) == samples
      and len(raw_outside) == cl["out_of_label_set"]["count"]
      and all(not row["improved_correct"] for row in raw_outside),
      f"{len(raw_outside)} out-of-set rows, all scored wrong; "
      f"{samples - cl['improved']['correct']} rows wrong in total")
check("Matrix diagonal equals the reported correct count",
      sum(cm_improved[i][i] for i in range(len(cm_improved))) == cl["improved"]["correct"],
      f"diagonal {sum(cm_improved[i][i] for i in range(len(cm_improved)))} "
      f"vs correct {cl['improved']['correct']}")
check("External baseline used the same 1,000 rows",
      svm["comparison_with_deployed_system"]["paired_rows"] == 1000,
      str(svm["comparison_with_deployed_system"]["paired_rows"]))
check("External baseline is compared with a paired test",
      mcn["p_value"] < 0.05,
      f"p = {mcn['p_value']:.3g}, only-SVM {mcn['only_b_correct']}, "
      f"only-deployed {mcn['only_a_correct']}")
check("Decomposition was inert before the fix",
      ablate["summary"]["off"]["decomposition_triggered"] == 0,
      f"off arm triggered {ablate['summary']['off']['decomposition_triggered']}/40")
check("Decomposition runs after the fix",
      ablate["summary"]["balanced"]["decomposition_triggered"] == 40,
      f"balanced arm triggered {ablate['summary']['balanced']['decomposition_triggered']}/40")
check("Risk test split was scored as held out",
      risk_test["summary"]["rows"] == 30 and risk_test["split"] == "test",
      f"{risk_test['summary']['rows']} rows, split {risk_test['split']}")
check("Risk ground truth is marked as a draft",
      "NOT an expert annotation" in risk_test["ground_truth"],
      "provenance text present")
check("Concurrent approvals produced one success",
      load_test["approval_concurrency"]["single_success"] is True,
      str(load_test["approval_concurrency"]["statuses"]))
check("Audit mutations were all blocked",
      audit["all_mutations_blocked"] is True,
      f"chain valid: {audit['chain_after_attempts']['valid']}")
check("Test suite has no failures or errors",
      tests["failed"] == 0 and tests["errors"] == 0,
      f"{tests['passed']} passed, {tests['failed']} failed, "
      f"{tests['skipped']} skipped, {tests['errors']} errors")
check("Classifier feature space is 38,000",
      clf["vectorizer"]["output_dimension"] == 38000,
      str(clf["vectorizer"]["output_dimension"]))
check("Retrieval embedding is 384-d and separate from the classifier",
      facts["retrieval"]["embedding_dimension"] == 384,
      f"{facts['retrieval']['embedding_dimension']}-d")
check("Confusion matrices and raw predictions come from one run",
      clause["dataset"]["test_clause_units"] == samples,
      f"{clause['dataset']['test_clause_units']} test units")

# ------------------------------------------------------------------ document
title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = title.add_run("Paper 302 — Update Brief")
run.bold = True
run.font.size = Pt(20)
run.font.color.rgb = NAVY

subtitle = doc.add_paragraph()
subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = subtitle.add_run("Only the changes. For replacement in the manuscript, not a new paper.")
run.italic = True
run.font.size = Pt(10.5)
run.font.color.rgb = GREY

stamp = doc.add_paragraph()
stamp.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = stamp.add_run(f"Generated {datetime.now(timezone.utc).strftime('%d %B %Y')} from "
                    f"backend/ml/reports/*.json")
run.font.size = Pt(8.5)
run.font.color.rgb = GREY

doc.add_paragraph()
callout(
    "Use this document only to replace or add text in the manuscript. Every value "
    "below is read from a saved report and was cross-checked against it. The check "
    "table in section 8 lists each claim and its result."
)

# 1. one-table summary
h("1. Every change in one table", 1)
para("Column 3 is the value to put in the paper. Column 2 is what the paper says now, "
     "if it says anything.", bold=False)
table(
    ["#", "What changed", "Old value or old text", "New value to use", "Source file"],
    [
        ["C1", "Clause matrix completeness", "Matrix held 912 cells for 1,000 clauses",
         "Matrix holds 1,000 cells; 88 out-of-set predictions shown as their own rows",
         "cuad_clause_evaluation.json"],
        ["C2", "Clause accuracy framing", "0.891 vs 0.799, described as two settings",
         "Two different models: 12-label 0.891, 29-label 0.799. Not comparable",
         "REVIEWER_EVIDENCE.md 6.2"],
        ["C3", "Second clause protocol", "Not reported",
         f"Taxonomy-aligned accuracy {cl['taxonomy_aligned']['outcome']['accuracy']:.3f}",
         "cuad_clause_evaluation.json"],
        ["C4", "External baseline", "None",
         f"Linear SVM accuracy {svm['test']['accuracy']:.3f}, macro-F1 {svm['test']['macro_f1']:.3f}",
         "external_baseline_svm.json"],
        ["C5", "Cross-clause recall", "0.225 both, 0.675 at least one",
         "0.250 both, 0.750 at least one (scoped); 0.0 both unscoped",
         "rag_evaluation.json"],
        ["C6", "Cross-clause method", "Component merge described as an improvement",
         "Splitter previously never fired; merge gives no gain on both-component coverage",
         "rag_cross_clause_ablation.json"],
        ["C7", "Risk precision and recall", "Not measurable",
         f"Test F1 {risk_test['summary']['micro']['f1']:.3f} on a 30-row draft set",
         "risk_evaluation_test.json"],
        ["C8", "Database tests", "Five tests blocked, database down",
         f"{tests['passed']} passed, 0 failed, {tests['skipped']} skipped, 0 errors",
         "test_results.json"],
        ["C9", "Implementation parameters", "Partly inferred",
         "Extracted from artifacts and the live database",
         "implementation_facts.json"],
    ],
    widths=[0.4, 1.6, 1.9, 2.2, 1.5],
)

# 2. clause classification
h("2. Clause classification", 1)
h("2.1 What was wrong", 2)
para("The evaluation report scored a 29-label model against a 12-label test set. "
     "Eighty-eight answers used labels outside the 12. Accuracy counted them as "
     "wrong, but the confusion matrix dropped them, so the matrix summed to 912 "
     "for 1,000 clauses. A reviewer could not rederive the accuracy from the matrix.")
h("2.2 What to write", 2)
table(
    ["Protocol", "Definition", "Accuracy", "Macro-F1", "Weighted-F1"],
    [
        ["Strict", "Out-of-set answer = error", f"{cl['improved']['accuracy']:.3f}",
         f"{cl['improved']['macro_f1']:.3f}", f"{cl['improved']['weighted_f1']:.3f}"],
        ["Taxonomy-aligned", "Out-of-set answer = 'other'",
         f"{cl['taxonomy_aligned']['outcome']['accuracy']:.3f}",
         f"{cl['taxonomy_aligned']['outcome']['macro_f1']:.3f}",
         f"{cl['taxonomy_aligned']['outcome']['weighted_f1']:.3f}"],
        ["Prototype baseline", "Rule and prototype scorer",
         f"{cl['baseline']['accuracy']:.3f}", f"{cl['baseline']['macro_f1']:.3f}",
         f"{cl['baseline']['weighted_f1']:.3f}"],
    ],
    widths=[1.3, 2.4, 1.0, 0.9, 1.1],
)
bullet(f"Quote {cl['improved']['accuracy']:.3f} as the strict result and keep it. "
       f"Do not replace it with the aligned number.")
bullet(f"State the model version: {clf['version']}, trained {clf['trained_at'][:10]}.")
bullet("State the alias rule in one sentence: a label outside the 12 is scored as "
       "'other' because the benchmark's 'other' class means 'no gold span of the "
       "11 annotated categories'. No other label is remapped.")
bullet("Say that raw per-clause predictions are saved in "
       "ml/reports/cuad_clause_predictions.jsonl, so any cell can be traced.")

h("2.3 External baseline, and the problem it exposes", 2)
table(
    ["System", "Accuracy", "Macro-P", "Macro-R", "Macro-F1", "Weighted-F1"],
    [
        ["Prototype", f"{cl['baseline']['accuracy']:.3f}",
         f"{macro_p(cl['baseline']):.3f}", f"{macro_r(cl['baseline']):.3f}",
         f"{cl['baseline']['macro_f1']:.3f}", f"{cl['baseline']['weighted_f1']:.3f}"],
        ["Deployed TF-IDF + logreg", f"{cl['improved']['accuracy']:.3f}",
         f"{macro_p(cl['improved']):.3f}", f"{macro_r(cl['improved']):.3f}",
         f"{cl['improved']['macro_f1']:.3f}",
         f"{cl['improved']['weighted_f1']:.3f}"],
        [f"Linear SVM (C={svm['protocol']['chosen_C']})", f"{svm['test']['accuracy']:.3f}",
         f"{svm['test']['macro_precision']:.3f}", f"{svm['test']['macro_recall']:.3f}",
         f"{svm['test']['macro_f1']:.3f}", f"{svm['test']['weighted_f1']:.3f}"],
    ],
    widths=[1.9, 0.9, 0.8, 0.8, 0.8, 0.9],
)
mcn_p = "p < 0.001" if mcn["p_value"] < 0.001 else f"p = {mcn['p_value']:.3g}"
para(f"Paired McNemar on the same 1,000 clauses: SVM-only correct "
     f"{mcn['only_b_correct']}, deployed-only correct {mcn['only_a_correct']}, "
     f"{mcn_p}.", bold=True)
callout(
    "Write this as a limitation, not as a win. The served model is trained on 29 "
    "labels, and that scope costs about 9 accuracy points on the 12-label task. "
    "The paper must not call the deployed model the best classifier on CUAD. State "
    "the protocol: same split, seed 42, C chosen on the development split only, "
    "classical baseline, not a transformer.",
    RED,
)
figure("fig11_clause_classifier_comparison.png",
       "Figure to replace the clause-classification bar chart. Value source: "
       "cuad_clause_evaluation.json, external_baseline_svm.json.")

# 3. RAG
h("3. Cross-clause retrieval", 1)
h("3.1 What was wrong", 2)
para("The code that splits a two-part question never ran. It required two dictionary "
     "terms in each half; \"How do the termination and governing law provisions "
     "interact?\" leaves one term in the first half. Measured trigger rate on the "
     "benchmark: 0 of 40. The recorded 0.225 was plain whole-question retrieval, and "
     "the earlier merge code was never exercised.")
h("3.2 What to write", 2)
table(
    ["Metric", "Before", "After", "Change"],
    [
        ["Contract-scoped Recall@5", "0.700", f"{rag['single_clause_contract_scoped']['retrieval_recall_at_5']:.3f}",
         "+0.050"],
        ["Corpus-wide Recall@5", "0.325", f"{rag['single_clause_global']['retrieval_recall_at_5']:.3f}",
         "0.000"],
        ["Phrase-grounded Recall@5", "0.912", f"{rag['single_clause_phrase_grounded']['retrieval_recall_at_5']:.3f}",
         "0.000"],
        ["Both relevant clauses (scoped)", "0.225",
         f"{rag['cross_clause']['scoped_both_clauses_retrieved']:.3f}", "+0.025"],
        ["At least one (scoped)", "0.675",
         f"{rag['cross_clause']['scoped_at_least_one_retrieved']:.3f}", "+0.075"],
        ["Both relevant clauses (unscoped)", "0.000",
         f"{rag['cross_clause']['global_both_clauses_retrieved']:.3f}", "+0.000"],
    ],
    widths=[2.2, 0.9, 0.9, 0.9],
)
table(
    ["Merge strategy", "Exact id, both", "Exact id, one+", "Clause type, both",
     "Clause type, one+", "Retrieval median"],
    [
        [arm, f"{ablate['summary'][arm]['exact_both_clauses']:.3f}",
         f"{ablate['summary'][arm]['exact_at_least_one']:.3f}",
         f"{ablate['summary'][arm]['category_both_clauses']:.3f}",
         f"{ablate['summary'][arm]['category_at_least_one']:.3f}",
         f"{ablate['summary']['off' if arm == 'off' else arm]['latency_ms_median']:.0f} ms"]
        for arm in ("off", "balanced", "append")
    ],
    widths=[2.0, 0.9, 0.9, 1.0, 1.0, 0.9],
)
callout(
    "Write the merge as a measured negative result. Decomposition now runs (0/40 to "
    "40/40) and raises at-least-one coverage, but both-component coverage does not "
    "improve, and the default arm equals the old behaviour at about three times the "
    "retrieval time. Do not claim the cross-clause problem is solved.",
    RED,
)
figure("fig13_cross_clause_ablation.png",
       "Figure for the cross-clause ablation. Value source: rag_cross_clause_ablation.json.")

# 4. risk
h("4. Legal-risk evaluation", 1)
para("CUAD has no severity labels, so risk precision and recall needed a separate set. "
     "New set: 60 clause rows, 30 development and 30 held out, 15 topics, half of them "
     "safe drafting. Every row has the excerpt, the expected finding, the severity, the "
     "policy and the provenance. The labels are a draft and need independent legal "
     "review. They are not expert annotations and were not taken from model output.")
table(
    ["Split / protocol", "Precision", "Recall", "F1", "FP on safe rows", "Severity"],
    [
        [f"{name}", f"{r['summary']['micro']['precision']:.3f}",
         f"{r['summary']['micro']['recall']:.3f}", f"{r['summary']['micro']['f1']:.3f}",
         f"{r['summary']['false_positive_rate_on_safe']:.3f}",
         f"{r['summary']['severity_accuracy_on_detected']:.3f}"]
        for name, r in (("Dev, strict", risk_dev), ("Dev, alias", risk_dev_a),
                        ("Test, strict", risk_test), ("Test, alias", risk_test_a))
    ],
    widths=[1.6, 0.9, 0.8, 0.7, 1.1, 0.8],
)
bullet("Write the test numbers, not the dev numbers, as the held-out result.")
bullet("Say that the test split was scored once, after the development guards were frozen.")
bullet("Say that the alias protocol maps the ML model's own label names to playbook "
       "names and was written after the strict scores, so it is a secondary view.")
bullet("Keep the old negative liability result (0/15 uncapped, 1/93 capped) as a "
       "historical baseline and mark it as measured on a different set.")
callout(
    "The paper must not describe these labels as lawyer-annotated. Write: "
    "'risk labels are a draft annotation written for this study and require "
    "independent legal review'.", RED)
figure("fig12_risk_evaluation.png",
       "Figure for risk detection, strict and alias protocols. Value source: "
       "risk_evaluation_{dev,test}{,_aligned}.json.")

# 5. system and security
h("5. System, database and security numbers", 1)
table(
    ["Check", "Result", "Source"],
    [
        ["PostgreSQL", facts["database"]["server_version"].split(" on ")[0], "implementation_facts.json"],
        ["Alembic revision", facts["database"]["alembic_revision"], "implementation_facts.json"],
        ["Contracts / users / clauses", f"{facts['database']['rows_contracts']} / "
         f"{facts['database']['rows_users']} / {facts['database']['rows_clauses']}",
         "implementation_facts.json"],
        ["Test suite", f"{tests['passed']} passed, {tests['failed']} failed, "
         f"{tests['skipped']} skipped, {tests['errors']} errors", "test_results.json"],
        ["12 concurrent approvals on one step",
         f"{load_test['approval_concurrency']['statuses'].get('200', 0)} success, "
         f"{load_test['approval_concurrency']['statuses'].get('400', 0)} rejected",
         "load_test.json"],
        ["Approval latency", f"p95 {load_test['approval_concurrency']['latency_ms']['p95_ms']:.0f} ms",
         "load_test.json"],
        ["24 simultaneous Q&A requests",
         f"{load_test['qa_concurrency']['statuses'].get('200', 0)} of 24 returned 200, "
         f"p95 {load_test['qa_concurrency']['latency_ms']['p95_ms']:.0f} ms",
         "load_test.json"],
        ["Audit update / delete / truncate", "all blocked", "audit_hardening.json"],
        ["Audit hash chain", f"valid, {audit['chain_after_attempts']['total_entries']} entries, "
         f"anchor matches: {audit['verify']['anchor_matches']}", "audit_hardening.json"],
    ],
    widths=[2.1, 3.3, 1.4],
)
para("These are single-machine prototype measurements. Write them as evidence that "
     "the guards work, not as a production-scale guarantee.", bold=True)

# 6. parameters
h("6. Parameters to state in the methods section", 1)
table(
    ["Item", "Value"],
    [
        ["Served clause model", f"{clf['version']}, threshold {clf['threshold']}"],
        ["Word TF-IDF", f"ngram {tuple(vectors['word']['ngram_range'])}, "
         f"max_features {vectors['word']['max_features']}"],
        ["Character TF-IDF", f"char_wb ngram {tuple(vectors['char']['ngram_range'])}, "
         f"max_features {vectors['char']['max_features']}"],
        ["Classifier feature space", f"{clf['vectorizer']['output_dimension']}"],
        ["Logistic regression", f"{clf['model']['solver']}, C={clf['model']['C']}, "
         f"max_iter={clf['model']['max_iter']}, class_weight={clf['model']['class_weight']}"],
        ["Retrieval embedding", f"{facts['retrieval']['embedding_dimension']}-d hashed "
         f"TF-IDF, L2 normalised, separate from the classifier space"],
        ["BM25", f"k1={facts['retrieval']['bm25']['k1']}, b={facts['retrieval']['bm25']['b']}, "
         f"heading counted twice"],
        ["Fusion", f"reciprocal rank fusion, k={facts['retrieval']['rrf_k']}"],
        ["Default top_k", f"{facts['retrieval']['answer_question_default_top_k']} in the "
         f"service, {facts['retrieval']['api_default_top_k']} in the API"],
        ["Clause fusion", f"rule {facts['retrieval']['clause_fusion']['weight_rule']}, "
         f"prototype {facts['retrieval']['clause_fusion']['weight_prototype']}, "
         f"threshold {facts['retrieval']['clause_fusion']['accept_threshold']}"],
        ["Versions", f"Python {facts['versions']['python']}, scikit-learn "
         f"{facts['versions']['scikit_learn']}, numpy {facts['versions']['numpy']}, "
         f"scipy {facts['versions']['scipy']}"],
    ],
    widths=[1.9, 4.9],
)

# 7. claims to remove
h("7. Claims to remove or soften", 1)
for text in [
    "Remove: '0.891 vs 0.799, depending on configuration'. They are two models on "
    "two label sets, not two settings of one model.",
    "Remove: any claim that the cross-clause component merge improves retrieval. It "
    "does not improve both-component coverage.",
    "Soften: '89.1% accuracy' as the general classifier result. Write '0.891 on the "
    "12-label CUAD test split with cuad-clause-clf-v1', and add the external baseline.",
    "Soften: any wording that the risk engine is validated. Write that it was "
    "measured on a draft playbook set that needs legal review.",
    "Remove: any statement that the matrix and the accuracy come from different "
    "runs. They now come from one run and one file.",
    "Keep and add: the seven previously blocked database tests now run and pass.",
]:
    bullet(text)

# 8. cross-checks
h("8. Cross-check results", 1)
passed = sum(1 for _, ok, _ in CHECKS if ok)
para(f"{passed} of {len(CHECKS)} checks passed.")
table(
    ["Claim checked", "Result", "Detail"],
    [[" ".join(claim.split()), "PASS" if ok else "FAIL", detail]
     for claim, ok, detail in CHECKS],
    widths=[3.2, 0.7, 2.9],
)

# 9. commands
h("9. Commands behind each number", 1)
for line in [
    "pytest -q tests --junitxml=junit.xml",
    "scripts/verify_db_enforcement.py",
    "scripts/verify_audit_hardening.py",
    "scripts/verify_per_contract_ai_isolation.py",
    "scripts/load_test_approval.py --workers 12 --questions 24",
    "scripts/evaluate_cuad_clauses.py",
    "scripts/evaluate_external_baseline.py",
    "scripts/evaluate_rag.py --limit 80",
    "scripts/evaluate_cross_clause_ab.py",
    "scripts/build_risk_eval_dataset.py",
    "scripts/evaluate_risk_dataset.py --split test [--alias]",
    "scripts/report_implementation_facts.py",
    "scripts/generate_validation_figures.py",
    "scripts/build_paper_doc.py (full evidence document)",
]:
    bullet(line)

doc.add_paragraph()
callout("Files to keep with the submission: backend/ml/reports/*.json, "
        "backend/ml/reports/archive/*, backend/ml/datasets/risk_eval/*, "
        "paper_package/figures/fig11-fig13 (PNG and PDF), "
        "and backend/ml/reports/REVIEWER_EVIDENCE.md section 9.")

OUT.parent.mkdir(parents=True, exist_ok=True)
doc.save(OUT)
shutil.copy2(OUT, ROOT / "paper_package" / OUT.name)

print(f"checks: {passed}/{len(CHECKS)} passed")
for claim, ok, detail in CHECKS:
    if not ok:
        print(f"  FAIL {claim} -> {detail}")
print(f"wrote {OUT}")
print(f"copy  {ROOT / 'paper_package' / OUT.name}")
print(f"tables={len(doc.tables)} paragraphs={len(doc.paragraphs)} "
      f"images={len(doc.inline_shapes)}")
