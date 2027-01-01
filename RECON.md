# RECON.md - current system recon (2026-12-18)

Scope: existing Enterprise CLM project at
`C:\Users\Veronica\Desktop\final papers\proj\Contract_Management_System_2z-main`.
This file is based on reading code and running checks on 2026-12-16.
If a feature is not listed as existing below, I did not see it in code or run it.

## Ground rules state

- No git repository, no git init and no commit. (One bare `git status` was run by mistake during final checks on 2026-12-18; it made no changes.)
- Backups: `../CLM_backup_2026-12-18` (made before the F1-F8 edits),
  `../CLM_backup_2026-12-16` (162 MB), and
  `../Contract_Management_System_2z-main_backup_2026-12-16`. They exclude
  `.env`, secrets, `node_modules`, `.venv`, caches and `.git`.
- Live database: PostgreSQL 16.15 in Docker, alembic head
  `0026_tenant_rls` (checked with `alembic current`, 2026-12-18; additive
  migrations 0025 and 0026 applied; `DB_TENANT_RLS` default off).
- Docker Desktop and the `postgres`, `redis` and `minio` containers were
  started for the check. They are running now.
- Test counts: 2026-12-16 baseline `302 passed, 16 skipped`; 2026-12-17 phases 1-7 `376 passed, 42 skipped`; 2026-12-18 after F1-F8 `405 passed, 54 skipped, 22 warnings in 21.43s` without `DATABASE_URL` (`results/task-f8-fullsuite.log`).
- Python venv: `backend/.venv/Scripts/python.exe`, Python 3.12.0.
  Frontend: Next.js 14.2.18, React 18.3.1, TypeScript 5.7.2.

## Existing system

