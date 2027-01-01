# PAPER NUMBERS AUDIT (review fixes 3)

Generated: 2026-12-22T20:17:16+00:00.
Read-only. Every value below comes from the named saved file. File dates are
the file modification dates on this machine.

If a value is missing, the script says MISSING; it never fills in a number.

## RQ1 enforcement

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| 30-attack ablation, blocked / 30 | A 14/30, B 30/30, C 15/30, D 30/30 | `results/enforcement_ablation.json` | 2026-12-18 | A app only, B trigger only, C app + row lock, D full |
| Legitimate controls allowed (full config) | 5/5 | `results/enforcement_ablation.json` | 2026-12-18 |  |
| Concurrency attack detail (12 and 50 threads) | {"A10": {"A_app_only": "1/12 succeeded; errors=AlreadyDecidedError", "B_trigger_only": "1/12 succeeded; errors=CheckViolation", "C_app_lock": "1/12 succeeded; errors=AlreadyDecidedError", "D_full": "1/12 succeeded; errors=AlreadyDecidedError"}, "A11": {"A_app_only": "10/50 succeeded; errors=AlreadyDecidedError", "B_trigger_only": "1/50 succeeded; errors=CheckViolation", "C_app_lock": "1/50 succeeded; errors=AlreadyDecidedError", "D_full": "1/50 succeeded; errors=AlreadyDecidedError"}} | `results/enforcement_ablation.json` | 2026-12-18 | raw verifier text; read the counts from the detail strings |
| Raw-SQL trigger probe, matching expectation | 21/21 | `results/task-1.1-trigger/enforcement.json` | 2026-12-18 |  |

## RQ1 audit

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Tamper matrix: total cases | 9 cases = 7 tamper + intact control + wrong-key check | `results/audit_tamper_matrix.json` | 2026-12-18 |  |
| Tamper matrix: verifier combinations | 9 cases x 6 verifiers = 54 combinations | `results/audit_tamper_matrix.json` | 2026-12-18 |  |
| Tamper matrix: detected cases per verifier | {"internal_chain_only": 4, "internal_db_anchor": 6, "internal_external_anchor": 7, "standalone_chain_only": 4, "standalone_db_anchor": 6, "standalone_external_anchor": 6} | `results/audit_tamper_matrix.json` | 2026-12-18 |  |
| Audit write overhead, median ms per write | 3.847 | `results/audit_overhead.json` | 2026-12-16 |  |
| Audit write overhead ratio (median) | 1.71 | `results/audit_overhead.json` | 2026-12-16 |  |
| Median write without / with chaining (ms) | 5.446 / 9.293 | `results/audit_overhead.json` | 2026-12-16 |  |
| Verify 100,000 entries (internal / standalone, s) | 1.0855 / 1.1058 | `results/audit_overhead.json` | 2026-12-16 | valid: True / True |

## RQ2 tenant isolation

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Tables covered by RLS | 27 | `results/task-f4-tenancy/matrix.json` | 2026-12-21 | all 27 application tables; uncovered_tables = 0 |
| Cross-company attacks blocked, app role with RLS on | 28/28 | `results/task-f4-tenancy/matrix.json` | 2026-12-21 |  |
| Cross-company attacks blocked, owner role / RLS off | owner 4/28; RLS off 4/28 | `results/task-f4-tenancy/matrix.json` | 2026-12-21 |  |
| Legitimate controls allowed with RLS on | 13/13 | `results/task-f4-tenancy/matrix.json` | 2026-12-21 |  |
| Fail-closed read with no company setting | visible rows 0 | `results/task-f4-tenancy/matrix.json` | 2026-12-21 |  |

