# Paper ↔ project reconciliation (CLM_Paper302_v7)

Every row below is a statement from `CLM_Paper302_v7_anonymized.pdf`, what the
code actually does, and the text that can replace it. Values are from
`ml/reports/*.json`, produced by the scripts named in `docs/CUAD_EVALUATION.md`
§9, on the CUAD v1 contract-held-out test split. Nothing here is an estimate.

The short version: the paper was written for the state before CUAD was
integrated, and it *disclaims* the measurements the project can now report. The
integration exists, the numbers exist, and the disclaimer paragraphs are now the
main thing standing between the paper and its results.

---

## 1. Claims that must be corrected (they are now false or unreproducible)

| # | Paper says | Reality | Action |
|---|---|---|---|
| 1 | §IV-A "CUAD is used only as a reference taxonomy for category names and organization. No dataset was used to train the hybrid classifier" | CUAD v1 is downloaded and processed: 510 contracts, 13,823 gold spans, 41 categories. 23 categories are mapped onto 11 project labels; a supervised TF-IDF + logistic-regression model is trained on 5,066 clauses and **served** (`classify_clause` prefers it, falls back to prototypes). | Replace with §2 text below. This is the single biggest change: the paper's own motivation ("organizations without labelled data") still holds for the prototype path, but the evaluation no longer needs to be deferred. |
| 2 | Abstract + §V-C + §VI(1) + §VII "Classification accuracy ... has not been measured ... no precision, recall, F1-score, per-category result or confusion matrix" | Measured: accuracy 0.891, macro-F1 0.864, per-class P/R/F1, confusion matrices, Wilson CIs and a McNemar test against two baselines. | Move the numbers into §V; delete the disclaimer. |
| 3 | Abstract ± "47 functional acceptance criteria (28 pytest, 19 Playwright)" | `python -m pytest -q` → **156 passed, 1 skipped, 2 failed, 5 errors of 164 collected**. There is **no Playwright suite anywhere in this repo** (no dependency, no `*.spec.*`). | Either point me at the Playwright suite (I will run it and report the real count) or report the pytest number and drop the 19. |
| 4 | Table II "eight relational tables" | 19 SQLAlchemy tables. | Say 19. |
| 5 | §III-A "over 35 REST endpoints" | 122 routes, 119 under `/api/v1`. | Say 119 under `/api/v1` (or "over 100"). |
| 6 | §IV-A "the system recognizes more than 40 types" | Exactly 40 prototypes in `CATEGORIES`. | Say 40. |
| 7 | Table IV "Threshold τ = 0.65 ... Weights wr = 0.60, wt = 0.40" presented as configuration | Implemented and measured. τ = 0.65 accepts **10.2%** of clauses (91.2% accuracy on those). Calibrated on dev: wr = 0.50, wt = 0.50, τ = 0.40 → 56.5% coverage at 68.7%. Weights are a plateau (identical labels for wr ∈ [0.4, 0.7]). | Replace with Table IV' below and say the constants were calibrated, not hand-set. |
| 8 | §V-C "no precision, recall, F1 ... for the 40+ clause categories" and §VI(1) "the correspondence between the system's categories and CUAD's is not documented" | Documented: 23 mapped CUAD categories, 18 unmapped with a stated reason each (`cuad_meta.json`, report §2). | Delete; cite the table. |
| 9 | §VI(2) "No baseline ... was run" | Two baselines were run on identical test clauses: rules only (0.392) and TF-IDF prototypes (0.382), plus the fused variant (0.523). | Cite them. |
| 10 | §V-C "no latency, throughput, concurrent-load or resource measurement" | Per-clause and per-document latency measured (§13 of the CUAD report). Concurrent-load is still **not** measured. | Report latency; keep the concurrency gap. |
| 11 | §V-C "Retrieval quality ... not been scored" | Still true. Nothing in the repo can score answer faithfulness or citation accuracy without a labelled QA set. | Keep this limitation as-is. |
| 12 | Table IV "Vector dimension 384" / "local TF-IDF" | True: hashed TF-IDF, 384 dimensions (`EMBEDDING_DIM`), with optional IDF fitted per corpus. | Keep. |
| 13 | §VII future work (i)-(iii) | Done for clause classification: contract-level splits, per-category P/R/F1 + confusion matrix, calibration on a dev split. Not done: the 40-60-contract two-annotator study with kappa. | Move (i)-(iii) from "future" to "done for CUAD; still open for enterprise data". |

---

## 2. Replacement text for §IV-A (data and classifier)

> **Data.** The classifier is evaluated on CUAD v1 [6], which annotates 510
> commercial contracts with lawyer-supervised spans for 41 clause categories
> (13,823 spans). We map 23 of those categories onto 11 of the system's 40
> categories; the remaining 18 are entity/date fields or categories with no
> counterpart in our taxonomy and are listed, with the reason for exclusion, in
> the released metadata. Contracts are split 360/75/75 (train/dev/test) **by
> contract**, stratified on contract family, so no clause from a test contract
> is seen in training. Fitting the vectorizer on the training split only, and
> checking for exact-normalised duplicates, leaves 4 of 1,000 test clauses
> (0.4%) that repeat cross-contract boilerplate; the effect on the score is
> therefore small but not zero.
>
> **Units.** Positive units are gold spans; negative units are sentence-group
> windows of the same contract that touch no gold span of any category, labelled
> `other`. After dropping spans shorter than 40 or longer than 1,500 characters
> and spans that overlap a previously assigned unit, the corpus is 7,183 clause
> units over 12 labels.
>
> **Classifier.** Two configurations are reported. (i) A *hybrid, training-free*
> classifier: a rule signal r(c) from characteristic regular expressions per
> category, fused with TF-IDF prototype similarity t(c) as
> S(c) = w_r r(c) + w_t t(c); a clause is auto-labelled only if S ≥ τ and is
> otherwise flagged for review. (ii) A *supervised* classifier: word- and
> character-n-gram TF-IDF into a class-balanced logistic regression, trained on
> the training contracts and selected on the dev contracts. Both are served by
> the same interface: the supervised model answers for the 11 CUAD-backed
> categories when its probability clears 0.45, and the hybrid/prototype path
> answers otherwise, so the API contract ("the category is always one of the 40")
> is unchanged.
>
> **Calibration.** w_r was swept over 0.0-1.0 in steps of 0.1 and τ over
> 0.05-0.95 in steps of 0.05, selecting on the dev contracts to maximise
> selective accuracy subject to coverage ≥ 0.60, then evaluated once on test.
> The selected point is w_r = 0.50, w_t = 0.50, τ = 0.40.
>
> **Not evaluated.** CUAD carries no risk-severity labels and no contract-type
> labels of our schema, so clause classification is the only task scored against
> CUAD gold annotations. Risk scoring and RAG faithfulness remain unevaluated
> (Sec. VI).