| Area | What exists (seen in code) |
|---|---|
| Backend | FastAPI app in `backend/app/main.py`; routers under `/api/v1`: auth, contracts, ai, governance, ml, approvals, reviewer, reviews, ai_reviews, obligations, qa, audit, analytics, templates, websockets, redlines, signatures, tracking, notifications, customer. |
| Frontend | Next.js App Router. Employee pages under `frontend/app/(app)`: dashboard, contracts, contracts/[id], tracking, tracking/[id], approvals, obligations, renewals, qa, analytics, playbook, audit, admin/users, reviews/[role]/*. Customer portal under `frontend/app/customer`: dashboard, contracts, contracts/[contractId], history, notifications, profile, login. 26 `page.tsx` files. |
| Database models | 24 ORM tables: `users`, `contracts`, `contract_versions`, `contract_metadata`, `clauses`, `risk_findings`, `risk_playbook_policies`, `analysis_feedback`, `approval_workflows`, `approvals`, `obligations`, `contract_templates`, `audit_log`, `audit_anchors`, `notifications`, `qa_sessions`, `contract_tracking_events`, `contract_status_history`, `contract_role_reviews`, `ai_review_reports`, `ai_review_findings`, `pending_contract_assignments`, `customer_organizations`, `customer_profiles`. |
| Migrations | `0001` to `0024`. `0019` hardens approval DELETE/TRUNCATE and decider immutability; `0020` adds finding mitigation columns; `0021` adds company profile/role/scoping; `0022` adds structured template columns; `0023` adds organizations/contacts and contract links; `0024` adds synthetic flags to contracts and approvals. |
| Auth and RBAC | Seven app roles: `admin`, `contract_user`, `legal`, `manager`, `finance`, `compliance_security`, `executive`. JWT login, role checks, ownership checks (`can_view_contract`, `has_capability`, `require_role`). Role logic in `backend/app/core/rbac.py` and `frontend/lib/roles.ts`. |
| Contracts | Create record, upload file, list, detail, edit, archive/delete paths, versions, compare versions, download with SHA-256 check, amend, renew, activate, submit for review. Upload parser and limits in `backend/app/services/parser.py` and `contracts.py`. |
| Approval workflow | Sequential steps Legal -> Manager -> Finance -> Security & Compliance in `backend/app/services/workflow/engine.py`. Row lock (`SELECT ... FOR UPDATE`), step-order checks, separation of duties, comments required for reject/change request, notifications. Database triggers from `0014`-`0019` (`trg_enforce_approval_transition`, delete and truncate guards). |
| Approval UI | `/approvals` page shows workflow cards and Approve / Request Changes / Reject controls only for the active step of the user's role. The decision modal includes `RiskFindingsPanel` beside the controls. |
| Risk detection | Hybrid rules + NLP + optional LLM in `backend/app/services/ai/risk.py`; deterministic reading guards in `risk_signals.py`; ML risk engine in `ml_risk_engine.py`; clause classifier in `ml_clause_classifier.py`. Risk findings are stored in `risk_findings` and shown in `RiskFindingsPanel.tsx`. |
| Playbook | 8 default policies in `backend/app/services/ai/playbook.py`, also stored in `risk_playbook_policies`. Each has name, clause category, requirement type (`required`, `recommended`, `prohibited_terms`), applies-to types, regex patterns, severity and short guidance. `/governance/playbook` GET/POST/PATCH and `/playbook` page exist. Legal/admin can edit. |
| Risk review | `POST /governance/risks/{finding_id}/review` records `open`, `confirmed`, `dismissed` or `corrected`; fields `reviewed_by`, `reviewed_at`, `reviewer_comment` exist. UI has Confirm and Dismiss. |
| Templates | `contract_templates` table and `/templates` GET/POST. Phase 3 links 5 standard templates (`contract_templates_v1.json`) with `template_key`, `company_roles`, `fields_schema`; `/contract-drafts` lists templates, previews a deterministic draft and creates a draft contract (DOCX version + extracted clauses). New page `/contracts/new`. Existing upload dialog and parser unchanged. |
| Obligations and renewals | `obligations` table, regex extraction in `services/obligations.py`, `/obligations` list/complete/assign and `/obligations/renewals`; `/obligations` and `/renewals` pages; Celery worker exists. |
| Audit | Hash-chained `audit_log`, append helper `services/audit/chain.py`, anchor helpers, `/audit`, `/audit/verify`, `/audit/contract/{id}`, standalone verifier script. |
| Other existing features | Version diff, AI review packets/reports, redline generation, signature certificate endpoints, RAG Q&A, analytics, live tracking events, notifications, customer portal (login, assigned contracts, history, profile), duplicate detection, pending assignment for unregistered emails. |
| CRM-lite (Phase 4) | `organizations` and `contacts` tables; `/organizations` router (list/create/read/update, nested contacts, optional Zoho sync off by default); contracts have optional `organization_id` and `primary_contact_id`; `/organizations` and `/organizations/[id]` pages; write roles `admin`, `legal`, `manager`, `contract_user`; reads company-scoped. |
| Filename clue (Phase 5) | Pure `services/filename_clues.py` parses type/company/date clues and compares them with selected type/company and optional text preview (`agrees`/`disagrees`/`unknown`, reasons, rules). Read-only `POST /contracts/filename-clue` (same upload extension/size validation, no storage, no DB writes); `FilenameClueCard` in the upload dialog and `/contracts/new`; never changes a selection. |

## Existing role layers (must stay separate)

| Layer | Current values | Where it is used |
|---|---|---|
| App permission roles | `admin`, `contract_user`, `legal`, `manager`, `finance`, `compliance_security`, `executive` | Login, RBAC, ownership, route guards |
| Approval roles | `legal`, `manager`, `finance`, `compliance_security` | `approvals.required_role` and workflow steps |
| Company roles | Implemented in Phase 2: `supplier`, `service_provider`, `customer`, `purchaser` | Stored on `company_profiles.default_role` and `contracts.company_role`. Used for side-aware policy findings. These are business attributes, not login roles. |

## Missing for the requested plan

| Requested item | State found |
|---|---|
| Phase 1: finding `source`, `policy_id`, structured `clause_evidence`, `business_impact`, `mitigation`, `alternative_wording` | Missing. `risk_findings` has `source_excerpt`, `source_page`, `recommendation`, scores and confidence only. `review_status` does not have `accepted` or `escalated`; it has `open`, `confirmed`, `dismissed`, `corrected`. |
| Phase 1: version-controlled playbook file with impact, steps, alternative wordings, role applicability, legal-review disclaimer | Missing. Policies live in Python defaults and DB rows only. No wording file. No 8/8 mitigation content. |
| Phase 1: three separate blocks on every finding in approval screen | Missing. The panel shows one combined card with confidence and one recommendation line. |
| Phase 1: test that mitigation/review actions do not change stored contract text | Missing. |
| Phase 2: `company_profile` table and `contract.company_role` | Implemented in Phase 2 (migration `0021_company_profile_role`): `company_profiles`, `users.company_id`, `contracts.company_id`, `contracts.company_role`. Existing rows are backfilled to a default company. |
| Phase 2: side-aware playbook findings with "from the viewpoint of: <role>" | Implemented in Phase 2: deterministic role checks for uncapped liability, payment terms and termination rights. |
| Phase 2: company-policy settings (liability cap rule, max payment days) driving deterministic findings | Implemented in Phase 2: `company_profiles.settings`, `/company/profile`, `/company/policy-settings`, `/settings/company`. Settings apply on next analysis or rescan. |
| Phase 2: service-layer company scoping and cross-company tests | Implemented in Phase 2: `services/company_scope.py`; two-company HTTP tests in `tests/test_company_perspective.py`. |
| Phase 3: five structured templates (NDA, MSA, SOW, Vendor Agreement, Service Agreement), field filling, editable draft | Implemented in Phase 3 (migration `0022_template_draft_fields`): `app/templates/contract_templates_v1.json`, `services/template_drafts.py`, `/contract-drafts` router, `/contracts/new` page, `tests/test_template_drafts.py`. Deterministic only; template choice by type + role; no AI in this path. UI not viewed in a browser. |
| Phase 4: CRM-lite organizations and contacts linked to contracts | Implemented in Phase 4 (migration `0023_crm_lite`): `organizations`, `contacts`, `contracts.organization_id`, `contracts.primary_contact_id`, `/organizations` router, `/organizations` pages, link validation and audit (`contract.organization_link`), `tests/test_crm_lite.py`. Existing free-text `contracts.counterparty` is kept. |
| Phase 4: optional Zoho adapter with mock, off by default | Implemented in Phase 4: `services/integrations/zoho.py`, `ZOHO_ENABLED=false` default, disabled path returns mock with `network_called=false`, fake-transport tests; `POST /organizations/{id}/zoho-sync`. |
| Phase 4: external counterparty view | Missing. The existing customer portal is for logged-in `contract_user` accounts, not external organizations. |
| Phase 5: filename clue parsing and validation | Implemented in Phase 5: `services/filename_clues.py`, read-only `POST /contracts/filename-clue`, `components/FilenameClueCard.tsx` in the upload dialog and `/contracts/new`, `tests/test_filename_clues.py`. The clue card shows suggested type/company/date, per-field status/reason and "Not applied"; no selection changes, no file persistence, no DB write. UI not viewed in a browser. |
| Phase 6: synthetic flags, deterministic business seed, DEMO.md | Implemented in Phase 6 (migration `0024_synthetic_flags`): `is_synthetic` on `company_profiles`, `organizations`, `contacts`, `contract_templates`, `contracts` and `approvals`; `scripts/seed_synthetic_demo.py` creates exactly 5 company profiles, 10 counterparties (10 organizations + 10 contacts), 5 templates, 20 contracts and 5 approval scenarios (including rejection and change request with comments), is idempotent and makes no external calls; reusable `SyntheticBadge` on contracts list/detail, organizations list/detail/contacts, template choices and company settings; `DEMO.md`; `tests/test_synthetic_seed.py`. UI not viewed in a browser. |
| Phase 7: Zoho reference study | Implemented in Phase 7: `ZOHO_REFERENCE.md` uses only official Zoho CRM and Zoho Contracts help pages (17 sources, all accessed 2026-12-17) and covers accounts/contacts, template-based contract creation, approvals, obligations and renewals. It records adoption/skip tables and states that no official page was found for a native CRM Contracts module or a Quote-to-Contract path. Research only; no code or integration added. |
| Audit of new actions | Existing helper is present, but new endpoints do not exist yet and must call it. |

## Security and tenancy limits (recorded as required)

- The default application database role `contracts` is still a PostgreSQL
  superuser with `BYPASSRLS` (re-confirmed in `results/task-r6-paper/tenancy_check.json`).
  Task F4 added role `clm_app` (NOLOGIN, NOSUPERUSER, NOBYPASSRLS) and RLS on an
  18-table covered subset with an opt-in switch `DB_TENANT_RLS=off` (default).
  9 tables are uncovered and full test-suite parity with the flag on is not
  achieved. On the disposable `contracts_tenancy` DB, 15/15 direct-SQL attacks
  were blocked with the app role and RLS on (`results/task-f4-tenancy/`).
- Therefore company isolation is still enforced in the service layer by
  default. Do not claim full or default database-level tenant isolation in this
  project; describe the covered subset and the opt-in flag honestly.
- Phase 2 added `services/company_scope.py` for service-layer company scoping
  (`users.company_id`, `contracts.company_id`, `scope_query`, `ensure_same_company`).
  Legacy rows with `company_id IS NULL` stay visible. The DB role still has
  `BYPASSRLS`, so this is not database-enforced RLS isolation.
- Existing object access rules: Admin sees all; `contract_user` sees own or
  assigned contracts; reviewer roles see all contracts in their permission set.
  New company scoping must narrow these rules by company when company data is
  added, without weakening existing role checks.
- Existing tests cover ownership, approval RBAC, workflow order, SQL trigger
  enforcement and audit integrity. All must stay green.

## Revision pass follow-up F1-F8 (2026-12-18)

| Task | State | Evidence |
|---|---|---|
| F1 comment gap | Migration `0025_approval_comment_required`: trigger refuses `rejected`/`changes_requested` without a non-empty trimmed comment. Ablation A 14/30, B 30/30, C 15/30, D 30/30, controls 5/5. | `results/enforcement_ablation.json`, `results/task-1.1-trigger/enforcement.json` |
| F2 29-label SVM candidate | Calibrated LinearSVC (sigmoid, cv=3) on same features and 43,287 train+dev rows. 29-class 0.9147 vs served 0.9098 (p=0.0097); 12-label strict 0.787 vs 0.799 (p=0.1416); aligned 0.854 vs 0.859. Recommendation: do not switch; `CLAUSE_MODEL=served` default; candidate kept alongside; `CLAUSE_SVM_MODEL_PATH` optional. | `results/task-f2-ml/`, `backend/tests/test_clause_model_switch.py` |
| F3 real screens | 10 pages/dialogs viewed in Playwright (desktop width); 0 console errors on target pages (only `/login` favicon 404). Fixes: WebSocket token query on `/ws/notifications` and `/ws/contracts`, RiskFindingsPanel header wrap, search icon padding in 4 pages. 10 UI smoke tests (skipped unless `UI_SMOKE=1`). | `results/task-f3-ui/`, `backend/scripts/capture_ui_task_f3.py`, `backend/tests/test_ui_smoke.py` |
| F4 DB company isolation | Migration `0026_tenant_rls`: role `clm_app` (NOLOGIN, NOSUPERUSER, NOBYPASSRLS), RLS enabled on 18 covered tables with policy `tenant_company_isolation` on `current_setting('app.company_id', true)`. 15/15 attacks blocked with RLS on and app role; 5/5 legitimate controls allowed; fail-closed 0 rows. Uncovered: `approval_workflows`, `audit_anchors`, `audit_log`, `contract_templates`, `customer_organizations`, `customer_profiles`, `qa_sessions`, `risk_playbook_policies`, `users`. App switch `DB_TENANT_RLS=off` default; full suite parity with flag on not achieved. | `results/task-f4-tenancy/`, `backend/tests/test_tenant_rls_migration.py` |
| F5 clean demo DB | `scripts/make_demo_db.py` builds fresh `contracts_demo` (migrate, seed, synthetic seed, analysis on 15 synthetic contracts). Counts: 27 contracts (20 synthetic), 10 orgs, 77 findings, 24 approvals, 79 audit entries, 10 users. Live DB untouched. | `results/task-f5-demo-counts.json` |
| F6 external anchor | `scripts/export_signed_anchor.py`, standalone `scripts/verify_anchor_standalone.py` (no app imports), `docs/AUDIT_ANCHOR_PROCEDURE.md`. Tamper test on `contracts_demo`: clean valid; tail deletion and chain rewrite detected. | `results/task-f6-anchor/` |
| F7 human studies | `results/HUMAN_STUDIES_GUIDE.md`; kits checked (blank 120-row sheets, 6 scenarios, blank participant record); single-annotator and <5-volunteer reporting rules; consent paragraph. No participants or labels invented. | `results/HUMAN_STUDIES_GUIDE.md` |
| F8 numbers refresh | `PAPER_NUMBERS_AUDIT.md` updated; stale values retired; latency numbers kept separate; `reproduce/` scripts 12-17 added; new data book section "Changes since 2026-12-17" in `Paper302_Verified_Data_2026-12-18.docx`. | `PAPER_NUMBERS_AUDIT.md`, `reproduce/README.md` |

## What must not break

- The served clause classifier artifact and risk model artifacts (no retraining
  or replacement without evidence).
- Approval trigger, row lock, sequential order, separation of duties, audit
  hash chain.
- Existing endpoints, tables and columns (additive migrations only; next
  migration starts at `0020`).
- Upload of existing contract files through the current parser.
- Existing UI routes and role-based navigation.
- No paid API call, no new LLM call, no new AI agent.