## RQ3 clause model

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Served, strict accuracy | point 0.799; cluster 95% CI 0.7688-0.8271 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 | 74 contracts, 10,000 contract resamples |
| Served, strict macro-F1 | point 0.8233; cluster 95% CI 0.7865-0.8483 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| Served, aligned accuracy | point 0.859; cluster 95% CI 0.8368-0.8809 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 | 74 contracts, 10,000 contract resamples |
| Served, aligned macro-F1 | point 0.8302; cluster 95% CI 0.7939-0.8553 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| Linear SVM accuracy | point 0.893; cluster 95% CI 0.8716-0.9133 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 | 74 contracts, 10,000 contract resamples |
| Linear SVM macro-F1 | point 0.8754; cluster 95% CI 0.847-0.8975 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| LEGAL-BERT probe accuracy | point 0.847; cluster 95% CI 0.826-0.8686 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 | 74 contracts, 10,000 contract resamples |
| LEGAL-BERT probe macro-F1 | point 0.816; cluster 95% CI 0.7847-0.8398 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| DistilBERT probe accuracy | point 0.804; cluster 95% CI 0.7809-0.8278 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 | 74 contracts, 10,000 contract resamples |
| DistilBERT probe macro-F1 | point 0.7837; cluster 95% CI 0.7517-0.8079 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| served strict minus linear svm | -0.0940; cluster 95% CI -0.1220 to -0.0688 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| served strict minus legal bert | -0.0480; cluster 95% CI -0.0810 to -0.0168 | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| Threshold 0.45, served coverage / accuracy on accepted / fallback | 0.838 / 0.9057 / 0.852 | `results/task-f2-ml/metrics.json` | 2026-12-18 |  |
| Threshold 0.45, candidate coverage / accuracy on accepted / fallback | 0.836 / 0.9055 / 0.852 | `results/task-f2-ml/metrics.json` | 2026-12-18 |  |

## RQ3 extraction

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Span extraction recall (74 contracts) | 0.7861 (654/832) | `backend/ml/reports/cuad_clause_evaluation.json` | 2026-12-16 |  |
| Document-level precision / recall / F1 (heading segmenter) | 0.7483 / 0.6011 / 0.6667 | `backend/ml/reports/cuad_clause_evaluation.json` | 2026-12-16 |  |
| Document-level precision / recall / F1 (fine segmenter) | 0.6181 / 0.941 / 0.7461 | `results/task-i-segmentation/segmenter_eval.json` | 2026-12-20 | default segmenter stays heading |
| Extraction recall, heading / fine segmenter | 0.7861 / 0.6346 | `results/task-i-segmentation/segmenter_eval.json` | 2026-12-20 |  |
| Real-study segmenter: median seconds and needs-review share | heading 1.296 s, 0.672; fine 2.546 s, 0.714 | `results/task-i-segmentation/real_segmenter_eval.json` | 2026-12-19 |  |

## RQ3 contract type

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Served contract type, v3-cuad accuracy / macro-F1 / coverage | 0.74 / 0.5131 / 0.68 | `results/task-i-reconcile/02_contract_type.json` | 2026-12-19 |  |
| Retrained CUAD candidate accuracy / macro-F1 | 0.88 / 0.8387 | `results/task-i-reconcile/02_contract_type.json` | 2026-12-19 |  |
| Old v2 artifact accuracy (do not mix with v3-cuad) | 0.520 (report); served v3-cuad 0.740 on the same 50-contract split | `results/task-i-reconcile/02_contract_type.json` | 2026-12-19 | read the explanation field; different artifact versions |

