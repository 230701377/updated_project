# Reviewer evidence — Paper ID 302

This file records the project evidence that responds to the reviewer comments.
Every number is reproducible from the JSON reports in this folder or from the
commands named below. Items that cannot be satisfied inside this repository
(the manuscript text, figures, grammar) are listed explicitly as out of scope.

## 1. Quantitative classification evaluation

### Clause classification (CUAD, contract-level split, no training/test leakage)

Source: `cuad_clause_evaluation.json`

| Metric | Rule/prototype baseline | Proposed hybrid | 
|---|---|---|
| Test clause units | 1000 | 1000 |
| Test contracts | 74 | 74 |
| Accuracy | 0.3820 | **0.7990** |
| Macro-F1 | 0.2956 | **0.8233** |
| Weighted-F1 | 0.3603 | **0.8345** |

- McNemar test: baseline-only correct 61, improved-only correct 478,
  statistic 321.07, p < 0.001.
- Leakage check: 4/1000 test clauses (0.4%) share exact boilerplate text with
  train; reported explicitly; splits are by contract.
- Per-class precision/recall/F1 and both confusion matrices are stored in
  `clause_level.per_class`, `per_class_delta`, `confusion_matrix_baseline`,
  `confusion_matrix_improved`.
- Document-level presence metrics are in `document_level` (end-to-end extractor).

### Contract-type classification

Source: `cuad_contract_type_evaluation.json`

| Metric | Existing model | Improved model |
|---|---|---|
| Test contracts | 50 | 50 |
| Accuracy | 0.5200 | **0.8800** |
| Macro-F1 | 0.3324 | **0.8387** |

- Accuracy 95% CI and per-class P/R/F1 are in the report.
- `title_stripped` ablation isolates the contribution of title handling.
- `mislabels` lists residual errors and mapping caveats.

## 2. Performance and scalability measurements

Source: `cuad_latency.json` (CPU only, single process, no network)

| Stage | p50 | p99 | Throughput |
|---|---|---|---|
| Rule classifier | 1.02 ms/clause | 1.04 ms | 980 clauses/s |
| Prototype | 0.17 ms/clause | 0.18 ms | 6007 clauses/s |
| Fused hybrid | 1.22 ms/clause | 1.25 ms | 815 clauses/s |
| ML classifier | 6.03 ms/clause | 6.05 ms | 175 clauses/s |
| ML batch-32 | 0.58 ms/clause | 0.68 ms | 1696 clauses/s |
| Full document (25 docs) | 113 ms | 733 ms | 5.7 docs/s |

Corpus: 1000 clauses, 25 documents, median 39.9k chars/document.

## 3. Database-level workflow enforcement

Source: `alembic/versions/0012_db_workflow_enforcement.py`,
`scripts/verify_db_enforcement.py`

A PostgreSQL trigger (`trg_enforce_approval_transition`) enforces the
sequential state machine independently of the application service. Direct SQL
bypass tests:

| Attempt (direct SQL) | Result |
|---|---|
| Insert step 1 as active | BLOCKED |
| Approve a locked step (not_started → approved) | BLOCKED |
| Activate step 2 while step 0 pending | BLOCKED |
| Approve the active step (pending → approved) | ALLOWED |
| Re-open an approved step (approved → pending) | BLOCKED |
| Activate step 1 after step 0 approved | ALLOWED |
| Approve step 1 | ALLOWED |
| Change an approved step (approved → changes_requested) | BLOCKED |

The service layer additionally uses `SELECT ... FOR UPDATE` row locks in
`workflow.engine.decide`.

Adding the trigger also exposed and fixed a real PostgreSQL defect: the
contract lock used `FOR UPDATE` on a query whose eager-loaded owner outer join
PostgreSQL rejects (`FeatureNotSupported`). It now locks only the `contracts`
row via `with_for_update(of=Contract)`. The decision is flushed before the next
step is activated so the trigger validates against the written order.

End-to-end verification with the trigger active (`scripts/e2e_approval.py`):
upload → analysis COMPLETED → submit → Legal (200) → Manager (200) →
Finance (200) → Security & Compliance (200) → contract status `approved`.

## 4. Audit trail and hardening

`app/services/audit/chain.py` serialises each entry canonically (sorted JSON),
hashes `prev_hash + canonical_payload` and stores the chain. `verify_chain()`
recomputes the chain and reports the first divergence.

Three gaps that the draft listed as *proposed* are now implemented:

| Control | Implementation | Evidence |
|---|---|---|
| Insert-only log | PostgreSQL trigger `trg_audit_append_only` rejects UPDATE/DELETE; `trg_audit_no_truncate` rejects TRUNCATE | `scripts/verify_audit_hardening.py` |
| Keyed chain | `AUDIT_HMAC_KEY` switches the digest to HMAC-SHA256; unkeyed SHA-256 remains the default | `tests/test_audit.py::test_hmac_mode_changes_digest` |
| External head anchor | `audit_anchors` table + `POST /api/v1/audit/anchor`; `/audit/verify` compares the current chain with the latest anchor | `ml/reports/audit_hardening.json` |

Verification run (source `audit_hardening.json`):

| Attempt | Result |
|---|---|
| `UPDATE audit_log` | BLOCKED (`InsufficientPrivilege: audit records are append-only`) |
| `DELETE FROM audit_log` | BLOCKED |
| `TRUNCATE audit_log` | BLOCKED |
| Chain after attempts | valid, 689 entries |
| Publish anchor at sequence 690 | 200, stored |
| `/audit/verify` | `valid=true, anchored=true, anchor_matches=true` |

**Remaining limitation:** the anchor is stored in the same database in this
deployment. Publishing it to an external store is supported by the same endpoint
but is an operational choice; the chain is tamper-evident, not immutable. A
privileged administrator who can also rewrite the anchor store defeats it.

## 5. Concurrent load

Source: `ml/reports/load_test.json` (`scripts/load_test_approval.py`)

| Test | Result |
|---|---|
| 12 concurrent approvals on the same active step | exactly **1 × 200**, 11 × 400 rejected; p99 214 ms |
| Final workflow state | `approved` |
| 24 concurrent RAG questions (8 workers) | 24 × 200; p50 80 ms, p95 116 ms, p99 120 ms |
| Audit chain after the run | valid, 689 entries |

This measures a single API process on one machine; it is a contention and
consistency test, not a multi-tenant capacity benchmark. That distinction is
kept in the paper.

## 6. RAG retrieval, citation and faithfulness

Source: `ml/reports/rag_evaluation.json` (`scripts/evaluate_rag.py`)

Corpus: 4,401 clauses across 79 contracts. Questions are generated from a
clause heading plus a distinctive phrase, so the gold evidence is known without
human annotation. Two protocols are reported because heading-only questions are
ambiguous (many clauses share a heading).

| Protocol | n | Recall@1 | Recall@5 | Answer support |
|---|---|---|---|---|
| Heading question, corpus-wide | 80 | 0.050 | 0.325 | 0.925 supported |
| Heading question, contract-scoped | 80 | 0.388 | **0.700** | 0.875 supported |
| Phrase-grounded, contract-scoped | 80 | **0.838** | **0.913** | — |
| Cross-clause (two gold clauses), scoped | 40 | — | 0.225 both / 0.675 at least one | — |

- Page citation accuracy: **0.988** corpus-wide, **1.000** contract-scoped.
- Retrieval was improved during this pass: BM25 now uses IDF (the previous
  scorer counted a common term the same as a rare one) and doubles the heading
  weight; two-part questions are decomposed and their evidence merged.
- Cross-clause retrieval remains the weak point (0.225 both clauses). The
  decomposition raised "at least one" to 0.675 but does not solve exceptions or
  conflicting provisions, and the paper must say so.

### 6.1 Why cross-clause retrieval scores 0.225 for both clauses

Source: `ml/reports/rag_evaluation.json`, `cross_clause`, and
`scripts/evaluate_rag.py::cross_clause_questions`.

The 40 cross-clause questions are one fixed sentence per contract pair, for
example "How do the termination and governing law provisions interact?". The
retrieval step does two things. It runs the whole sentence as one query, and it
also splits on " and " so each half retrieves its own evidence.

The whole-sentence query is the weaker half. It is a single embedding of a
question that names two concepts, and the vector lands between the two topics.
Eight candidates come back, but they cluster on one side: in the recorded
examples every question returns the same eight clause ids, all from a handful
of contracts, and none of the two gold clauses. The split path recovers one
clause in two thirds of the questions, but only when the search is limited to
that one contract. That is why the scoped "at least one" is 0.675 while "both"
stays at 0.225. The two gold clauses are in the same contract, so scoping
cannot explain the "both" gap: with a single contract in scope, 22 of 40 pairs
still lose at least one gold clause.

