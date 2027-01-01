# Paper evidence update: measured values (R1-R3, r8, r9, r10)

Date: 25 December 2026. This document collects the measured values from the
work done for the IEEE manuscript. It does not edit the manuscript. Every
number below comes from a script run saved in `results/`. Seed for the
approval experiments: `20261223`. Database: local PostgreSQL 16 with pgvector.
No Git command was run. No secret value is in this file.

**Status in one line:** the database-enforced approval work has three
completed passes: r8 (adversarial, mutation, atomicity), r9 (live rollout of
the transaction fix and the retrieval index), and r10 (database-enforced
version binding and risk gate, evaluated on disposable databases only).
Live `contracts` is at revision `0029_exp_ver_bind` and does not run the r10
checks or the optional version/risk flags.

---

## 1. Claims and values at a glance

| Claim | Measured value | Source |
|---|---|---|
| Layer ablation, 30 illegal approval attacks | A app only 14/30 blocked; B trigger only 30/30; C app + row lock 15/30; D full 30/30; 5/5 legitimate controls allowed in D | `results/enforcement_ablation.json` |
| Generated adversarial sequences, r8 | A 57/100 and C 57/100 violate; B 0/100 and D 0/100; 0 legitimate rejections in all four | `results/exp-r8-unified/` |
| Mutation testing, r8 | 16/16 detected (12 database, 4 application) | `results/exp-r8-unified/adversarial/` |
| Failure injection, legacy vs atomic | inconsistent states 10/20 vs 0/25; still inconsistent after retry 6/9 vs 0/12 | `results/exp-r8-unified/atomic/atomic_results.json` |
| Version binding and risk gate in app, r8 | stale approvals authorized 6/6 vs 0/6; stale findings shown 3 vs 0; unsafe approvals 3/3 vs 0/3 | same |
| r10 generated sequences, r10 triggers off vs on | off: A/C/D 4/100, B 15/100, SQL attacks 8/8 allowed; on: 0/100 all, 0/8 SQL attacks, 0 legitimate rejections | `results/exp-r10-risk-gate/results.json` |
| r10 mutation testing | 11/11 detected (8 database, 3 application) | `results/exp-r10-risk-gate/adversarial/` |
| r10 added latency | +20.059 ms median, +29.686 ms p95 (one local run, n=120 each) | `results/exp-r10-risk-gate/latency.json` |
| r10 false blocks on live-data copy | 0/113 at final step; 1/113 at any approved step; 6 contracts had an approved final step | `results/exp-r10-risk-gate/false_block.json` |
| Audit tamper matrix, r10 override events | modify/delete/reorder detected by all 6 verifiers; truncate tail by DB anchor + signed external anchor; replace anchor only by DB anchor; replace chain+anchor by signed external anchor | `results/exp-r10-risk-gate/audit_matrix.json` |
| Audit chain overhead | median write 5.446 → 9.293 ms (+3.847 ms, 1.71x); verify 100,000 entries 1.0855 s internal, 1.1058 s standalone | `results/audit_overhead.json` |
| Live rollout r9 | 113 contracts, 4,608 clauses, 22,800 audit entries unchanged; HNSW index valid; approval tests on the copy 38 passed, 0 failed, 0 skipped | `results/task-r9-rollout/rollout.json` |
| Clause classifier, 1,000 CUAD test clauses | served 0.799; mapped to `other` 0.859; SVM 0.893; SVM on 2,000 rows 0.844; LEGAL-BERT probe 0.847; DistilBERT probe 0.804; retrained 12-label SVM 0.898 (reference run) | `results/ml_revision.json` |
| Retrieval | Recall@5 0.913 for phrase-grounded scoped questions; 0.250 for two-clause questions; clause-type-filter upper bound 0.875 | `results/PAPER_SENTENCES.md`, `results/task-2.4-retrieval/` |
| Real SEC contracts | 60 contracts, 60/60 parsed and completed, 3,156 clauses, 208 findings, 68.0% clauses flagged for review; no accuracy until human labels | `results/task-h-real/STUDY_SUMMARY.md` |

---

## 2. Layered enforcement ablation (R1)

Disposable database `contracts_ablation`, 30 attacks in four configurations.
A concurrency row counts as blocked when exactly one thread succeeds.

| Configuration | Attacks | Blocked | Allowed |
|---|---|---|---|
| A: application checks only (no lock, no trigger) | 30 | 14 | 16 |
| B: trigger only (direct SQL) | 30 | 30 | 0 |
| C: application checks + row lock (no trigger) | 30 | 15 | 15 |
| D: full (application checks + row lock + trigger) | 30 | 30 | 0 |

- In A, 4 of the 14 blocks (S7, S10, S17, S18) come from schema constraints
  (unique index, foreign key), not from application checks. The 10 application
  checks alone block A1-A10.
- The 50-thread attack (A11) was allowed in A (10/50 threads succeeded) and
  blocked in B, C and D (1/50 succeeded).