## RQ3 risk and liability

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Liability flag, served path: uncapped / capped flagged | uncapped 0/15; capped 1/93 | `results/task-i-reconcile/03_liability_flag.json` | 2026-12-19 |  |
| Liability flag, raw argmax: uncapped / capped flagged | uncapped 13/15; capped 74/93 | `results/task-i-reconcile/03_liability_flag.json` | 2026-12-19 | raw model label, not a returned finding |
| Real-contract liability direction reader (313 clauses) | {"generated_at": "2026-12-20T18:50:24.841317+00:00", "task": "Task I-3b liability reader on full extracted clauses", "disclaimer": "CUAD labels clause presence, not risk. Direction counts are agreement with the CUAD family label (capped or capped_with_carve_outs vs uncapped), not precision or recall. On real contracts no gold direction exists.", "definitions": {"part_a": "CUAD test spans of Uncapp | `results/task-i-reconcile/07_liability_full_clause.json` | 2026-12-21 |  |

## RQ4 retrieval

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Phrase-grounded contract-scoped Recall@5 (original report) | 0.9125 | `backend/ml/reports/rag_evaluation.json` | 2026-12-10 |  |
| Heading contract-scoped / global Recall@5 (original report) | 0.75 / 0.325 | `backend/ml/reports/rag_evaluation.json` | 2026-12-10 |  |
| Two-clause both found, scoped / global (original report) | 0.25 / 0.0 | `backend/ml/reports/rag_evaluation.json` | 2026-12-10 |  |
| heading_unscoped: old -> new | {"old": {"recall_at_5": 0.2625, "recall_at_10": 0.4125, "both_clauses_found": null, "at_least_one_found": null, "latency": {"n": 80, "median_ms": 3726.3, "p95_ms": 3957.4, "mean_ms": 3631.3}}, "new": {"recall_at_5": 0.1, "recall_at_10": 0.15, "both_clauses_found": null, "at_least_one_found": null, "latency": {"n": 80, "median_ms": 265.5, "p95_ms": 392.1, "mean_ms": 250.5}}} | `results/review-fixes-3/retrieval_quality_old_vs_new.json` | 2026-12-23 | same questions, same corpus copy |
| heading_scoped: old -> new | {"old": {"recall_at_5": 0.7, "recall_at_10": 0.7875, "both_clauses_found": null, "at_least_one_found": null, "latency": {"n": 80, "median_ms": 97.2, "p95_ms": 193.3, "mean_ms": 104.0}}, "new": {"recall_at_5": 0.625, "recall_at_10": 0.7125, "both_clauses_found": null, "at_least_one_found": null, "latency": {"n": 80, "median_ms": 32.1, "p95_ms": 45.9, "mean_ms": 25.3}}} | `results/review-fixes-3/retrieval_quality_old_vs_new.json` | 2026-12-23 | same questions, same corpus copy |
| phrase_grounded_scoped: old -> new | {"old": {"recall_at_5": 0.9125, "recall_at_10": 0.9375, "both_clauses_found": null, "at_least_one_found": null, "latency": {"n": 80, "median_ms": 101.4, "p95_ms": 200.6, "mean_ms": 102.9}}, "new": {"recall_at_5": 0.9125, "recall_at_10": 0.9375, "both_clauses_found": null, "at_least_one_found": null, "latency": {"n": 80, "median_ms": 32.7, "p95_ms": 246.7, "mean_ms": 83.7}}} | `results/review-fixes-3/retrieval_quality_old_vs_new.json` | 2026-12-23 | same questions, same corpus copy |
| two_clause_unscoped: old -> new | {"old": {"recall_at_5": null, "recall_at_10": null, "both_clauses_found": 0.0, "at_least_one_found": 0.0, "latency": {"n": 40, "median_ms": 11127.7, "p95_ms": 11622.2, "mean_ms": 11037.7}}, "new": {"recall_at_5": null, "recall_at_10": null, "both_clauses_found": 0.0, "at_least_one_found": 0.0, "latency": {"n": 40, "median_ms": 990.0, "p95_ms": 1151.9, "mean_ms": 998.5}}} | `results/review-fixes-3/retrieval_quality_old_vs_new.json` | 2026-12-23 | same questions, same corpus copy |
| two_clause_scoped: old -> new | {"old": {"recall_at_5": null, "recall_at_10": null, "both_clauses_found": 0.275, "at_least_one_found": 0.7, "latency": {"n": 40, "median_ms": 118.6, "p95_ms": 534.4, "mean_ms": 181.2}}, "new": {"recall_at_5": null, "recall_at_10": null, "both_clauses_found": 0.2, "at_least_one_found": 0.675, "latency": {"n": 40, "median_ms": 149.2, "p95_ms": 495.7, "mean_ms": 203.5}}} | `results/review-fixes-3/retrieval_quality_old_vs_new.json` | 2026-12-23 | same questions, same corpus copy |
| RAG_SPLIT_MERGE, two_clause_unscoped: off -> on | {"off": {"questions": 40, "both_clauses_found": 0.0, "at_least_one_found": 0.0, "latency": {"n": 40, "median_ms": 769.9, "p95_ms": 1130.8, "mean_ms": 846.6}}, "on": {"questions": 40, "both_clauses_found": 0.0, "at_least_one_found": 0.025, "latency": {"n": 40, "median_ms": 809.3, "p95_ms": 923.2, "mean_ms": 804.4}}} | `results/review-fixes-3/two_clause_split_merge.json` | 2026-12-23 | flag default off |
| RAG_SPLIT_MERGE, two_clause_scoped: off -> on | {"off": {"questions": 40, "both_clauses_found": 0.2, "at_least_one_found": 0.675, "latency": {"n": 40, "median_ms": 126.4, "p95_ms": 373.0, "mean_ms": 161.7}}, "on": {"questions": 40, "both_clauses_found": 0.35, "at_least_one_found": 0.675, "latency": {"n": 40, "median_ms": 156.0, "p95_ms": 515.4, "mean_ms": 206.8}}} | `results/review-fixes-3/two_clause_split_merge.json` | 2026-12-23 | flag default off |
| RAG_SPLIT_MERGE, heading_unscoped: off -> on | {"off": {"questions": 80, "recall_at_5": 0.1, "recall_at_10": 0.15, "latency": {"n": 80, "median_ms": 219.6, "p95_ms": 795.9, "mean_ms": 310.9}}, "on": {"questions": 80, "recall_at_5": 0.125, "recall_at_10": 0.1625, "latency": {"n": 80, "median_ms": 236.7, "p95_ms": 798.1, "mean_ms": 328.1}}} | `results/review-fixes-3/two_clause_split_merge.json` | 2026-12-23 | flag default off |
| RAG_SPLIT_MERGE, heading_scoped: off -> on | {"off": {"questions": 80, "recall_at_5": 0.625, "recall_at_10": 0.7125, "latency": {"n": 80, "median_ms": 124.7, "p95_ms": 385.4, "mean_ms": 128.9}}, "on": {"questions": 80, "recall_at_5": 0.675, "recall_at_10": 0.7375, "latency": {"n": 80, "median_ms": 119.9, "p95_ms": 368.9, "mean_ms": 126.4}}} | `results/review-fixes-3/two_clause_split_merge.json` | 2026-12-23 | flag default off |
| RAG_SPLIT_MERGE, phrase_grounded_scoped: off -> on | {"off": {"questions": 80, "recall_at_5": 0.9125, "recall_at_10": 0.9375, "latency": {"n": 80, "median_ms": 114.7, "p95_ms": 212.6, "mean_ms": 100.6}}, "on": {"questions": 80, "recall_at_5": 0.9125, "recall_at_10": 0.9375, "latency": {"n": 80, "median_ms": 114.3, "p95_ms": 206.6, "mean_ms": 102.9}}} | `results/review-fixes-3/two_clause_split_merge.json` | 2026-12-23 | flag default off |
| HNSW unscoped median / p95 before -> after | 10,801.658 / 11,185.842 ms -> 106.096 / 159.754 ms (101.81x) | `results/review-fixes-2/retrieval_after.json` | 2026-12-22 | synthetic 30,000-clause corpus; recall@10 1.0 |

## RQ5 real study

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Contracts uploaded / parse success | 60 / 60 | `results/task-h-real/operational.json` | 2026-12-19 |  |
| Clauses extracted / contracts | 3156 / 60 | `results/task-h-real/operational.json` | 2026-12-19 |  |
| Needs-review share | 0.68 | `results/task-h-real/operational.json` | 2026-12-19 |  |
| Median analysis / total seconds per contract | 2.921 / 3.426 | `results/task-h-real/operational.json` | 2026-12-19 |  |
| Risk findings total / median per contract / with mitigation block | 208 / 3.0 / 66 | `results/task-h-real/operational.json` | 2026-12-19 |  |
| Share labelled other (cluster 95% CI) | 0.4303 (0.3205-0.5276) | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| Share below confidence 0.45 (cluster 95% CI) | 0.2902 (0.2528-0.3311) | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| Coverage at 0.45, label_and_probability (cluster 95% CI) | 0.3904 (0.323-0.4657) | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| Coverage at 0.45, benchmark_labels_with_probability (cluster 95% CI) | 0.494 (0.4162-0.5567) | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| Coverage at 0.45, probability_only (cluster 95% CI) | 0.7098 (0.6689-0.7472) | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |
| Median analysis seconds, cluster 95% CI | 2.9215 (2.4715-3.283) | `results/review-fixes-3/cluster_bootstrap.json` | 2026-12-23 |  |

## RQ5 mitigation

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Live database findings total / policy-key after backfill / generic after | 374 / 362 / 12 | `results/review-fixes-2/backfill_live_apply.json` | 2026-12-22 |  |
| Live database generic by type (after) | {"high_risk_language_density": 9, "conflict:payment_terms": 3} | `results/review-fixes-2/backfill_live_apply.json` | 2026-12-22 |  |
| Study database findings / mapped / generic | 208 / 203 / 5 | `results/task-i-mitigation/mitigation_coverage_after_map.json` | 2026-12-21 |  |

## RQ5 load

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Sustained load: clients -> requests / error rate | 1 -> 6453 / 0.0; 5 -> 25215 / 0.0; 20 -> 34288 / 0.0 | `results/task-3.1-load/load.json` | 2026-12-13 |  |
| Sustained load: p95 ms at 1 / 5 / 20 clients | 57.47 / 110.91 / 460.5 | `results/task-3.1-load/load.json` | 2026-12-13 |  |
| Total requests across the three 10-minute levels | 65956 | `results/task-3.1-load/load.json` | 2026-12-13 |  |

## Tests

| Quantity | Value | Source file | File date | Note |
|---|---|---|---|---|
| Backend suite (RLS on, no DATABASE_URL) | 439 passed, 59 skipped | `results/review-fixes-2/full_suite_after_part_a.log` | 2026-12-22 |  |
| Database tests under RLS, v2 run | {"total": 168, "passed": 168, "failed": 0, "error": 0, "skipped": 0} | `results/review-fixes-3/db_tests_rls_on_v2.json` | 2026-12-23 |  |

## Conflicts

### Audit tamper cases

- results/audit_tamper_matrix.json: 9 cases (7 tamper + intact control + wrong-key check)
- Paper text and PAPER_NUMBERS_AUDIT.md: '7 tamper cases + control + wrong-key'

**Answer:** audit_tamper_matrix.json contains 9 cases: 7 tampering cases, 1 intact control and 1 wrong-key check. Quote 9 cases (or '7 tamper cases plus a control and a wrong-key check'), not 7.

### RLS legitimate controls

- results/task-f4-tenancy/matrix.json: 13 controls
- Master document and older data books: 11 controls

**Answer:** results/task-f4-tenancy/matrix.json contains 13 legitimate controls, all allowed with RLS on. The 11 value is stale.

### Concurrency success counts with no row lock

- results/enforcement_ablation.json: 12 threads 1/12 succeeded (A10), 50 threads 10/50 succeeded (A11), app checks only
- PAPER_NUMBERS_AUDIT.md: 12 threads 3 succeeded; 50 threads 29 succeeded

**Answer:** The saved trigger-fixed run (migration 0025) shows 1/12 and 10/50 successes without the row lock. The old 3 and 29 values do not reproduce against this file; do not quote them.

### Sustained load total requests

- results/task-3.1-load/load.json: 65956 (6453 + 25215 + 34288)
- Paper abstract: 60,956 requests

**Answer:** The saved three levels sum to 65,956 requests. 60,956 is a transposed-digit error. Quote 65,956, or quote one level only.

### Contract-type accuracy

- Served artifact now contract-type-clf-v3-cuad: 0.740
- Old v2 artifact in an earlier report: 0.520
- Retrained CUAD candidate: 0.880

**Answer:** Not a conflict of the same artifact. Always name the artifact: v3-cuad served 0.740, v2 0.520, candidate 0.880 on the same 50-contract split.

### p95 latency

- results/task-3.1-load/load.json: 460.5 ms at 20 clients (mixed workload)
- Approval-only 12-thread test: 205 ms
- 4438-clause original retrieval report: 2038 ms median unscoped heading

**Answer:** Different protocols and workloads. Never mix the approval-only 205 ms or the old retrieval latency with the sustained p95.

