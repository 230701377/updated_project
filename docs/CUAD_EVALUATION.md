# CUAD v1 evaluation of the CLM pipeline

Everything in this document comes from running the scripts in
`backend/scripts/` against the local copy of CUAD v1. Every number is written
to a JSON report by those scripts first and transcribed here; nothing is
estimated.

> **Dataset.** CUAD v1 — Hendrycks, Burns, Chen, Ball, *CUAD: An
> Expert-Annotated NLP Dataset for Legal Contract Review*, NeurIPS 2021
> Datasets & Benchmarks Track. DOI [10.5281/zenodo.4595826](https://doi.org/10.5281/zenodo.4595826).
> 510 commercial contracts filed with the SEC, 13,823 annotated clause spans
> across 41 categories, licensed CC BY 4.0.

---

## 1. What was integrated, and what was not

CUAD supplies **clause-presence annotations only**. It has no risk severity
labels and no labels from this project's contract-type taxonomy. The
integration therefore keeps the three learned components separate:

| Component | CUAD used for | Artifact | Served by the API? |
|---|---|---|---|
| Clause classification (`clauses.py`) | Training + contract-level held-out evaluation | `ml/models/cuad_clause_model.joblib` | **Yes**, when the artifact exists |
| Contract-type classification (`ml_contract_type.py`) | Transfer evaluation + optional retraining | `ml/models/cuad_contract_type_model.joblib` | No — kept separate, see §6 |
| Risk scoring (`risk.py`, `ml_risk_engine.py`) | Nothing. No use as a benchmark | unchanged | unchanged |

The clause model is only used for the **11 categories CUAD actually covers**.
A clause the model calls `other` falls through to the existing hand-written
prototype classifier, so the served `category` is still always one of the 40
values in `CATEGORIES`. With the artifact absent, `classify_clause` behaves
exactly as before.

```
extract_clauses()                    unchanged
        │
        ▼
classify_clause(body)
        │
        ├─ CUAD model (11 categories, p >= 0.45) ──► category, probability
        │
        └─ otherwise ──► classify_clause_prototype()  (40 categories, unchanged)
```

## 2. Category mapping

23 of CUAD's 41 categories were mapped onto 11 categories of this project.
Some CUAD categories collapse into one internal label (all licensing and IP
ownership → `intellectual_property`). 18 categories were deliberately left
unmapped: 5 are metadata/entity or date fields rather than clause classes, and
13 have no counterpart in this taxonomy. Forcing them onto a nearest label
would have manufactured labels that the report would then have scored.

| CUAD category | Internal label | Gold spans |
|---|---|---:|
| Governing Law | `governing_law` | 464 |
| Non-Compete | `non_compete` | 259 |
| Exclusivity | `exclusivity` | 410 |
| No-Solicit Of Employees / Of Customers | `non_solicitation` | 149 |
| Termination For Convenience | `termination` | 246 |
| Anti-Assignment | `assignment` | 654 |
| Audit Rights | `audit_rights` | 643 |
| Cap On Liability / Uncapped Liability | `limitation_of_liability` | 839 |
| Warranty Duration | `warranty` | 176 |
| Insurance | `insurance` | 560 |
| Renewal Term | `renewal` | 210 |
| Notice Period To Terminate Renewal | `auto_renewal` | 122 |
| Price Restrictions | `pricing` | 27 |
| License Grant, IP Ownership Assignment, Joint IP Ownership, Non-Transferable License, Irrevocable/Perpetual License, Affiliate License (×2), Unlimited License | `intellectual_property` | 1 889 |

Full mapping and per-category reasons: `backend/ml/datasets/cuad_meta.json`.

Three mapped categories were then **excluded for insufficient support** after
filtering, and this is reported rather than hidden:

| Category | Train | Dev | Test | Reason |
|---|---:|---:|---:|---|
| `renewal` | 71 | 19 | 7 | fewer than 15 clauses in the test split |
| `auto_renewal` | 12 | 1 | 0 | too few distinct clauses |
| `pricing` | 14 | 5 | 5 | 27 gold spans total, too few after deduplication |

The reported label space is therefore **11 CUAD-backed categories + `other`**.

## 3. Unit construction and leakage control

A clause-classification task needs negative examples. CUAD only annotates
where a clause *is*, so negatives were built from the same contract:

- **Positives** — a gold span whose category maps onto the internal taxonomy,
  40–1 500 characters, deduplicated by normalised text.
- **Negatives (`other`)** — up to 4 sentence-group windows per contract that
  overlap **no** gold span of **any** of the 41 categories. A window that
  touched an unmapped category was discarded too, so `other` never means "a
  clause CUAD labelled as something else".
- Spans dropped during preparation: 67 too short, 56 too long, 515 duplicates,
  674 overlapping a different mapped category (ambiguous gold). Reported in
  `cuad_meta.json`.

**Splitting is by contract, never by clause.** 510 contracts → 360 train /
75 dev / 75 test, stratified on the coarse contract family so rare families
appear on all sides. The vectorizer is fitted on the training contracts only.

Leakage check on the resulting test set: **4 of 1 000 test clauses (0.4 %)**
have an exact normalised duplicate in training. These are cross-contract
boilerplate sentences (e.g. the same "governed by the laws of Delaware"
clause appearing in two different contracts). The share is small enough that
it cannot explain the result, and it is reported so the effect is visible.

## 4. Clause classification: existing vs improved

Identical 1 000-clause test set (708 gold spans + 292 negatives) from 74
held-out contracts.

| System | Accuracy (95 % CI) | Macro-F1 | Weighted-F1 |
|---|---|---|---|
| Existing prototype classifier | 0.382 (0.352–0.413) | 0.296 | 0.360 |
| CUAD-trained classifier | **0.891 (0.870–0.909)** | **0.864** | **0.890** |

Paired McNemar test on the same clauses: 526 clauses that only the trained
model gets right, 17 that only the prototype classifier gets right,
χ² = 475.3, **p < 0.0001**. The improvement is not a few lucky clauses.

### Per-class results (test split)

| Category | Support | Baseline F1 | Improved P | Improved R | Improved F1 |
|---|---:|---:|---:|---:|---:|
| `assignment` | 92 | 0.523 | 0.954 | 0.902 | **0.927** |
| `audit_rights` | 68 | 0.000 | 0.957 | 0.985 | **0.971** |
| `exclusivity` | 51 | 0.230 | 0.791 | 0.667 | 0.723 |
| `governing_law` | 73 | 0.534 | 1.000 | 0.945 | **0.972** |
| `insurance` | 58 | 0.215 | 1.000 | 0.966 | **0.983** |
| `intellectual_property` | 168 | 0.269 | 0.903 | 0.887 | **0.895** |
| `limitation_of_liability` | 91 | 0.426 | 0.950 | 0.835 | **0.889** |
| `non_compete` | 25 | 0.195 | 0.600 | 0.600 | 0.600 |
| `non_solicitation` | 22 | 0.209 | 0.905 | 0.864 | **0.884** |
| `termination` | 33 | 0.308 | 0.800 | 0.848 | 0.824 |
| `warranty` | 27 | 0.154 | 0.909 | 0.741 | 0.816 |
| `other` | 292 | 0.484 | 0.841 | 0.942 | **0.889** |

The baseline fails in two distinct ways, both visible in its confusion
matrix: it assigns 52 `intellectual_property` clauses and 35 `assignment`
clauses to `other`, and it over-fires `non_solicitation` on 44 genuine
negatives. Its prototypes are English-language paraphrases of clause
headings; real EDGAR drafting does not use those phrasings.

The trained model's remaining errors are almost entirely gold spans that it
calls `other` (11 `limitation_of_liability`, 9 `intellectual_property`,
8 `exclusivity`), i.e. recall failures on unusually worded clauses rather
than confusions between two categories.

`non_compete` is the weakest class (F1 0.600, n = 25): non-compete language is
short, frequently embedded inside exclusivity or non-solicitation sections, and
the gold spans are often partial sentences. This is the first class to revisit.

## 5. Two findings about the rest of the pipeline

### 5.1 The heading extractor finds the text but segments it far too coarsely

`extract_clauses` is measured independently of any classifier by asking
whether each gold span's exact normalised text appears inside a produced
clause body:

- **Extraction recall: 0.998** (830 of 832 gold spans found).
- **Clauses per contract: median 3, max 79.**
- **Clause size: median 1 521 characters, max 158 831.**

So the text is captured, but whole articles are merged into single clauses.
That matters downstream: one clause gets exactly one category, one risk pass
and one page reference.

### 5.2 Consequently, end-to-end document recall is an extraction problem

Document-level presence (75 held-out contracts × 11 categories), two views:

| View | System | Precision | Recall | F1 |
|---|---|---:|---:|---:|
| Current extractor (deployed path) | Baseline | 0.656 | 0.236 | 0.347 |
| Current extractor (deployed path) | Improved | 0.840 | 0.118 | 0.207 |
| Matched ~400-char windows | Baseline | 0.544 | 0.795 | 0.646 |
| Matched ~400-char windows | Improved | **0.678** | **0.947** | **0.790** |

Read together: with fine segmentation the trained classifier recovers 94.7 %
of clause categories per contract (337 TP / 160 FP / 19 FN), against 79.5 %
for the prototypes. Through the *current* coarse extractor both systems
collapse, and the more decisive classifier actually recalls **less** (0.118),
because a 1 500-character article containing six clause types receives one
label. Improving clause segmentation is the highest-value follow-up work; the
classifier is no longer the bottleneck.

Reporting the second row alone would have flattered the model. Reporting only
the first would have blamed the classifier for an extraction defect.

## 6. Contract-type classification on real contracts

CUAD has no labels from this project's taxonomy. The labels below come from a
keyword mapping of CUAD's free-text `Document Name-Answer` field onto the 19
internal slugs; **this is this project's annotation, not CUAD ground truth**,
and mapping errors lower both systems' scores equally. 343 of 510 contracts
mapped (167 excluded). Split by contract: 243 train / 50 dev / 50 test.

| System | Accuracy (95 % CI) | Macro-F1 | Auto-accept coverage @ 0.45 |
|---|---|---|---|
| Existing served model (`contract-type-clf-v2`) | 0.260 (0.159–0.396) | 0.260 | **0.0 %** |
| Retrained with CUAD train contracts | **0.900 (0.786–0.957)** | **0.854** | — |

McNemar: 33 contracts improved-only, 1 existing-only, χ² = 28.26,
**p = 1.1 × 10⁻⁷**.

Two checks were run because a 0.26 → 0.90 jump invites suspicion:

1. **Title leakage.** The contract's own title ("DISTRIBUTOR AGREEMENT")
   appears in the body and is what the keyword mapping reads. Removing every
   occurrence of the title from the test contracts leaves the retrained model
   at **0.880** (existing: 0.200), so the gain is not a title-reading artifact.
2. **Regression on the existing domain.** On the 13 hand-written realistic
   documents held out in `train_contract_type_model.py`, the existing model
   scores **0.769** and the CUAD-augmented model **0.692** (10/13 vs 9/13,
   difference of one document, n = 13 — not statistically meaningful).

   Re-run after the title-marker override and ambiguity margin were added to the
   deployed classifier (`scripts/evaluate_contract_type_model.py`): **0.923**
   (12/13, CI 66.7–98.6 %), clear documents **8/8**, and 6/6 of the documents
   accepted above the 0.45 threshold correct; the one remaining miss (`ev-28`,
   license vs maintenance at 0.22/0.21) is routed to human review. The previous
   0.769 figure is kept above as the pre-change baseline.

`ml/models/cuad_contract_type_model.joblib` is written as a **separate
artifact and is not installed**. The API still serves `contract-type-clf-v2`.
Adopting it is a product decision: it is far better on real third-party
contracts and one document worse on the hand-written set.

Per-class on the CUAD test contracts (retrained model): `supplier` 1.000 F1
(n = 6), `partnership` 0.938 (15), `vendor` 0.923 (6), `license` 0.889 (5),
`service` 0.889 (8), `software` 0.857 (4), `consulting` 0.667 (2),
`maintenance` 0.667 (4).

## 7. Risk scoring: not evaluated, and why

CUAD annotates clause *presence*. It does not label risk severity, or even
whether a clause is risky. Any precision/recall/accuracy figure for the risk
engine computed from CUAD would be invented, so none is reported and
`risk.py` was not modified.

One **directional** check is included because it is cheap and diagnostic. It
compares two clause families whose direction is not in dispute — CUAD
`Uncapped Liability` vs `Cap On Liability` — on the 75 held-out contracts:

| CUAD family | Clauses | Flagged risky | Flag rate | Most predicted types |
|---|---:|---:|---:|---|
| Uncapped Liability | 15 | 15 | 1.000 | `unlimited_liability` 12 |
| Cap On Liability | 93 | 90 | 0.968 | `unlimited_liability` 53 |

**Result: the risk model does not separate them.** It flags 96.8 % of
explicitly *capped* liability clauses, and labels 53 of those 93 as
`unlimited_liability`. The synthetic training corpus does not contain enough
real "liability shall not exceed…" language, so the model has learned that
liability vocabulary is risky without learning the direction of the cap.

This is consistent with two pre-existing unit-test failures in the repository
(`test_no_findings_on_safe_contract`, `test_mutual_cap_is_not_flagged`), which
fail on a mutual liability cap being labelled `unlimited_liability`. Those two
tests fail identically with the CUAD artifacts removed, so they are not caused
by this work; they are the same defect seen from the other side.

Recommended fix (not done here, out of scope): add CUAD `Cap On Liability`
spans as verified `safe_clause` hard negatives to `risk_clauses.jsonl` and
retrain — CUAD can supply negatives for the risk model even though it cannot
supply risk labels.

## 8. Threats to validity

- **Contract-type labels are ours.** The keyword mapping in
  `cuad_common.CONTRACT_TYPE_RULES` is not CUAD ground truth; §6 results
  measure agreement with that mapping. 38 test classifications disagree with
  at least one system and each is listed with its CUAD title in the JSON report
  so the mapping can be audited.
- **Small test split for contract types.** 50 contracts, 8 of the mapped
  classes present. The 95 % CI (0.786–0.957) is honest about that.
- **The clause label space is partial.** 11 of 40 internal categories are
  CUAD-backed and the rest still rely on prototypes. The 0.891 figure is not
  an estimate for all 40 categories.
- **Negatives are model-free but heuristic.** `other` windows are defined by
  non-overlap with gold spans, not by a lawyer saying "this is not a clause".
- **CUAD's own population.** The authors note EDGAR contracts are "more
  complicated and heavily negotiated than the general population"; scores here
  are on that harder population.
- **One seed, one split.** Splits are deterministic (seed 42) but not
  cross-validated across seeds. Cross-validation over contracts would tighten
  the clause-level CIs at more compute cost.

## 9. Reproducing

From `backend/`, in order:

```bash
.venv/Scripts/python scripts/prepare_cuad_dataset.py
.venv/Scripts/python scripts/train_cuad_clause_model.py
.venv/Scripts/python scripts/evaluate_cuad_clauses.py
.venv/Scripts/python scripts/evaluate_cuad_contract_type.py
.venv/Scripts/python scripts/evaluate_cuad_risk_consistency.py
```

The CUAD folder is discovered automatically next to the repository, or pass
`--cuad-dir PATH` / set `CUAD_DIR`. Everything runs locally on scikit-learn
TF-IDF + logistic regression: no network calls, no paid APIs, no GPU.

| Output | Path |
|---|---|
| Clause units | `backend/ml/datasets/cuad_clauses.jsonl` |
| Contract split + types | `backend/ml/datasets/cuad_contracts.jsonl` |
| Mapping, counts, drops | `backend/ml/datasets/cuad_meta.json` |
| Clause model | `backend/ml/models/cuad_clause_model.joblib` |
| Clause evaluation | `backend/ml/reports/cuad_clause_evaluation.json` |
| Contract-type evaluation | `backend/ml/reports/cuad_contract_type_evaluation.json` |
| Risk consistency check | `backend/ml/reports/cuad_risk_consistency.json` |

## 10. Tables for the paper (LaTeX)

```latex
\begin{table}[t]
\centering
\caption{Clause classification on 1{,}000 held-out CUAD clause units
(74 contracts, contract-level split).}
\label{tab:clause}
\begin{tabular}{lccc}
\hline
System & Accuracy & Macro-F1 & Weighted-F1 \\
\hline
Prototype classifier (existing) & 0.382 & 0.296 & 0.360 \\
CUAD-trained classifier        & \textbf{0.891} & \textbf{0.864} & \textbf{0.890} \\
\hline
\end{tabular}
\end{table}
```

```latex
\begin{table}[t]
\centering
\caption{Per-category clause classification (test split).}
\label{tab:perclass}
\begin{tabular}{lrrrrr}
\hline
Category & $n$ & Base F1 & Prec. & Rec. & F1 \\
\hline
assignment              &  92 & 0.523 & 0.954 & 0.902 & 0.927 \\
audit\_rights           &  68 & 0.000 & 0.957 & 0.985 & 0.971 \\
exclusivity             &  51 & 0.230 & 0.791 & 0.667 & 0.723 \\
governing\_law          &  73 & 0.534 & 1.000 & 0.945 & 0.972 \\
insurance               &  58 & 0.215 & 1.000 & 0.966 & 0.983 \\
intellectual\_property  & 168 & 0.269 & 0.903 & 0.887 & 0.895 \\
limitation\_of\_liability & 91 & 0.426 & 0.950 & 0.835 & 0.889 \\
non\_compete            &  25 & 0.195 & 0.600 & 0.600 & 0.600 \\
non\_solicitation       &  22 & 0.209 & 0.905 & 0.864 & 0.884 \\
termination             &  33 & 0.308 & 0.800 & 0.848 & 0.824 \\
warranty                &  27 & 0.154 & 0.909 & 0.741 & 0.816 \\
other                   & 292 & 0.484 & 0.841 & 0.942 & 0.889 \\
\hline
macro average           &     & 0.296 &       &       & 0.864 \\
\hline
\end{tabular}
\end{table}
```

```latex
\begin{table}[t]
\centering
\caption{Document-level clause presence on 75 held-out contracts.}
\label{tab:doclevel}
\begin{tabular}{llrrr}
\hline
Segmentation & System & Prec. & Rec. & F1 \\
\hline
Current extractor   & Prototype & 0.656 & 0.236 & 0.347 \\
Current extractor   & CUAD model & 0.840 & 0.118 & 0.207 \\
Matched 400-char windows & Prototype & 0.544 & 0.795 & 0.646 \\
Matched 400-char windows & CUAD model & 0.678 & 0.947 & 0.790 \\
\hline
\end{tabular}
\end{table}
```

## 11. Citation

If CUAD data or these artifacts are used in the paper:

> D. Hendrycks, C. Burns, S. Chen, and S. Ball, "CUAD: An Expert-Annotated NLP
> Dataset for Legal Contract Review," in *Proc. NeurIPS Datasets and
> Benchmarks Track*, 2021. DOI: 10.5281/zenodo.4595826.

Licensed under CC BY 4.0; the attribution above must be retained.

## 12. Calibrating the fused classifier (the paper's Eq. 1)

The paper describes the deployed classifier as a fusion of a rule signal and a
prototype-similarity signal,
`S(c) = w_r·r(c) + w_t·t(c)`, with `w_r = 0.60`, `w_t = 0.40` and `tau = 0.65`,
and states that those constants were never validated against gold labels.
The rule signal did not exist in the code, so it was implemented
(`app/services/ai/clause_rules.py`, 40 categories, characteristic regexes only)
and the constants were then fitted and measured on CUAD. The fusion is also the
serving fallback: `classify_clause` uses the trained model when its probability
clears 0.45 and otherwise falls through to the fused classifier, so a checkout
without the CUAD artifact behaves as the paper's Fig. 2 pipeline describes.

Protocol: `w_r` swept 0.0-1.0 in steps of 0.1 and `tau` 0.05-0.95 in steps of
0.05 (80 admissible points), selected on the **dev contracts** to maximise
selective accuracy subject to coverage >= 0.60, then evaluated once on the
held-out test contracts. Script: `scripts/calibrate_cuad_classifier.py`;
output: `ml/reports/cuad_classifier_calibration.json`.

### 12.1 Test results (1,000 clauses, 74 held-out contracts)

| Variant | Accuracy | Macro-F1 | Coverage | Accuracy on accepted |
|---|---|---|---|---|
| Rules only | 0.392 | 0.473 | 0.552 | 0.676 |
| TF-IDF prototypes only (original) | 0.382 | 0.296 | 1.000 | 0.382 |
| Fused, paper constants (0.60/0.40, tau 0.65) | 0.523 | 0.491 | 0.102 | **0.912** (0.841-0.953) |
| Fused, calibrated (0.50/0.50, tau 0.40) | 0.523 | 0.491 | 0.565 | 0.687 (0.647-0.724) |
| CUAD-trained model (served) | **0.891** | **0.864** | 0.633 | 0.945 (0.924-0.960) |

Accuracy, macro-F1 and coverage are over all test clauses. "Accuracy on
accepted" is the score among clauses whose fused score cleared `tau`, i.e. the
subset the system would label without human review. Folding convention: a
prediction outside the 11 mapped categories is scored as `other`, which is the
convention used in Section 4 (strict, unfolded accuracy is given in
`cuad_classifier_calibration.json` under `strict_unfolded`: rules 0.281,
prototypes 0.217, fused 0.323).

Paired McNemar against the prototype classifier, on identical clauses: fused
0.523 vs 0.382, 167 clauses fixed and 26 broken, chi2 = 101.55, p = 7.0e-24.
The rule signal **alone** is not better than the prototypes (0.392 vs 0.382,
188 vs 178 discordant, p = 0.64); the gain comes from the fusion, which is what
Eq. 1 predicts and what makes the fusion worth reporting as a design choice.

### 12.2 What calibration changes

1. **`tau = 0.65` is not a usable operating point.** It accepts 10.2% of
   clauses. The fused score is a convex combination of two [0,1] scores, and
   the 384-dimensional hashed TF-IDF cosine lives in a narrow band (~0.2-0.5),
   so a high threshold mostly measures the cosine distribution, not confidence.
   At 91.2% accuracy on the accepted 102 clauses it is a defensible
   *high-precision, low-coverage* setting - just not the setting the paper
   implies.
2. **The weights do not matter much; the threshold does.** Every `w_r` in
   [0.4, 0.7] produced *identical* forced-choice labels on the test split
   (0 label differences between 0.50/0.50 and 0.60/0.40), so the reported
   weights should be presented as a plateau, not a tuned optimum.
3. **Fusion is not competitive with the trained model.** The best fused
   configuration reaches 0.523 accuracy; the CUAD-trained model reaches 0.891
   (McNemar 526 vs 17, p < 1e-100, Section 4). Fusion is the right choice when
   no labelled data exists, which is the paper's premise, but it must not be
   presented as the accuracy-bearing component once CUAD is available.
4. **The dev/test gap of the trained model is real**: 0.983 dev vs 0.891 test.
   The model is selected on dev, so the test figure is the honest one.

### 12.3 LaTeX

```latex
\begin{table}[t]
\centering
\caption{Clause classification on 1,000 held-out CUAD clauses. Coverage is the
share of clauses a variant labels without review.}
\label{tab:calibration}
\begin{tabular}{lrrrr}
\hline
System & Acc. & Macro-F1 & Cov. & Acc. on accepted \\
\hline
Rule signal only                        & 0.392 & 0.473 & 0.552 & 0.676 \\
TF-IDF prototypes only                  & 0.382 & 0.296 & 1.000 & 0.382 \\
Fused, untuned (0.60/0.40, $\tau$=0.65) & 0.523 & 0.491 & 0.102 & 0.912 \\
Fused, calibrated (0.50/0.50, $\tau$=0.40) & 0.523 & 0.491 & 0.565 & 0.687 \\
CUAD-trained logistic regression         & 0.891 & 0.864 & 0.633 & 0.945 \\
\hline
\end{tabular}
\end{table}
```

## 13. Latency and throughput

Measured with `scripts/benchmark_cuad_latency.py` (CPU only, single process, no
network; 1,000 test clauses capped at 4,000 characters, 20 held-out contracts
with a median of 32,566 characters). Output:
`ml/reports/cuad_latency.json`.

| Stage | Mean | p50 | p95 | Throughput |
|---|---|---|---|---|
| Rule signal, per clause | 1.40 ms | 1.40 ms | 1.43 ms | 714 clauses/s |
| Prototype similarity, per clause | 0.35 ms | 0.35 ms | 0.37 ms | 2,849 clauses/s |
| Fused (Eq. 1), per clause | 1.87 ms | 1.87 ms | 1.90 ms | 535 clauses/s |
| CUAD model, one clause at a time | 5.42 ms | 5.40 ms | 5.48 ms | 185 clauses/s |
| CUAD model, batches of 32 | 0.96 ms | 0.72 ms | 1.51 ms | 1,045 clauses/s |
| Whole document (extract + classify) | 213 ms | 128 ms | 674 ms | 4.7 documents/s |

The per-clause numbers are totals for all clauses in a repetition divided by the
clause count, repeated 3 times on the same corpus. The document row is
`extract_clauses` plus fused classification of every clause, i.e. the upload
path before risk scoring; its p99 was 906 ms and its maximum 906 ms on the
largest contract in the sample. Batching the trained model is ~5.7x cheaper per
clause than scoring one at a time, which is the number to quote for uploads
that classify every clause of a contract.

## 14. Functional verification and the numbers the paper cites

Run from `backend/` with `python -m pytest -q`:

| Metric | Value |
|---|---|
| Tests collected | 164 |
| Passed | 156 |
| Skipped | 1 |
| Failed | 2 (`test_no_findings_on_safe_contract`, `test_mutual_cap_is_not_flagged`) |
| Errors | 5 (`tests/test_pending_assignment.py`, PostgreSQL not running) |

The two failures are the pre-existing risk-engine defect described in Section 7
(a limitation-of-liability cap is still flagged as uncapped liability); they are
independent of the CUAD work and reproduce with the CUAD artifact moved aside.
The five errors are connection failures, not assertion failures.

Static counts taken from the running application:

| Item | Count |
|---|---|
| REST routes (total / under `/api/v1`) | 122 / 119 |
| SQLAlchemy tables | 19 |
| Clause categories with a prototype | 40 |
| CUAD categories mapped onto them | 23 across 11 labels (Section 2) |

**There is no Playwright or other end-to-end suite in this repository**: no
`playwright` dependency in `frontend/package.json`, and no `*.spec.*` files.
Any end-to-end criterion count in the paper has to come from a suite outside
this checkout; it cannot be reproduced here.