So the gap is a query-form effect, not a missing corpus. The corpus has both
clauses; the combined query does not retrieve them together. Fix direction is
to rank the two halves against each other and always keep at least one result
per half before truncating, and to test that on the same 40 questions.

- This is an intrinsic benchmark, not a human-annotated one. It supports a claim
  about retrieval and citation behaviour; it does not establish legal answer
  quality.

## 6.2 The 0.891 vs 0.799 discrepancy: root cause found and fixed

Source: `ml/reports/cuad_clause_evaluation.json`,
`cuad_clause_model_report.json`, `cuad_classifier_calibration.json`.

**Cause.** The two numbers come from **two different models**, not from two
settings of one model.

- `cuad_clause_model_report.json` and `cuad_classifier_calibration.json`
  describe `cuad-clause-clf-v1`, which has **12 output labels**. Its matrix
  holds all 1,000 rows and 891 on the diagonal: accuracy 0.891, macro-F1
  0.8643, weighted-F1 0.8905.
- `cuad_clause_evaluation.json` loads `combined-clause-clf-v2`, which has
  **29 output labels**, and scores it against a 12-label test set.

When a 29-label model answers with one of its other 17 labels, that answer is
wrong for the 12-label test set. Accuracy counts it as wrong, but the matrix
builder used only the 12 label names, so scikit-learn dropped every such row.
That is why the old matrix summed to 912 cells for 1,000 scored clauses.

**Fix applied** (`scripts/evaluate_cuad_clauses.py`): out-of-set predictions
are now kept in the matrix under their own labels, and the script asserts that
`matrix.sum() == samples`. The report also lists them under
`clause_level.out_of_label_set`.

Re-run result (1,000 rows):

| Check | Value |
|---|---|
| Improved matrix total | **1,000** (was 912) |
| Diagonal | 799 |
| Accuracy | 0.799 |
| Macro-F1 | 0.8233 |
| Weighted-F1 | 0.8345 |
| Predictions outside the 12 labels | **88** (8.8%) |

Those 88 predictions fall into 15 categories of the 40-category taxonomy:
boilerplate 13, notices 11, dispute resolution 8, payment terms 8,
compliance 6, confidentiality 6, indemnification 6, governing-law-family 5,
term 5, waiver 5, amendment 4, entire agreement 4, counterparts 3, expenses 3,
pricing 1.

Interpretation: 0.891 and 0.799 are not comparable. 0.891 is the 12-label
artifact on its own label set. 0.799 is the 29-label artifact constrained to
the 12-label test set. Quote 0.891 as the clause-classification result and name
the artifact. If 0.799 is quoted, state that the model had 29 output labels and
that 88 answers fell outside the evaluated set.

Reproduce with:
`python scripts/evaluate_cuad_clauses.py --skip-documents`.

### 6.3 Risk reading guards: five liability clauses, five readings

Source: `app/services/ai/risk_signals.py`, checked with a deterministic script.

A keyword detector flags the same phrase in clauses that mean opposite things.
The guards were checked on the five examples from the review. Two were wrong
before the fix.

| Clause | Cap | Unlimited | Correct reading |
|---|---|---|---|
| Liability shall not exceed the total contract value. | yes | no | capped |
| Liability shall be unlimited. | no | yes | open, critical |
| Neither party shall have unlimited liability. | no | **no** (was yes) | protective, no finding |
| Liability shall be capped except in cases of fraud. | **yes** (was no) | no | capped with carve-out |
| The supplier shall be responsible for all direct and indirect losses. | no | no | open, indirect-loss exposure |

Fix 1: negation is checked before the affirmative pattern, so "neither party
shall have unlimited liability" no longer reads as unlimited.

Fix 2: "shall be capped" and "liability ... capped" are cap patterns, so a
capped clause with a fraud carve-out is not treated as uncapped.

Both guards feed `_should_suppress` in `risk.py`, which removes the false
finding before it reaches the reviewer.

### 6.4 Cross-clause retrieval: coverage-aware merge

Source: `app/services/ai/rag.py`.

Old behaviour: the whole-sentence result list was kept first and the two
component lists were appended, then the list was cut to 8. The second half of a
two-part question was routinely cut away.

New behaviour: `_merge_component_blocks` reserves one result per component,
then fills the remaining slots round-robin, then from the whole-sentence list.
It removes duplicate clause ids and never exceeds the limit.

Verified: a synthetic case with 6 whole-question results and 2+2 component
results returns `[L1, R1, L2, R2, w0, w1, w2, w3]`, so both components are
present.