## 3. Replacement text for §V-C (results)

> **C. Clause classification (CUAD, 1,000 held-out clauses).** Table IV'
> reports four systems on identical inputs. The rule signal alone is no better
> than prototype similarity (0.392 vs 0.382; McNemar p = 0.64), but their fusion
> is (0.523; 167 clauses fixed, 26 broken against prototypes, p = 7.0e-24), which
> supports the two-signal design of Fig. 2. The supervised model is far ahead at
> 0.891 accuracy and 0.864 macro-F1 (95% CI 0.870-0.909), fixing 526 clauses that
> the prototype classifier gets wrong and breaking 17 (p < 1e-100). At its
> serving threshold it auto-labels 63.3% of clauses at 94.5% accuracy and flags
> the rest, which is the operating point the approval workflow consumes.
>
> Two caveats are reported rather than hidden. First, the model's dev accuracy
> is 0.983 against 0.891 on test, so the test figure is the one to quote. Second,
> if predictions outside the 11 mapped categories are counted as errors instead
> of being folded to `other`, the prototype classifier scores 0.217 and the
> fused classifier 0.323; folding is the convention used in the table and is
> stated in the caption.
>
> **D. Latency.** Per clause (CPU, single process): rule signal 1.40 ms,
> prototype similarity 0.35 ms, fused 1.87 ms, supervised model 5.42 ms
> unbatched and 0.96 ms per clause in batches of 32. A full document pass
> (extraction plus classification of every clause) takes 128 ms at the median
> and 674 ms at p95 on contracts of ~33k characters. Concurrent-load and
> resource measurements were not made.

## 4. Replacement Table IV (classifier configuration)

| Item | Setting | Evidence |
|---|---|---|
| Vector dimension | 384 | hashed TF-IDF, local |
| Clause categories | 40 | exactly 40 prototypes |
| CUAD categories mapped | 23 → 11 labels | 18 unmapped, reasons listed |
| Fusion weights | w_r = 0.50, w_t = 0.50 | fitted on dev; plateau wr ∈ [0.4, 0.7] |
| Threshold τ | 0.40 | fitted on dev (coverage ≥ 0.60) |
| Untuned setting (reported as ablation) | 0.60 / 0.40, τ = 0.65 | 10.2% coverage, 91.2% accuracy |
| Supervised model | TF-IDF + logistic regression, threshold 0.45 | 0.891 accuracy, 63.3% coverage |

## 5. Results table to paste into §V

| System | Accuracy | Macro-F1 | Coverage | Acc. on accepted |
|---|---|---|---|---|
| Rules only | 0.392 | 0.473 | 0.552 | 0.676 |
| TF-IDF prototypes only | 0.382 | 0.296 | 1.000 | 0.382 |
| Fused, untuned (0.60/0.40, τ = 0.65) | 0.523 | 0.491 | 0.102 | 0.912 |
| Fused, calibrated (0.50/0.50, τ = 0.40) | 0.523 | 0.491 | 0.565 | 0.687 |
| CUAD-trained model (served) | **0.891** | **0.864** | 0.633 | 0.945 |

LaTeX for this table is in `docs/CUAD_EVALUATION.md` §12.3.

## 6. Claims that stay exactly as written

- Hash-chain audit trail: tamper evidence, not immutability, under a trusted
  administrator. Still true; no external anchoring exists.
- Approval order enforced transactionally in the service layer, HTTP 409 on a
  locked step, database trigger proposed not implemented. Still true.
- LLM stage configured (`gpt-4o-mini`) but not invoked; every reported number is
  from the local heuristic provider. Still true after this work — the CUAD model
  is local scikit-learn, not an API.
- RAG answer faithfulness and citation accuracy not measured. Still true.
- Risk severity not validated. Still true, and CUAD cannot supply the labels;
  the directional check in `ml/reports/cuad_risk_consistency.json` is not a
  benchmark.
- Contract-type classification: CUAD-augmented model exists (0.900 vs 0.260 on
  510 mapped CUAD contracts) but is **not installed**, because it loses one of
  13 hand-written real contracts. Do not report it as deployed.

## 7. One sentence for the abstract

> On 1,000 clauses from 74 held-out CUAD contracts the served classifier reaches
> 0.891 accuracy (macro-F1 0.864), against 0.382 for the training-free prototype
> baseline and 0.523 for a calibrated rule-plus-prototype fusion, while a
> contract-sized document is segmented and classified in 128 ms at the median.

If the paper keeps a "not yet measured" section, it should now list only:
enterprise-contract accuracy, concurrent approval throughput, RAG faithfulness
and citation accuracy, and database-level enforcement.