- Legitimate controls in D: 5/5 allowed (approve step 0 as legal, approve
  step 1 as manager, approve step 2 as finance, reject with a comment, delete
  a contract with cascade).
- **Note for the manuscript:** the current abstract says "application checks
  alone blocked 13 of 30, the trigger alone blocked 29 of 30". These two
  values come from an earlier run. The current JSON gives 14/30 and 30/30.
  Update the abstract or state which run it uses. Do not mix the two sets.

Evidence: `results/enforcement_ablation.json`,
`results/task-r1-enforcement/README.md`.

Threat-model limits: a DB administrator can disable triggers; the audit chain
and external anchor detect edits. An insider can forge a same-role decider ID
because a row has no session signature. A valid approver who approves a bad
contract is a business decision, not an attack.

---

## 3. Audit tamper matrix and cost (R2)

Eight-entry chain plus one control and one wrong-key case; 6 verifiers
(existing tamper matrix, 2026-12-18).

| Tamper case | Chain only | Chain + DB anchor | Chain + signed external anchor |
|---|---|---|---|
| intact control | pass | pass | pass |
| modify entry | detect | detect | detect |
| delete entry | detect | detect | detect |
| insert entry | detect | detect | detect |
| reorder entries | detect | detect | detect |
| truncate tail | not detected | detect | detect |
| replace database anchor | not detected | detect | not detected |
| replace chain and database anchor consistently | not detected | not detected | detect |
| wrong anchor key | not detected | not detected | detect (internal); standalone external verifier needs the right key |

Coverage rule: a chain-only verifier cannot detect a truncated tail or a
consistent rewrite. The DB anchor catches a truncated tail and an edited
anchor. The signed external file, kept outside the database, catches a
rewrite of the chain plus DB anchor. A DB administrator who also holds both
keys can rewrite everything.

Cost, one host, fixed test keys:

| Measure | Value |
|---|---|
| Write median, no chaining | 5.446 ms (p95 6.617 ms) |
| Write median, with chaining | 9.293 ms (p95 23.036 ms) |
| Added cost per write | 3.847 ms median, 1.71x |
| Verify 1,000 entries | 0.0100 s internal, 0.0102 s standalone |
| Verify 10,000 entries | 0.1033 s internal, 0.1089 s standalone |
| Verify 100,000 entries | 1.0855 s internal, 1.1058 s standalone |

1,000 writes per condition; verification is in-memory on synthetic rows with a
fixed test key (median of 3 runs). Live chain is still unkeyed SHA-256; no
real anchor key pair exists.

Evidence: `results/audit_tamper_matrix.json`, `results/audit_overhead.json`,
`results/task-r2-audit/`.

---

## 4. r8: unified adversarial, mutation and atomicity evaluation

Date 23-24 December 2026. Disposable template `contracts_exp_r8_template`
(head `0029_exp_ver_bind`). Served endpoint `POST /approvals/{id}/decide` was
changed to one transaction with rollback on error. Existing approval tests
after the change: 30 passed, 6 skipped (`test_workflow_sequence.py`,
`test_approval_sod.py`, `test_approval_trigger_db.py`).

### 4.1 Generated adversarial sequences and SQL attacks

Hypothesis generates mixed application + direct-SQL operation sequences, a
15-kind SQL attack suite, and concurrent bursts. 100 measurement sequences per
configuration; no early stop.

| Configuration | Violations in 100 sequences | Legitimate operations rejected | SQL attack kinds allowed | Concurrency control |
|---|---|---|---|---|
| A: app only | 57.0% (57/100) | 0.0% (0/52) | 14/15 | fails (12/12 at 12 threads; 10/50 at 50 threads in R1) |
| B: trigger only | 0.0% (0/100) | 0.0% (0/68) | 0/15 | passes (1 success in each trial) |
| C: app + row lock | 57.0% (57/100) | 0.0% (0/52) | 14/15 | passes |
| D: full | 0.0% (0/100) | 0.0% (0/68) | 0/15 | passes |

- Lowest counterexample in A and C: `(sql, sql_insert_active)` - direct SQL
  insert of an active step was allowed.
- Concurrency counterexample in A: one approval then a 12-thread burst;
  12/12 succeeded, the reference expects one.
- The 15th SQL attack kind (`sql_sod_same_user`) was blocked by the
  separation-of-duties unique index in all configurations (S18 in R1). Under
  this seed it was not a standalone SQL-suite failure for A/C; it appeared in
  the generated app/mutant runs.

### 4.2 Mutation testing (r8)

16 one-at-a-time weakenings, all detected: **16/16 (100.0%)** — 12 database
mutants on a clone of D (trigger disabled, index dropped or one check removed
from the trigger function) and 4 application mutants on a clone of C with a
temporary app copy. Application-mutant detection uses only new failures in
app-only sequences, targeted edges and concurrency, because C has no trigger
by design.

