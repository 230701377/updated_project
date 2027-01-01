"""Render the served model's 12-label strict confusion matrix as a vector PDF.

Source: ``ml/reports/cuad_clause_evaluation.json`` and
``ml/reports/cuad_clause_predictions.jsonl`` produced by
``scripts/evaluate_cuad_clauses.py`` (CUAD v1, contract-held-out split, seed 42).

Protocol: strict. A prediction outside the 12 benchmark labels is an error; it
is reported separately and is NOT drawn as a matrix cell. The matrix therefore
sums to 912 (1000 scored clauses minus 88 out-of-label predictions), and
799 of those 912 cells are on the diagonal.

Writes:
  results/task-2.2-confusion/confusion_matrix_12.pdf
  results/task-2.2-confusion/confusion_matrix_12.png (preview only)
  results/task-2.2-confusion/error_analysis.json
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

REPORT = BACKEND_ROOT / "ml" / "reports" / "cuad_clause_evaluation.json"
PREDICTIONS = BACKEND_ROOT / "ml" / "reports" / "cuad_clause_predictions.jsonl"
OUT = BACKEND_ROOT.parent / "results" / "task-2.2-confusion"


def main() -> int:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    clause = report["clause_level"]
    labels = report["dataset"]["labels"]
    assert len(labels) == 12, labels

    matrix_full = np.array(clause["confusion_matrix_improved"]["matrix"])
    full_labels = clause["confusion_matrix_improved"]["labels"]
    index = {label: i for i, label in enumerate(full_labels)}
    matrix = np.array([[matrix_full[index[r], index[c]] for c in labels] for r in labels])
    outside = clause["out_of_label_set"]
    correct = int(np.trace(matrix))
    total = int(matrix.sum()) + int(outside["count"])
    assert correct == clause["improved"]["correct"] == 799, correct
    assert total == 1000, total

    rows = [json.loads(line) for line in PREDICTIONS.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    by_pair: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        pair = (row["label"], row["improved_prediction"])
        if pair[0] != pair[1] and pair[1] in labels:
            by_pair.setdefault(pair, []).append({
                "contract_id": row["contract_id"],
                "row_index": row["index"],
                "text": (row.get("text_head") or "")[:200],
            })
    top = sorted(by_pair.items(), key=lambda item: len(item[1]), reverse=True)[:5]
    top_confusions = [
        {"actual": pair[0], "predicted": pair[1], "count": len(examples),
         "examples": examples[:2]}
        for pair, examples in top
    ]

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "error_analysis.json").write_text(json.dumps({
        "source_report": str(REPORT.relative_to(BACKEND_ROOT.parent)),
        "protocol": "strict (out-of-label prediction = error)",
        "scored_clauses": total,
        "correct": correct,
        "accuracy": round(correct / total, 4),
        "matrix_sum": int(matrix.sum()),
        "out_of_label_predictions": outside,
        "top_5_confusions_within_12_labels": top_confusions,
        "note": ("Out-of-label predictions are listed separately. Adding them back "
                 "gives 912 + 88 = 1000 scored clauses."),
    }, indent=2), encoding="utf-8")

    plt.rcParams.update({
        "font.family": "serif",
        "font.serif": ["DejaVu Serif", "Times New Roman"],
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    })
    fig, ax = plt.subplots(figsize=(3.45, 3.55))
    im = ax.imshow(matrix, cmap="Blues", vmin=0, vmax=matrix.max())
    ax.set_xticks(range(len(labels)))
    ax.set_yticks(range(len(labels)))
    pretty = [label.replace("_", " ") for label in labels]
    ax.set_xticklabels(pretty, rotation=55, ha="right", fontsize=5.2)
    ax.set_yticklabels(pretty, fontsize=5.2)
    ax.set_xlabel("Predicted label", fontsize=6.5)
    ax.set_ylabel("True label", fontsize=6.5)
    for i in range(len(labels)):
        for j in range(len(labels)):
            value = int(matrix[i, j])
            if value:
                colour = "white" if value > matrix.max() * 0.55 else "black"
                weight = "bold" if i == j else "normal"
                ax.text(j, i, str(value), ha="center", va="center",
                        fontsize=5.4, color=colour, fontweight=weight)
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03)
    cbar.ax.tick_params(labelsize=5)
    cbar.set_label("Clauses", fontsize=6)
    ax.set_title(f"CUAD clause classifier, 12 labels\n"
                 f"{correct}/{matrix.sum()} in-label correct "
                 f"({outside['count']} out-of-label errors not shown)",
                 fontsize=6.5, pad=6)
    fig.tight_layout(pad=0.3)
    # Keep the page at the single-column width exactly; tight_layout has already
    # made room for the rotated labels.
    fig.savefig(OUT / "confusion_matrix_12.pdf", format="pdf")
    fig.savefig(OUT / "confusion_matrix_12.png", dpi=300)
    plt.close(fig)
    print(f"matrix sum {matrix.sum()}, correct {correct}, out-of-label {outside['count']}")
    print(f"Saved -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
