# reproduce/ - commands, seeds, versions and data sources

Every number in `PAPER_NUMBERS_AUDIT.md`, the revision edit pack and the data
book comes from a script in this folder or from a saved report listed in
`data_sources.csv`.

## Versions (measured on this machine; updated 2026-12-18)

| Item | Version |
|---|---|
| OS | Windows 11 |
| Python (venv) | 3.12.0 |
| scikit-learn | 1.6.0 |
| numpy / scipy | 2.2.6 / 1.13.1 |
| SQLAlchemy / psycopg2 | 2.0.36 / 2.9.12 |
| torch / transformers | 2.5.1+cpu / 4.46.3 |
| PostgreSQL | 16.15 (Docker `pgvector/pgvector:pg16`) |
| Alembic head | `0026_tenant_rls` (live DB upgraded 2026-12-18) |
| Hardware | Intel Core 7 240H (10 cores / 16 threads), 15.7 GB RAM |
| Browser automation | Playwright (Python) driving installed Chrome (`channel="chrome"`) |

## Seeds

| Script | Seed |
|---|---|
| `scripts/enforcement_ablation.py` | no random seed; probe UUIDs random |
| `scripts/audit_tamper_matrix.py` | fixed timestamps, fixed test keys (not real keys) |
| `scripts/ml_revision_evidence.py` | 42 (matches the dataset split seed) |
| `scripts/task_f2_svm_29label.py` | 42 |
| `scripts/export_risk_labeling_v2.py` | 2026 (shuffle + CUAD sample) |
| `scripts/score_risk_sheet.py` | 42 (bootstrap, 2000 resamples) |
| `scripts/train_cuad_clause_model.py`, `run_transformer_baseline.py`, `evaluate_external_baseline.py` | 42 |
| `scripts/build_study_kit.py` | 2026 (fixed scenario list) |
| `scripts/seed_synthetic_demo.py` | 20261217 (fixed synthetic demo seed) |
| `scripts/make_demo_db.py` | uses the two seeds above; deterministic synthetic rows |
| `scripts/anchor_tamper_test.py` | fixed demo test anchor key (not real); disposable `contracts_demo` only |
| `scripts/h_real_collect.py` | 20261218 (EDGAR query candidates, year windows, CUAD overlap) |
| `scripts/h_real_build_kit.py` | 20261218 (200-clause and 40-finding sample) |

## Scripts (one per evidence group)

| Script | Produces | Runtime |
|---|---|---|
| `01_enforcement_ablation.sh` | `results/enforcement_ablation.json`, `results/task-r1-enforcement/` (now includes migration 0025 comment check) | ~3 min |
| `02_audit_tamper_matrix.sh` | `results/audit_tamper_matrix.json`, `results/task-r2-audit/README.md` | <10 s |
| `03_audit_overhead.sh` | `results/audit_overhead.json`, `results/task-r2-audit/OVERHEAD.md` | ~30 s |
| `04_ml_revision.sh` | `results/ml_revision.json`, `results/task-r3-ml/README.md` | ~1 min |
| `05_risk_sheet.sh` | `results/task-r4-risk/` (120-row sheet) | ~10 s |
| `06_score_risk_sheet.sh` | prints scoring result (needs returned labels; runs self-test) | <5 s |
| `07_study_kit.sh` | `results/task-r5-study/` | <5 s |
| `08_transformer_baseline.sh` | `results/task-2.1-transformer/` | ~45 min CPU |
| `09_cuad_clause_eval.sh` | `backend/ml/reports/cuad_clause_evaluation.json` | ~16 s |
| `10_figures.sh` | `paper_package/figures/` | ~1 min |
| `11_tests.sh` | full backend test suite output (no `DATABASE_URL`) | ~25 s |
| `12_ml_svm_29label.sh` | `results/task-f2-ml/` + candidate `backend/ml/models/cuad_clause_model_svm_calibrated.joblib` | ~4 min CPU |
| `13_ui_smoke.sh` | `results/task-f3-ui/` screenshots + report; UI smoke tests (needs local backend 8000 and frontend 3000 running) | ~1-2 min |
| `14_tenant_rls_attack.sh` | `results/task-f4-tenancy/matrix.json` + README (disposable `contracts_tenancy` DB; sets up `clm_app` local login) | ~30 s |
| `15_demo_db.sh` | clean `contracts_demo` DB + `results/task-f5-demo-counts.json` | ~1 min |
| `16_external_anchor.sh` | `results/task-f6-anchor/tamper_test.json` + anchor files; re-runs tamper matrix (disposable `contracts_demo` only; rebuilds it after tamper tests) | ~2-3 min |
| `17_human_studies_selfcheck.sh` | runs kit self-tests and prints kit checks (no participants, no labels) | <10 s |
| `18_real_collect.sh` | `results/task-h-real/manifest.csv`, `collection_summary.json`, `rejected_candidates.jsonl` (needs `SEC_USER_AGENT` or `scratch/sec_user_agent.txt`; cached EDGAR files reused) | ~1-20 min (cache dependent) |
| `19_real_db_pipeline.sh` | rebuilds disposable `contracts_realstudy`, runs study API on 127.0.0.1:8077, uploads 60 real contracts; writes `operational.json`, `operational_contracts.json` | ~4-5 min |
| `20_real_cuad_compare.sh` | `results/task-h-real/cuad_vs_real.json` (needs `contracts_realstudy` from 19) | ~30 s |
| `21_real_human_kit.sh` | `results/task-h-real/human_kit/` blank kits + scorer (prints "no labels filled" until returned sheets exist) | ~5 s |
| `22_real_governance.sh` | starts study API on 8077, runs 10-contract approval test, audit chain, signed anchor + standalone verify; writes `governance.json` and `external_anchor/` (disposable `contracts_realstudy`, study demo keys only) | ~20 s |
| `23_real_check_outputs.sh` | checks Task H files exist, manifest is 60 rows 10x6, human-label cells are blank | <5 s |