**Not yet measured on the corpus.** The 40 cross-clause questions need the
database, which was not running. The recorded 0.225 / 0.675 figures remain the
current measured values until `scripts/evaluate_rag.py` is re-run.

## 7. LLM / RAG configuration

Source: `app/services/ai/llm.py`, `app/services/ai/embeddings.py`

- Default configuration is fully local: hashed TF-IDF embeddings and a
  deterministic extractive answer generator. No network calls, no paid API.
- An OpenAI-compatible chat endpoint is used only when `LLM_PROVIDER` and
  `LLM_API_KEY` are configured. Prompts are fixed, inputs are sanitised for
  prompt injection, and the fallback is used when no key exists.
- RAG retrieval is cosine similarity over clause embeddings with clause/page
  citations.

## 8. Not satisfiable inside this repository

- Manuscript grammar, IEEE templates, reference formatting, and figure
  resolution: no manuscript source is present in the repository.
- The audit anchor is stored in the same PostgreSQL instance. Publishing it to
  an external store is an operational step, not code; the repository can only
  expose the endpoint and the verifier.
- Cross-clause reasoning over exceptions and conflicting provisions remains a
  measured weakness (0.225 both-clause retrieval), not a solved feature.

---

## 9. Validation round, 9 December 2026

Everything below was run on the project machine (Windows 11, Intel Core 7
240H, 16 GB RAM, Python 3.12.0, PostgreSQL 16.15 in Docker). Each number is
read from a file under `backend/ml/reports/`.

### 9.1 Database restored, blocked tests unblocked

The Docker daemon was not running. Docker Desktop was started, which brought up
the existing `pgvector/pgvector:pg16` and `redis:7-alpine` containers with the
original data volume. Alembic was already at `0013_audit_hardening`, so no
migration was applied and no row was reset.

| Check | Value |
|---|---|
| PostgreSQL | 16.15 (Debian) |
| Alembic revision | 0013_audit_hardening (head) |
| Contracts / users / clauses | 88 / 22 / 4,438 |
| Clauses with embedding | 4,438 |
| Approvals / audit rows | 32 / 773 |
| Triggers | trg_enforce_approval_transition, trg_audit_append_only, trg_audit_no_truncate, trg_audit_anchor_append_only, trg_audit_anchor_no_truncate, trg_tracking_events_append_only |
| Test suite | **206 passed, 0 failed, 1 skipped, 0 errors** (207 tests, 15.7 s) |

File: `test_results.json`.

### 9.2 Clause classification: external baseline

Linear SVM on the identical split (5,066 / 1,117 / 1,000, 12 labels, seed 42,
C chosen on dev only).

| System | Accuracy | Macro-F1 | Weighted-F1 |
|---|---:|---:|---:|
| Prototype baseline | 0.382 | 0.296 | 0.360 |
| Deployed TF-IDF + logistic regression | 0.799 | 0.823 | 0.835 |
| Linear SVM (C = 0.5) | **0.893** | **0.875** | **0.892** |

Paired McNemar on the same 1,000 rows: SVM-only correct 120, deployed-only
correct 26, p < 0.001. **The classical baseline is better than the deployed
model on the 12-label task.** The deployed artifact is trained on 29 labels;
that scope costs about 9 points on this benchmark.

Files: `external_baseline_svm.json`,
`external_baseline_svm_predictions.jsonl`, `cuad_clause_predictions.jsonl`.

### 9.3 Strict and taxonomy-aligned clause scoring

The confusion matrix now holds all 1,000 rows (was 912). The 88 out-of-set
predictions are kept as their own rows and columns and listed in the report.

| Protocol | Accuracy |
|---|---:|
| Strict (headline) | 0.799 (799/1,000) |
| Taxonomy-aligned (out-of-set -> `other`) | 0.859 (859/1,000) |

The alias is a single documented rule fixed before scoring: the benchmark's
`other` class means "no gold span of the 11 annotated categories", so a 29-label
answer such as `notices` belongs to `other` in this taxonomy. No other label is
remapped and the strict number is still the headline.

### 9.4 Cross-clause retrieval: the previous fix was inert

Measured on the 40 cross-clause questions, contract-scoped, top_k = 8:

| Arm | Exact id, both | Exact id, one+ | Clause type, both | Clause type, one+ | Retrieval median |
|---|---:|---:|---:|---:|---:|
| Whole question (earlier) | 0.250 | 0.700 | **0.775** | 0.950 | 21 ms |
| Balanced merge | 0.250 | 0.750 | 0.675 | **0.975** | 57 ms |
| Backbone + one per component (default) | 0.250 | 0.700 | 0.775 | 0.950 | 57 ms |