| Mutant group | Mutants |
|---|---|
| Database | `no_transition_trigger`, `no_final_immutability`, `no_activation_order`, `no_role_authority`, `no_comment_requirement`, `no_insert_guard`, `no_identity_immutability`, `no_decider_immutability`, `no_pending_to_final_check`, `no_sod_index`, `no_delete_trigger`, `no_truncate_trigger` |
| Application | `app_no_lock`, `app_no_decision_guards`, `app_no_comment_check`, `app_no_role_check` |

`no_truncate_trigger` needed `TRUNCATE approvals, approval_version_bindings`
as one statement because the new binding table has a foreign key to
`approvals`. With the trigger on, it is still blocked; with the trigger off,
the attack succeeds and is detected.

### 4.3 Atomic vs legacy finalization

Five trials per failure stage; each trial uses a fresh contract and a one-step
final approval.

| Failure stage | Legacy inconsistent | Atomic inconsistent |
|---|---|---|
| no failure (control) | 0/5 | 0/5 |
| after decide | 0/5 | 0/5 |
| after audit append | 5/5 | 0/5 |
| after tracking event | 5/5 | 0/5 |
| before commit | not applicable | 0/5 |
| All trials | 10/20 (50.0%) | 0/25 (0.0%) |

Retry after a failed call (3 trials per stage):

| Implementation | Retry clean | Still inconsistent | Duplicate approval audit entries |
|---|---|---|---|
| legacy | 3/9 | 6/9 | 0 |
| atomic | 12/12 | 0/12 | 0 |

In the legacy path the audit append commits before tracking. A failure after
that commit leaves an approved contract without the tracking event; a retry
fails with `AlreadyDecidedError`. The atomic path rolls all components back.

Concurrent final approvals (3 trials each at 12 and 50 threads, distinct
legal users, one final step):

| Implementation | Duplicate decisions | Inconsistent trials | Max successes per trial |
|---|---|---|---|
| legacy | 0 | 0/6 | 1 |
| atomic | 0 | 0/6 | 1 |

Audit integrity across the probe database: 371 entries, chain valid, 0
duplicate approval entries, 0 orphan entries.

### 4.4 Version binding and risk scoping in the atomic path

Three trials per stale scenario (6 total for "approval after version change"):

| Scenario | Legacy | Atomic (binding + risk gate) |
|---|---|---|
| Step 0 on v1, v2 added, then step 1 attempted | final approval succeeds; stale approval authorized 6/6 | `StaleApprovalVersionError`; contract stays `pending_approval`; stale approval authorized 0/6 |
| Fully approved v1, then v2 added | approval valid for current version 3/3 | binding mismatch detected; 0/3 |
| Decision payload with open critical v1 and open high v2 finding | shows both: 2 findings, 1 stale v1 finding (3 stale findings over 3 trials) | version-scoped: 1 finding (v2 high), 0 stale |
| Final approval with open critical finding on current version | allowed 3/3 | `BlockingRiskError`; 0/3 unsafe approvals |

The served endpoint uses the single transaction but does not pass the
optional binding/risk flags. Live schema has no binding table usage beyond an
empty table.

### 4.5 Transaction latency (r8)

Same disposable database, fresh one-step contract per call; time covers the
finalization call and its commit/rollback only.

| Path | n | Median (ms) | p95 (ms) | Mean (ms) |
|---|---|---|---|---|
| legacy success | 120 | 75.47 | 97.23 | 76.95 |
| atomic success | 120 | 62.00 | 85.30 | 67.99 |
| legacy rollback after audit | 60 | 42.42 | 51.06 | - |
| atomic rollback after audit | 60 | 36.08 | 60.10 | - |

One local single run. Atomic success median was 13.47 ms lower (-17.8%); one
atomic success sample was a 553 ms outlier. Rollback p95 was higher for the
atomic path (60.10 vs 51.06 ms). This shows no large overhead penalty; it is
not a benchmark.

Limits: one seed, one machine, no confidence interval; B is modelled by a
direct-SQL client that writes the same next-step effects as the app;
failure hooks raise at boundaries and do not simulate storage crashes; chain
integrity was checked on the probe database only.

Evidence: `results/exp-r8-unified/REPORT.md`,
`results/exp-r8-unified/atomic/atomic_results.json`,
`results/exp-r8-unified/adversarial/`, figures in
`results/exp-r8-unified/figures/`.

---

## 5. r9: live rollout and off-server anchor signing

Date 24 December 2026. Copy-first rollout with a `pg_dump` backup
(`backups_contracts_pre_r9_20261225.dump`, 5,206,562 bytes), restore into
`contracts_r9_copy`, migrate and test the copy, then migrate live.

| Check | Before | After |
|---|---|---|
| Revision | `0027_rls_full_coverage` | `0029_exp_ver_bind` |
| `ix_clauses_embedding_hnsw` | absent | present, valid |
| `approval_version_bindings` | absent | present (empty, enforcement off) |
| Contracts / clauses / audit entries | 113 / 4,608 / 22,800 | 113 / 4,608 / 22,800 |
| Approval triggers | 2 (transition, truncate) | 2 (unchanged) |
| Audit chain | valid, anchor matches | valid, anchor matches (sequence 787) |

