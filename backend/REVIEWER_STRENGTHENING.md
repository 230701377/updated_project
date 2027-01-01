# Reviewer strengthening — implementation record

Date: 2026-12-10
Scope: changes made in response to IEEE reviewer feedback on Paper 302.

## Safety model

These rules were applied to every change:

* **No retraining, no model replacement.** The served clause, contract-type and
  risk models are untouched.
* **No benchmark was rerun or overwritten.** Every existing file under
  `ml/reports/` and `ml/datasets/` is unchanged.
* **New behaviour is off by default.** Each experiment sits behind a feature
  flag that defaults to false, so the served system and the verified numbers do
  not change.
* **No schema change, no data change.** No migration was added, no row was
  edited, and the database-enforced approval mechanism is untouched.
* **No paid service.** The transformer path uses open weights and runs locally.
* **The paper was not edited.** This record is input for the next revision, not
  a rewrite of the results.

## Status of each reviewer point

| # | Reviewer point | Status | Where |
|---|---|---|---|
| 1 | Legal-domain transformer baseline, fair comparison, 12/29 separation | Harness + loader implemented; **not measured** (torch absent) | `app/services/ai/neural_baseline.py`, `model_comparison.py`, `scripts/evaluate_neural_baseline.py` |
| 2 | Clause-dependency linking, context reranking, query decomposition | Implemented behind `FEATURE_RAG_ADVANCED`; measured on live data | `clause_dependency.py`, `legal_query.py`, `rag_advanced.py` |
| 2 | Citation grounding / no unsupported interpretation | Implemented (lexical grounding check) | `rag_advanced.ground_answer` |
| 2 | Retrieval latency | Reduced the dense scoring cost; bottleneck identified and measured | `embeddings.dense_scores`, `rag.py` |
| 3 | Capped vs uncapped liability, severity, evidence, mitigation | Structured analyzer implemented behind `FEATURE_LIABILITY_ANALYZER`; **not scored** | `liability.py` |
| 3 | Human verification of risk findings | **Already existed** (`risk_findings.review_status`, `/governance` review endpoints) and was reused, not rebuilt | see "What already existed" |
| 4 | Nested clauses, multiple categories, ambiguous headings, page/section ids | Implemented behind `FEATURE_SEGMENTATION_V2`; **not benchmarked** | `segmentation.py` |
| 5 | Independent external audit anchoring, separate key, standalone verifier | Implemented and **verified on the live chain (862 entries)** | `audit/external_anchor.py`, `scripts/verify_audit_standalone.py`, `GET /audit/export` |
| 6 | Indexing, query cost, pool sizing, cross-contract isolation | Read-only audit implemented and run; pool now configurable | `scripts/audit_db_performance.py`, `core/config.py`, `db/session.py` |

## What already existed and was not rebuilt

Before writing code I checked for duplicates. These reviewer points were already
implemented, so the change set reuses them:

* risk review states (`open / confirmed / dismissed / corrected`), reviewer
  comment, reviewer id and timestamp; a re-scan preserves that state;
* cross-clause conflict detection (`conflicts.py`: cap vs unlimited, termination
  convenience, notice periods, indemnity, payment terms, renewal) — the new
  linker does **not** duplicate it; it only selects clauses to read together;
* per-contract AI isolation and RBAC on Q&A and audit endpoints;
* database-enforced sequential approval (`verify_db_enforcement.py`, 8 cases);
* hash chain with optional HMAC and an in-database anchor.

## 1. Neural classification baseline

**What is implemented**

* `neural_baseline.py`: a local-only wrapper around an open-weight encoder
  (LEGAL-BERT by default, DistilBERT as the small control). It uses attention-
  masked mean pooling, CPU only, `local_files_only=True` by default, and it
  returns an explicit "unavailable" reason instead of a score when the packages
  or weights are missing.
* `model_comparison.py`: one harness for all classifiers. It refuses to compare
  systems with different row counts, refuses duplicate row ids, declares the
  label scope (12-label vs 29-label), flags a system that is being scored
  outside its training scope, and reports McNemar for every pair.