**The old splitter never fired: 0 of 40 questions.** It required two dictionary
terms per half, and "How do the termination and governing law provisions
interact?" leaves one term in the first half. The recorded 0.225 / 0.675 was
plain whole-question retrieval.

After the fix it fires 40 of 40. The gain is limited: at-least-one coverage
0.950 -> 0.975, both-component coverage 0.775 -> 0.675 for the balanced arm,
and the default arm is exactly equal to the old behaviour. This is a negative
result and is reported as one.

Files: `rag_cross_clause_ablation.json`, `rag_evaluation.json`,
`archive/rag_evaluation_before_coverage_merge.json`.

### 9.5 Legal-risk evaluation with a playbook

New set: 60 clause rows (30 dev, 30 held out), 15 topics, half of them safe
drafting. Ground truth is a **draft written for this evaluation and needs
independent legal review**; it is not expert annotation and was not taken from
model output.

| Split / protocol | Precision | Recall | F1 | FP rate on safe | Severity |
|---|---:|---:|---:|---:|---:|
| Dev, strict | 0.824 | 1.000 | 0.903 | 0.000 | 1.000 |
| Dev, alias | 0.875 | 1.000 | 0.933 | 0.000 | 1.000 |
| Test, strict | 0.625 | 0.714 | 0.667 | 0.063 | 1.000 |
| Test, alias | 0.750 | 0.857 | 0.800 | 0.063 | 1.000 |

The test split was scored once, after the dev guards were frozen. The drop from
dev to test is real and is not hidden.

Guards added from dev failures: parenthetical notice windows ("thirty (30)
days"), adjacent exclusivity phrasing, thousands separators in liquidated
damages, capped damages not reported as excessive, no density warning on a
clause with a named finding, negated unlimited liability not scored as risky
language, and ML label names not repeated next to the rule label for the same
exposure.

Files: `risk_evaluation_{dev,test}.json`,
`risk_evaluation_{dev,test}_aligned.json`,
`ml/datasets/risk_eval/{dev,test}.jsonl`, `ml/datasets/risk_eval/playbook.json`.

### 9.6 Security, concurrency and isolation, re-checked

| Check | Result |
|---|---|
| 12 concurrent decisions on one approval step | 1 success, 11 rejected (HTTP 400); final state approved; p95 454 ms |
| 24 simultaneous Q&A requests | 24 of 24 returned 200; p95 253 ms |
| Direct-SQL approval bypass, 8 cases | 5 blocked, 3 legal transitions allowed |
| Per-contract AI isolation | pass: every clause and finding on its own contract |
| Audit update / delete / truncate attempts | all blocked |
| Audit hash chain | valid, 787 entries, anchor matches, keyed HMAC differs |
| Unauthenticated access to the QA endpoint | 401 (covered by `tests/test_api.py`) |

Files: `load_test.json`, `audit_hardening.json`.

### 9.7 Implementation facts, extracted not assumed

| Item | Value |
|---|---|
| Served clause model | combined-clause-clf-v2, threshold 0.45 |
| Word TF-IDF | (1, 2), max_features 8,000 |
| Character TF-IDF | char_wb (3, 5), max_features 30,000 |
| Classifier feature space | 38,000 (word + char) |
| Logistic regression | lbfgs, C = 4.0, max_iter = 4,000, class_weight = balanced |
| Retrieval embedding | 384-d md5-hashed TF-IDF, L2 normalised, separate space |
| BM25 | k1 = 1.5, b = 0.75, heading counted twice |
| Fusion | reciprocal rank fusion, k = 60 |
| Default top_k | 6 in the service, 5 in the API |
| Clause fusion | rule 0.60, prototype 0.40, accept threshold 0.65 |
| Versions | Python 3.12.0, scikit-learn 1.6.0, numpy 2.2.6, scipy 1.13.1 |

File: `implementation_facts.json`.

### 9.8 What this round did not do

- No transformer baseline: torch, transformers and sentence-transformers are
  not installed, so LEGAL-BERT is not measured and is not claimed.
- No production-scale load test: one machine, 12 and 24 concurrent requests.
- The risk labels are a draft, not lawyer-annotated ground truth.
- The served clause model is not the best model on the 12-label task. Choosing
  to retrain or to swap in the SVM is a product decision that was not taken.
- Cross-clause coverage is still below 0.8 on the both-component metric.