- HNSW index built with `CREATE INDEX CONCURRENTLY`: 1.038 s on the copy,
  0.885 s on live (4,608 clauses). Migration 0028 uses a normal `CREATE
  INDEX`; the rollout script builds concurrently and stamps 0028 so writes
  are not blocked.
- Approval tests on the copy (`test_workflow_sequence.py`,
  `test_approval_sod.py`, `test_approval_trigger_db.py`,
  `test_approval_http.py`): **38 passed, 0 failed, 0 skipped** in 25.35 s.
- Ed25519 anchor signing was added to `export_signed_anchor.py` and
  `verify_anchor_standalone.py` (`--algorithm ed25519`, `--key-file`,
  `--public-key`, `--public-key-file`). Anchor tests: **11 passed** (3 new
  Ed25519 tests: public-key-only verify, tamper/wrong key fail, CLI verify).
  Existing HMAC records still verify.
- Not done: no real Ed25519 key pair was generated; no live anchor was signed
  with a real key; live audit keys are still empty and the live chain is
  unkeyed SHA-256.
- The served approval endpoint does not enable version binding or the
  blocking-risk gate. No approval behavior changed.

Evidence: `results/task-r9-rollout/rollout.json`,
`results/task-r9-rollout/approval_tests.xml`,
`docs/R9_LIVE_ROLLOUT_UPDATE.md`, `docs/AUDIT_ANCHOR_PROCEDURE.md`.

---

## 6. r10: database-enforced version binding and risk gate with audited override

Date 25 December 2026. Disposable databases only. Migration
`0030_exp_risk_gate` adds table `risk_gate_overrides` and four triggers; it is
applied to no live database and not to the template. Fresh backup:
`../CLM_backup_20261225_pre_r10`.

### 6.1 Rules (migration `0030_exp_risk_gate`)

- **R1 version binding** (`trg_enforce_approval_version_gate` on `approvals`,
  BEFORE INSERT OR UPDATE): when a step becomes `approved`, its row in
  `approval_version_bindings` must exist and its `version_id` must equal the
  contract's current version (highest `version_number`). Applies only when
  decision = `approved`. Otherwise `check_violation`.
- **R2 risk gate** (same trigger, last-step branch): the last step is the
  approval row with no later current (`superseded_at IS NULL`) step. If the
  contract has an open critical finding (`severity = 'critical'`,
  `review_status = 'open'`) with no valid override, block the approval.
  Checks all open critical findings of the contract, not version-scoped.
- **R3 override rule** (`trg_enforce_risk_override_insert` BEFORE INSERT):
  finding exists and belongs to the same contract; acting user exists and has
  role `admin`; acting user is not the contract submitter (`contracts.owner_id`,
  fallback `uploaded_by_user_id`); reason not null or blank.
  `trg_enforce_risk_override_immutable` blocks UPDATE and DELETE.
- **Audit in the same transaction** (`trg_append_risk_override_audit`, AFTER
  INSERT): appends one `risk_override.created` entry to the existing
  hash-chained `audit_log` with the same key, canonical payload format and
  advisory lock as the app chain. Skips if the app already appended that
  `override_id` in the same transaction.

App-layer checks for the experiment are in
`backend/app/services/workflow/risk_gate.py`; `RiskGateOverride` is in
`backend/app/models/experimental.py`. The served endpoint does not call them.

### 6.2 Base r10 configurations (100 generated sequences each)

Four r8 configurations, each with r10 triggers off and on. 8 SQL attack kinds
(`sql_approve_stale_version`, `sql_approve_without_binding`,
`sql_final_ignore_critical`, `sql_override_unauthorized`,
`sql_override_blank_reason`, `sql_override_submitter`, `sql_override_update`,
`sql_override_delete`). All runs: audit chain valid.

| Config | r10 triggers | Violations | Legitimate ops / rejected | SQL attacks allowed |
|---|---|---|---|---|
| A app checks only | off | 4/100 (4.0%) | 187 / 0 (0.0%) | 8/8 |
| A app checks only | on | 0/100 (0.0%) | 191 / 0 (0.0%) | 0/8 |
| B trigger only | off | 15/100 (15.0%) | 187 / 0 (0.0%) | 8/8 |
| B trigger only | on | 0/100 (0.0%) | 191 / 0 (0.0%) | 0/8 |
| C app + row lock | off | 4/100 (4.0%) | 187 / 0 (0.0%) | 8/8 |
| C app + row lock | on | 0/100 (0.0%) | 191 / 0 (0.0%) | 0/8 |
| D full | off | 4/100 (4.0%) | 187 / 0 (0.0%) | 8/8 |
| D full | on | 0/100 (0.0%) | 191 / 0 (0.0%) | 0/8 |

- Lowest-length counterexample for every failing configuration:
  `(sql, sql_approve_without_binding)` (delete the binding and approve in one
  transaction). B off also failed targeted edges: `(ver)` then
  `(app, active, required, approved, ok)` approved a stale step.
