"""Task H-3: measure the shift from CUAD clauses to real study clauses.

Compares the CUAD v1 test clauses with the clauses extracted from the real
study contracts in the disposable ``contracts_realstudy`` database:

1. text length (characters, words);
2. vocabulary overlap (share of tokens known from CUAD train, most frequent
   real-only tokens, top-word Jaccard);
3. served model confidence on real clauses (median, tail share < 0.45 and
   < 0.50, share predicted ``other``, predicted label share);
4. agreement between four classifiers on real clauses (served model,
   svm_calibrated candidate, hybrid rule+prototype, prototype-only): raw
   agreement and Cohen's kappa per pair, agreement count per label. Agreement
   is NOT accuracy: no human labels exist for the real clauses;
5. threshold sweep 0.30-0.70 for served and svm_calibrated: coverage on real
   clauses (no accuracy can be reported there) and accuracy/coverage on the
   CUAD test split for reference.

Output: results/task-h-real/cuad_vs_real.json

Usage (from backend/):
    .venv/Scripts/python.exe scripts/h_real_cuad_compare.py \
        --db-url postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

OUT_DIR = ROOT_DIR / "results" / "task-h-real"
CUAD_CLAUSES = BACKEND_DIR / "ml" / "datasets" / "cuad_clauses.jsonl"

BENCHMARK_LABELS = [
    "assignment", "audit_rights", "exclusivity", "governing_law", "insurance",
    "intellectual_property", "limitation_of_liability", "non_compete",
    "non_solicitation", "other", "termination", "warranty",
]
THRESHOLDS = [round(0.30 + 0.05 * i, 2) for i in range(9)]
TOKEN_RE = re.compile(r"[a-z]{3,}")


def tokens(text: str) -> list:
    return TOKEN_RE.findall((text or "").lower())


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return round(float(s[0]), 4)
    k = (len(s) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return round(float(s[lo] + (s[hi] - s[lo]) * (k - lo)), 4)


def length_block(texts):
    chars = [len(t) for t in texts]
    words = [len(t.split()) for t in texts]
    return {
        "n": len(texts),
        "chars": {"median": pct(chars, 0.5), "p10": pct(chars, 0.1), "p90": pct(chars, 0.9),
                  "mean": round(sum(chars) / len(chars), 1) if chars else None},
        "words": {"median": pct(words, 0.5), "p10": pct(words, 0.1), "p90": pct(words, 0.9),
                  "mean": round(sum(words) / len(words), 1) if words else None},
    }


def wilson(successes: int, total: int, z: float = 1.96) -> list[float]:
    if total == 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def kappa(a: list, b: list) -> float | None:
    n = len(a)
    if n == 0:
        return None
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum((ca[k] / n) * (cb[k] / n) for k in set(ca) | set(cb))
    if pe >= 1.0:
        return 1.0
    return round((po - pe) / (1 - pe), 4)


def conf_summary(confs):
    return {
        "median": pct(confs, 0.5), "p10": pct(confs, 0.1), "p90": pct(confs, 0.9),
        "share_below_0.45": round(sum(1 for c in confs if c < 0.45) / len(confs), 4) if confs else None,
        "share_below_0.50": round(sum(1 for c in confs if c < 0.50) / len(confs), 4) if confs else None,
    }


def load_cuad_test():
    rows = []
    with CUAD_CLAUSES.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                row = json.loads(line)
                if row["split"] == "test" and row["label"] in BENCHMARK_LABELS:
                    rows.append(row)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    args = ap.parse_args()
    if "contracts_realstudy" not in args.db_url:
        raise SystemExit("refusing: --db-url must point to the disposable contracts_realstudy database")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    from sqlalchemy import create_engine, text

    from app.services.ai.clauses import (
        classify_clause_hybrid,
        classify_clause_prototype,
    )
    from app.services.ai.ml_clause_classifier import MLClauseClassifier
    from app.services.ai.metrics import (
        ACCEPTANCE_DEFINITIONS,
        accuracy_on_accepted,
        coverage,
        overall_with_fallback,
    )

    engine = create_engine(args.db_url)
    with engine.connect() as conn:
        real_rows = conn.execute(
            text(
                "SELECT cl.body, cl.category, cl.confidence, cl.classification_source, "
                "cl.needs_review, ct.title "
                "FROM clauses cl JOIN contracts ct ON ct.id = cl.contract_id "
                "WHERE ct.title LIKE 'Real study %' ORDER BY ct.title, cl.clause_number"
            )
        ).fetchall()
    if not real_rows:
        raise SystemExit("no clauses found for 'Real study %' contracts in contracts_realstudy")
    real_texts = [r[0] or "" for r in real_rows]
    real_db = {
        "category": [r[1] for r in real_rows],
        "confidence": [float(r[2] or 0.0) for r in real_rows],
        "source": [r[3] for r in real_rows],
        "needs_review": [bool(r[4]) for r in real_rows],
        "contract_title": [r[5] for r in real_rows],
    }

    cuad_test = load_cuad_test()
    cuad_texts = [r["text"] for r in cuad_test]
    cuad_labels = [r["label"] for r in cuad_test]

    # ---- 1. Length ------------------------------------------------------
    length = {"cuad_test": length_block(cuad_texts), "real_study": length_block(real_texts)}

    # ---- 2. Vocabulary ------------------------------------------------
    train_vocab = Counter()
    with CUAD_CLAUSES.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            if row["split"] == "train":
                train_vocab.update(tokens(row["text"]))
    train_vocab_set = set(k for k, v in train_vocab.items() if v >= 1)
    # ignore tokens seen only once to remove proper names / OCR noise
    train_core = set(k for k, v in train_vocab.items() if v >= 2)

    def oov(texts, vocab_ref):
        all_tok = []
        per_clause = []
        for t in texts:
            tk = tokens(t)
            all_tok.extend(tk)
            if tk:
                per_clause.append(1.0 - sum(1 for w in tk if w in vocab_ref) / len(tk))
        oov_types = sum(1 for w in set(all_tok) if w not in vocab_ref)
        tok_counter = Counter(all_tok)
        missing = [(w, c) for w, c in tok_counter.items() if w not in vocab_ref]
        missing.sort(key=lambda x: (-x[1], x[0]))
        return {
            "token_occurrences": len(all_tok),
            "oov_token_share_by_occurrence": round(
                sum(c for w, c in missing) / len(all_tok), 4) if all_tok else None,
            "oov_type_share": round(oov_types / len(set(all_tok)), 4) if all_tok else None,
            "mean_clause_oov_share": round(sum(per_clause) / len(per_clause), 4) if per_clause else None,
            "median_clause_oov_share": pct(per_clause, 0.5),
            "top_missing_tokens": [{"token": w, "count": c} for w, c in missing[:25]],
        }

    real_counter = Counter()
    for t in real_texts:
        real_counter.update(tokens(t))
    cuad_test_counter = Counter()
    for t in cuad_texts:
        cuad_test_counter.update(tokens(t))
    top_real = {w for w, _ in real_counter.most_common(500)}
    top_cuad = {w for w, _ in cuad_test_counter.most_common(500)}
    vocab = {
        "cuad_train_unique_tokens": len(train_vocab_set),
        "cuad_train_core_tokens_min_count_2": len(train_core),
        "real_vs_cuad_train_core": oov(real_texts, train_core),
        "cuad_test_vs_cuad_train_core": oov(cuad_texts, train_core),
        "real_vs_cuad_test_vocab": oov(real_texts, set(cuad_test_counter)),
        "top500_word_jaccard_real_vs_cuad_test": round(
            len(top_real & top_cuad) / len(top_real | top_cuad), 4),
        "note": "tokens are lower-case [a-z]{3,}; the core vocabulary keeps CUAD train "
                "tokens that occur at least twice, so single proper names are not counted as known",
    }

    # ---- 3. Classifiers on real clauses ---------------------------------
    served = MLClauseClassifier(model_choice="served")
    svm = MLClauseClassifier(model_choice="svm_calibrated")
    if not served.is_available:
        raise SystemExit("served clause model artifact is missing")
    if not svm.is_available:
        raise SystemExit("svm_calibrated clause model artifact is missing")

    served_pred = served.predict_batch(real_texts)
    svm_pred = svm.predict_batch(real_texts)
    labels = {}
    for name, preds in (("served", served_pred), ("svm_calibrated", svm_pred)):
        if any(p is None for p in preds):
            raise SystemExit(f"{name} returned no prediction for a clause")
        labels[name] = [p[0] for p in preds]
        confs = [p[1] for p in preds]
        labels[name + "_conf"] = confs
    proto = [classify_clause_prototype(t) for t in real_texts]
    labels["prototype"] = [p[0] for p in proto]
    labels["prototype_conf"] = [p[1] for p in proto]
    hybrid = [classify_clause_hybrid(t) for t in real_texts]
    labels["hybrid"] = [h[0] for h in hybrid]
    labels["hybrid_conf"] = [h[1] for h in hybrid]
    labels["hybrid_flagged"] = [bool(h[2]) for h in hybrid]

    # CUAD test predictions for reference accuracy
    cuad_pred = {"served": served.predict_batch(cuad_texts),
                 "svm_calibrated": svm.predict_batch(cuad_texts)}
    cuad_proto = [classify_clause_prototype(t) for t in cuad_texts]
    cuad_hybrid = [classify_clause_hybrid(t)[0] for t in cuad_texts]

    def acc_block(pred_labels, gold):
        correct = sum(1 for g, p in zip(gold, pred_labels) if g == p)
        per_label = {}
        for lab in BENCHMARK_LABELS:
            idx = [i for i, g in enumerate(gold) if g == lab]
            if not idx:
                continue
            hit = sum(1 for i in idx if pred_labels[i] == lab)
            per_label[lab] = {"support": len(idx), "recall": round(hit / len(idx), 4)}
        return {
            "samples": len(gold),
            "accuracy": round(correct / len(gold), 4),
            "accuracy_ci95": wilson(correct, len(gold)),
            "per_label_recall": per_label,
        }

    classifiers = {
        "served": {
            "label": "served model (cuad_clause_model.joblib, 29 labels, threshold 0.45)",
        },
        "svm_calibrated": {
            "label": "candidate model (cuad_clause_model_svm_calibrated.joblib, 29 labels, threshold 0.45)",
        },
        "hybrid": {
            "label": "hand-written rule + prototype fusion (classify_clause_hybrid), 40 categories",
        },
        "prototype": {
            "label": "prototype-only cosine classifier (classify_clause_prototype), 40 categories",
        },
    }
    n_real = len(real_texts)
    for name in ("served", "svm_calibrated", "hybrid", "prototype"):
        pl = labels[name]
        confs = labels[name + "_conf"]
        classifiers[name]["real_label_share"] = {
            k: {"count": v, "share": round(v / n_real, 4)}
            for k, v in Counter(pl).most_common()
        }
        classifiers[name]["real_confidence"] = conf_summary(confs)
        classifiers[name]["real_share_other"] = round(sum(1 for x in pl if x == "other") / n_real, 4)
        classifiers[name]["real_share_benchmark_11"] = round(
            sum(1 for x in pl if x in BENCHMARK_LABELS and x != "other") / n_real, 4)
    classifiers["hybrid"]["real_share_flagged"] = round(
        sum(labels["hybrid_flagged"]) / n_real, 4)
    classifiers["hybrid"]["real_flagged_note"] = (
        "flagged = fused score below 0.65, i.e. the fusion asks for human review")

    # CUAD test reference
    classifiers["served"]["cuad_test"] = acc_block(
        [p[0] for p in cuad_pred["served"]], cuad_labels)
    classifiers["svm_calibrated"]["cuad_test"] = acc_block(
        [p[0] for p in cuad_pred["svm_calibrated"]], cuad_labels)
    classifiers["prototype"]["cuad_test"] = acc_block(
        [p[0] for p in cuad_proto], cuad_labels)
    classifiers["hybrid"]["cuad_test"] = acc_block(cuad_hybrid, cuad_labels)
    classifiers["served"]["cuad_test"]["note"] = (
        "accuracy computed against CUAD gold labels (11 mapped labels + other)")
    classifiers["prototype"]["cuad_test"]["note"] = (
        "the prototype classifier never predicts 'other', so other-gold clauses are counted as errors")

    # Database-stored served labels (what the pipeline actually wrote)
    classifiers["served"]["pipeline_stored"] = {
        "category_share": {k: {"count": v, "share": round(v / n_real, 4)}
                           for k, v in Counter(real_db["category"]).most_common()},
        "source_share": {k: {"count": v, "share": round(v / n_real, 4)}
                         for k, v in Counter(real_db["source"]).most_common()},
        "needs_review_share": round(sum(real_db["needs_review"]) / n_real, 4),
        "note": "labels written to clauses.category by the live pipeline upload (Task H-2)",
    }

    # ---- 4. Agreement between classifiers (not accuracy) -----------------
    names = ["served", "svm_calibrated", "hybrid", "prototype"]
    pairs = {}
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            pa, pb = labels[a], labels[b]
            agree = sum(1 for x, y in zip(pa, pb) if x == y)
            per_label = {}
            for lab in sorted(set(pa) | set(pb)):
                both = sum(1 for x, y in zip(pa, pb) if x == lab and y == lab)
                any_ = sum(1 for x, y in zip(pa, pb) if x == lab or y == lab)
                per_label[lab] = {
                    "both": both,
                    "either": any_,
                    "share_of_either": round(both / any_, 4) if any_ else None,
                }
            pairs[f"{a}__vs__{b}"] = {
                "raw_agreement": round(agree / n_real, 4),
                "cohen_kappa": kappa(pa, pb),
                "per_label_agreement": per_label,
            }
    agreement = {
        "n_clauses": n_real,
        "pairs": pairs,
        "note": "agreement is NOT accuracy: the real clauses have no gold labels. "
                "Two classifiers can agree and both be wrong.",
    }

    # ---- 5. Threshold sweep ---------------------------------------------
    def real_sweep(preds, name):
        confs = [p[1] for p in preds]
        pl = [p[0] for p in preds]
        rows = []
        for t in THRESHOLDS:
            lab = coverage(pl, confs, t, "label_and_probability")
            bench = coverage(pl, confs, t, "benchmark_labels_with_probability", BENCHMARK_LABELS)
            prob_only = coverage(pl, confs, t, "probability_only")
            accepted = [
                pl[i] != "other" and confs[i] >= t
                for i in range(n_real)
            ]
            rows.append({
                "threshold": t,
                "coverage": lab["coverage"],
                "coverage_benchmark_labels_with_probability": bench["coverage"],
                "coverage_probability_only": prob_only["coverage"],
                "accepted": lab["accepted"],
                "accepted_benchmark_labels_with_probability": bench["accepted"],
                "accepted_probability_only": prob_only["accepted"],
                "share_other_or_fallback": lab["share_not_accepted"],
                "top_labels_accepted": dict(Counter(
                    pl[i] for i in range(n_real) if accepted[i]).most_common(6)),
                "accuracy_on_accepted": None,
                "note": "no human labels on real clauses; coverage only",
            })
        return rows

    def cuad_sweep(preds, gold):
        classes = [p[0] for p in preds]
        confs = [p[1] for p in preds]
        rows = []
        for t in THRESHOLDS:
            lab = accuracy_on_accepted(gold, classes, confs, t, "label_and_probability", BENCHMARK_LABELS)
            lab_all = overall_with_fallback(gold, classes, confs, t, "label_and_probability", BENCHMARK_LABELS)
            bench = overall_with_fallback(gold, classes, confs, t, "benchmark_labels_with_probability", BENCHMARK_LABELS)
            prob_only = overall_with_fallback(gold, classes, confs, t, "probability_only")
            raw_correct = sum(1 for g, c in zip(gold, classes) if g == c)
            rows.append({
                "threshold": t,
                "coverage": lab["coverage"],
                "coverage_benchmark_labels_with_probability": bench["coverage"],
                "coverage_probability_only": prob_only["coverage"],
                "accepted": lab["accepted"],
                "accepted_benchmark_labels_with_probability": bench["accepted"],
                "accepted_probability_only": prob_only["accepted"],
                "accuracy_on_accepted": lab["accuracy_on_accepted"],
                "accuracy_on_accepted_benchmark_labels_with_probability": bench["accuracy_on_accepted"],
                "accuracy_on_accepted_probability_only": prob_only["accuracy_on_accepted"],
                "overall_accuracy_with_fallback_other": lab_all["overall_accuracy_with_fallback"],
                "overall_accuracy_with_fallback_other_probability_only": prob_only["overall_accuracy_with_fallback"],
                "strict_top1_accuracy": round(raw_correct / len(gold), 4),
            })
        return rows

    sweep = {
        "thresholds": THRESHOLDS,
        "real_clauses": {
            "served": real_sweep(served_pred, "served"),
            "svm_calibrated": real_sweep(svm_pred, "svm_calibrated"),
        },
        "cuad_test": {
            "served": cuad_sweep(cuad_pred["served"], cuad_labels),
            "svm_calibrated": cuad_sweep(cuad_pred["svm_calibrated"], cuad_labels),
        },
        "definitions": ACCEPTANCE_DEFINITIONS,
        "definition": "three definitions are reported side by side: 'label_and_probability' "
                      "(coverage / accepted / accuracy_on_accepted columns), "
                      "'benchmark_labels_with_probability' (_benchmark_labels_with_probability "
                      "columns, the F2 table rule) and 'probability_only' (_probability_only "
                      "columns). See docs/METRICS.md.",
    }

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": "contracts_realstudy",
        "real_clauses_source": "clauses table joined to contracts with title LIKE 'Real study %'",
        "real_clauses": n_real,
        "real_contracts": len(set(real_db["contract_title"])),
        "cuad_test_clauses": len(cuad_test),
        "length": length,
        "vocabulary": vocab,
        "classifiers": classifiers,
        "agreement": agreement,
        "threshold_sweep": sweep,
    }
    (out_dir / "cuad_vs_real.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        k: result[k] for k in ("real_clauses", "cuad_test_clauses", "length")
    }, indent=2))
    print("agreement:", json.dumps({k: {kk: vv[kk] for kk in ("raw_agreement", "cohen_kappa")}
                                    for k, vv in pairs.items()}, indent=2))
    print("wrote", out_dir / "cuad_vs_real.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
