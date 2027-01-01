# FINAL_REPORT.md - revision pass, 2026-12-16

Project: `Contract_Management_System_2z-main` (no git repository).
Backup: `../Contract_Management_System_2z-main_backup_2026-12-16` (160 MB).
Nothing was committed or pushed. No paid API or LLM call was used.

## Status by task

| Task | Status | Main evidence |
|---|---|---|
| 1. Enforcement ablation + close gaps | **Done** | `results/enforcement_ablation.json`, `results/task-r1-enforcement/README.md` + PNG; migration 0019; tests |
| 2. Audit tamper matrix + overhead | **Done** | `results/audit_tamper_matrix.json`, `results/audit_overhead.json`, `results/task-r2-audit/` |
| 3. ML credibility | **Done** | `results/ml_revision.json`, `results/task-r3-ml/README.md`; transformer re-run reproduced |
| 4. Independent risk labels | **Prepared, not labelled** | `results/task-r4-risk/` (120-row sheet, 2 copies, scoring script) |
| 5. Risk-at-decision study | **Kit prepared, not run** | `results/task-r5-study/` (6 scenarios, 2 screens, record CSV, analysis script) |
| 6. Demote/remove weak material | **Blocked: no LaTeX/PDF in project** | cut list and sentences in `results/task-r6-paper/REVISION_EDIT_PACK.md` |
| 7. Numbers audit + reproducibility | **Partial** (no paper text to match) | `PAPER_NUMBERS_AUDIT.md`, `reproduce/`, `results/REVISION_ABSTRACT.md` |
| 8. Rewrite for clarity | **Blocked: no LaTeX/PDF in project** | ready text in `results/task-r6-paper/REVISION_EDIT_PACK.md` |

## Task 1 - enforcement ablation (done)

- New script `backend/scripts/enforcement_ablation.py` runs **30 attacks** on a
  disposable PostgreSQL database (`contracts_ablation`, migrated to 0019) in
  four configurations, on the same attack list:

| Configuration | Blocked | Allowed |
|---|---|---|
| A application checks only (no lock, no trigger) | 13/30 | 17/30 |
| B trigger only (direct SQL) | 29/30 | 1/30 (reject without mandatory comment) |
| C application checks + row lock (no trigger) | 15/30 | 15/30 |
| D full (application checks + row lock + trigger) | 30/30 | 0/30 |

- Concurrency measured directly: 12 simultaneous approvals gave **3 successes**
  with no row lock and **1** with the lock; 50 simultaneous gave **29** with no
  lock and **1** with the lock.
- Five legitimate controls in the full configuration all succeeded (approve
  active step, activate next, approve final, reject with comment, delete whole
  contract via cascade).
- Migration `0019_approval_truncate_delete` closes the remaining gaps:
  no approval DELETE while the contract exists, BEFORE TRUNCATE trigger on
  `approvals`, and immutable `decided_by`/`decided_at` on final rows. The
  probe `verify_approval_enforcement.py` was re-run on the live database:
  **21/21** expected outcomes.
- Threat model (in `results/task-r1-enforcement/README.md`): application bug,
  malicious insider with app access, insider with SQL access, database
  administrator. A DB administrator who disables triggers is not stopped inside
  the database; the audit chain and external anchor cover that attacker.
- Test counts: before `299 passed, 16 skipped`; after `302 passed, 16 skipped`
  (three new static migration tests). With `DATABASE_URL` exported, the
  approval trigger/SOD/HTTP tests: `22 passed`.

Paper change: see edit pack sections 1, 2 (contribution 1, RQ1), 3.1.

## Task 2 - audit matrix and overhead (done)

- `audit_tamper_matrix.py`: 7 tamper cases + intact control + wrong-key check,
  across chain-only, DB-anchor and external-anchor verifiers, internal and
  standalone:

| Case | Int. chain | Int. DB anchor | Int. ext. anchor | SA chain | SA DB anchor | SA ext. anchor |
|---|---|---|---|---|---|---|
| intact_control | - | - | - | - | - | - |
| modify_entry | det | det | det | det | det | det |
| delete_entry | det | det | det | det | det | det |
| insert_entry | det | det | det | det | det | det |
| reorder_entries | det | det | det | det | det | det |
| truncate_tail | - | det | det | - | det | det |
| replace_anchor | - | det | - | - | det | - |
| replace_chain_and_anchor | - | - | det | - | - | det |
| wrong_anchor_key | - | - | det | - | - | - |

- `audit_overhead.py`: 1,000 writes on disposable DB: plain insert median
  **5.446 ms**, chained append median **9.293 ms** (+3.847 ms, 1.71x).
  Verification median of 3 runs: internal **0.010 / 0.103 / 1.086 s** for
  1k / 10k / 100k entries; standalone **0.010 / 0.109 / 1.106 s**.