## Preparation (one time)

```bash
# Docker Desktop must be running
docker compose up -d postgres redis minio
cd backend
# disposable database used by 01 and 03
.venv/Scripts/python.exe -c "import psycopg2; c=psycopg2.connect('postgresql://contracts:contracts@localhost:5432/postgres'); c.autocommit=True; cur=c.cursor(); cur.execute(\"select 1 from pg_database where datname='contracts_ablation'\"); (cur.fetchone() or cur.execute('CREATE DATABASE contracts_ablation')); c.close()"
DATABASE_URL='postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_ablation' \
  .venv/Scripts/python.exe -m alembic upgrade head
```

The ablation script refuses to run unless the database name starts with
`contracts_abl`. The overhead script refuses the live database.
`make_demo_db.py` only accepts names starting with `contracts_demo` and drops
nothing without `--recreate`. `anchor_tamper_test.py` only runs on
`contracts_demo*` and rebuilds that database after the tamper steps.

Task H needs the SEC User-Agent (name + contact e-mail) in `SEC_USER_AGENT` or
`scratch/sec_user_agent.txt`; the value is not stored in scripts or results.
The study database is `contracts_realstudy` only. The governance and pipeline
runs use two throw-away study keys (`h-realstudy-audit-chain-key-2026` and
`h-realstudy-external-anchor-key-2026`); they are not production credentials.
Scripts 19 and 22 expect the study API on 127.0.0.1:8077 (they start it).

For the UI capture, start the local servers first (`uvicorn` on 127.0.0.1:8000
with `DATABASE_URL` pointing at the seeded DB, and `npm run dev` on 127.0.0.1:3000)
and use the demo users in `DEMO.md`.

## Data sources

See `data_sources.csv`. Main inputs:

| Input | Path | Used by |
|---|---|---|
| CUAD v1 clauses (contract-held-out split) | `backend/ml/datasets/cuad_clauses.jsonl` (7,183 rows: 5,066 / 1,117 / 1,000) | clause eval, transformer, ML revision, F2 |
| CUAD + LEDGAR combined 29-label corpus | `backend/ml/datasets/` combined table used by `task_f2_svm_29label.py` (43,287 train+dev, 6,617 dev, 7,175 test) | F2 SVM candidate and served 29-label evaluation |
| CUAD v1 raw | `../CUAD_v1` (outside project) | extraction/document-level eval |
| Draft risk playbook rows (60) | `backend/ml/datasets/risk_eval/{dev,test}.jsonl`, `playbook.json` | risk sheet, risk eval |
| Served clause model | `backend/ml/models/cuad_clause_model.joblib` (`combined-clause-clf-v2`, 29 labels, threshold 0.45) | ML revision threshold table, F2 baseline |
| Candidate clause model | `backend/ml/models/cuad_clause_model_svm_calibrated.joblib` (29-label calibrated LinearSVC, not default) | F2 evaluation; select with `CLAUSE_MODEL=svm_calibrated` |
| Saved per-row predictions | `backend/ml/reports/cuad_clause_predictions.jsonl`, `external_baseline_svm_predictions.jsonl`, `svm_train2000_predictions.jsonl`; `results/task-f2-ml/*predictions*.jsonl` | ML revision, F2 |
| Saved SVM report | `backend/ml/reports/external_baseline_svm.json` | ML revision |
| Saved transformer run | `results/task-r3-ml/transformer-run-2026-12-12/`, re-run in `results/task-2.1-transformer/` | ML revision |
| 8 playbook policies (live DB) | `risk_playbook_policies` table | risk sheet |
| Live DB | `postgresql://contracts:contracts@localhost:5432/contracts` (superuser; alembic head 0026; has probe residue) | tenancy check, live probes |
| Clean demo DB | `postgresql://contracts:contracts@localhost:5432/contracts_demo` (built by `make_demo_db.py`) | demo counts, anchor tamper test |
| Disposable tenancy DB | `postgresql://contracts:contracts@localhost:5432/contracts_tenancy` | RLS attack matrix |
| Disposable ablation DB | `postgresql://contracts:contracts@localhost:5432/contracts_ablation` | enforcement ablation, audit overhead |
| Real-contract manifest | `results/task-h-real/manifest.csv` (60 SEC EDGAR EX-10 exhibits; raw files cached under `data/real_contracts/raw/`) | Task H collect, pipeline, governance |
| Disposable study DB | `postgresql://contracts:contracts@localhost:5432/contracts_realstudy` (rebuilt by `scripts/h_real_setup_db.py --recreate`) | Task H pipeline, CUAD comparison, human kits, governance |

## Full test suite (final counts)

```bash
cd backend
env -u DATABASE_URL .venv/Scripts/python.exe -m pytest -q --disable-warnings
```

- 2026-12-16 revision pass start: `302 passed, 16 skipped`.
- 2026-12-17 after phases 1-7: `376 passed, 42 skipped`.
- 2026-12-18 after F1-F8: `405 passed, 54 skipped, 22 warnings in 21.43s`
  (`results/task-f8-fullsuite.log`). Skipped include the 10 UI smoke tests
  (`UI_SMOKE=1` enables them) and DB tests without `DATABASE_URL`.
- Targeted DB files with `DATABASE_URL` set: `tests/test_approval_trigger_db.py`
  + `tests/test_approval_http.py` 16 passed; `tests/test_tenant_rls_migration.py`
  12 passed. `tests/test_clause_model_switch.py` +
  `tests/test_external_anchor_export.py` 16 passed (no DB).
- `frontend`: `npm run build` passed (2026-12-18).