* `evaluate_neural_baseline.py`: frozen-encoder linear probe, `C` chosen on the
  development split only, test read once, predictions dumped, and the aligned
  comparison run against the saved deployed and Linear-SVM predictions.

**Measured now**

```
$ python scripts/evaluate_neural_baseline.py --check
available: false
reason: torch and transformers are not installed.
```

The script wrote `ml/reports/neural_baseline_status.json` with
`status: unavailable`. **No transformer accuracy exists and none is claimed.**

**Still requires validation**

1. Install `requirements-experimental.txt`.
2. Run `evaluate_neural_baseline.py --model legal-bert` and `--model distilbert`.
3. Report the paired table from `model_comparison` (same 1,000 rows, McNemar,
   declared scope). Fine-tuning, if attempted, is a separate run and must keep
   the development split frozen.

## 2. Cross-clause retrieval and RAG

**What is implemented**

* `legal_query.py` turns a question into a plan: components, intent
  (`cap`, `carve_out`, `conflict`, `conditional`, `termination`, `obligation`)
  and a flag that says whether the answer needs a linked clause.
* `clause_dependency.py` builds a typed link graph per contract:
  `cap_exception`, `indemnity_cap`, `termination_survival`, `definition_use`,
  `precedence`. Bounded to 4 edges per clause, one hop only.
* `rag_advanced.py` expands the evidence set with one hop of links when the plan
  needs it, reranks with fixed weights (intent category, graph proximity,
  original score), and checks the answer sentence by sentence against the
  evidence. Unsupported sentences are returned, not hidden.
* `rag.retrieve_clauses` now scores the dense part with one matrix product
  instead of one Python call per clause.
* `qa.py` calls the advanced path only when `FEATURE_RAG_ADVANCED=1`.

**Measured on the live database (4,442 clauses)**

| Check | Result |
|---|---|
| Top-10 ranking, vectorised vs per-clause cosine | identical for 5 of 5 probe questions |
| Scoped question, 1 contract | 16–32 ms, 2 of 2 sentences grounded |
| Dependency links on a scoped liability question | `indemnity_cap`, `termination_survival`; the linked clause appears in the sources |
| Unscoped question, 4,442 clauses | 3.1 s (legacy) vs 3.2 s (advanced), about 4% overhead |
| Row fetch for the whole corpus | 1.7 s of that 3.1 s |

**Honest limits**

* On the CUAD-derived clause units, link edges rarely start from the retrieved
  clause: the units are already split, so the clause that creates an exception
  sometimes has no neighbouring clause in the same contract. The mechanism
  works on complete contracts (verified above), not on pre-segmented units.
* Grounding is lexical. It catches invented text; it cannot prove that a quoted
  clause was interpreted correctly.
* No retrieval quality metric was computed for the new path. The existing RAG
  benchmark was **not** rerun. A future run must score both paths on the same
  80 + 40 questions and report both-component coverage.

## 3. Legal risk detection

**What is implemented**

* `liability.py` reads one clause into a structured record: verdict
  (`capped / uncapped / conflicting / unclear`), cap basis (fixed amount, fees
  paid in a period, percentage, excluded damages only), parsed amounts, fee
  period, mutuality, carve-outs and exceptions with character offsets, evidence
  quotes, severity suggestion and mitigation text.
* `enrich_liability_findings` (flag `FEATURE_LIABILITY_ANALYZER=1`) removes a
  keyword finding that the structured reading proves wrong, and adds a
  structured finding when a clause really is uncapped or self-contradictory.
* A negation bug is fixed in the new analyzer: "liability shall be unlimited
  and shall not be subject to any limitation" was read as a negation. The
  served `risk_signals` guard is deliberately **not** changed, because that
  would alter the existing risk benchmark without a rerun; the gap is recorded
  as a known difference between the two paths.
* Severity, evidence and mitigation come from the structured record, so the
  reviewer sees why a finding exists.

**Measured now**

* Unit tests: 10 cases, including capped, uncapped, conflicting, negated
  unlimited, carve-outs, thousands separators, percentages.
