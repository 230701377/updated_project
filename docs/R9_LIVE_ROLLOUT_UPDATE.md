# Update record: r8 evaluation and r9 live rollout

Date: 24 December 2026. Scope: the last two work passes, r8 (unified
enforcement and atomicity evaluation) and r9 (live migration, retrieval index,
off-server anchor signing). The IEEE manuscript was not edited. No Git command
was run. No secret value is stored in the new files.

## 1. Short summary

| Area | Change | State on live `contracts` |
|---|---|---|
| Approval endpoint | One database transaction for decision, contract status, status history, audit entry and tracking event | Active |
| Atomic finalization module | New `decide_atomic`, `decide_legacy` comparator, optional version binding and blocking-risk gate | Present; optional checks off |
| Migration `0028_clause_embedding_hnsw` | HNSW vector index `ix_clauses_embedding_hnsw` on `clauses.embedding` | Applied, valid |
| Migration `0029_exp_ver_bind` | New `approval_version_bindings` table | Applied, table empty, enforcement off |
| Live rollout script | Backup, restore copy, migrate copy, run tests on copy, then migrate live | Run once; copy dropped |
| Audit anchor signing | Optional Ed25519 signatures; verifier needs only the public key | Code and procedure ready; live chain is still unkeyed SHA-256 and no key pair was made |
| Retrieval | Served code uses SQL + HNSW vector search | Was already in code; index now exists on live |

## 2. Live database changes (r9)

Live database: `contracts` (PostgreSQL 16 with pgvector, Docker container
`contract_management_system_2z-main-postgres-1`).

### 2.1 Before and after

| Check | Before | After |
|---|---|---|
| Alembic revision | `0027_rls_full_coverage` | `0029_exp_ver_bind` |
| `ix_clauses_embedding_hnsw` | absent | present, `indisvalid = true` |
| `approval_version_bindings` table | absent | present |
| Contracts | 113 | 113 |
| Clauses | 4,608 | 4,608 |
| Audit log entries | 22,800 | 22,800 |
| Approval triggers | present | present (2: transition and truncate) |
| Audit chain | valid, anchor matches | valid, anchor matches (sequence 787) |

I checked this state again with read-only queries while writing this record.

### 2.2 Steps, in order

1. `pg_dump -Fc` backup of live `contracts`:
   `backups_contracts_pre_r9_20261225.dump` (5,206,562 bytes).
2. Restore the dump into disposable `contracts_r9_copy`.
3. Copy: build `ix_clauses_embedding_hnsw` with
   `CREATE INDEX CONCURRENTLY` (1.038 s).
4. Copy: `alembic stamp 0028_clause_embedding_hnsw`, then
   `alembic upgrade head` (applies 0029).
5. Copy: run the 4 approval test files. Result: **38 passed, 0 failed,
   0 skipped** in 25.35 s. Chain valid, anchor matches.
6. Live: build the index with `CREATE INDEX CONCURRENTLY` (0.885 s on
   4,608 clauses), stamp 0028, run `alembic upgrade head`.
7. Live: verify revision, index, table, row counts, audit chain and trigger.
8. Drop `contracts_r9_copy`.

### 2.3 Why the index was built outside the migration

Migration 0028 uses a normal `CREATE INDEX`, which takes a SHARE lock and
blocks writes while it builds. The rollout script builds the index with
`CREATE INDEX CONCURRENTLY` and then stamps 0028, so writes were not blocked.
The migration text was not changed; the docstring already names this route.

### 2.4 What the new table does and does not do

`approval_version_bindings` binds an approval to a contract version when the
application passes the optional flag. The served approval endpoint does **not**
pass that flag, and it does **not** enable the blocking-risk gate. The live
database has only the table. No approval behavior changed.

## 3. Code changes

### 3.1 Approval decision endpoint (r8)

File: `backend/app/api/v1/approvals.py`.

`POST /approvals/{id}/decide` now writes in one transaction:

- approval decision and step state (through `engine.decide()`),
- contract status and status history,
- audit entry with `audit_append(..., commit=False)`,
- tracking event.

It calls `db.commit()` once and `db.rollback()` on any error. Before this
change, the audit append committed on its own, so a failure after that point
could leave an audit entry without the final tracking event.

### 3.2 Atomic finalization module (r8)

New file: `backend/app/services/workflow/atomic_finalization.py`.

- `decide_atomic`: one commit, explicit rollback, failure hooks at
  `after_decide`, `after_audit`, `after_tracking` and `before_commit`.
- `decide_legacy`: the old ordering, kept only for comparison.
- Optional version-binding check: refuses a decision when the approval was
  made on an older contract version.
- Optional blocking-risk gate: refuses a final approval when the current
  version has an open critical risk finding.

These optional checks are experiments. The served endpoint does not use them.

