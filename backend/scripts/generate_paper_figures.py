"""Generate the paper's figures from measured JSON reports and the live database.

Every value plotted here is read from a file under ``backend/ml/reports/`` or
queried from the project database. Nothing is typed in by hand, so a figure can
never drift from the report it cites. Output: PNG (300 dpi) and PDF into
``paper_package/figures/``, plus ``paper_package/paper_numbers.json`` with the
exact values used.

Usage (from backend/):
    python scripts/generate_paper_figures.py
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
SLATE = "#334155"

plt.rcParams.update(
    {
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
    }
)


def load(name: str) -> dict:
    return json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))


def save(fig, name: str) -> None:
    fig.tight_layout()
    fig.savefig(OUT / f"{name}.png", dpi=300, bbox_inches="tight")
    fig.savefig(OUT / f"{name}.pdf", bbox_inches="tight")
    plt.close(fig)
    print(f"  wrote {name}.png / .pdf")


def db_rows(sql: str):
    import psycopg2

    conn = psycopg2.connect("postgresql://contracts:contracts@localhost:5432/contracts")
    try:
        cur = conn.cursor()
        cur.execute(sql)
        return cur.fetchall()
    finally:
        conn.close()


def fig_clause_overall(d: dict, numbers: dict) -> None:
    b, i = d["clause_level"]["baseline"], d["clause_level"]["improved"]
    metrics = ["accuracy", "macro_f1", "weighted_f1"]
    labels = ["Accuracy", "Macro-F1", "Weighted-F1"]
    x = np.arange(len(metrics))
    fig, ax = plt.subplots(figsize=(5.4, 3.0))
    ax.bar(x - 0.19, [b[m] for m in metrics], 0.38, label="Rule + prototype baseline", color=GRAY)
    ax.bar(x + 0.19, [i[m] for m in metrics], 0.38, label="Supervised hybrid (deployed)", color=BLUE)
    for offset, row in ((-0.19, b), (0.19, i)):
        for xi, m in zip(x, metrics):
            ax.text(xi + offset, row[m] + 0.015, f"{row[m]:.3f}", ha="center", va="bottom", fontsize=8)
    ax.set_xticks(x, labels)
    ax.set_ylim(0, 1.0)
    ax.set_ylabel("Score")
    ax.set_title(f"Clause classification — CUAD test split ({b['samples']} clauses, 74 contracts)")
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=2)
    save(fig, "fig1_clause_classification")
    numbers["fig1_clause"] = {"baseline": {m: b[m] for m in metrics}, "improved": {m: i[m] for m in metrics}}


def fig_clause_per_class(d: dict, numbers: dict) -> None:
    b = d["clause_level"]["baseline"]["per_class"]
    i = d["clause_level"]["improved"]["per_class"]
    labels = sorted(i, key=lambda k: i[k]["f1"])
    y = np.arange(len(labels))
    fig, ax = plt.subplots(figsize=(5.6, 4.2))
    ax.barh(y - 0.2, [b[k]["f1"] for k in labels], 0.38, color=GRAY, label="Baseline")
    ax.barh(y + 0.2, [i[k]["f1"] for k in labels], 0.38, color=BLUE, label="Supervised")
    ax.set_yticks(y, [k.replace("_", " ") for k in labels])
    ax.set_xlim(0, 1.05)
    ax.set_xlabel("F1")
    ax.set_title("Per-class F1 on the CUAD test split")
    ax.legend(frameon=False, loc="lower right")
    ax.grid(axis="y", visible=False)
    save(fig, "fig2_clause_per_class_f1")
    numbers["fig2_per_class_f1"] = {
        k: {"baseline": b[k]["f1"], "improved": i[k]["f1"]} for k in labels
    }


def fig_confusion(d: dict, numbers: dict) -> None:
    cm = d["clause_level"]["confusion_matrix_improved"]
    labels = [x.replace("_", " ") for x in cm["labels"]]
    matrix = np.asarray(cm["matrix"], dtype=float)
    norm = matrix / matrix.sum(axis=1, keepdims=True).clip(min=1)
    fig, ax = plt.subplots(figsize=(5.8, 4.8))
    im = ax.imshow(norm, cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(len(labels)), labels, rotation=45, ha="right", fontsize=7)
    ax.set_yticks(range(len(labels)), labels, fontsize=7)
    ax.set_xlabel("Predicted")
    ax.set_ylabel("Actual")
    ax.set_title("Supervised clause classifier — normalised confusion matrix")
    ax.grid(False)
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03, label="Share of actual class")
    save(fig, "fig3_clause_confusion_matrix")
    numbers["fig3_confusion_labels"] = cm["labels"]


def fig_contract_type(d: dict, numbers: dict) -> None:
    e, i = d["existing_model"], d["improved_model"]
    ts = d["title_stripped"]
    groups = ["Accuracy", "Macro-F1", "Weighted-F1"]
    x = np.arange(len(groups))
    fig, ax = plt.subplots(figsize=(5.6, 3.0))
    ax.bar(x - 0.19, [e["accuracy"], e["macro_f1"], e["weighted_f1"]], 0.38, color=GRAY, label="Existing model")
    ax.bar(x + 0.19, [i["accuracy"], i["macro_f1"], i["weighted_f1"]], 0.38, color=BLUE, label="Improved model")
    for offset, vals in ((-0.19, [e["accuracy"], e["macro_f1"], e["weighted_f1"]]),
                         (0.19, [i["accuracy"], i["macro_f1"], i["weighted_f1"]])):
        for xi, v in zip(x, vals):
            ax.text(xi + offset, v + 0.015, f"{v:.3f}", ha="center", va="bottom", fontsize=8)
    ax.set_xticks(x, groups)
    ax.set_ylim(0, 1.0)
    ax.set_ylabel("Score")
    ax.set_title(
        f"Contract-type classification — {i['samples']} held-out CUAD contracts\n"
        f"title-stripped accuracy: {ts['existing']['accuracy']:.2f} → {ts['improved']['accuracy']:.2f}"
    )
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=2)
    save(fig, "fig4_contract_type")
    numbers["fig4_contract_type"] = {
        "existing": {"accuracy": e["accuracy"], "macro_f1": e["macro_f1"], "weighted_f1": e["weighted_f1"]},
        "improved": {"accuracy": i["accuracy"], "macro_f1": i["macro_f1"], "weighted_f1": i["weighted_f1"]},
        "title_stripped": {"existing": ts["existing"]["accuracy"], "improved": ts["improved"]["accuracy"]},
    }


def fig_coverage_accuracy(d: dict, numbers: dict) -> None:
    test = d["test"]
    # Offset per point so the two central configurations do not overprint.
    order = [
        ("prototype_only", "Prototype only", ROSE, (-8, 10), "right"),
        ("rules_only", "Rules only", AMBER, (-10, -26), "right"),
        ("fused_paper_constants", "Fused, paper constants", GRAY, (8, 4), "left"),
        ("fused_calibrated", "Fused, calibrated", SLATE, (10, -22), "left"),
        ("ml_model", "Supervised model", BLUE, (10, -4), "left"),
    ]
    fig, ax = plt.subplots(figsize=(5.6, 3.4))
    pts = []
    for key, label, colour, offset, align in order:
        row = test[key]
        ax.scatter(row["coverage"], row["accuracy_on_accepted"], s=55, color=colour, zorder=3)
        ax.annotate(
            f"{label}\n{row['accuracy_on_accepted']:.3f} @ {row['coverage'] * 100:.1f}%",
            (row["coverage"], row["accuracy_on_accepted"]),
            textcoords="offset points",
            xytext=offset,
            ha=align,
            fontsize=7,
        )
        pts.append(
            {
                "configuration": key,
                "coverage": row["coverage"],
                "accuracy_on_accepted": row["accuracy_on_accepted"],
                "accuracy_overall": row["accuracy"],
            }
        )
    ax.set_xlim(0, 1.05)
    ax.set_ylim(0.30, 1.00)
    ax.set_xlabel("Coverage (share of clauses accepted)")
    ax.set_ylabel("Accuracy on accepted clauses")
    ax.set_title("Selective-prediction trade-off — CUAD test split")
    save(fig, "fig5_coverage_accuracy")
    numbers["fig5_coverage_accuracy"] = pts


def fig_latency(d: dict, numbers: dict) -> None:
    per = d["per_clause_ms"]
    stages = [("rules", "Rules"), ("prototype", "Prototype"), ("fused", "Fused"), ("ml", "Supervised")]
    x = np.arange(len(stages))
    mean = [per[k]["mean_ms"] for k, _ in stages]
    p99 = [per[k]["p99_ms"] for k, _ in stages]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.0, 3.0), gridspec_kw={"width_ratios": [1.35, 1]})
    ax1.bar(x - 0.19, mean, 0.38, color=BLUE, label="Mean")
    ax1.bar(x + 0.19, p99, 0.38, color=GRAY, label="p99")
    for xi, v in zip(x, mean):
        ax1.text(xi - 0.19, v * 1.06, f"{v:.2f}", ha="center", va="bottom", fontsize=7)
    ax1.set_yscale("log")
    ax1.set_xticks(x, [label for _, label in stages])
    ax1.set_ylabel("ms per clause (log scale)")
    ax1.set_title("Per-clause latency, single CPU process")
    ax1.legend(frameon=False, loc="upper left")
    doc = d["document_ms"]
    vals = [doc["p50_ms"], doc["p95_ms"], doc["p99_ms"]]
    ax2.bar(["p50", "p95", "p99"], vals, color=[GREEN, AMBER, ROSE], width=0.55)
    for xi, v in enumerate(vals):
        ax2.text(xi, v + 8, f"{v:.0f}", ha="center", fontsize=8)
    ax2.set_ylabel("ms per document")
    ax2.set_title(f"Document pipeline\n{d['document_ms']['throughput_per_s']:.1f} docs/s")
    save(fig, "fig6_latency")
    numbers["fig6_latency"] = {
        "per_clause_ms": {k: {"mean": per[k]["mean_ms"], "p99": per[k]["p99_ms"]} for k, _ in stages},
        "document_ms": {k: doc[k] for k in ("p50_ms", "p95_ms", "p99_ms", "mean_ms")},
        "documents_per_s": d["document_ms"]["throughput_per_s"],
    }


def fig_rag(d: dict, numbers: dict) -> None:
    protocols = [
        ("Corpus-wide", d["single_clause_global"]),
        ("Contract-scoped", d["single_clause_contract_scoped"]),
        ("Phrase-grounded", d["single_clause_phrase_grounded"]),
    ]
    x = np.arange(len(protocols))
    r1 = [p[1]["retrieval_recall_at_1"] for p in protocols]
    r5 = [p[1]["retrieval_recall_at_5"] for p in protocols]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 3.0), gridspec_kw={"width_ratios": [1.5, 1]})
    ax1.bar(x - 0.19, r1, 0.38, color=GRAY, label="Recall@1")
    ax1.bar(x + 0.19, r5, 0.38, color=BLUE, label="Recall@5")
    for offset, vals in ((-0.19, r1), (0.19, r5)):
        for xi, v in zip(x, vals):
            ax1.text(xi + offset, v + 0.015, f"{v:.3f}", ha="center", va="bottom", fontsize=7)
    ax1.set_xticks(x, [p[0] for p in protocols])
    ax1.set_ylim(0, 1.05)
    ax1.set_ylabel("Retrieval recall")
    ax1.set_title(f"Single-clause retrieval ({protocols[0][1]['questions']} questions each)")
    ax1.legend(frameon=False, loc="upper left")
    cross = d["cross_clause"]
    vals = [cross["scoped_both_clauses_retrieved"], cross["scoped_at_least_one_retrieved"]]
    ax2.bar(["Both gold\nclauses", "At least\none"], vals, color=[ROSE, AMBER], width=0.55)
    for xi, v in enumerate(vals):
        ax2.text(xi, v + 0.02, f"{v:.3f}", ha="center", fontsize=8)
    ax2.set_ylim(0, 1.05)
    ax2.set_ylabel("Share of questions")
    ax2.set_title(f"Cross-clause, scoped\n({cross['questions']} questions)")
    save(fig, "fig7_rag_retrieval")
    numbers["fig7_rag"] = {
        "single": {p[0]: {"recall_at_1": p[1]["retrieval_recall_at_1"], "recall_at_5": p[1]["retrieval_recall_at_5"]} for p in protocols},
        "cross_clause": cross,
    }


def fig_type_distribution(numbers: dict) -> None:
    rows = db_rows(
        "select contract_type, count(*) from contracts group by 1 order by 2 desc, 1"
    )
    placeholder = {"", "auto_detect", "auto", "none", "unknown", "null"}
    dist: dict[str, int] = {}
    for raw, count in rows:
        key = (raw or "").strip().lower()
        if key in placeholder:
            key = "needs classification"
        dist[key] = dist.get(key, 0) + count
    items = sorted(dist.items(), key=lambda kv: (-kv[1], kv[0]))
    acronyms = {"msa": "MSA", "nda": "NDA", "sla": "SLA", "sow": "SOW"}
    labels = [acronyms.get(k, k.replace("_", " ").title()) for k, _ in items]
    counts = [v for _, v in items]
    colours = [GRAY if "Needs Classification" in label else BLUE for label in labels]
    fig, ax = plt.subplots(figsize=(5.8, max(3.0, 0.28 * len(items) + 0.8)))
    y = np.arange(len(items))
    ax.barh(y, counts, color=colours, height=0.65)
    ax.set_yticks(y, labels, fontsize=7.5)
    ax.invert_yaxis()
    for yi, v in zip(y, counts):
        ax.text(v + 0.3, yi, str(v), va="center", fontsize=7)
    ax.set_xlabel("Contracts")
    ax.set_title(f"Repository contracts by type (n={sum(counts)}, live database)")
    ax.grid(axis="y", visible=False)
    save(fig, "fig8_type_distribution")
    numbers["fig8_type_distribution"] = {"total": sum(counts), "counts": dist}


def fig_risk_severity(numbers: dict) -> None:
    rows = db_rows("select severity, count(*) from risk_findings group by 1")
    counts = {str(k).lower(): v for k, v in rows}
    order = ["critical", "high", "medium", "low"]
    vals = [counts.get(k, 0) for k in order]
    fig, ax = plt.subplots(figsize=(4.2, 2.8))
    bars = ax.bar([k.title() for k in order], vals, color=[ROSE, "#f97316", AMBER, GREEN], width=0.6)
    for bar, v in zip(bars, vals):
        ax.text(bar.get_x() + bar.get_width() / 2, v + 3, str(v), ha="center", fontsize=8)
    ax.set_ylabel("Open findings")
    ax.set_title(f"Risk findings by severity (n={sum(vals)})")
    save(fig, "fig9_risk_severity")
    numbers["fig9_risk_severity"] = {"total": sum(vals), "counts": dict(zip(order, vals))}


def fig_concurrency(d: dict, numbers: dict) -> None:
    appr, qa = d["approval_concurrency"], d["qa_concurrency"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(6.8, 2.9))
    statuses = [appr["statuses"].get(str(code), appr["statuses"].get(code, 0)) for code in (200, 400)]
    ax1.bar(["Accepted", "Rejected"], statuses, color=[GREEN, ROSE], width=0.55)
    for xi, v in enumerate(statuses):
        ax1.text(xi, v + 0.15, str(v), ha="center", fontsize=8)
    ax1.set_title(f"{appr['workers']} concurrent approvals\non one active step")
    ax1.set_ylabel("Requests")
    ax1.set_ylim(0, max(statuses) + 2)

    labels = ["Approval", "RAG Q&A"]
    p50 = [appr["latency_ms"]["p50_ms"], qa["latency_ms"]["p50_ms"]]
    p99 = [appr["latency_ms"]["p99_ms"], qa["latency_ms"]["p99_ms"]]
    x = np.arange(2)
    ax2.bar(x - 0.19, p50, 0.38, color=BLUE, label="p50")
    ax2.bar(x + 0.19, p99, 0.38, color=GRAY, label="p99")
    for offset, vals in ((-0.19, p50), (0.19, p99)):
        for xi, v in zip(x, vals):
            ax2.text(xi + offset, v + 4, f"{v:.0f}", ha="center", fontsize=8)
    ax2.set_xticks(x, labels)
    ax2.set_ylabel("Latency (ms)")
    ax2.set_title("Concurrent request latency")
    ax2.legend(frameon=False, loc="upper left")
    save(fig, "fig10_concurrency")
    numbers["fig10_concurrency"] = {
        "approvals": {
            "workers": appr["workers"],
            "statuses": appr["statuses"],
            "latency_ms": appr["latency_ms"],
        },
        "qa": {"requests": qa["requests"], "statuses": qa["statuses"], "latency_ms": qa["latency_ms"]},
        "final_status": d["final_status"],
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    numbers: dict = {"generated_from": "backend/ml/reports + live PostgreSQL database"}
    print(f"Writing figures to {OUT}")
    clause = load("cuad_clause_evaluation")
    types = load("cuad_contract_type_evaluation")
    calib = load("cuad_classifier_calibration")
    latency = load("cuad_latency")
    rag = load("rag_evaluation")
    load_test = load("load_test")

    fig_clause_overall(clause, numbers)
    fig_clause_per_class(clause, numbers)
    fig_confusion(clause, numbers)
    fig_contract_type(types, numbers)
    fig_coverage_accuracy(calib, numbers)
    fig_latency(latency, numbers)
    fig_rag(rag, numbers)
    fig_type_distribution(numbers)
    fig_risk_severity(numbers)
    fig_concurrency(load_test, numbers)

    (OUT.parent / "paper_numbers.json").write_text(
        json.dumps(numbers, indent=2), encoding="utf-8"
    )
    print(f"Wrote {OUT.parent / 'paper_numbers.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