* Live sample: the flag changed 2 findings to 1 on 25 liability clauses by
  dropping one false positive; no structured finding was added there because
  none of those clauses was uncapped or conflicting.

**Still requires validation**

* Score the analyzer on the frozen risk dev/test sets (60 rows) and report
  precision, recall, FP on safe rows and severity accuracy separately from the
  keyword path. **Do not merge the two scores.**
* The draft risk labels still need independent legal review.

## 4. Clause extraction and segmentation

**What is implemented** (`segmentation.py`, flag `FEATURE_SEGMENTATION_V2=1`)

* nested item detection `(a)`, `(b)`, `(i)`, `(ii)` with offsets;
* secondary categories per segment (keyword vote, capped at three) so one
  segment can be liability *and* indemnity;
* exception, conditional and obligation markers with offsets;
* heading quality: `explicit`, `inherited` (repeats the previous heading) or
  `ambiguous` (long or sentence-like);
* hierarchical `section_id`, page number and character range preserved;
* oversized clauses split at nested markers above 2,600 characters.

**Measured now**

* 12 unit tests.
* Live synthetic page: nested count 2, secondary category `payment_terms`
  detected, section ids now `1.1` and `2.2` (a duplicate-prefix bug found during
  this work and fixed).

**Still requires validation**

* Extraction quality must be measured on a held-out document set (span-level
  precision/recall, page attribution accuracy). No such number exists yet.
* The flag changes the clause list, so it must not be enabled before the
  extraction benchmark is rerun in an isolated run.

## 5. Audit security and independent verification

**What is implemented**

* `audit/external_anchor.py`: signed export with a **separate** key
  (`AUDIT_ANCHOR_KEY`) and key id. The signature covers head sequence, head
  hash, entry count, anchor sequence and anchor hash, so truncation and
  re-anchoring change the signed payload. The export refuses to sign when the
  anchoring key equals the chain key.
* `GET /api/v1/audit/export`: role-gated (admin, compliance, executive, legal)
  JSON bundle. Read-only.
* `scripts/verify_audit_standalone.py`: **imports no application code**. It
  re-implements the canonicalisation and recomputes every hash, verifies the
  bundle signature, compares against an in-database anchor or an external
  anchor file, and can write an external anchor JSON. Exit code 0 = valid.

**Measured now**

| Check | Result |
|---|---|
| Live database, 862 entries | VALID, exit 0 |
| Signed export (temporary key) | `signed: true`, 862 entries |
| Independent verification of that bundle | VALID, signature `key_id: smoke-1` |
| Tamper, gap, anchor mismatch, truncation | all detected (7 unit tests) |

**Still requires validation**

* A real key-management process (key stored outside the host, rotated, with an
  audit of its own).
* A scheduled anchor written to external storage (object store or a second
  system). The verifier supports the file, but the schedule and custody are an
  operational task, not a code change.

## 6. Scalability and reliability

**What is implemented**

* `scripts/audit_db_performance.py`: read-only audit of sequential scans,
  foreign keys without a leading index, unused indexes, table sizes, connection
  usage and `pg_stat_statements` when available. It reports; it does not change.
