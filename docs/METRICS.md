# METRICS.md - one definition per word

This file defines the evaluation words used by the scripts and the API. The
shared code is `backend/app/services/ai/metrics.py`. Scripts must call those
helpers instead of writing the rule again. A test checks that the scripts use
the helpers (`backend/tests/test_task_i_metrics.py`).

## Acceptance and coverage

A clause classifier returns a top-1 label and a probability for each clause.
There are two acceptance rules in the project history. They give different
coverage numbers on the same clauses, so both are reported side by side.

| Term | Definition |
|---|---|
| **accepted (label_and_probability)** | The predicted label is not `other` (and, for the 12-label CUAD protocol, is one of the 12 evaluated labels) AND the top-1 probability is at least the threshold. |
| **accepted (benchmark_labels_with_probability)** | The predicted label is one of the evaluated labels (including `other` when it is in the evaluated set) AND the top-1 probability is at least the threshold. This is the rule the F2 threshold table used. |
| **accepted (probability_only)** | The top-1 probability is at least the threshold, whatever the label is (including 29-class labels outside the 12). |
| **coverage** | Accepted clauses divided by all clauses. Always state the acceptance rule and the threshold, for example "coverage (label_and_probability, t=0.45)". |
| **share_other_or_fallback** | One minus the coverage under the same rule. |
| **accuracy on accepted** | Share of accepted clauses whose predicted label equals the gold label. Needs gold labels. Report as "unknown" on unlabelled real clauses. |
| **overall with fallback** | Share of all clauses scored correct when every non-accepted clause is replaced by the fallback label (default `other`). Needs gold labels. |
| **strict top-1 accuracy** | Share of all clauses whose top-1 label equals the gold label, with no fallback and no threshold. |

At threshold 0.45 on the 1,000-clause CUAD test split (served clause model):

| Rule | Coverage | Accuracy on accepted | Overall with `other` fallback |
|---|---:|---:|---:|
| `label_and_probability` | 0.623 | 0.9197 | 0.852 |
| `benchmark_labels_with_probability` | 0.838 | 0.9057 | 0.852 |
| `probability_only` | 0.911 | 0.8877 | 0.852 |

On the 3,156 real-study clauses (served model, no gold labels, coverage only):
`label_and_probability` 0.3904, `benchmark_labels_with_probability` 0.494,
`probability_only` 0.7098. (These are computed from the current real-study DB;
the task I reconcile file records the exact numbers.)

The 0.623 and 0.838 differ because `benchmark_labels_with_probability` accepts
clauses the model called `other` when the probability of `other` is at least
0.45. `probability_only` (0.911) also accepts labels outside the 12-label
benchmark. Overall fallback accuracy is the same for all three because a
non-accepted or wrong `other` becomes the `other` fallback either way. The
earlier notes called 0.838 "probability alone"; it is not: it also requires the
label to be one of the 12 benchmark labels. The task H and real-study coverage
figures use `label_and_probability`

## needs_review

`needs_review` is a property of an extracted clause set by the analysis
pipeline (`clauses.classify_clause_detailed`): true when the clause is too
short to label, the model label was not accepted and the rule + prototype
fallback decided it, the confidence is below 0.60, or the model called the
clause `other`. It is not a risk score and not a legal judgement.

The reason for a flagged clause is computed on read by `metrics.review_cause`:

| Cause | Rule (first match wins) |
|---|---|
| **parse_oddity** | Body under 40 characters, fewer than 25 alphanumeric characters, or more than 5% control / replacement characters. |
| **very_long_clause** | Body longer than 2,000 characters. |
| **label_other** | Served category is `other`. |
| **low_confidence** | Confidence is below 0.45. |
| **rule_model_disagreement** | The classification source is `hybrid` (the supervised model did not accept the label, so the rule + prototype fusion decided it). |

`metrics.needs_review_breakdown` counts flagged clauses by cause. A flagged
clause is assigned to one cause only (the first match); `long_clause_total`
also counts how many flagged clauses are longer than 2,000 characters when
another cause was reported first.

## Reviewer priority order

`metrics.priority_order` sorts clauses for a reviewer:

1. clauses with `needs_review = true` first, then the rest;
2. within flagged clauses, risk relevance:
   - priority 0: a finding on this clause maps to a policy P1-P8;
   - priority 1: the clause category is named by a policy P1-P8
     (`limitation_of_liability`, `indemnification`, `payment_terms`,
     `auto_renewal`, `termination`, `data_protection`,
     `intellectual_property`);
   - priority 2: other clauses;
3. then confidence descending, page, clause number.

"Clauses read before the first high-risk finding" counts flagged clauses in
that reading order up to and including the first flagged clause that has a
`high` or `critical` finding. It is a count, not an accuracy measure.

## Agreement

`metrics.agreement` returns raw agreement and Cohen's kappa between two label
lists. Agreement is not accuracy: two classifiers can agree and both be wrong.
Real-study agreement figures use this helper.

## Classifier names

| Name | What it is |
|---|---|
| **served** | `ml/models/cuad_clause_model.joblib`, 29 labels, threshold 0.45 (default; `CLAUSE_MODEL=served`). |
| **svm_calibrated** | Candidate `ml/models/cuad_clause_model_svm_calibrated.joblib`, 29 labels, threshold 0.45, only with `CLAUSE_MODEL=svm_calibrated`. |
| **hybrid** | Rule + prototype fusion (`classify_clause_hybrid`), 40 categories. |
| **prototype** | Prototype-only cosine classifier (`classify_clause_prototype`), 40 categories. |

## Risk flag (liability consistency check)

`evaluate_cuad_risk_consistency.py` reports two different "flagged" counts in
`results/task-i-reconcile/03_liability_flag.json`:

- **served flag**: `MLRiskEngine.predict_clause` returns a finding. This applies
  the binary risk probability threshold (0.55), the safe-class rule, the top
  category share rule (0.20) and the cap/mutual reading guards. Previous value:
  0 of 15 uncapped and 1 of 93 capped clauses.
- **latent category flag**: argmax of the category model over all classes
  (including `safe_clause`) is a risk class. No threshold and no reading guard.
  This is what an earlier document reported: 15 of 15 uncapped and 90 of 93
  capped clauses, with 53 of 93 capped clauses labelled `unlimited_liability`.

The served flag is the product path. The latent flag describes the model's
raw label, not a returned finding.