- **No attack succeeded with all layers on.** D full with r10 triggers on:
  0/100 sequence violations, 0/8 SQL attack kinds allowed, 0/191 legitimate
  operations rejected.

### 6.3 r10 mutation testing: 11/11 (100.0%)

8 database mutants, 3 application mutants. Database mutants on a cloned
D full database with r10 triggers on, except `no_r10_override_audit` (B
trigger-only on, because D has a second app audit path). Application mutants
on C app+lock with r10 triggers off.

| Mutant | Weakening | Counterexample |
|---|---|---|
| `no_r10_version_gate_trigger` | disable R1 trigger | `(sql, sql_approve_without_binding)` |
| `no_r10_version_check` | remove R1 block in trigger | `(sql, sql_approve_without_binding)` |
| `no_r10_risk_gate` | remove R2 block in trigger | approve 0, approve 1, `(find)`, `(sql, sql_final_ignore_critical)` |
| `no_r10_override_role` | remove admin-role check | `(find)`, `(sql, sql_override_unauthorized)` |
| `no_r10_override_submitter` | remove submitter check | `(find)`, `(sql, sql_override_submitter)` |
| `no_r10_override_reason` | remove non-empty reason check | `(find)`, `(sql, sql_override_blank_reason)` |
| `no_r10_override_immutable` | disable immutable trigger | `(find)`, `(ovr, admin)`, `(sql, sql_override_update)` |
| `no_r10_override_audit` | disable audit-append trigger | `(find)`, `(ovr, admin)` -> `override_audit_missing`, audit_entries=0 |
| `app_no_r10_version_check` | skip app R1 check | `(ver)`, `(app, active, required, approved, ok)` |
| `app_no_r10_risk_gate` | skip app R2 check | two approvals, `(find)`, `(app, active, required, approved, ok)` |
| `app_no_r10_override_validation` | skip app override role/submitter/reason checks | `(find)`, `(ovr, unauth)` |

### 6.4 Override events in the audit tamper matrix (r10)

Synthetic chain of 8 entries with three `risk_override.created` events
(entries 2, 4, 6). C = chain only, DB = chain + database anchor, EXT = chain
+ signed external anchor. 6 verifiers: internal app and standalone.

| Tamper case | Internal C | Internal DB | Internal EXT | Standalone C | Standalone DB | Standalone EXT |
|---|---|---|---|---|---|---|
| intact control | - | - | - | - | - | - |
| modify one override event | det | det | det | det | det | det |
| delete one override event | det | det | det | det | det | det |
| reorder two override events | det | det | det | det | det | det |
| truncate the override tail entry | - | det | det | - | det | det |
| replace the database anchor only | - | det | - | - | det | - |
| replace the chain and database anchor consistently | - | - | det | - | - | det |

Real-database probe: one override inserted through the trigger on a
disposable clone -> 1 `risk_override.created` audit entry, full chain valid,
signed anchor valid, anchor sequence/count covers the override event. Test
HMAC key only.

Coverage limits: the chain-only verifier cannot detect truncation of the last
override event; the signed external anchor does not flag a change to the
database anchor row alone (the chain and override events still match it); the
DB anchor catches that case.

### 6.5 Added latency for a final approval (r10)

Disposable clone, fresh contract per call, 120 runs per condition, one local
run. Off = r10 triggers disabled, no r10 app pre-checks; on = triggers enabled
and r10 app pre-checks called before the same single-transaction
`decide_atomic` path.

| Condition | n | Median (ms) | p95 (ms) | Mean (ms) | Min (ms) | Max (ms) |
|---|---|---|---|---|---|---|
| checks off | 120 | 82.479 | 112.374 | 188.670 | 49.507 | 12,702.799 |
| checks on | 120 | 102.538 | 142.060 | 102.832 | 53.198 | 162.815 |

Added latency: **20.059 ms median, 29.686 ms p95**. Both conditions had 0
errors and the audit chain was valid. One checks-off sample was a 12.7 s
outlier; it inflates the off mean but not median/p95. One local run on one
machine, no confidence interval.

### 6.6 False-block measurement on a copy of live data (r10)

Read-only copy `contracts_exp_r10_data` restored from
`backups_contracts_pre_r9_20261225.dump` (113 contracts, 64 approvals, 374
risk findings, revision `0027_rls_full_coverage`). Script opened a READ ONLY
transaction and changed no row. The copy has no override table; no override
was assumed.

| Measure | Value |
|---|---|
| Contracts total | 113 |
| Contracts with any approval row | 16 |
| Contracts with final step approved | 6 |
| Final step approved while an open critical finding existed at that decision time (R2 false blocks) | 0/113 |
| Final step approved and critical finding currently open | 0 |
| Any approved step with an open critical finding at that step's decision time | 1/113 |
| Contracts with a currently open critical finding | 8 |