* Pool size, overflow and recycle are now settings
  (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_RECYCLE_SECONDS`) with the old
  values as defaults.
* The dense retrieval loop was vectorised (same ranking, verified).

**Measured now**

* Connection usage: 6 of 100, 0 idle in transaction.
* 19 foreign keys have no leading index:
  `ai_review_findings.reviewed_by`, `ai_review_findings.source_clause_id`,
  `ai_review_reports.version_id`, `ai_review_reports.reviewed_by`,
  `analysis_feedback.version_id`, `analysis_feedback.finding_id`,
  `analysis_feedback.created_by`, `analysis_feedback.clause_id`,
  `approvals.workflow_id`, `approvals.assignee_id`,
  `contracts.parent_contract_id`, `contracts.template_id`,
  `contract_status_history.changed_by`, `contract_tracking_events.performed_by`,
  `contract_versions.created_by`, `obligations.source_clause_id`,
  `qa_sessions.user_id`, `risk_findings.reviewed_by`, `risk_findings.clause_id`.
* Unscoped retrieval over the corpus costs 3.1 s, of which 1.7 s is the row
  fetch. A scoped request costs 16–32 ms. This is the main known bottleneck.
* Report written to `ml/reports/db_performance_audit.json`.

**Still requires validation**

* Add the missing indexes in a maintenance window, then re-measure the same
  queries. Do not add them blind: each needs a write-cost check.
* Replace the full-corpus BM25 pass with PostgreSQL full-text search and measure
  the same 80 + 40 questions before switching.
* Re-run the concurrency test at a larger scale; the existing evidence is one
  machine and 12/24 concurrent requests.

## Feature flags

All false by default. Set to `1` to enable.

| Flag | Effect |
|---|---|
| `FEATURE_RAG_ADVANCED` | dependency-aware retrieval, rerank, grounding |
| `FEATURE_LIABILITY_ANALYZER` | structured capped/uncapped findings |
| `FEATURE_SEGMENTATION_V2` | nested items, multi-category, section ids |
| `FEATURE_NEURAL_BASELINE` | reserved for the transformer experiment |
| `AUDIT_ANCHOR_KEY` / `AUDIT_ANCHOR_KEY_ID` | signed audit export |

## Files

New:

```
app/services/ai/neural_baseline.py
app/services/ai/model_comparison.py
app/services/ai/legal_query.py
app/services/ai/clause_dependency.py
app/services/ai/rag_advanced.py
app/services/ai/liability.py
app/services/ai/segmentation.py
app/services/audit/external_anchor.py
scripts/verify_audit_standalone.py
scripts/evaluate_neural_baseline.py
scripts/audit_db_performance.py
requirements-experimental.txt
tests/test_model_comparison.py        tests/test_liability.py
tests/test_clause_dependency.py       tests/test_segmentation_v2.py
tests/test_legal_query.py             tests/test_rag_advanced.py
tests/test_audit_standalone.py        tests/test_retrieval_scoring.py
```

Modified (small, guarded):

```
app/core/config.py            new settings and flags
app/db/session.py             pool values from settings
app/services/ai/clauses.py    optional v2 post-pass at the end of extraction
app/services/ai/risk.py       optional structured liability pass in detect_risks
app/services/ai/rag.py        vectorised dense scoring, dead locals removed
app/services/ai/embeddings.py new dense_scores helper
app/api/v1/qa.py              flag-routed answer function
app/api/v1/audit.py           GET /audit/export
```

## Test evidence

```
263 passed, 1 skipped        (before the retrieval change, full suite)
267 passed, 1 skipped        (after the retrieval change, full suite)
```

Both runs are on the real database. The skip is the pre-existing one.

## Reproduction

```bash
cd backend
.venv/Scripts/python.exe -m pytest -q tests
.venv/Scripts/python.exe scripts/evaluate_neural_baseline.py --check
.venv/Scripts/python.exe scripts/audit_db_performance.py
.venv/Scripts/python.exe scripts/verify_audit_standalone.py \
  --database-url "postgresql://contracts:contracts@localhost:5432/contracts" \
  --hmac-key "$AUDIT_HMAC_KEY" --write-anchor anchor.json
```

## What is implemented vs what needs validation

| Item | Implemented | Measured now | Needs a fresh experiment |
|---|---|---|---|
| Transformer baseline | yes | availability only | yes — accuracy, paired test |
| Dependency linking | yes | works on a complete contract | yes — retrieval coverage |
| Context reranking | yes | ordering verified | yes — recall, both-component coverage |
| Answer grounding | yes | live questions checked | yes — precision of the flag |
| Liability structure | yes | unit + live sample | yes — dev/test risk metrics |
| Segmentation v2 | yes | unit + synthetic page | yes — span-level extraction metrics |
| Signed audit export | yes | live chain + independent verify | no, operational key custody remains |
| DB audit | yes | 19 missing FK indexes found | yes — after index changes |
| Pool settings | yes | loaded from settings | yes — larger load test |