### 3.3 Experimental model and migration 0029 (r8)

- New model file: `backend/app/models/experimental.py`
  (`ApprovalVersionBinding`).
- Migration: `backend/alembic/versions/0029_exp_approval_version_binding.py`,
  revision `0029_exp_ver_bind`. It creates `approval_version_bindings` with
  `approval_id` (unique), `contract_id`, `version_id`, `version_number`,
  `version_sha256`, `bound_at` and cascade foreign keys. Downgrade drops the
  table. The revision name is short because `alembic_version.version_num` is
  `varchar(32)`.
- The migration notes said "disposable experiment DBs only". r9 applied it to
  live because live and the test copy must share the same head. The table
  does nothing without application flags.

### 3.4 Live rollout script (r9)

New file: `backend/scripts/r9_live_rollout.py`.

Safety guards:

- Requires live at `0027_rls_full_coverage` before it starts.
- Writes the pg_dump backup first.
- Restores into the fixed disposable name `contracts_r9_copy`.
- Runs the approval tests only against the copy.
- If tests fail, stops and leaves live unchanged.
- After each migration step, checks revision, index validity, table, and that
  contract, clause and audit counts did not change.
- `--copy-only` stops before live. `--keep-copy` keeps the copy.

Tests run on the copy:

- `tests/test_workflow_sequence.py`
- `tests/test_approval_sod.py`
- `tests/test_approval_trigger_db.py`
- `tests/test_approval_http.py`

### 3.5 Audit anchor signing with Ed25519 (r9)

Files:

- `backend/scripts/export_signed_anchor.py`
- `backend/scripts/verify_anchor_standalone.py`
- `backend/tests/test_external_anchor_export.py`

Exporter:

- New `--algorithm hmac-sha256|ed25519` (default `hmac-sha256`).
- `--key-file` reads the key from a file. For Ed25519 this is a PEM private
  key.
- Record gains `signature_algorithm`. Existing HMAC behavior is unchanged.
- The chain-key separation check stays for HMAC. For Ed25519 the private key
  is not a shared secret.

Verifier:

- New `--public-key` and `--public-key-file`.
- Accepts a PEM public key, or a base64 or hex raw 32-byte key.
- Ed25519 records verify with the public key only.
- Old HMAC records, without `signature_algorithm`, still verify with `--key`.
- Still imports no application code.

Tests: 3 new Ed25519 tests (public-key-only verify, tamper and wrong key fail,
CLI verify with public-key file). File total: **11 passed**.

Not done: no real key pair was generated, no live anchor was exported with a
real key, and live audit configuration still has `AUDIT_HMAC_KEY` and
`AUDIT_ANCHOR_KEY` empty. The live chain remains unkeyed SHA-256.

### 3.6 Retrieval index (r9, migration 0028)

File: `backend/alembic/versions/0028_clause_embedding_hnsw.py`.

- Creates `ix_clauses_embedding_hnsw` on
  `clauses USING hnsw (embedding vector_cosine_ops)`, which matches the `<=>`
  cosine-distance operator in the code.
- Downgrade drops the index.
- The SQL + HNSW retrieval path in `backend/app/services/ai/rag.py` was
  already in the served code from the earlier pass. r9 only added the index
  on live. A read-only live smoke as `clm_app` with RLS on returned 5 clauses.

## 4. Files added or changed

| File | Change |
|---|---|
| `backend/app/api/v1/approvals.py` | Single transaction and rollback on the decision endpoint |
| `backend/app/services/workflow/atomic_finalization.py` | New: atomic, legacy, binding and risk helpers |
| `backend/app/models/experimental.py` | New: approval-version binding model |
| `backend/alembic/versions/0028_clause_embedding_hnsw.py` | HNSW index migration |
| `backend/alembic/versions/0029_exp_approval_version_binding.py` | Binding table migration |
| `backend/requirements-testing.txt` | Pins `hypothesis==6.98.15` |
| `backend/scripts/exp_r8_adversarial_worker.py`, `exp_r8_adversarial_runner.py` | New: adversarial and mutation experiment |
| `backend/scripts/exp_r8_atomic.py` | New: failure, retry, concurrency, version and risk experiment |
| `backend/scripts/exp_r8_consolidate.py` | New: table, CSV/JSON and figures |
| `backend/scripts/r9_live_rollout.py` | New: guarded copy-first live rollout |
| `backend/scripts/export_signed_anchor.py` | Ed25519 signing, key-file option |
| `backend/scripts/verify_anchor_standalone.py` | Ed25519 public-key verification |
| `backend/tests/test_external_anchor_export.py` | 3 Ed25519 tests added (11 total) |
| `docs/AUDIT_ANCHOR_PROCEDURE.md` | Ed25519 off-server key custody section |
| `results/exp-r8-unified/` | New: REPORT, README, adversarial, atomic, figures, tables |
| `results/task-r9-rollout/rollout.json`, `approval_tests.xml`, `README.md` | New: rollout evidence |
| `backups_contracts_pre_r9_20261225.dump` | Backup of live before rollout |
| `CHANGES.md` | r8 and r9 sections |