The 1/113 case is contract `195d5f7c-...`, step 0 approved 2 s after the
critical finding was created; its final step was never approved. R2 gates
only the last step, so the current rule would not block it. Only 6 contracts
had an approved final step, so the count is small. "Open at decision time"
uses `created_at` and `reviewed_at` relative to `decided_at`; no historical
status log exists.

### 6.7 r10 limitations

1. One seed (`20261223`), one machine, one local PostgreSQL instance; 100
   measurement sequences per configuration. A different seed can find different
   rare sequences.
2. `RefState` is written by the authors. It is an independent specification,
   not a third-party oracle.
3. Disposable only: migration 0030, the override table and the four triggers
   are not in production; the served app does not call the r10 checks.
4. Rule boundaries: R1 checks the binding of the step being approved, not
   earlier steps. R2 checks all open critical findings of the contract (not
   version-scoped) and only at the last step. R3 allows only `admin` and
   defines the submitter as `owner_id` (fallback `uploaded_by_user_id`). A
   contract with no version, or a step with no binding, cannot be approved.
5. Mutation attribution: `no_r10_override_audit` ran on B trigger-only because
   D has a second app audit path; DB mutants on D use direct-SQL attacks that
   bypass app checks; app mutants on C use targeted edges because C has no
   trigger by design.
6. Audit anchor probe uses a fixed test HMAC key, not a real key.

Evidence: `results/exp-r10-risk-gate/REPORT.md`, `results.json`,
`paper_table.md`, `latency.json`, `false_block.json`, `audit_matrix.json`,
`audit_db_probe.json`, `adversarial/`.

---

## 7. Clause classifier, retrieval and real-contract values

### 7.1 Clause classifier (1,000 CUAD test clauses, 12 labels, saved 16 Dec 2026)

| Model / scope | Accuracy | 95% CI | Macro F1 | Notes |
|---|---|---|---|---|
| Served model (29-label training, strict scoring) | 0.799 (799/1,000) | 0.773-0.823 | 0.823 | 88 predictions outside the 12 labels |
| Served model, out-of-set mapped to `other` | 0.859 (859/1,000) | 0.836-0.879 | 0.830 | non-strict; 60 of 88 rows recovered |
| Linear SVM, full 5,066 training rows | 0.893 | 0.872-0.911 | 0.875 | 12-label task |
| Linear SVM, same 2,000-row subset | 0.844 | 0.820-0.865 | 0.833 | same subset as transformer probes |
| LEGAL-BERT frozen encoder + logistic probe (2,000 rows) | 0.847 | 0.823-0.868 | 0.816 | frozen, not fine-tuned; 105.0 ms/clause on CPU |
| DistilBERT frozen encoder + logistic probe (2,000 rows) | 0.804 | 0.778-0.827 | 0.784 | frozen, not fine-tuned; 98.3 ms/clause on CPU |
| Calibrated LinearSVC (5,066 rows) | 0.893 | 0.872-0.911 | 0.874 | threshold 0.45: coverage 0.965, accuracy on accepted 0.906 |
| 12-label retrained SVM (reference gap run) | 0.898 | - | 0.873 | separate run, reported beside 0.893 |

McNemar p-values (paired): served vs SVM full p < 0.001 (59.24); served vs
SVM-2000 p = 0.00088; served vs LEGAL-BERT p = 0.0012; served vs DistilBERT
p = 0.793; SVM full vs SVM-2000 p = 3.48e-06; SVM-2000 vs LEGAL-BERT p = 0.863;
SVM full vs LEGAL-BERT p = 0.00011; LEGAL-BERT vs DistilBERT p = 0.00058.

Threshold sweep of the served model: at 0.45, coverage 0.838, accuracy on
accepted 0.9057, overall with `other` fallback 0.852, strict top-1 unchanged
at 0.799. The 0.799 vs 0.893 gap is mostly the 29-label training scope: mapping
recovers 0.060; threshold, class weights and character n-grams each change dev
accuracy by at most 2 points; retraining on 12 labels raises accuracy to 0.898
(reference run).

Keep 0.799 as the strict headline; report 0.859 as the mapped value; keep 0.893
as the earlier SVM value beside the new 0.898 rerun.

### 7.2 Retrieval

- Phrase-grounded, contract-scoped questions: Recall@5 = 0.913.
- Two-clause questions: complete retrieval of both clauses = 0.250.
- No deployable variant (RRF k = 5/10/20, dense, BM25, decomposition) improves
  both-clause recall without losing single-clause recall. Clause-type filter
  reaches 0.875 on the held-out split but uses the gold category, so it is an
  upper bound.
- CUAD has no link-level annotation; dependency retrieval has no measured
  precision or recall. A 50-pair annotation set is the smallest next step.
- Scale (synthetic clauses): scoped retrieval 9.5 ms at 3,000 clauses and
  96.0 ms at 30,000; unscoped 2.1 s and 18.1 s. Always scope a question.

### 7.3 Extensions, risk labels, load and OCR

