"""Part 1 (review fixes 3): cluster-bootstrap confidence intervals by contract.

Read-only.  Clauses from the same contract are related, so a clause-level
Wilson interval is too narrow.  This script resamples whole contracts with
replacement (10,000 resamples, fixed seed) and reports percentile 95%
intervals next to the saved Wilson interval where one exists.

Data sources (saved predictions, no retraining):
  * served strict / aligned predictions: ml/reports/cuad_clause_predictions.jsonl
    (1,000 CUAD test clauses, 74 held-out contracts)
  * Linear SVM: ml/reports/external_baseline_svm_predictions.jsonl
  * LEGAL-BERT and DistilBERT probes: results/task-2.1-transformer/*/predictions.csv
  * document-level extraction precision/recall/F1: saved pooled counts in
    ml/reports/cuad_clause_evaluation.json (per-contract counts are NOT saved)
  * 60 real-study contracts: clauses read only from contracts_realstudy
    (title LIKE 'Real study %'); the served model is re-run locally to get the
    per-clause label and probability, because those per-clause predictions were
    not saved.  Needs-review shares and analysis times come from
    results/task-h-real/operational_contracts.json.

Outputs:
    results/review-fixes-3/cluster_bootstrap.json
    results/review-fixes-3/cluster_bootstrap.md

Usage (from backend/):
    .venv/Scripts/python.exe scripts/review3_cluster_bootstrap.py
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import numpy as np

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

OUT_DIR = ROOT / "results" / "review-fixes-3"
CUAD_PRED = BACKEND / "ml" / "reports" / "cuad_clause_predictions.jsonl"
SVM_PRED = BACKEND / "ml" / "reports" / "external_baseline_svm_predictions.jsonl"
CUAD_EVAL = BACKEND / "ml" / "reports" / "cuad_clause_evaluation.json"
CUAD_META = BACKEND / "ml" / "datasets" / "cuad_meta.json"
TRANSFORMER_DIR = ROOT / "results" / "task-2.1-transformer"
STUDY_OPERATIONAL = ROOT / "results" / "task-h-real" / "operational_contracts.json"

RESAMPLES = 10_000
SEED = 20261222
Z95 = 1.96
REAL_STUDY_DB = "contracts_realstudy"
THRESHOLD = 0.45


def wilson(successes: int, total: int, z: float = Z95) -> list[float]:
    if total == 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - margin), 4),
            round(min(1.0, centre + margin), 4)]


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def percentile_ci(values: np.ndarray) -> list[float]:
    lo, hi = np.percentile(values, [2.5, 97.5])
    return [round(float(lo), 4), round(float(hi), 4)]


def macro_f1_from_recall_precision(mat: np.ndarray) -> float:
    """Macro-F1 over the evaluated labels from a KxK confusion matrix.

    ``mat[g, p]`` counts gold g predicted as p.  Only predictions inside the
    evaluated label set are in the matrix; out-of-set predictions still count
    as false negatives for their gold class (they never become a true
    positive), which matches sklearn f1_score(labels=labels, average='macro',
    zero_division=0) used by the saved reports.
    """
    k = mat.shape[1] - 1
    tp = np.diag(mat[:, :k]).astype(float)
    pred_total = mat[:, :k].sum(axis=0).astype(float)
    gold_total = mat.sum(axis=1).astype(float)
    precision = np.divide(tp, pred_total, out=np.zeros_like(tp), where=pred_total > 0)
    recall = np.divide(tp, gold_total, out=np.zeros_like(tp), where=gold_total > 0)
    denom = precision + recall
    f1 = np.divide(2 * precision * recall, denom, out=np.zeros_like(tp), where=denom > 0)
    return float(f1.mean())


def confusion_by_contract(golds: list[str], preds: list[str], groups: list[str],
                          labels: list[str]) -> tuple[list[str], np.ndarray, np.ndarray]:
    """Per-contract confusion matrices (inside the label set) and correct counts."""
    index = {label: i for i, label in enumerate(labels)}
    contracts = sorted(set(groups))
    cidx = {c: i for i, c in enumerate(contracts)}
    k = len(labels)
    # One extra column holds predictions outside the evaluated label set.  They
    # count as false negatives for the gold class but are not a predicted class,
    # which is how sklearn scores labels=labels with zero_division=0.
    mats = np.zeros((len(contracts), k, k + 1), dtype=np.float64)
    correct = np.zeros(len(contracts), dtype=np.float64)
    total = np.zeros(len(contracts), dtype=np.float64)
    for g, p, c in zip(golds, preds, groups):
        i = cidx[c]
        total[i] += 1
        if g == p:
            correct[i] += 1
        if g in index:
            mats[i, index[g], index[p] if p in index else k] += 1
    return contracts, mats, correct, total


def resample_weights(n: int, rng: np.random.Generator) -> np.ndarray:
    counts = np.zeros((RESAMPLES, n), dtype=np.float64)
    for b in range(RESAMPLES):
        picks = rng.integers(0, n, size=n)
        counts[b] = np.bincount(picks, minlength=n)
    return counts


def bootstrap_accuracy(correct: np.ndarray, total: np.ndarray,
                       weights: np.ndarray) -> dict:
    point = float(correct.sum() / total.sum())
    num = weights @ correct
    den = weights @ total
    draws = num / den
    return {
        "point": round(point, 4),
        "cluster_ci95": percentile_ci(draws),
        "n_contracts": int(len(correct)),
        "n_clauses": int(total.sum()),
        "bootstrap_se": round(float(draws.std(ddof=1)), 4),
    }


def bootstrap_macro_f1(mats: np.ndarray, weights: np.ndarray) -> dict:
    point = macro_f1_from_recall_precision(mats.sum(axis=0))
    draws = np.empty(RESAMPLES, dtype=np.float64)
    stacked = mats.reshape(len(mats), -1)
    for b in range(RESAMPLES):
        summed = (weights[b] @ stacked).reshape(mats.shape[1], mats.shape[2])
        draws[b] = macro_f1_from_recall_precision(summed)
    return {
        "point": round(point, 4),
        "cluster_ci95": percentile_ci(draws),
        "bootstrap_se": round(float(draws.std(ddof=1)), 4),
    }


def bootstrap_ratio_by_size(counts: np.ndarray, sizes: np.ndarray,
                            weights: np.ndarray) -> dict:
    """Ratio estimator (sum counts / sum sizes) over resampled clusters."""
    point = float(counts.sum() / sizes.sum())
    num = weights @ counts
    den = weights @ sizes
    draws = num / den
    return {
        "point": round(point, 4),
        "cluster_ci95": percentile_ci(draws),
        "wilson_ci95_clause_level": wilson(int(counts.sum()), int(sizes.sum())),
        "bootstrap_se": round(float(draws.std(ddof=1)), 4),
    }


def bootstrap_median(values: np.ndarray, weights: np.ndarray) -> dict:
    point = float(np.median(values))
    draws = np.empty(RESAMPLES, dtype=np.float64)
    for b in range(RESAMPLES):
        picks = np.repeat(np.arange(len(values)), weights[b].astype(int))
        draws[b] = np.median(values[picks])
    return {
        "point": round(point, 4),
        "cluster_ci95": percentile_ci(draws),
        "wilson_ci95_clause_level": None,
        "bootstrap_se": round(float(draws.std(ddof=1)), 4),
        "unit": "seconds per contract (analysis_seconds)",
    }


def paired_accuracy(a_correct: np.ndarray, b_correct: np.ndarray,
                    total: np.ndarray, weights: np.ndarray) -> dict:
    point_a = float(a_correct.sum() / total.sum())
    point_b = float(b_correct.sum() / total.sum())
    a_draws = (weights @ a_correct) / (weights @ total)
    b_draws = (weights @ b_correct) / (weights @ total)
    diff = a_draws - b_draws
    return {
        "a_point": round(point_a, 4),
        "b_point": round(point_b, 4),
        "difference_point": round(point_a - point_b, 4),
        "difference_cluster_ci95": percentile_ci(diff),
        "bootstrap_se": round(float(diff.std(ddof=1)), 4),
    }


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    meta = json.loads(CUAD_META.read_text(encoding="utf-8"))
    labels = meta["mapping"]["labels_used"]

    # ---------------- CUAD test (74 contracts, 1,000 clauses) ----------------
    served_rows = read_jsonl(CUAD_PRED)
    svm_rows = read_jsonl(SVM_PRED)
    gold = [r["label"] for r in served_rows]
    groups = [r["contract_id"] for r in served_rows]
    if len(served_rows) != 1000 or len(svm_rows) != 1000:
        raise SystemExit("expected 1,000 CUAD test rows in each prediction file")
    if [r["label"] for r in svm_rows] != gold or \
            [r["contract_id"] for r in svm_rows] != groups:
        raise SystemExit("SVM predictions are not aligned row-for-row with served")
    transformers = {}
    for name in ("legal-bert", "distilbert"):
        path = TRANSFORMER_DIR / name / "predictions.csv"
        with path.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        if len(rows) != 1000 or [r["gold"] for r in rows] != gold or \
                [r["contract_id"] for r in rows] != groups:
            raise SystemExit(f"{name} predictions are not aligned row-for-row")
        transformers[name] = [r["prediction"] for r in rows]

    systems = {
        "served_strict": [r["improved_prediction"] for r in served_rows],
        "served_aligned": [r["aligned_prediction"] for r in served_rows],
        "linear_svm": [r["svm_prediction"] for r in svm_rows],
        "legal_bert": transformers["legal-bert"],
        "distilbert": transformers["distilbert"],
    }

    contracts, _, _, totals = confusion_by_contract(gold, gold, groups, labels)
    weights = resample_weights(len(contracts), rng)

    per_system = {}
    correct_by_system = {}
    for name, preds in systems.items():
        _, mats, correct, total = confusion_by_contract(gold, preds, groups, labels)
        correct_by_system[name] = correct
        acc = bootstrap_accuracy(correct, total, weights)
        acc["wilson_ci95_clause_level"] = wilson(int(correct.sum()), int(total.sum()))
        mf1 = bootstrap_macro_f1(mats, weights)
        per_system[name] = {"accuracy": acc, "macro_f1": mf1}

    paired = {
        "served_strict_minus_linear_svm": paired_accuracy(
            correct_by_system["served_strict"], correct_by_system["linear_svm"],
            totals, weights),
        "served_strict_minus_legal_bert": paired_accuracy(
            correct_by_system["served_strict"], correct_by_system["legal_bert"],
            totals, weights),
        "served_aligned_minus_linear_svm": paired_accuracy(
            correct_by_system["served_aligned"], correct_by_system["linear_svm"],
            totals, weights),
        "served_aligned_minus_legal_bert": paired_accuracy(
            correct_by_system["served_aligned"], correct_by_system["legal_bert"],
            totals, weights),
        "note": ("Same 1,000 clauses and same 74 contracts for every pair; the "
                 "same contract resample is applied to both systems."),
    }

    # Document-level extraction: pooled counts are saved, per-contract counts are not.
    cuad_eval = json.loads(CUAD_EVAL.read_text(encoding="utf-8"))
    doc = cuad_eval["document_level"]["end_to_end_current_extractor"]["improved"]
    extraction_recall = cuad_eval["extraction"]

    not_saved = {
        "document_level_extraction": {
            "saved_pooled_counts": {
                "precision": doc["precision"], "recall": doc["recall"],
                "f1": doc["f1"], "tp": doc["tp"], "fp": doc["fp"], "fn": doc["fn"],
                "tn": doc["tn"], "cells": doc["tp"] + doc["fp"] + doc["fn"] + doc["tn"],
                "contracts": 74, "categories": 11,
            },
            "cluster_ci95": None,
            "reason": ("ml/reports/cuad_clause_evaluation.json saves only the "
                       "pooled confusion counts. Per-contract document-level "
                       "counts were not saved, and the CUAD source contracts are "
                       "not inside the project, so the 74-contract resample "
                       "cannot be formed. No interval is guessed."),
        },
        "span_extraction_recall": {
            "saved_pooled": {
                "recall": extraction_recall["recall"],
                "gold_spans_found": extraction_recall["gold_spans_found_in_extracted_clauses"],
                "gold_spans_considered": extraction_recall["gold_spans_considered"],
            },
            "cluster_ci95": None,
            "reason": "per-contract hit/total counts are not saved",
        },
    }

    # ---------------- 60 real EDGAR contracts (no labels) ----------------
    from sqlalchemy import create_engine, text
    from app.core.config import settings
    from app.services.ai.ml_clause_classifier import MLClauseClassifier
    from app.services.ai.metrics import coverage

    base = urlparse(settings.sqlalchemy_database_uri)
    if base.path.lstrip("/") == REAL_STUDY_DB:
        real_url = settings.sqlalchemy_database_uri
    else:
        real_url = urlunparse(base._replace(path="/" + REAL_STUDY_DB))
    if urlparse(real_url).path.lstrip("/") != REAL_STUDY_DB:
        raise SystemExit("refusing: read-only connection must target contracts_realstudy")
    engine = create_engine(real_url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT cl.contract_id, ct.title, cl.body "
                "FROM clauses cl JOIN contracts ct ON ct.id = cl.contract_id "
                "WHERE ct.title LIKE 'Real study %' "
                "ORDER BY ct.title, cl.clause_number"
            )).fetchall()
    finally:
        engine.dispose()
    if not rows:
        raise SystemExit("no real-study clauses found")

    real_contract_ids = [str(r[0]) for r in rows]
    real_texts = [r[2] or "" for r in rows]
    served = MLClauseClassifier(model_choice="served")
    if not served.is_available:
        raise SystemExit("served clause model artifact is missing")
    preds = served.predict_batch(real_texts)
    pred_labels = [p[0] for p in preds]
    pred_confs = [float(p[1]) for p in preds]

    real_contracts = sorted(set(real_contract_ids))
    rc_idx = {c: i for i, c in enumerate(real_contracts)}
    sizes = np.zeros(len(real_contracts), dtype=np.float64)
    other_counts = np.zeros(len(real_contracts), dtype=np.float64)
    below_counts = np.zeros(len(real_contracts), dtype=np.float64)
    rule_counts = {k: np.zeros(len(real_contracts), dtype=np.float64) for k in
                   ("label_and_probability", "benchmark_labels_with_probability",
                    "probability_only")}
    for cid, lab, conf in zip(real_contract_ids, pred_labels, pred_confs):
        i = rc_idx[cid]
        sizes[i] += 1
        if lab == "other":
            other_counts[i] += 1
        if conf < THRESHOLD:
            below_counts[i] += 1
        if lab != "other" and conf >= THRESHOLD:
            rule_counts["label_and_probability"][i] += 1
        if lab in labels and conf >= THRESHOLD:
            rule_counts["benchmark_labels_with_probability"][i] += 1
        if conf >= THRESHOLD:
            rule_counts["probability_only"][i] += 1

    real_weights = resample_weights(len(real_contracts), rng)
    real = {
        "contracts": len(real_contracts),
        "clauses": len(real_contract_ids),
        "source": "contracts_realstudy clauses (title LIKE 'Real study %'), read only",
        "served_predictions": ("re-run locally with the served model "
                               "ml/models/cuad_clause_model.joblib; per-clause "
                               "real predictions were not saved"),
        "share_labelled_other": bootstrap_ratio_by_size(other_counts, sizes, real_weights),
        "share_below_confidence_0.45": bootstrap_ratio_by_size(below_counts, sizes, real_weights),
        "coverage_at_0.45": {
            rule: bootstrap_ratio_by_size(counts, sizes, real_weights)
            for rule, counts in rule_counts.items()
        },
    }

    # Needs-review share and analysis time per contract: saved Task H file.
    operational = json.loads(STUDY_OPERATIONAL.read_text(encoding="utf-8"))
    if len(operational) != 60:
        raise SystemExit("expected 60 contracts in operational_contracts.json")
    op_contracts = [str(r["contract_id"]) for r in operational]
    if sorted(op_contracts) != real_contracts:
        raise SystemExit("operational_contracts.json contracts differ from DB contracts")
    review_counts = np.array([float(r["clauses_needs_review"]) for r in operational])
    review_sizes = np.array([float(r["clauses"]) for r in operational])
    analysis = np.array([float(r["analysis_seconds"]) for r in operational])
    real["needs_review_share"] = bootstrap_ratio_by_size(
        review_counts, review_sizes, real_weights)
    real["median_analysis_seconds"] = bootstrap_median(analysis, real_weights)
    real["median_analysis_seconds"]["point_from_saved_summary"] = 2.921
    real["median_analysis_seconds"]["saved_summary_source"] = \
        "results/task-h-real/STUDY_SUMMARY.md (seconds_per_contract.analysis_median)"

    # Verify the point estimates reproduce the saved values.
    checks = {
        "served_strict_accuracy": (per_system["served_strict"]["accuracy"]["point"], 0.799),
        "served_aligned_accuracy": (per_system["served_aligned"]["accuracy"]["point"], 0.859),
        "linear_svm_accuracy": (per_system["linear_svm"]["accuracy"]["point"], 0.893),
        "legal_bert_accuracy": (per_system["legal_bert"]["accuracy"]["point"], 0.847),
        "distilbert_accuracy": (per_system["distilbert"]["accuracy"]["point"], 0.804),
        "real_share_other": (real["share_labelled_other"]["point"], 0.4303),
        "real_below_0.45": (real["share_below_confidence_0.45"]["point"], 0.2902),
        "real_coverage_label_and_probability": (
            real["coverage_at_0.45"]["label_and_probability"]["point"], 0.3904),
        "real_coverage_benchmark_labels": (
            real["coverage_at_0.45"]["benchmark_labels_with_probability"]["point"], 0.494),
        "real_coverage_probability_only": (
            real["coverage_at_0.45"]["probability_only"]["point"], 0.7098),
        "real_needs_review_share": (real["needs_review_share"]["point"], 0.68),
        "served_strict_macro_f1": (per_system["served_strict"]["macro_f1"]["point"], 0.8233),
        "served_aligned_macro_f1": (per_system["served_aligned"]["macro_f1"]["point"], 0.8302),
        "svm_macro_f1": (per_system["linear_svm"]["macro_f1"]["point"], 0.8754),
        "legal_bert_macro_f1": (per_system["legal_bert"]["macro_f1"]["point"], 0.816),
        "distilbert_macro_f1": (per_system["distilbert"]["macro_f1"]["point"], 0.7837),
    }
    mismatches = {k: {"measured": a, "saved": b} for k, (a, b) in checks.items()
                  if abs(a - b) > 0.0006}
    if mismatches:
        raise SystemExit(f"point estimates do not match saved values: {mismatches}")

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "task": "Cluster-bootstrap confidence intervals by contract (review fixes 3, part 1)",
        "method": ("Non-parametric cluster bootstrap: whole contracts are sampled "
                   "with replacement; all clauses of a sampled contract enter "
                   "together. Percentile 95% interval over 10,000 resamples. "
                   "Paired differences use the same contract resample for both "
                   "systems. Wilson intervals are the old clause-level intervals "
                   "and are shown for comparison."),
        "resamples": RESAMPLES,
        "seed": SEED,
        "rng": "numpy.random.default_rng(seed), integers(0, n_contracts, size=n_contracts) per resample",
        "sources": {
            "served_strict_aligned": "backend/ml/reports/cuad_clause_predictions.jsonl",
            "linear_svm": "backend/ml/reports/external_baseline_svm_predictions.jsonl",
            "legal_bert": "results/task-2.1-transformer/legal-bert/predictions.csv",
            "distilbert": "results/task-2.1-transformer/distilbert/predictions.csv",
            "cuad_report": "backend/ml/reports/cuad_clause_evaluation.json",
            "real_study_operational": "results/task-h-real/operational_contracts.json",
            "real_study_db": "contracts_realstudy (read only)",
        },
        "cuad_test": {
            "clauses": 1000,
            "contracts": len(contracts),
            "systems": per_system,
            "paired_differences": paired,
            "point_estimates_verified_against_saved_values": {
                k: {"measured": a, "saved": b} for k, (a, b) in checks.items()},
        },
        "real_study_60_contracts": real,
        "could_not_bootstrap": not_saved,
    }
    (OUT_DIR / "cluster_bootstrap.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8")

    # ---------------- readable table ----------------
    lines = [
        "# Cluster-bootstrap 95% confidence intervals by contract",
        "",
        f"Generated: {payload['generated_at']}. Seed {SEED}; {RESAMPLES:,} resamples.",
        "",
        "Whole contracts are resampled with replacement, so clauses of one contract",
        "always stay together. The Wilson interval is the old clause-level interval.",
        "A percentile interval is a cluster interval; it is wider when contracts differ.",
        "",
        "## CUAD test (74 contracts, 1,000 clauses)",
        "",
        "| Metric | Point | Cluster 95% CI | Old Wilson 95% CI |",
        "|---|---:|---|---|",
    ]

    def row(label: str, acc: dict, mf1: dict | None = None) -> str:
        w = acc.get("wilson_ci95_clause_level")
        w_txt = f"{w[0]:.4f} - {w[1]:.4f}" if w else "not saved"
        return (f"| {label} | {acc['point']:.3f} | "
                f"{acc['cluster_ci95'][0]:.4f} - {acc['cluster_ci95'][1]:.4f} | {w_txt} |")

    for name, label in (
            ("served_strict", "Served clause model, strict accuracy"),
            ("served_aligned", "Served clause model, aligned accuracy"),
            ("linear_svm", "Linear SVM accuracy"),
            ("legal_bert", "LEGAL-BERT probe accuracy"),
            ("distilbert", "DistilBERT probe accuracy")):
        lines.append(row(label, per_system[name]["accuracy"]))
    lines += ["", "Macro-F1:", "",
              "| Metric | Point | Cluster 95% CI | Old Wilson 95% CI |",
              "|---|---:|---|---|"]
    for name, label in (
            ("served_strict", "Served strict macro-F1"),
            ("served_aligned", "Served aligned macro-F1"),
            ("linear_svm", "Linear SVM macro-F1"),
            ("legal_bert", "LEGAL-BERT macro-F1"),
            ("distilbert", "DistilBERT macro-F1")):
        mf1 = per_system[name]["macro_f1"]
        lines.append(f"| {label} | {mf1['point']:.3f} | "
                     f"{mf1['cluster_ci95'][0]:.4f} - {mf1['cluster_ci95'][1]:.4f} | - |")
    lines += ["", "Paired differences (same clauses, same contract resample):", "",
              "| Pair | A | B | A - B | Cluster 95% CI of A - B |",
              "|---|---:|---:|---:|---|"]
    for key in ("served_strict_minus_linear_svm", "served_strict_minus_legal_bert",
                "served_aligned_minus_linear_svm", "served_aligned_minus_legal_bert"):
        p = paired[key]
        lines.append(f"| {key.replace('_', ' ')} | {p['a_point']:.3f} | {p['b_point']:.3f} | "
                     f"{p['difference_point']:+.3f} | "
                     f"{p['difference_cluster_ci95'][0]:+.4f} - "
                     f"{p['difference_cluster_ci95'][1]:+.4f} |")
    lines += ["",
              "Document-level extraction precision/recall/F1 (0.748 / 0.601 / 0.667) "
              "could not be bootstrapped: only pooled counts "
              f"(tp={doc['tp']}, fp={doc['fp']}, fn={doc['fn']}, tn={doc['tn']}) are saved; "
              "per-contract counts are not saved and the CUAD source contracts are not "
              "in the project. No interval is given.",
              "",
              "## 60 real EDGAR contracts (3,156 clauses, no gold labels)",
              "",
              "| Metric | Point | Cluster 95% CI | Old Wilson 95% CI |",
              "|---|---:|---|---|"]
    for label, blk in (
            ("Share of clauses needing review", real["needs_review_share"]),
            ("Share labelled other", real["share_labelled_other"]),
            ("Share below confidence 0.45", real["share_below_confidence_0.45"])):
        w = blk["wilson_ci95_clause_level"]
        lines.append(f"| {label} | {blk['point']:.4f} | "
                     f"{blk['cluster_ci95'][0]:.4f} - {blk['cluster_ci95'][1]:.4f} | "
                     f"{w[0]:.4f} - {w[1]:.4f} |")
    for label, key in (
            ("Coverage at 0.45, label_and_probability", "label_and_probability"),
            ("Coverage at 0.45, benchmark_labels_with_probability",
             "benchmark_labels_with_probability"),
            ("Coverage at 0.45, probability_only", "probability_only")):
        blk = real["coverage_at_0.45"][key]
        w = blk["wilson_ci95_clause_level"]
        lines.append(f"| {label} | {blk['point']:.4f} | "
                     f"{blk['cluster_ci95'][0]:.4f} - {blk['cluster_ci95'][1]:.4f} | "
                     f"{w[0]:.4f} - {w[1]:.4f} |")
    med = real["median_analysis_seconds"]
    lines.append(f"| Median analysis time (s per contract) | {med['point']:.3f} | "
                 f"{med['cluster_ci95'][0]:.3f} - {med['cluster_ci95'][1]:.3f} | - |")
    lines += ["",
              "The served model was re-run locally on the 3,156 real clauses "
              "read from contracts_realstudy because per-clause real predictions were "
              "not saved. Point estimates reproduce the saved values "
              "(0.4303, 0.2902, 0.3904, 0.494, 0.7098, 0.68).",
              "",
              "## What could not be bootstrapped",
              "",
              "- Document-level extraction precision/recall/F1: per-contract counts not saved.",
              "- Extraction span recall: per-contract counts not saved.",
              "- The paper's Wilson interval for document-level F1 was not saved either."]
    (OUT_DIR / "cluster_bootstrap.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"wrote {OUT_DIR / 'cluster_bootstrap.json'}")
    print(f"wrote {OUT_DIR / 'cluster_bootstrap.md'}")
    print(json.dumps({
        "served_strict": per_system["served_strict"]["accuracy"],
        "served_aligned": per_system["served_aligned"]["accuracy"],
        "svm": per_system["linear_svm"]["accuracy"],
        "legal_bert": per_system["legal_bert"]["accuracy"],
        "distilbert": per_system["distilbert"]["accuracy"],
        "paired_served_minus_svm": paired["served_strict_minus_linear_svm"],
        "paired_served_minus_legal_bert": paired["served_strict_minus_legal_bert"],
        "real_other": real["share_labelled_other"],
        "real_needs_review": real["needs_review_share"],
        "real_median_time": real["median_analysis_seconds"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
