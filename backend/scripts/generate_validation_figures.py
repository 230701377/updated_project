"""Figures for the 9 December 2026 validation round.

Every value is read from a report under ``ml/reports/``; nothing is typed in.
Output: PNG (300 dpi) and PDF into ``paper_package/figures/``.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/generate_validation_figures.py
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPORTS = BACKEND_ROOT / "ml" / "reports"
OUT = BACKEND_ROOT.parent / "paper_package" / "figures"

BLUE = "#3568ff"
GRAY = "#94a3b8"
GREEN = "#10b981"
AMBER = "#f59e0b"
ROSE = "#f43f5e"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9,
    "axes.titlesize": 10,
    "axes.labelsize": 9,
    "axes.edgecolor": "#cbd5e1",
    "axes.grid": True,
    "grid.color": "#e5e7eb",
    "grid.linewidth": 0.6,
    "axes.axisbelow": True,
    "figure.dpi": 300,
})


def load(name: str) -> dict:
    return json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))


def save(fig, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(OUT / f"{name}.png", dpi=300, bbox_inches="tight")
    fig.savefig(OUT / f"{name}.pdf", bbox_inches="tight")
    plt.close(fig)
    print(f"  wrote {name}.png / .pdf")


def figure_classifier_comparison() -> None:
    clause = load("cuad_clause_evaluation")
    svm = load("external_baseline_svm")
    labels = ["Prototype\n(baseline)", "TF-IDF + logistic\nregression (deployed)",
              "Linear SVM\n(external baseline)"]
    acc = [clause["clause_level"]["baseline"]["accuracy"],
           clause["clause_level"]["improved"]["accuracy"],
           svm["test"]["accuracy"]]
    macro = [clause["clause_level"]["baseline"]["macro_f1"],
             clause["clause_level"]["improved"]["macro_f1"],
             svm["test"]["macro_f1"]]
    weighted = [clause["clause_level"]["baseline"]["weighted_f1"],
                clause["clause_level"]["improved"]["weighted_f1"],
                svm["test"]["weighted_f1"]]

    fig, ax = plt.subplots(figsize=(6.6, 3.4))
    x = np.arange(len(labels))
    width = 0.26
    for offset, values, name, colour in (
        (-width, acc, "Accuracy", GRAY),
        (0.0, macro, "Macro-F1", BLUE),
        (width, weighted, "Weighted-F1", GREEN),
    ):
        bars = ax.bar(x + offset, values, width, label=name, color=colour)
        ax.bar_label(bars, fmt="%.3f", fontsize=7, padding=1)
    ax.set_xticks(x, labels, fontsize=8)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Score")
    ax.set_title("Clause classification on the same 1,000 held-out clauses")
    ax.legend(frameon=False, ncols=3, loc="upper center", bbox_to_anchor=(0.5, -0.10), fontsize=7)
    save(fig, "fig11_clause_classifier_comparison")


def figure_risk_evaluation() -> None:
    dev = load("risk_evaluation_dev")
    dev_a = load("risk_evaluation_dev_aligned")
    test = load("risk_evaluation_test")
    test_a = load("risk_evaluation_test_aligned")
    groups = ["Dev (strict)", "Dev (alias)", "Test (strict)", "Test (alias)"]
    runs = [dev, dev_a, test, test_a]
    precision = [r["summary"]["micro"]["precision"] for r in runs]
    recall = [r["summary"]["micro"]["recall"] for r in runs]
    f1 = [r["summary"]["micro"]["f1"] for r in runs]
    fp_rate = [r["summary"]["false_positive_rate_on_safe"] for r in runs]

    fig, ax = plt.subplots(figsize=(6.6, 3.4))
    x = np.arange(len(groups))
    width = 0.2
    for offset, values, name, colour in (
        (-1.5 * width, precision, "Precision", BLUE),
        (-0.5 * width, recall, "Recall", GREEN),
        (0.5 * width, f1, "F1", AMBER),
        (1.5 * width, fp_rate, "False-positive rate", ROSE),
    ):
        bars = ax.bar(x + offset, values, width, label=name, color=colour)
        ax.bar_label(bars, fmt="%.2f", fontsize=6, padding=1)
    ax.set_xticks(x, groups)
    ax.set_ylim(0, 1.08)
    ax.set_ylabel("Score")
    ax.set_title("Risk detection on the playbook set (30 dev, 30 test rows)")
    ax.legend(frameon=False, ncols=4, loc="upper center", bbox_to_anchor=(0.5, -0.10), fontsize=7)
    save(fig, "fig12_risk_evaluation")


def figure_cross_clause_ablation() -> None:
    ab = load("rag_cross_clause_ablation")
    arms = ["off", "balanced", "append"]
    names = ["Whole question\n(earlier behaviour)", "Balanced merge\n(one slot each)",
             "Backbone + one per\ncomponent (default)"]
    exact_both = [ab["summary"][a]["exact_both_clauses"] for a in arms]
    exact_one = [ab["summary"][a]["exact_at_least_one"] for a in arms]
    cat_both = [ab["summary"][a]["category_both_clauses"] for a in arms]
    cat_one = [ab["summary"][a]["category_at_least_one"] for a in arms]

    fig, ax = plt.subplots(figsize=(6.6, 3.4))
    x = np.arange(len(arms))
    width = 0.2
    for offset, values, name, colour in (
        (-1.5 * width, exact_both, "Exact id, both", GRAY),
        (-0.5 * width, exact_one, "Exact id, one or more", BLUE),
        (0.5 * width, cat_both, "Clause type, both", GREEN),
        (1.5 * width, cat_one, "Clause type, one or more", AMBER),
    ):
        bars = ax.bar(x + offset, values, width, label=name, color=colour)
        ax.bar_label(bars, fmt="%.2f", fontsize=6, padding=1)
    ax.set_xticks(x, names, fontsize=8)
    ax.set_ylim(0, 1.08)
    ax.set_ylabel("Recall")
    ax.set_title("Cross-clause questions, contract-scoped, 40 questions, top_k = 8")
    ax.legend(frameon=False, ncols=2, loc="upper center", bbox_to_anchor=(0.5, -0.12), fontsize=7)
    save(fig, "fig13_cross_clause_ablation")


def main() -> int:
    print("writing validation figures ...")
    figure_classifier_comparison()
    figure_risk_evaluation()
    figure_cross_clause_ablation()
    print(f"done -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