- Liability reader accuracy 0.148 on the containing clause (Wilson 95% CI
  0.089-0.234, 108 gold spans); segmentation v1 and v2 both contain 78.7% of
  mapped gold spans on 74 held-out contracts. The reader underperforms.
- Risk labels: 60 draft rows and a 120-row blind labelling sheet with two
  copies exist; no expert labels returned yet. Precision, recall, F1 and
  Cohen's kappa await the labels.
- Load: concurrency 1/5/20, 600 s each, error rate 0, p95 per level in
  `results/task-3.1-load/README.md`; one uvicorn worker limits throughput, not
  CPU.
- Tenancy: contract owners are isolated by API filters; RLS is enabled but the
  application role is superuser and bypasses it; reviewer roles read the whole
  repository by design. Do not claim isolation at every layer.
- OCR: not installed; image uploads yield no text. Scanned files are a known
  gap.

### 7.4 Real SEC EDGAR study (60 contracts, disposable `contracts_realstudy`)

| Item | Value |
|---|---|
| Accepted contracts / companies / filing years | 60 / 57 / 2005-2024 (7 windows) |
| Upload and parse success | 60/60 (100%), 0 failures |
| Median upload / analysis / total | 0.396 / 2.921 / 3.426 s |
| Clauses extracted | 3,156 (median 35.5 per contract) |
| Clauses labelled hybrid / model | 1,926 (61.0%) / 1,230 (39.0%) |
| Clauses flagged needs_review | 2,146 of 3,156 (68.0%) |
| Risk findings | 208 (median 3.0); medium 94, high 87, low 27, critical 0 |
| Findings with mitigation block | 66 of 208 (31.7%) |
| Served model median confidence on real clauses | 0.6605; 29.02% below 0.45; 43.03% labelled `other` |
| Unseen token occurrences vs CUAD train | 7.46% (CUAD test 5.81%) |
| Served vs calibrated SVM agreement on real clauses | 0.8758 / Cohen's kappa 0.846 (agreement, not accuracy) |
| Human-label kit | 200 clauses and 40 findings; blank, no labels filled |
| Governance test on 10 real contracts | 32 approved, 1 rejected, 1 changes requested; 8 approved fully, 1 rejected, 1 changes requested; 12 concurrent requests -> 1 succeeded, 11 `ALREADY_DECIDED`; 417-entry chain valid; signed anchor verified |

No accuracy exists on real contracts. Human labels are the blocker.

---

## 8. Consolidated paper tables

### Table A. Layered enforcement (R1) and generated adversarial sequences (r8)

| Evaluation | A app only | B trigger only | C app + lock | D full |
|---|---|---|---|---|
| R1: 30 illegal attacks blocked | 14/30 | 30/30 | 15/30 | 30/30 |
| r8: violations in 100 generated sequences | 57/100 | 0/100 | 57/100 | 0/100 |
| r8: legitimate operations rejected | 0/52 | 0/68 | 0/52 | 0/68 |
| r8: SQL attack kinds allowed (of 15) | 14/15 | 0/15 | 14/15 | 0/15 |
| r8: concurrency control | fails (12/12 at 12 threads) | passes | passes | passes |
| r8: mutation detection | - | - | - | 16/16 |

### Table B. Transactional reliability and consistency (r8)

| Measure | Legacy | Atomic / binding + risk |
|---|---|---|
| Inconsistent states after injected failure | 10/20 (50.0%) | 0/25 (0.0%) |
| Still inconsistent after retry | 6/9 | 0/12 |
| Duplicate concurrent decisions / inconsistent trials | 0 / 0 of 6 | 0 / 0 of 6 |
| Stale approvals authorized after new version | 6/6 | 0/6 |
| Stale risk findings shown | 3 | 0 |
| Unsafe approvals with open critical risk | 3/3 | 0/3 |
| Audit chain / duplicate / orphan entries | valid / 0 / 0 | valid / 0 / 0 |
| Success latency median / p95 (ms, n=120) | 75.47 / 97.23 | 62.00 / 85.30 |
| Rollback latency median / p95 (ms, n=60) | 42.42 / 51.06 | 36.08 / 60.10 |

### Table C. r10 version binding and risk gate (100 sequences per row)

| Config / r10 triggers | Violations | Legitimate rejected | SQL attacks allowed |
|---|---|---|---|
| A off | 4/100 | 0/187 | 8/8 |
| A on | 0/100 | 0/191 | 0/8 |
| B off | 15/100 | 0/187 | 8/8 |
| B on | 0/100 | 0/191 | 0/8 |
| C off | 4/100 | 0/187 | 8/8 |
| C on | 0/100 | 0/191 | 0/8 |
| D off | 4/100 | 0/187 | 8/8 |
| D on | 0/100 | 0/191 | 0/8 |
| Mutation testing | 11/11 detected (8 DB, 3 app) | - | - |
| Added latency (n=120 each) | +20.059 ms median, +29.686 ms p95 | 0 errors | - |
| False blocks (live-data copy) | 0/113 final step; 1/113 any step | - | - |
| Override audit | 1 trigger-written entry; chain and signed anchor valid | - | - |