## 5. Measured results from r8

Seed `20261223`. Only disposable databases were used; the template
`contracts_exp_r8_template` remains.

### 5.1 Adversarial and mutation evaluation

| Configuration | Violations in 100 generated sequences | Legitimate operations rejected | SQL attack kinds allowed | Concurrency |
|---|---|---|---|---|
| A: app checks only | 57/100 | 0/52 | 14/15 | fails (12/12 at 12 threads) |
| B: trigger only | 0/100 | 0/68 | 0/15 | passes |
| C: app checks + row lock | 57/100 | 0/52 | 14/15 | passes |
| D: full | 0/100 | 0/68 | 0/15 | passes |

Mutation testing: **16/16 detected** (12 database mutants, 4 application
mutants).

### 5.2 Atomic versus legacy finalization

| Scenario | Legacy | Atomic |
|---|---|---|
| Inconsistent states after injected failure | 10/20 | 0/25 |
| Still inconsistent after retry | 6/9 | 0/12 |
| Duplicate concurrent decisions | 0 | 0 |
| Stale approval authorized after new version | 6/6 | 0/6 |
| Stale risk finding shown | 3 | 0 |
| Unsafe approval with open critical risk | 3/3 | 0/3 |
| Audit chain | valid | valid |

Latency (one local run, finalization call only):

| Path | Median (ms) | p95 (ms) |
|---|---|---|
| Legacy success (n=120) | 75.47 | 97.23 |
| Atomic success (n=120) | 62.00 | 85.30 |
| Legacy rollback (n=60) | 42.42 | 51.06 |
| Atomic rollback (n=60) | 36.08 | 60.10 |

Limits: one seed, one machine, no confidence interval. App mutants run on
configuration C (no trigger), so their detection rests on app-only and
concurrency failures. Failure hooks raise at boundaries; they do not simulate
storage crashes. Full detail: `results/exp-r8-unified/REPORT.md`.

## 6. How to repeat or continue

Run from `backend/` with the local virtual environment.

```bash
# r8 experiment (disposable databases only; never point at live)
.venv/Scripts/python.exe scripts/exp_r8_adversarial_runner.py
.venv/Scripts/python.exe scripts/exp_r8_atomic.py --db-url <disposable-url>
.venv/Scripts/python.exe scripts/exp_r8_consolidate.py

# r9 rollout (for a database still at 0027; live is now at 0029)
.venv/Scripts/python.exe scripts/r9_live_rollout.py --copy-only
.venv/Scripts/python.exe scripts/r9_live_rollout.py

# Anchor unit tests
.venv/Scripts/python.exe -m pytest tests/test_external_anchor_export.py -q
```

Off-server anchor signing with Ed25519 (auditor machine):

```bash
openssl genpkey -algorithm ed25519 -out anchor_private.pem
openssl pkey -in anchor_private.pem -pubout -out anchor_public.pem
python scripts/export_signed_anchor.py --db-url "$READONLY_DB_URL" \
    --algorithm ed25519 --key-file anchor_private.pem --out-dir ./anchors
python scripts/verify_anchor_standalone.py --file anchors/audit_anchor_....jsonl \
    --public-key-file anchor_public.pem --database-url "$READONLY_DB_URL"
```

See `docs/AUDIT_ANCHOR_PROCEDURE.md` for the full procedure.

## 7. Open items from the same suggestion list

These were not done:

- Human labels, legal review and user study: need people. Kits are in
  `results/task-h-real/human_kit/` and `results/HUMAN_STUDIES_GUIDE.md`.
- Real audit key custody: needs an external auditor to generate and hold the
  Ed25519 private key.
- Classifier switch: stayed at `CLAUSE_MODEL=served`. The fair 12-label
  comparison is served 0.799 vs SVM 0.787 (`results/task-f2-ml/RECOMMENDATION.md`).
- OCR for scanned PDFs: still a documented gap (`results/task-3.5-ocr/`).
- CI pipeline: no `.github` workflow exists.
- Version-binding enforcement and blocking-risk gate: intentionally off.

## 8. Current live state (checked 24 December 2026)

| Item | Value |
|---|---|
| Revision | `0029_exp_ver_bind` |
| `ix_clauses_embedding_hnsw` | present, valid |
| `approval_version_bindings` | present |
| Contracts / clauses / audit entries | 113 / 4,608 / 22,800 |
| Approval triggers | 2 (transition, truncate) |
| `contracts_r9_copy` | dropped |
| Backup | `backups_contracts_pre_r9_20261225.dump` |