- Statement kept: a DB administrator holding both keys can rewrite history;
  the off-site signed anchor file is the limit.

Paper change: edit pack sections 1, 2 (contribution 2, RQ2), 3.2.

## Task 3 - ML (done)

- Transformer re-run (`run_transformer_baseline.py --models legal-bert
  distilbert --train-limit 2000 --max-length 192`) finished **exit 0** on CPU
  and reproduced the saved run exactly: LEGAL-BERT **0.847** (CI 0.8234-0.868,
  macro-F1 0.816), DistilBERT **0.804** (CI 0.7783-0.8274, macro-F1 0.7837).
  CPU latency in the re-run was lower (105.0 / 98.3 ms median) than on 12 Dec
  (337.6 / 179.2 ms); accuracy is identical. Old run preserved in
  `results/task-r3-ml/transformer-run-2026-12-12/`.
- `ml_revision_evidence.py` re-reads every saved row prediction, asserts
  alignment with the 1,000 test gold labels, and recomputes:
  served 0.799 (CI 0.773-0.823, macro-F1 0.823), aligned 0.859, existing SVM
  (full 5,066) 0.893 (0.872-0.911, 0.875), SVM on 2,000 rows 0.844,
  LEGAL-BERT 0.847, DistilBERT 0.804. Paired McNemar: served vs SVM full
  p < 0.0001; served vs LEGAL-BERT p = 0.00118; served vs DistilBERT p = 0.793;
  LEGAL-BERT vs SVM-2,000 p = 0.863.
- **Stale result found and flagged:** the old saved threshold table
  (0.945 at 63.3% coverage, overall 0.891) was written before the current model
  file. Fresh table from the current artifact (0.30-0.70) at 0.45: coverage
  0.838, accuracy on accepted 0.906, fallback overall 0.852, strict top-1 0.799.
  Do not quote the old values.
- 88 out-of-set predictions analysed: 60 are gold `other` (recovered by mapping
  to `other`, giving 0.859), 28 remain wrong; top labels named: boilerplate 13,
  notices 11, payment_terms 8, dispute_resolution 8, etc.
- Calibrated LinearSVC (same TF-IDF features, sigmoid calibration, same
  fallback) reaches **0.893** (CI 0.872-0.911, macro-F1 0.874); at 0.45
  coverage 0.965, accepted accuracy 0.906, fallback overall 0.882; fit 6.0 s
  on CPU, 0.03 ms/clause, no new dependency. The served artifact was **not**
  replaced; the paper should call the classifier a supporting component and
  state this drop-in candidate.

Paper change: edit pack sections 1, 2 (contribution 3, RQ3), 3.3.

## Task 4 - risk labels (prepared; needs two humans)

- `export_risk_labeling_v2.py` produced `results/task-r4-risk/`: 120 rows
  (60 draft playbook excerpts + 60 CUAD test clauses sampled by label, seed
  2026), shuffled, two identical blank reviewer sheets, labels
  `safe/risky/unclear`, the 8 active playbook policies (P1-P8), model output in
  a separate hidden file, guide md/pdf. No labels were written.
- `score_risk_sheet.py` computes Cohen's kappa (3 labels, bootstrap 95% CI),
  disagreements, consensus set, binary P/R/F1/accuracy with Wilson and
  bootstrap CIs; `--self-test` passed (dummy answers; dummy data not in
  results).
- Blocked on humans: two independent reviewers. Paper wording stays "draft
  labels, not independent" until then.

## Task 5 - walkthrough study (kit prepared; needs volunteers)

- `results/task-r5-study/`: 6 synthetic scenarios with seeded risks, two static
  HTML approval screens (findings beside Approve/Request changes/Reject vs no
  findings), task sheet, counterbalanced assignment plan A/B, blank
  `participant_record.csv`, analysis plan, README.
- `analyze_decision_study.py`: per-version counts/medians, paired Wilcoxon and
  sign tests only when n >= 5, otherwise descriptive only; prints `no data` on
  the blank sheet; self-test passed.
- Blocked on humans: 5-8 volunteers. No participants or results invented.

## Task 6 - demote/remove weak material (blocked)

No `.tex` and no `final_revised_paper302.pdf` exist in the project. The edit
pack contains the cut list (merge Tables VIII and XI into one paragraph or
supplement; keep contract-scoped retrieval 0.913, citation 1.000 and the 0.250
two-clause weakness; shorten unscored extensions; remove "tenants isolated",
"scanned images", 0.945, 18/20, 206 tests). Tenancy re-confirmed by query:
`results/task-r6-paper/tenancy_check.json` (RLS enabled/forced, role `contracts`
superuser + BYPASSRLS, 90 contracts visible, 0 of 92 users with
`auth_user_id`).