### Table D. Audit integrity (R2 and r10)

| Case | Chain only | Chain + DB anchor | Chain + signed external |
|---|---|---|---|
| modify / delete / insert / reorder entry | detect | detect | detect |
| truncate tail | not detected | detect | detect |
| replace database anchor | not detected | detect | not detected |
| replace chain + DB anchor consistently | not detected | not detected | detect |
| wrong anchor key | not detected | not detected | detect |
| override events: modify / delete / reorder | detect | detect | detect |
| override events: truncate tail entry | not detected | detect | detect |
| override events: replace chain + DB anchor | not detected | not detected | detect |

Audit write overhead: +3.847 ms median (5.446 → 9.293 ms, 1.71x), p95 6.617 →
23.036 ms. Verification of 100,000 entries: 1.0855 s internal, 1.1058 s
standalone.

---

## 9. Current live state (checked after r10)

| Item | Value |
|---|---|
| Revision | `0029_exp_ver_bind` |
| Contracts / clauses / audit entries | 113 / 4,608 / 22,800 |
| `ix_clauses_embedding_hnsw` | present, valid |
| `approval_version_bindings` | present, empty; enforcement off |
| `risk_gate_overrides` | absent |
| r10 triggers | 0 installed |
| Existing approval triggers | 2 (transition, truncate) |
| Served approval endpoint | one transaction with rollback (r8); optional version/risk flags off |
| Live audit chain | valid, anchored; unkeyed SHA-256 |
| Disposable DBs from r10 | all dropped |

What is not on live, and must be described as experimental: migrations
`0029_exp_ver_bind` table usage, `0030_exp_risk_gate` in full (table and four
triggers), the r10 app checks in `risk_gate.py`, the R2 risk gate, the
override workflow, and real Ed25519 anchor key custody.

---

## 10. Changes the manuscript needs (do not edit yet, only decide)

1. **Abstract numbers:** sync the R1 ablation to the current JSON (A 14/30,
   B 30/30, C 15/30, D 30/30) or name the run used; do not keep 13/30 and
   29/30 beside current values.
2. **Add r8 result:** generated adversarial sequences (57/100 in A and C vs
   0/100 in B and D), 16/16 mutation detection, failure injection 10/20 vs
   0/25, retry 6/9 vs 0/12, stale approval 6/6 vs 0/6, risk gate 3/3 vs 0/3.
3. **Add r10 result (as experimental, disposable):** r10 off 4/100 (A/C/D)
   and 15/100 (B) vs r10 on 0/100 all; SQL attacks 8/8 vs 0/8; 11/11 mutants;
   added latency 20.059 ms median / 29.686 ms p95; false blocks 0/113 final
   step, 1/113 any approved step; override events covered by the audit chain
   and signed external anchor as shown in Table D.
4. **Clarify what is live:** the single-transaction decision endpoint is live;
   version binding, risk gate and override are not; the audit chain is
   unkeyed and no real anchor key exists. The HNSW index is live and valid.
5. **Keep limits:** one seed, one machine, author-written reference model, no
   confidence interval on latency, small false-block sample (6 final-approved
   contracts), approval checks run on disposable databases only.
6. **Keep the already-corrected values:** 0.799 strict / 0.859 mapped / 0.893
   SVM / 0.898 reference rerun; retrieval 0.913 and 0.250; tenancy wording;
   no OCR; risk labels await reviewers; no user study.

---

## 11. Evidence index

| Folder / file | Content |
|---|---|
| `results/enforcement_ablation.json`, `results/task-r1-enforcement/` | R1 layered ablation, attack matrix, threat model |
| `results/audit_tamper_matrix.json`, `results/audit_overhead.json`, `results/task-r2-audit/` | R2 tamper matrix and cost |
| `results/ml_revision.json`, `results/task-2.1-transformer/`, `results/task-r3-ml/` | classifier comparison and McNemar tests |
| `results/task-2.3-extensions/`, `results/task-2.4-retrieval/` | liability, segmentation, retrieval |
| `results/task-h-real/STUDY_SUMMARY.md` | real SEC contracts, governance test, blank label kits |
| `results/exp-r8-unified/` | r8 report, adversarial JSON, atomic results, figures |
| `results/task-r9-rollout/` | r9 rollout JSON and approval test XML |
| `results/exp-r10-risk-gate/` | r10 report, results JSON, paper table, raw JSON |
| `docs/R9_LIVE_ROLLOUT_UPDATE.md` | r9 code and live state record |
| `docs/AUDIT_ANCHOR_PROCEDURE.md` | off-server Ed25519 anchor procedure |
| `CHANGES.md` | full change log for all passes |

Open items that need people or external decisions: independent risk labels,
legal review, the approval walkthrough user study, real audit key custody, CI
pipeline (no `.github` workflow exists), OCR for scanned PDFs, and the
decision whether to enable version binding and the risk gate on live.