## Task 7 - numbers and reproducibility (partial)

- `PAPER_NUMBERS_AUDIT.md`: all numbers from the data pack and earlier
  sentence list mapped to source files; mismatches listed (stale threshold
  table, test count 206 -> 302, 0.898 vs 0.893, latency 454/460 belongs to
  different tests, live counts moved to 90 contracts/92 users).
- `reproduce/`: README with versions, seeds, commands and data-source table;
  11 scripts, one per evidence group; `data_sources.csv`.
- `results/REVISION_ABSTRACT.md`: final abstract draft, **217 words** (<250),
  with three headline results and limits. Still needs to be pasted into the
  submission system because the CMT abstract is old.
- Not done: matching numbers against the paper sentences (no manuscript
  file), and confirming the submission-system abstract text (no CMT access).

## Task 8 - rewrite for clarity (blocked)

No LaTeX. The edit pack has the abstract, gap sentence, three contributions,
RQ1-RQ4 mapping to result subsections, result sentences, a closing limit
sentence for each results subsection, the limitations paragraph, future work
and a remaining-user list (page limit, artifact availability, commercial-tool
references). IEEE formatting and page visual check cannot be done without the
source.

## What was not done, and why

- Paper LaTeX edits, PDF rebuild, page-limit check, table renumbering:
  the manuscript file is not in the project; ask the user for it.
- Independent risk labels and user study: need people. No numbers invented.
- GPU fine-tune of LEGAL-BERT: CPU-only hardware; not run.
- Tenant isolation in the database: needs a product decision (reviewers read
  the whole repository by design), a non-superuser role and an RLS policy keyed
  on local user IDs.
- Off-site audit anchor copy: operational step; key custody documented.
- Slow saved tests (sustained load 3x600 s, configurable scale test, RAG
  evaluation, contract-type run) were not re-run this pass; their saved files
  are used and marked as `saved` in `PAPER_NUMBERS_AUDIT.md`.
- `paper_package/PAPER_DATA_LATEST.md` itself was left unchanged; its stale
  threshold and test-count values are flagged in the audit file.
- Docker Desktop was stopped at the start; it was started to run the database
  work, and the containers remain running. Disposable database
  `contracts_ablation` remains (needed to reproduce overhead and ablation).

## Self-check (honest scores out of 10, after applying the edit pack)

| Criterion | Score | Reason |
|---|---|---|
| Clarity of contribution | 7 | The ablation gives one clear, defensible claim ("layered database enforcement closes gaps left by application checks"), but the paper currently mixes many components; the rewrite pack is not applied yet. |
| Novelty vs related work | 6 | DB triggers, hash chains and TF-IDF classifiers are each known; the novelty is the combined governance design and measured layer ablation. No comparison with a commercial CLM system or another architecture. |
| Evaluation tests the main claim | 8 | 30 attacks x 4 configurations now directly test the claim, with realistic controls and concurrency; limits: our own attack scripts, one PostgreSQL host, no network/multi-node failure test. |
| Honesty of limits | 9 | Tenancy, draft risk labels, no user study, CPU-only encoders, and the DB-administrator limit are stated; stale threshold numbers must be replaced. |
| Reproducibility | 8 | Commands, seeds, versions, saved per-row predictions and data sources exist; the paper source is absent, CUAD is external, and slow experiments were not re-run in this pass. |
| Presentation | 5 now (8 after edits) | Cannot edit LaTeX; too many tables and stale numbers remain in the current manuscript. After the cut list and edit pack are applied, readability should improve a lot. |

**Average: about 7.2 / 10 now; about 7.7 / 10 after the paper edits.**

Three weakest remaining points:
1. **No human evidence:** risk detection still has no independent labels and
   the decision-point benefit has no user study. These two gaps limit the
   practical claim more than any other.
2. **Paper not updated yet:** the manuscript still carries stale numbers (0.945
   at 63.3%, 206 tests, old DELETE count) and still spends space on weak
   tables; without the LaTeX this pass cannot improve the PDF.
3. **Attack suite is self-authored:** the 30 attacks are written by us for this
   system. A reviewer may ask for a standard threat model exercise or an
   independent red-team run, and for a multi-host deployment test.

## Needs a human

1. **You:** send the LaTeX source (or PDF) of `final_revised_paper302.pdf`,
   the conference page limit, whether artifacts will be published, and any
   official CLM vendor documentation you want cited.
2. **Two risk reviewers:** fill `risk_labeling_120_reviewer1.csv` and
   `risk_labeling_120_reviewer2.csv`, then run `score_risk_sheet.py`.
3. **5-8 volunteers:** run the walkthrough in `results/task-r5-study/`, then
   run `analyze_decision_study.py`.
4. **Product/security decision:** move the app off the superuser DB role and
   define department access rules before claiming tenant isolation.
