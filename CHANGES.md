# CHANGES.md - revision pass, 2026-12-16

Backup: `../Contract_Management_System_2z-main_backup_2026-12-16` (160 MB,
`.env`, keys, `.venv`, `node_modules`, caches skipped).
No git commands. Every change below is either a new evidence script, a new
migration + tests, or a results/documentation file.

## Database migration (live DB applied)

| Revision | Purpose |
|---|---|
| `0019_approval_truncate_delete` | Replaces the delete guard: no approval row can be deleted while its contract exists (contract cascade still allowed). Adds `trg_enforce_approval_truncate` BEFORE TRUNCATE statement trigger. Adds decider/time immutability for final rows in `enforce_approval_transition`. |

Live DB alembic head is now `0019_approval_truncate_delete`. Downgrade path
restores the 0017 delete function and the 0016 transition function.

## Source files changed

| File | Change |
|---|---|
| `backend/alembic/versions/0019_approval_truncate_and_delete_hardening.py` | new migration |
| `backend/tests/test_approval_trigger_db.py` | static tests for 0019; live tests for pending-row delete, TRUNCATE, decider rewrite |
| `backend/scripts/verify_approval_enforcement.py` | wording of G1 updated (no longer "open gap") |

## New scripts

| File | Purpose |
|---|---|
| `backend/scripts/enforcement_ablation.py` | 30 attacks x 4 layer configurations on a disposable DB; writes `results/enforcement_ablation.json`, README and figure |
| `backend/scripts/audit_tamper_matrix.py` | 9 tamper/control cases x 6 verifier combinations; writes `results/audit_tamper_matrix.json` + README |
| `backend/scripts/audit_overhead.py` | 1,000 chained vs plain writes; 1k/10k/100k verification times; writes `results/audit_overhead.json` + OVERHEAD.md |
| `backend/scripts/ml_revision_evidence.py` | same-test classifier table, McNemar, threshold table, 88 out-of-set analysis, calibrated SVM; writes `results/ml_revision.json` + README |
| `backend/scripts/export_risk_labeling_v2.py` | 120-row blind risk labelling sheet, two copies, hidden model output, 8 policies, guide; writes `results/task-r4-risk/` |
| `backend/scripts/score_risk_sheet.py` | Cohen's kappa + bootstrap CI, consensus binary P/R/F1 with Wilson/bootstrap CI; self-test |
| `backend/scripts/build_study_kit.py` | 6 synthetic scenarios, two HTML approval screens, task sheet, assignment plan, blank record; writes `results/task-r5-study/` |
| `backend/scripts/analyze_decision_study.py` | paired analysis of walkthrough records; prints "no data" on a blank sheet; self-test |
| `scratch/backup_project_2026-12-16.ps1` | backup script used for the 2026-12-16 backup |

## Result and document files added

| File | Contents |
|---|---|
| `results/enforcement_ablation.json` | raw matrix + trigger definitions |
| `results/enforcement_ablation.log` | script run output |
| `results/task-r1-enforcement/README.md`, `enforcement_ablation.png` | readable matrix, controls, threat model, reproduce steps |
| `results/audit_tamper_matrix.json` | tamper matrix |
| `results/audit_overhead.json` | write and verification timings |
| `results/task-r2-audit/README.md`, `OVERHEAD.md` | readable tables |
| `results/ml_revision.json` | classifier comparison, thresholds, out-of-set, calibrated SVM |
| `results/task-r3-ml/README.md` | readable tables |
| `results/task-r3-ml/transformer-run-2026-12-12/` | preserved copy of the 12 Dec transformer run |
| `results/task-r3-ml/transformer_rerun.log` | re-run log (see FINAL_REPORT for outcome) |
| `results/task-r4-risk/*` | 120-row sheets (2 copies), hidden model output, policies, guide, manifest, row sources |
| `results/task-r5-study/*` | stand-up study kit (no participant data) |
| `results/task-r6-paper/tenancy_check.json` | live tenancy facts |
| `results/task-r6-paper/REVISION_EDIT_PACK.md` | ready paper text and cut list (paper file absent) |
| `results/REVISION_ABSTRACT.md` | abstract draft for the submission system |
| `results/task-1.1-trigger/enforcement.json`, `README.md` | regenerated live run (21/21) |
| `RECON.md`, `PAPER_NUMBERS_AUDIT.md`, `FINAL_REPORT.md`, `CHANGES.md` | reports |
| `reproduce/` | commands, seeds, versions, one script per evidence group |

## Test counts

- Before any change: `299 passed, 16 skipped`.
- After changes: recorded in `FINAL_REPORT.md` (full suite re-run).
- Target database tests: `22 passed` (approval trigger/SOD/HTTP with
  `DATABASE_URL` exported).

## Company-oriented improvement pass (started 2026-12-16)

No application code changed in this step; plan stage only.

| File | What | Why |
|---|---|---|
| `../CLM_backup_2026-12-16` | Backup copy made (162 MB; excludes `.env`, keys, `.venv`, `node_modules`, caches). Script: `scratch/backup_clm_2026-12-16.ps1`. | Ground rule: backup before changes. |
| `RECON.md` | Rewritten as current codebase recon: existing features, missing features, role layers, tenancy limit, baseline test count. | Ground rule: understand before changing. |
| `PLAN.md` | New mentor-feedback plan with workflow, ranked improvements, pages, DB/API/UI changes and phase tests. | Step 1: plan first, wait for "go". |
| `CHANGES.md` | This section appended. | Log every change. |

Baseline with Postgres running: `302 passed, 16 skipped` in 14.21s; alembic head
`0019_approval_truncate_delete`. No git command was run.

### Phase 1 - actionable risk mitigation (done 2026-12-16)

| File | What | Why |
|---|---|---|
| `backend/app/policies/risk_playbook_v1.json` | New playbook file v1.0: 8 policies P1-P8 with business impact, mitigation steps, 1-2 draft wordings marked "Draft, for legal review", role applicability. | Versioned policy mitigation content; no YAML dependency. |
| `backend/app/services/risk_playbook.py` | New loader/validator, file-to-finding enrichment, `finding_blocks()` response builder. | One place builds the three reviewer blocks; legacy rows get file fallback. |
| `backend/app/models/models.py` | `RiskFinding` new columns: `finding_source`, `policy_id`, `policy_key`, `clause_evidence`, `business_impact`, `mitigation`, `mitigation_steps`, `alternative_wording`, `wording_disclaimer`, `viewpoint_role`. | Store the three blocks per finding (additive). |
| `backend/alembic/versions/0020_risk_finding_mitigation.py` | New additive migration 0020; applied to live DB (`alembic current` = `0020_risk_finding_mitigation`). | Schema for Phase 1. |
| `backend/app/services/ai/risk.py` | `RiskHit` new fields; rules set `finding_source=rule_match` and clause evidence span; ML sets `model_prediction`; NLP stays `rule_match`; LLM extras tagged `model_prediction`; file enrichment applied. | Three separate layers with source and evidence. No detector logic changed. |
| `backend/app/services/ai/playbook.py` | Policy hits set `policy_violation`, `policy_key`, clause evidence and mitigation from the file. | Policy layer carries its own block. |
| `backend/app/services/ai/finding_store.py` | Persist new fields, link `policy_id` by policy name; keep accepted/escalated findings on rescan. | Findings keep blocks and human decisions. |
| `backend/app/api/v1/governance.py` | `_finding_dict` returns three blocks; review accepts `accepted`/`escalated` (legacy values kept); audit payload records old/new status and comment; playbook endpoint returns file fields. | Reviewer actions and explainable findings. |
| `backend/app/api/v1/ai.py` | `GET /ai/risks/{id}` returns `finding_blocks()` dicts. | Same blocks on both risk endpoints. |
| `backend/app/schemas/schemas.py` | `RiskOut` new optional columns. | Keep schema in sync with model. |
| `frontend/components/RiskFindingsPanel.tsx` | Per finding: 3 labelled blocks (model prediction / company policy violation with evidence / suggested mitigation), Accept, Dismiss, Escalate buttons. | Reviewer can act on findings where they decide; contract text never touched. |
| `frontend/app/(app)/playbook/page.tsx` | Shows policy key, company roles, business impact, steps and draft wordings read-only. | Policy owner sees mitigation content. |
| `backend/tests/test_risk_mitigation.py` | New tests: 8/8 file validation, three-layer separation, all blocks present, HTTP review accepted/escalated/dismissed with unchanged text/hash/clause body, audit row, `contract_user` 403, playbook endpoint fields. | Phase 1 measurable outcomes. |

Test counts:
- Baseline (no `DATABASE_URL` export): `302 passed, 16 skipped`.
- After Phase 1 (no `DATABASE_URL` export): `309 passed, 20 skipped`.
- New test file with `DATABASE_URL`: `11 passed`.
- `npm run build`: passed.
- Note: `backend/tests/test_api.py` runs `Base.metadata.drop_all` on the exported `DATABASE_URL` database and failed at `DROP TABLE users` because of the `customer_profiles` FK. It is pre-existing and destructive; it was not changed. Live data was checked after: 90 contracts, 106 users, 336 risk findings, all tables present. Do not export `DATABASE_URL` for the full suite on the live DB.
- No git command was run.

### Phase 2 - company perspective (done 2026-12-16)

| File | What | Why |
|---|---|---|
| `backend/alembic/versions/0021_company_profile_role.py` | New additive migration 0021; applied to live DB (`alembic current` = `0021_company_profile_role`). Creates `company_profiles`, adds indexed `users.company_id` and `contracts.company_id`, adds `contracts.company_role`, backfills existing users/contracts to default company. | Company profile, role and scoping schema. |
| `backend/app/models/models.py` | New `CompanyProfile`; `User.company_id`; `Contract.company_id`, `Contract.company_role`. | ORM for Phase 2 columns. |
| `backend/app/services/company_policy.py` | New deterministic helpers: settings defaults/validation, payment-day parsing, side-aware severity for liability, payment terms and termination, role applicability. No ML, no LLM, no network. | Same clause gives different result per company role; settings drive policy limits. |
| `backend/app/services/company_scope.py` | New company scope helpers: default company, actor company, `scope_query`, `ensure_same_company`, contract policy context. | Service-layer company scoping; DB role bypasses RLS. |
| `backend/app/api/v1/company.py`, `backend/app/main.py` | New `/company/profile` (GET/PATCH), `/company/policy-settings` (GET/PATCH); read for authenticated users, edit for admin/legal; validation and audit (`company.profile_update`, `company.settings_update`). | Company settings API and audit. |
| `backend/app/services/ai/playbook.py` | `evaluate_policies`/`evaluate_policies_with` accept `company_role` and `settings`; payment limits follow `max_payment_days`; severity is side-aware; viewpoint stored. | Side-aware policy evaluation with unchanged defaults when no role is given. |
| `backend/app/services/ai/risk.py` | `RiskHit.viewpoint_role`; `detect_risks` accepts `company_role`/`settings`; rule findings get side-aware severity and viewpoint. | Every finding states its viewpoint. |
| `backend/app/services/ai/finding_store.py` | `analyze_clauses` accepts role/settings; persisted findings store `viewpoint_role`. | Stored findings carry the company viewpoint. |
| `backend/app/api/v1/governance.py` | Compliance/rescan use contract company role and settings; company scope checks on contract and finding review; response includes `company_role`/`viewpoint`; rescan audit includes role. | Side-aware API and cross-company protection. |
| `backend/app/api/v1/contracts.py`, `backend/app/schemas/schemas.py` | `company_role` accepted on create/update/upload with enum validation; contract gets company id and role; list/get/update company-scoped; create/update audit includes role. | Contract role selection and isolation. |
| `backend/app/api/v1/ai.py` | Analysis passes contract role/settings; risk and analyze endpoints enforce company scope. | Findings use role/settings and block other companies. |
| `backend/app/api/v1/auth.py` | New users get the creating actor's company (or default). | Keep one company per user. |
| `frontend/app/(app)/settings/company/page.tsx`, `frontend/components/Sidebar.tsx` | New `/settings/company` page (profile + policy settings, read-only for non-editors); sidebar link. | Company settings UI. |
| `frontend/app/(app)/contracts/[id]/page.tsx`, `frontend/app/(app)/contracts/page.tsx`, `frontend/lib/types.ts` | "Our role in this contract" badge and selector; upload/create role selector; list role label; `company_id`/`company_role` types. | Visible company role on contract pages. |
| `frontend/app/(app)/playbook/page.tsx` | "From the viewpoint of" selector and policy applicability preview. | Role applicability visibility. |
| `backend/tests/test_company_perspective.py` | New tests: 6 worked examples (liability, payment, termination), settings change, validation, rule detector viewpoint, cross-company profile/settings/contracts/findings/review, forbidden settings edit, audit, contract role create/update validation. | Phase 2 measurable outcomes. |
| `RECON.md` | Updated company role and company scoping status, and recorded service-layer limitation. | Keep recon current; do not claim DB RLS isolation. |

Test counts:
- Before Phase 2: `309 passed, 20 skipped`.
- After Phase 2 (no `DATABASE_URL` export): `319 passed, 24 skipped`.
- New test file with `DATABASE_URL`: `14 passed`.
- `npm run build`: passed; `/settings/company` route generated.
- Live DB after migration: `90/90` contracts have `company_id`.
- No git command was run. UI pages were not viewed in a browser; check `/settings/company`, `/playbook`, `/contracts`, and a contract detail page.

### Phase 3 - contract creation by type (done 2026-12-17)

| File | What | Why |
|---|---|---|
| `backend/app/templates/contract_templates_v1.json` | New template file v1.0: 5 templates (NDA, MSA, SOW, Vendor Services Agreement, Service Agreement) with field schema, deterministic clause bodies, role party labels, expected clause categories, type aliases and choice map. | Structured contract creation as data; no YAML dependency. |
| `backend/app/services/template_drafts.py` | New deterministic service: type resolution, template choice by type + role, strict field validation (required, date order, number ranges, select options, length, control chars, unknown fields), text and DOCX rendering (`python-docx`), edited-text DOCX, template row upsert. No ML, no LLM, no network. | One place for template choice, validation and draft generation. |
| `backend/alembic/versions/0022_template_draft_fields.py` | New additive migration 0022; applied to live DB (`alembic current` = `0022_template_draft_fields`). Adds `contract_templates.template_key` (unique index), `company_roles` JSONB, `fields_schema` JSONB, `is_synthetic` bool. | Schema for structured templates; additive only. |
| `backend/app/models/models.py` | `ContractTemplate` new columns `template_key`, `company_roles`, `fields_schema`, `is_synthetic`. | ORM for Phase 3 columns. |
| `backend/app/api/v1/contract_drafts.py`, `backend/app/main.py` | New router `/contract-drafts`: `GET /templates`, `POST /preview`, `POST /` (creates draft Contract + DOCX version + Clause rows). Uses existing `contract:create` capability, company scope, owner rule, duplicate-title check (same company), template row link, audit action `contract.draft_create`, tracking event and realtime event. | Structured draft API; existing upload path unchanged. |
| `frontend/app/(app)/contracts/new/page.tsx`, `frontend/app/(app)/contracts/page.tsx` | New `/contracts/new` page: type + role select, template summary, schema-driven form, preview, editable draft text, create draft. "New from template" link on `/contracts` for roles that can create. Existing upload dialog unchanged. | Company-facing creation workflow. |
| `backend/tests/test_template_drafts.py` | New tests: 5-template file checks, placeholders, choice by type/role/aliases, validation, deterministic render, role labels, DOCX -> parser -> clause extraction -> classifier for each template, HTTP templates/preview/403/201 draft with version+clauses+audit/edited text/409 duplicate/400 unknown field. | Phase 3 measurable outcomes. |
| `RECON.md` | Updated alembic head and Phase 3 status. | Keep recon current. |
| `scratch/check_template_classes.py`, `scratch/start_docker.ps1` | Diagnostic script for template classification; helper script to start Docker Desktop. | Local debugging only. |

Template pipeline results (from the test run, 5/5 template expected categories present):
- NDA: 11 clauses extracted (10 template clauses + intro), categories include confidentiality, term, definitions, governing_law, notices, entire_agreement, amendment, severability.
- MSA: 14 clauses extracted (13 template clauses + intro), categories include term, deliverables, payment_terms, intellectual_property, confidentiality, indemnification, limitation_of_liability, warranty, data_protection, termination, governing_law, notices, entire_agreement.
- SOW: 13 clauses extracted (12 template clauses + intro), categories include deliverables, milestones, acceptance, payment_terms, change_control, intellectual_property, confidentiality, warranty, term, limitation_of_liability, governing_law, notices.
- Vendor: 13 clauses extracted (12 template clauses + intro), categories include term, warranty, payment_terms, insurance, compliance, confidentiality, intellectual_property, indemnification, limitation_of_liability, termination, governing_law, notices.
- Service: 15 clauses extracted (14 template clauses + intro), categories include deliverables, service_levels, data_protection, payment_terms, term, auto_renewal, confidentiality, intellectual_property, limitation_of_liability, termination, indemnification, governing_law, notices, entire_agreement.

Test counts:
- Before Phase 3: `319 passed, 24 skipped`.
- After Phase 3 (no `DATABASE_URL` export): `337 passed, 30 skipped`.
- New test file with `DATABASE_URL`: `24 passed` (incl. 6 HTTP/DB tests).
- `test_schema_indexes_db.py` with `DATABASE_URL`: `1 passed`.
- `npm run build`: passed; `/contracts/new` route generated.
- Live DB after migration: head `0022_template_draft_fields`, 90 contracts, 0 probe draft contracts left, 5 template rows linked (`nda_standard`, `msa_standard`, `sow_standard`, `vendor_standard`, `service_standard`), 3 `contract.draft_create` audit rows from the tests remain (audit trail is append-only), 24 probe users `draft-probe-*@example.com` stay (same pattern as Phase 2).
- No git command was run. UI `/contracts/new` was not viewed in a browser; check it before the demo.

### Phase 4 - CRM-lite organizations, contacts and optional Zoho adapter (done 2026-12-17)

| File | What | Why |
|---|---|---|
| `backend/alembic/versions/0023_crm_lite.py` | New additive migration 0023; applied to live DB (`alembic current` = `0023_crm_lite`). Creates `organizations` (unique company+name, indexed `company_id`, `name`) and `contacts` (indexed `organization_id`). Adds nullable indexed `contracts.organization_id` and `contracts.primary_contact_id` with ON DELETE SET NULL. | CRM-lite address book linked to contracts; existing contracts stay unlinked. |
| `backend/app/models/models.py` | New `Organization`, `Contact` models; `Contract.organization_id`, `Contract.primary_contact_id` plus `organization`/`primary_contact` relationships. | ORM for Phase 4. |
| `backend/app/schemas/schemas.py` | `ContractCreate`/`ContractUpdate` accept `organization_id`, `primary_contact_id`; `ContractOut` returns IDs plus `organization_name`, `primary_contact_name`. | Contract link fields. |
| `backend/app/api/v1/contracts.py` | New `_resolve_org_contact` helper: same-company check, contact-must-belong-to-organization check, contact-only sets organization. Applied to `POST /contracts`, `PATCH /contracts/{id}` (changing organization clears old contact when needed; audit `contract.organization_link`), `POST /contracts/upload` form fields. `_enrich_contract_out` fills organization/contact names. | Validated links and explicit link audit. |
| `backend/app/api/v1/organizations.py`, `backend/app/main.py` | New `/organizations` router: list (search/type, contact/contract counts), create, detail (organization + contacts + visible contracts + obligations), update, nested contact create/update, `POST /organizations/{id}/zoho-sync`. Read scoped by company for all authenticated users; write for `admin`, `legal`, `manager`, `contract_user` (403 for other roles). Audits `organization.create`, `organization.update`, `contact.create`, `contact.update`, `organization.zoho_sync`. | CRM-lite API with role checks, company scoping and audit. |
| `backend/app/services/integrations/__init__.py`, `zoho.py` | New optional Zoho adapter, off by default. Disabled returns `status=disabled`, `network_called=false` and deterministic mock payload; enabled without config returns `not_configured`; only enabled+configured calls the injected transport. No credentials in code. | Optional integration with no required network call. |
| `backend/app/core/config.py`, `.env.example` | New `ZOHO_ENABLED=false`, `ZOHO_API_BASE_URL`, `ZOHO_CLIENT_ID`, `ZOHO_CLIENT_SECRET` names only (empty values). | Configuration switches; no secrets. |
| `frontend/app/(app)/organizations/page.tsx`, `frontend/app/(app)/organizations/[id]/page.tsx` | New organization list (search, type filter, create) and detail page (edit, contacts with primary toggle, linked contracts, obligations, optional Zoho sync result box). | CRM-lite UI. |
| `frontend/components/Sidebar.tsx`, `frontend/lib/types.ts` | "Organizations" nav item for admin/legal/manager/executive/contract_user; contract type gains organization/contact fields. | Navigation and types. |
| `frontend/app/(app)/contracts/page.tsx`, `frontend/app/(app)/contracts/[id]/page.tsx` | Upload dialog adds optional organization and primary contact selects. Contract detail shows organization/contact and lets owner/legal/admin change the links. | Link contracts to organizations from the UI. |
| `backend/tests/test_crm_lite.py` | New tests: Zoho disabled/not-configured/fake-transport (4 pure), HTTP org/contact CRUD with audit and duplicate 409, validation, forbidden roles 403 + read allowed, contract link validation (wrong contact 400, cross-company 403, contact-only auto-link, org change clears contact), org detail contract/obligation visibility (owner vs legal), link audit rows, Zoho sync endpoint off (no network, no external id written, audit row). | Phase 4 measurable outcomes. |
| `RECON.md` | Updated alembic head, migration list and Phase 4 status. | Keep recon current. |

Decisions recorded:
- Organization/contact write roles: `admin`, `legal`, `manager`, `contract_user`. `executive`, `finance` and `compliance_security` can read within their company but get 403 on writes.
- Contact must belong to the organization. Changing organization on a contract without naming a contact clears the old contact if it belongs to another organization.
- External counterparty portal is still future work (not built).
- Zoho sync in the disabled/mock path writes nothing to the organization row.

Test counts:
- Before Phase 4: `337 passed, 30 skipped`.
- After Phase 4 (no `DATABASE_URL` export): `341 passed, 35 skipped`.
- New test file with `DATABASE_URL`: `9 passed` (4 pure + 5 HTTP/DB; pure-only run `4 passed, 5 skipped`).
- `test_schema_indexes_db.py` with `DATABASE_URL`: `1 passed`.
- `npm run build`: passed; `/organizations` and `/organizations/[id]` routes generated.
- Live DB after migration: head `0023_crm_lite`, 90 contracts, 0 organizations, 0 contacts, 0 probe contracts/orgs left, 20 probe users `crm-probe-*@example.com` stay (same pattern as earlier phases).
- No git command was run. UI pages `/organizations`, `/organizations/[id]`, `/contracts/new` and the changed contract pages were not viewed in a browser.

### Phase 5 - filename clue with validation (done 2026-12-17)

| File | What | Why |
|---|---|---|
| `backend/app/services/filename_clues.py` | New pure deterministic module. Parses extension/stem for type keywords (NDA, MSA, SOW, vendor, service; longest non-overlapping phrase wins, ambiguous keywords give no single type), residual company candidates (split on `vs`/`and` etc.), ISO/compact/year-month/year dates. Compares with selected type/company and optional first-1500-character text preview. Returns per-field and overall `agrees`/`disagrees`/`unknown` with reasons, rules used and qualitative confidence. Always `applied=false`, `read_only=true`; no ML/LLM, no persistence. | Explainable filename hint that never overrides the user. |
| `backend/app/api/v1/contracts.py` | New `POST /contracts/filename-clue` (`FilenameClueRequest` + `filename_clue`). Requires existing `contract:create` capability (403 for other roles); validates filename extension and optional size with `validate_upload` (same limits as upload); takes optional selected type/company and text preview; no `get_db` dependency, no storage, no audit row. | Read-only clue API with same validation as upload. |
| `frontend/components/FilenameClueCard.tsx` | New reusable read-only clue card: overall status, suggested type/company/date, three check rows with reasons, and a visible "Not applied" note. | Show hints in both create flows. |
| `frontend/app/(app)/contracts/page.tsx` | Upload dialog sends filename, size, selected type, selected company (linked org or counterparty) and text preview for plain-text files to the clue endpoint; shows `FilenameClueCard`. Effect never calls `setForm`. | Read-only hint in upload dialog. |
| `frontend/app/(app)/contracts/new/page.tsx` | Adds optional reference document file input for the clue (file not saved), sends filename/size/selected type/counterparty name/text preview, shows `FilenameClueCard`. Effect never changes contract type or fields. | Read-only hint on template draft page. |
| `backend/tests/test_filename_clues.py` | New tests: parsing basics/phrases/misleading/no-type/short dates/multi-company/text window; comparison agree/disagree/unknown, wrong dates, multi-company, text comparison, no override; 24-filename corpus with printed counts; endpoint auth 403, bad extension/size 400, empty filename 422, selection kept, text preview, static check that frontend clue effects do not set form fields; DB test proves no contract or audit row is added. | Phase 5 measurable outcomes. |
| `RECON.md` | Added Phase 5 row and marked filename clue implemented. | Keep recon current. |

Decisions recorded:
- Filename clues are heuristic text only. A name with multiple type keywords (for example `NDA_vendor_msa_2025.pdf`) gives `unknown` with an ambiguity reason, not a guessed type.
- A company name compares by exact normalized tokens or contiguous token subset (`Acme` matches `Acme Corp`). Multi-company names split on `vs`, `versus`, `and`, `between`, `with`.
- Dates: full ISO/compact date > year-month > year. Filename date vs text date agrees on any overlap at the known precision.
- With no selected company, a text preview is used: candidate mention in the preview agrees; no mention disagrees. With a selected company, the filename candidates are compared with the selection.
- The endpoint is read-only and needs no audit row; when the user later creates the contract, the existing create/draft audit covers it. No file is stored by the clue path.
- Text preview is optional. The UI sends first 1500 characters for plain-text files; PDF/DOCX uploads compare filename clues with the selected type/company only.

Test counts:
- Before Phase 5: `341 passed, 35 skipped`.
- After Phase 5 (no `DATABASE_URL` export): `369 passed, 36 skipped`.
- New test file with `DATABASE_URL`: `29 passed` (28 pure/HTTP + 1 DB no-side-effect test; pure-only run `28 passed, 1 skipped`).
- 24-filename corpus overall counts from the actual test run: `agrees=13`, `disagrees=8`, `unknown=3` (includes misleading `NDA_vendor_msa_2025.pdf` unknown, `Contract_2025_final.pdf` unknown, wrong date disagree, wrong selected type disagree, multi-company agree and disagree).
- `npm run build`: passed; `/contracts` and `/contracts/new` routes built.
- No schema migration in Phase 5; alembic head stays `0023_crm_lite`. DB test confirmed no contract or audit row is added by the clue endpoint.
- No git command was run. The clue card and changed pages were not viewed in a browser; check the upload dialog and `/contracts/new`.

### Phase 6 - synthetic demo data and badges (done 2026-12-17)

| File | What | Why |
|---|---|---|
| `backend/alembic/versions/0024_synthetic_flags.py` | New additive migration 0024; applied to live DB (`alembic current` = `0024_synthetic_flags`). Adds `is_synthetic` boolean (default false) to `contracts` and `approvals`. Existing flags on `company_profiles`, `organizations`, `contacts` and `contract_templates` stay. | Clear synthetic data marker; existing rows stay false. |
| `backend/app/models/models.py`, `backend/app/schemas/schemas.py`, `backend/app/api/v1/templates.py`, `backend/app/api/v1/organizations.py` | `Contract.is_synthetic`, `Approval.is_synthetic`; `ContractOut.is_synthetic`; `TemplateOut.is_synthetic`; organization detail contract rows include `is_synthetic`. Validators treat ORM `None` as `false` so existing template/contract response tests stay green. | Expose synthetic flags to the UI without changing existing rows. |
| `backend/scripts/seed_synthetic_demo.py` | New deterministic seeder (`FIXED_SEED=20261217`, UUID5 IDs, no deletes, no network/LLM). Creates 5 `[SYNTHETIC]` company profiles, 10 organizations + 10 contacts, 5 templates (`synthetic_demo_*`), 20 contracts (`SYN-DEMO-001..020`) across 4 company roles and 5 types, and 5 approval scenarios. Uses the real workflow engine (`start_workflow` + `decide`) and real risk detector with Phase 1 mitigation content; appends audit actions. | Repeatable viva data with exact counts and marked rows. |
| `frontend/components/SyntheticBadge.tsx` | New amber badge ("Synthetic demo data") reused across pages. | One visible marker for synthetic rows. |
| `frontend/app/(app)/contracts/page.tsx`, `contracts/[id]/page.tsx`, `organizations/page.tsx`, `organizations/[id]/page.tsx`, `settings/company/page.tsx`, `frontend/lib/realtime.ts`, `frontend/lib/types.ts` | Badge beside synthetic contract titles, organization names, contacts, synthetic templates in the upload dialog/template list, and synthetic company profile heading; optional `is_synthetic` types. | Users and examiners can see which rows are synthetic. |
| `backend/tests/test_synthetic_seed.py` | New tests: exact seed sizes/specs, role/type coverage, scenario actions/comments, deterministic IDs; DB tests for exact counts, rerun with 0 created and no duplicates, every seeded row flagged synthetic, 5 scenario states/comments, default-company visibility, risk mitigation fields, obligations, API `is_synthetic` flags, renewals/audit data, badge usage. | Phase 6 measurable outcomes. |
| `DEMO.md` | New click-by-click viva walkthrough: local seed commands, logins, organizations, template draft, risk blocks, pre-seeded rejection and change request plus live Legal decision, activation, obligations, renewal, audit, final checks. | Examiner-ready step list using actual routes/labels. |
| `RECON.md` | Updated alembic head to `0024_synthetic_flags`, migration range and Phase 6 row. | Keep recon current. |

Decisions recorded:
- Synthetic operational rows use the existing default company `00000000-0000-0000-0000-000000000001`, so the existing demo logins can see them under service-layer company scoping.
- The 5 synthetic company profiles are separate scenario profiles with `default_role` covering `supplier`, `service_provider`, `customer` and `purchaser`; company roles are data attributes only, not login roles.
- The 10 counterparties are 10 organizations with 1 primary contact each (10 contacts); every row is marked synthetic.
- Only the 5 approval scenario contracts have approval chains (20 steps total) and risk findings (7 each from the real detector). Other 15 contracts have versions and extracted clauses; active/approved contracts have 3 obligations each.
- The seed never deletes or resets rows. If a seeded scenario is changed during a demo, rerun the seed does not undo it.

Test counts:
- Before Phase 6 (no `DATABASE_URL` export): `369 passed, 36 skipped` (recorded at Phase 5 end).
- After Phase 6 (no `DATABASE_URL` export): `376 passed, 41 skipped`.
- New test file with `DATABASE_URL`: `13 passed` (7 pure + 6 DB/HTTP); with `tests/test_schema_indexes_db.py` together: `14 passed`.
- `npm run build`: passed; all 25 static and dynamic routes built.
- Live seed: first run created `company_profiles=5, organizations=10, contacts=10, templates=5, contracts=20, approval_scenarios=5`; second run created all zeros; counts stayed 20 synthetic contracts on 5 scenario contracts, 10 orgs, 10 contacts, 5 templates, 5 company profiles, 20 synthetic approvals.
- No git command was run. UI pages were not viewed in a browser; check the synthetic badges on `/contracts`, a contract detail, `/organizations`, an organization detail, the upload dialog template list, `/settings/company`, and follow `DEMO.md`.

### Phase 7 - Zoho official documentation study (done 2026-12-17)

| File | What | Why |
|---|---|---|
| `ZOHO_REFERENCE.md` | New research document based only on official Zoho CRM and Zoho Contracts help pages. Source index has 17 URLs, each accessed 2026-12-17. Covers accounts/contacts model, template-based contract creation, approvals, obligations and renewals. Includes "ideas worth adopting", "ideas we skip and why", and missing-page limits. States that no official page was found for a native CRM Contracts module or Quote-to-Contract path. | Phase 7 research deliverable with traceable sources. |
| `RECON.md` | Marked Phase 7 study implemented and recorded its scope and limits. | Keep recon current. |

Decisions recorded:
- Research uses official `help.zoho.com` pages only. No third-party blogs or vendor comparisons were used.
- No code, API call, credential or integration was added. The existing Zoho adapter stays off by default.
- Adoption ideas focus on contract-contact roles, reusable clause library with standard/alternative language, configurable approval routing by contract type, obligation delegation/recurrence, renewal state model/letter and contract-type renewal rules.
- Skip list includes full CRM sales suite, CRM approval engine features, parallel approvals now, Zoho Writer/Word editing, Zoho Sign, external negotiation portal, live CRM sync, fully automatic evergreen renewal, paid-plan obligation dependency, a deal object, and all 14 built-in contract types.

Test counts:
- Phase 6 end: `376 passed, 41 skipped` without `DATABASE_URL`; `14 passed` with `DATABASE_URL` for `test_synthetic_seed.py` + `test_schema_indexes_db.py`.
- Phase 7: no backend or frontend code changed. Full backend suite rerun: `376 passed, 42 skipped`.
- No git command was run. `ZOHO_REFERENCE.md` is documentation only; no UI or app behavior changed.

### Updated verified data document (done 2026-12-17)

| File | What | Why |
|---|---|---|
| `Paper302_Verified_Data_2026-12-17.docx` | New 15-section, 25-table Word data book. Updates the 2026-12-09 book with the revision pass and company phases 1-7: current test counts, route/table/migration counts, live DB snapshot, synthetic seed counts, enforcement/audit/ML results, Zoho study, stale values, limits, commands. | User asked for updated data in depth in a Word doc. |
| `scratch/build_updated_data_doc.py` | Builder script for the Word file (python-docx). | Keep the document reproducible. |

No application code, schema or data changed. Full backend suite rerun for the document (no `DATABASE_URL`): `376 passed, 42 skipped` in 14.84 s. Live DB snapshot read on 2026-12-17. No git command was run.

### Revision pass follow-up F1-F8 (2026-12-18)

Backup: `../CLM_backup_2026-12-18` (created by `scratch/backup_clm_2026-12-18.ps1`; excludes `.env`, secrets, `node_modules`, `.venv`). Baseline before these tasks: `376 passed, 42 skipped, 22 warnings`. No git init or commit was run. (One bare `git status` was run by mistake during final checks; it made no changes.)

#### Task F1 - reject / changes_requested comment enforced in the database

| File | What | Why |
|---|---|---|
| `backend/alembic/versions/0025_approval_comment_required.py` | Additive migration replacing `enforce_approval_transition()` so a final decision `rejected` or `changes_requested` needs a non-empty trimmed `approvals.comments`. Live DB upgraded to `0025_approval_comment_required`. | Trigger-only configuration B let this one attack through. |
| `backend/tests/test_approval_trigger_db.py`, `backend/tests/test_approval_http.py` | Static migration tests and live SQL checks; HTTP test `test_reject_and_change_request_require_comment`. | Prove direct SQL and API paths both refuse empty comments. |
| `backend/scripts/enforcement_ablation.py` | Notes updated for 0025; re-run on disposable `contracts_ablation` upgraded to head. A 14/30, B 30/30 (was 29/30), C 15/30, D 30/30, controls 5/5 allowed. | Refresh evidence. |
| `results/enforcement_ablation.json`, `results/task-r1-enforcement/README.md`, `results/task-1.1-trigger/enforcement.json` + README | Refreshed ablation and raw-SQL probe outputs (21/21). | Evidence files match the new trigger. |

#### Task F2 - calibrated linear SVM on the same 29 labels (candidate only)

| File | What | Why |
|---|---|---|
| `backend/scripts/task_f2_svm_29label.py` | Trains `LinearSVC(C=0.5, class_weight=balanced)` inside `CalibratedClassifierCV(method=sigmoid, cv=3)`, same TF-IDF features, same train+dev (43,287 rows), same fallback/threshold rule. Evaluates 12-label and 29-class protocols, McNemar/Wilson, threshold table 0.30-0.70, weak classes, latency, calibration. | Fair comparison with the served 29-label model. |
| `backend/ml/models/cuad_clause_model_svm_calibrated.joblib` | Candidate artifact (20 MB). Served artifact untouched. | Candidate alongside the served model. |
| `results/task-f2-ml/` (`metrics.json`, `README.md`, `RECOMMENDATION.md`, 2 prediction jsonl) | 29-class: SVM 0.9147 vs served 0.9098 (p=0.0097). 12-label strict: 0.787 vs 0.799 (p=0.1416); aligned 0.854 vs 0.859 (p=0.5510). Weak classes F1: non_compete 0.560->0.652, warranty 0.627->0.640, exclusivity 0.742->0.643. Threshold 0.45: candidate coverage 0.836, accepted 0.905, fallback 0.852; served 0.838 / 0.9057 / 0.852. Median 10.583 vs 10.122 ms/clause; fit 180.8 s. | Recommendation: **do not switch yet**; keep `CLAUSE_MODEL=served`. |
| `backend/app/core/config.py`, `backend/app/services/ai/ml_clause_classifier.py` | `CLAUSE_MODEL=served|svm_calibrated` (default `served`), `CLAUSE_SVM_MODEL_PATH`; missing/unknown choice falls back to served. | Select candidate by config only. |
| `backend/tests/test_clause_model_switch.py` | 8 tests: default served, candidate load and 29 labels, calibrated probabilities, threshold uncertain/send-to-human behaviour, fallbacks. | Prove the switch and approval behaviour. |

#### Task F3 - real screens in a browser

| File | What | Why |
|---|---|---|
| `backend/scripts/capture_ui_task_f3.py`, `backend/tests/test_ui_smoke.py` | Playwright capture at desktop width for 10 pages/dialogs plus 10 smoke tests (skipped unless `UI_SMOKE=1`). | Evidence and regression smoke checks. |
| `results/task-f3-ui/` | 10 screenshots + `report.json`. All 10 target pages had 0 console errors; only `[login]` favicon 404. | Real UI evidence. |
| `frontend/lib/realtime.ts`, `frontend/components/NotificationCenter.tsx` | Send `?token=` on `/ws/notifications` and `/ws/contracts` WebSocket URLs. | Removed 401/403 WebSocket console errors. |
| `frontend/components/RiskFindingsPanel.tsx` | Header wraps (`flex-wrap`, `min-w-0 max-w-full`). | Header overlap in compact panel. |
| `frontend/app/(app)/organizations/page.tsx`, `contracts/page.tsx`, `audit/page.tsx`, `frontend/app/customer/contracts/page.tsx` | Search icon `!pl-9` (and audit `!py-2`) so icon does not overlap text. | Padding utility did not apply. |
| `frontend` build (`npm run build`) and `UI_SMOKE=1` run | Build passed; targeted smoke file `10 passed in 39.46s`. | Verify fixes. |

#### Task F4 - database-enforced company isolation (covered subset, opt-in)

| File | What | Why |
|---|---|---|
| `backend/alembic/versions/0026_tenant_rls.py` | Creates role `clm_app` NOLOGIN NOSUPERUSER NOBYPASSRLS, grants DML on covered tables, enables RLS on 18 tables with policy `tenant_company_isolation` keyed on `NULLIF(current_setting('app.company_id', true), '')::uuid`. Applied to disposable `contracts_tenancy`, then to live DB (additive; default off; owner still bypasses). | Database-level company isolation for the covered subset. |
| `backend/app/core/config.py`, `backend/app/db/session.py`, `backend/app/api/deps.py` | `DB_TENANT_RLS=False` default, `APP_DATABASE_URL`; `resolve_database_url()`, request-scoped ContextVar and `set_config('app.company_id', ..., true)` in transaction; request company bound from current user. | Switchable app role with per-request company setting. |
| `backend/scripts/tenant_rls_attack.py`, `results/task-f4-tenancy/matrix.json` + `README.md` | 15 attacks: owner_default 0/15 blocked, app_role_rls_off 0/15 blocked, app_role_rls_on 15/15 blocked; fail-closed 0 rows; 5/5 legitimate controls allowed. Lists covered (18) and uncovered tables. | Attack proof and honest scope. |
| `backend/tests/test_tenant_rls_migration.py` | 6 static tests + switch tests + live catalog test (only with `DATABASE_URL`): 12 passed with `DATABASE_URL`. | Guard the migration and switch. |
| Safety note | Full test suite parity with `DB_TENANT_RLS=on` is NOT achieved. Uncovered: `approval_workflows`, `audit_anchors`, `audit_log`, `contract_templates`, `customer_organizations`, `customer_profiles`, `qa_sessions`, `risk_playbook_policies`, `users`. Do not call the system "tenant-isolated". | Honest limits. |

#### Task F5 - clean demo database

| File | What | Why |
|---|---|---|
| `backend/scripts/make_demo_db.py` | Creates/rebuilds only `contracts_demo*` (`--recreate` drops only that disposable DB), migrates to head, runs `seed.py`, `seed_synthetic_demo.py`, then runs the risk analysis (`analyze_clauses` + `persist_findings`) on the 15 synthetic contracts without findings (30 findings created; 5 scenario contracts already had seeded findings). Saves counts. | Clean demo and citable counts; live DB untouched. |
| `results/task-f5-demo-counts.json` (+ run log `results/task-f5-demo_run.log`) | Clean `contracts_demo`: 27 contracts (20 synthetic), 10 organizations, 10 contacts, 6 company profiles, 8 templates, 3 workflows, 26 contract versions, 211 clauses, 77 risk findings (65 on synthetic contracts, all open), 24 approvals, 49 obligations, 13 notifications, 79 audit entries (50 synthetic), 10 users. | Re-measured counts on clean DB. |

#### Task F6 - signed external audit anchor

| File | What | Why |
|---|---|---|
| `backend/scripts/export_signed_anchor.py` | Reads audit head/count/db anchor and writes a signed JSON-lines anchor file outside the DB (HMAC-SHA256 with `AUDIT_ANCHOR_KEY`); refuses missing key or key equal to `AUDIT_HMAC_KEY`. | Repeatable external anchor. |
| `backend/scripts/verify_anchor_standalone.py` | Standalone `verify_anchor_file` check with no application imports: format, signature, order, optional DB compare (anchored hash, live count, optional full chain recompute). | Auditor can check without application code. |
| `backend/scripts/anchor_tamper_test.py`, `results/task-f6-anchor/` | Against disposable `contracts_demo`: clean anchor valid; tail deletion detected (anchored entry 79 missing; count 78 vs 79); rewrite of entry 2 plus recomputed chain detected (anchored hash mismatch); DB rebuilt after test. Demo key only. | End-to-end tamper test. |
| `docs/AUDIT_ANCHOR_PROCEDURE.md` | Frequency, storage, key custody, commands, protections and limits. | Operational procedure. |
| `backend/tests/test_external_anchor_export.py` | 8 unit tests (sign/verify, tamper, wrong key, refusal cases, no app imports in verifier). | Guard the anchor code. |
| `results/audit_tamper_matrix.json`, `results/task-r2-audit/README.md` | Re-run `scripts/audit_tamper_matrix.py` (exit 0). | Refresh matrix. |

#### Task F7 - human studies guide

| File | What | Why |
|---|---|---|
| `results/HUMAN_STUDIES_GUIDE.md` | Plain-language guide: who (2 non-author reviewers; 5-8 volunteers), time, step-by-step, exact scoring/analysis commands, single-annotator rule (single-annotator labels, no kappa; `--reviewer2` omitted), <5 volunteers rule (exploratory, counts only, no significance), consent/instruction paragraph, kit check results. | Make the two human studies easy to run; nothing filled in or invented. |
| `backend/scripts/analyze_decision_study.py` | `--self-test` now runs without requiring `--records` (defaults scenarios path). | Self-test command in guide works. |

#### Task F8 - refreshed numbers and data book section

| File | What | Why |
|---|---|---|
| `PAPER_NUMBERS_AUDIT.md` | Updated with F1-F6 numbers; stale values marked retired (0.945@63.3%, 206 passed, 9 indexes, "18 of 20", "tenants isolated"); two latency numbers kept separate. | Keep the audit current. |
| `reproduce/` | Updated versions/head/seed/scripts tables, new scripts 12-17, data sources. | Repro commands for new evidence. |
| `Paper302_Verified_Data_2026-12-18.docx` | Copy of the 2026-12-17 data book with new final section "Changes since 2026-12-17" (final test counts and F1-F8 changes). Old file untouched. | New data book section. |
| `DEMO.md` | Added clean demo database section (`scripts/make_demo_db.py`, counts, commands). | Document the demo DB script. |

Test counts after F1-F8 (no `DATABASE_URL` export): `405 passed, 54 skipped, 22 warnings in 21.43s` (baseline `376 passed, 42 skipped`). Skipped include the 10 UI smoke tests (need `UI_SMOKE=1`) and DB-only tests. With `DATABASE_URL` for targeted files: `test_approval_trigger_db.py` + `test_approval_http.py` 16 passed; `test_tenant_rls_migration.py` 12 passed; `test_external_anchor_export.py` + `test_clause_model_switch.py` 16 passed. `UI_SMOKE=1` test file: 10 passed. Frontend `npm run build`: passed. No git init or commit was run.

## Task H - real SEC EDGAR contract study (2026-12-18)

Backup made before work: `../CLM_backup_2026-12-18_b` (excludes `.env`, keys, `node_modules`, `.venv`). No git command was run. Study database only: `contracts_realstudy` (disposable, rebuilt by `h_real_setup_db.py --recreate`). The live DB `contracts` was not used.

| File | What | Why |
|---|---|---|
| `backend/scripts/h_real_collect.py`, `results/task-h-real/manifest.csv`, `collection_summary.json`, `rejected_candidates.jsonl`, `results/task-h-real_collect.log` | EDGAR full-text search over EX-10 exhibits (8-K/10-K/10-Q, 7 year windows), cached downloads, >= 0.22 s between requests, User-Agent from `SEC_USER_AGENT` or `scratch/sec_user_agent.txt` (not in scripts), seed 20261218, max 2 per CIK. Type guess from heading lines + joined heading block, rejecting amendments, severance, offer letters, non-compete, asset purchases, etc. CUAD overlap by sha256 or difflib >= 0.85 after 5-gram prefilter; detector self-test stored. | 60 real contracts: 10 per guessed type (nda, services, supply_purchase, license, employment_consulting, lease_other), 57 companies, 7 years, htm 54/txt 5/pdf 1, 2,410,846 chars, median 11 pages; 0 CUAD drops, 0 parse failures, 898 title rejects, 31 filename rejects, 0 network errors. |
| `backend/scripts/h_real_setup_db.py`, `results/task-h-real_setupdb.log` | Creates/recreates only `contracts_realstudy`, migrates to head, runs `scripts/seed.py`. Run with the study chain key so seed and runtime audit entries use the same HMAC key. | Isolated study database. |
| `backend/scripts/h_real_pipeline.py`, `results/task-h-real/operational_contracts.json`, `operational.json`, `results/task-h-real_pipeline.log` | Logs in as `requester@acme.io`, uploads each manifest file via `POST /api/v1/contracts/upload` (`auto_detect_ai=true`, `contract_type=auto_detect`, company role alternating supplier/purchaser), polls `GET /api/v1/contracts/{id}` until done, reads clauses/findings from the study DB. | 60/60 uploaded and COMPLETED; median total 3.426 s, p90 8.012 s, max 26.021 s; 956 pages (median 10.5, max 137); 3,156 clauses (median 35.5, max 350); 2,146 needs_review (68.0%); label source hybrid 1,926 / ml 1,230; 208 findings (medium 94, high 87, low 27, critical 0), 66 with mitigation (31.7%); no failures. |
| `backend/scripts/h_real_cuad_compare.py`, `results/task-h-real/cuad_vs_real.json`, `results/task-h-real_cuad_compare.log` | CUAD test (1,000 clauses) vs 3,156 real clauses: length, vocabulary, served confidence, four classifiers (served, svm_calibrated, hybrid, prototype) agreement (NOT accuracy), threshold sweep 0.30-0.70. | Median length 426 vs 373.5 chars (67 vs 54.5 words); p90 1,471.5 vs 642.1 chars; unseen token occurrences 7.46% vs 5.81%; served median confidence 0.6605, 29.02% below 0.45, 43.03% `other`, 26.05% on the 11 mapped labels; coverage at 0.45: 39.04% real vs 62.3% CUAD; served vs svm agreement 0.8758 (kappa 0.846), served vs hybrid 0.1946, served vs prototype 0.1119; CUAD test accuracy served 0.799, svm 0.787, hybrid 0.323, prototype 0.217. |
| `backend/scripts/h_real_build_kit.py`, `h_real_score_kit.py`, `results/task-h-real/human_kit/` | Blind kits: 200 clauses stratified by served label (15 per mapped label, 36 other, 2 rows filled from wider pool; 132 low-confidence/needs_review), two blank annotator copies, separate `clause_predictions.csv`, `label_definitions.md` (11 labels + other + unclear), guide with time estimate (about 2.5 h clauses, 40 min findings); 40 findings (all with mitigation) sheet; scorer prints "no labels filled" on blank sheets, otherwise accuracy, macro-F1, per-label recall, Cohen's kappa per classifier, inter-annotator kappa, counts/% with Wilson 95% intervals (spot check, not a precision measurement). | Human labels are blank; no labels invented. |
| `backend/scripts/h_real_governance.py`, `results/task-h-real/governance.json`, `results/task-h-real/external_anchor/`, `results/task-h-real_governance.log` | 10 real contracts: submit, 4-step workflow (legal, manager, finance, compliance_security), 8 full approvals, 1 rejection with comment, 1 change request with comment, 12 concurrent decisions on one active step; recomputes the audit chain; exports a signed anchor with a separate study anchor key and verifies it with `verify_anchor_standalone.py`. | 32 approved, 1 rejected, 1 changes_requested, 0 pending; 8 approved/1 rejected/1 changes_requested contracts; concurrent: 1x 200, 11x 400 ALREADY_DECIDED; 417-entry chain valid (head `daf7b436...17c4`); anchor file `audit_anchor_20261218T193837Z_seq417_n417.jsonl`; standalone verifier exit 0 VALID. Study keys only (`h-realstudy-audit-chain-key-2026`, `h-realstudy-external-anchor-key-2026`), different from each other. |
| `results/task-h-real/README.md`, `STUDY_SUMMARY.md` | File map, method, results, limits, paste-ready sentences and one small table using only measured values. | Evidence trail. |
| `reproduce/18_real_collect.sh` ... `23_real_check_outputs.sh`, `backend/scripts/h_real_check_outputs.py`, `reproduce/README.md`, `reproduce/data_sources.csv` | Repro scripts and data sources for Task H; check script verifies required files, 60 rows 10x6, blank human-label cells. | Re-run and integrity check. |

Notes and limits:
- Title filtering was tightened after wrong types were found (severance, offer letters, non-compete, amended, asset purchase). Final manifest checked row by row: 0 rows fail the filter.
- Audit chain: the first governance run mixed an unkeyed seed chain with a keyed runtime chain and failed recomputation; the study DB was rebuilt and the pipeline and governance runs repeated with the same study chain key. The discarded run is not in `governance.json`.
- No accuracy on real contracts; agreement is not accuracy; EDGAR-only, English-only, small sample, type is a title-based guess, timings from one machine with heuristic analysis.
- No pytest test was added or run for Task H; scripts were checked with `python -m py_compile` and by the real runs listed above.

## Paper document (2026-12-19)

| File | What | Why |
|---|---|---|
| `Paper302_Full_Project_Document_2026-12-19.docx` (builder: `scratch/build_paper_document.py`) | Full project document for the paper: system design, all measured values, Task H real-contract study, 13 insights, retired values, evidence map, ready paper text, open items. Checked by reopening: 49 headings, 25 tables, 213 table rows. | Single paper-facing data book. |
| `Paper302_Updated_Values_2026-12-19.docx` (builder: `scratch/build_updated_values_doc_2026-12-19.py`) | Short current data book: project details and stack, verified 19 December values (tests 426 passed / 54 skipped, clause intelligence, Task H), the four reconciled values with old value / current value / one-sentence reason, Task I change states, protocol labels, evidence index, limits. Checked by reopening: 18 headings, 13 tables. Values come from `results/task-i-reconcile/01..04` (rerun 2026-12-19 17:19) and `results/task-i-fullsuite.log`. | Replaces the conflicting values with the current ones in one paper-facing document. |

## Task I revision after review (2026-12-20)

| File | What | Why |
|---|---|---|
| `Paper302_Updated_Values_2026-12-19.docx` (builder `scratch/build_updated_values_doc_2026-12-19.py`) | Revised data book: static counts 25 tables / 153 route entries (150 HTTP, 3 WebSocket) / 134 paths; paper contract type named v2 (0.520) and served v3-cuad (0.740, 0.735 without the duplicate); segmentation text and insight fixed (median 551 chars, F1 0.667 to 0.746, precision falls); one 75-contract split with 74 clause-unit contracts; liability before/after counts; mitigation 66/208 to 208/208; fine segmenter CUAD and 60-contract results; UI browser check. Reopened: 19 headings, 13 tables, 49,824 bytes. | Fix the stale and over-strong statements found in review. |
| `backend/scripts/task_i_contract_type_leakage.py`, `results/task-i-reconcile/05_contract_type_leakage.json` | Leakage check: 0 contract-id overlap between test and train+dev; one CUAD contract appears twice (ADUROBIOTECH original in dev, "(1)" copy in test), predicted correctly; served accuracy 37/50 = 0.740 and 36/49 = 0.735 without that contract. | Answer the leakage question with evidence. |
| `backend/scripts/task_i_real_segmenter_eval.py`, `results/task-i-segmentation/real_segmenter_eval.json` | 60 real contracts, read-only: heading 3,055 clauses / 207 findings / 67.2% needs_review / 1.296 s median; fine 7,763 clauses / 317 findings / 71.4% needs_review / 2.546 s median. | Fine segmenter real-contract evaluation. |
| `backend/scripts/task_i_mitigation_coverage.py`, `results/task-i-mitigation/mitigation_coverage.json` | Read-only recheck on the 60 study contracts: 66/208 stored findings had a mitigation; current code gives 208/208 with all three blocks (106 policy-mapped, 102 generic). No row updated. | Mitigation coverage after the fix. |
| `backend/scripts/report_static_counts.py`, `results/task-i-reconcile/06_static_counts.json` | Counts from the live FastAPI app and SQLAlchemy metadata: 25 ORM tables, 153 route entries (150 HTTP, 3 WebSocket), 134 unique paths, 40 categories. | Replace the stale 24 tables / 130 endpoints. |
| `frontend/app/(app)/contracts/[id]/page.tsx` | Clause list: "Needs review (N)" toggle, priority order when on, priority badge and review reason text. Viewed in Chromium on contract f45dd7a5: 291 of 350 clauses, reason "The classifier confidence is below 0.45." Screenshots `results/task-i-ui/02-clauses-review-filter.png`, `03-clauses-needs-review-only.png`. `npm run build` passed (log `results/task-i-ui-frontend-build.log`). | Review burden UI. |
| `results/task-i-reconcile/liability_eval.json`, `liability_eval_rerun.log` | Re-run after the reader edit: 15 uncapped-group spans 3 capped / 12 unclear; 93 cap-group spans 9 capped / 84 unclear; 0 findings with the analyzer on or off. | Before/after counts for the liability reader. |
| `results/task-i-segmentation/segmenter_eval.json` | CUAD heading vs fine: heading extraction recall 0.787, served doc-level P 0.748 / R 0.601 / F1 0.667; fine recall 0.637, served P 0.618 / R 0.941 / F1 0.746. | Segmentation evaluation. |
| `PAPER_NUMBERS_AUDIT.md` | Updated rows for extraction/fine, contract type versions and leakage, and static counts. | Keep the audit in line with the data book. |

Checks: scripts compile (`py_compile`); `npm run build` passed; doc reopened. No backend app code changed this turn, so the full backend suite was not re-run; last full suite: 426 passed, 54 skipped (`results/task-i-fullsuite.log`).

## Master project document (2026-12-20)

| File | What | Why |
|---|---|---|
| `Paper302_Master_Project_Document_2026-12-20.docx` (builder `scratch/build_master_doc_2026-12-20.py`, based on `build_paper_document.py`) | Deep paper-facing data book: purpose and scope; stack and architecture; core capabilities; roles and security; AI pipeline; migrations; all measured values (tests 426/54, enforcement ablation, audit matrix and overhead, CUAD clause values, extraction with fine segmenter, contract type v2/v3-cuad with leakage check, risk and liability, retrieval, load, RLS subset, demo DB, phases); new section 3.13 Task I pass (acceptance rules, fine segmenter CUAD and 60-contract comparison, liability before/after, mitigation 66/208 to 208/208, review filter, reconciled table); Task H deep study; 14 insights; retired values; evidence map; new 239-word abstract, Task I paragraph and Task H table; open items. Checked by reopening: 58 headings, 31 tables, 75,650 bytes. | Single in-depth document for updating the paper. |
| `PAPER_NUMBERS_AUDIT.md`, `CHANGES.md` | Earlier values and change log kept in line. | Traceability. |

Only the document builder was added. No application code changed. The document was reopened to check structure; it was not viewed in Word.

## Task I follow-up and paper update (2026-12-20)

| File | What | Why |
|---|---|---|
| `backend/scripts/task_i_liability_full_clause.py`, `results/task-i-reconcile/07_liability_full_clause.json`, `07_liability_full_clause.log` | New read-only script. Part A: CUAD Uncapped (15) and Cap On Liability (93) test spans (60+ chars) evaluated on the full heading-segmenter clause that contains each span (86 of 108 matched, 22 fallback): uncapped group read as uncapped 0/15 (capped 5, unclear 10); cap group capped 13/93 (unclear 80), grouped agreement 13/108 (0.120); 0 liability findings with the analyzer off or on. Part B: 60 real contracts parsed from the manifest, 3,055 clauses, 313 liability-related clauses (37 served `limitation_of_liability`, 297 body mention, 58 heading; overlap allowed): capped 3, capped_with_carve_outs 1, unclear 309, uncapped 0, conflicting 0; 0 liability findings off/on. | Fair test of the mentor's item 7: in the product the reader sees whole extracted clauses, not CUAD fragments. Result is still conservative on full clauses. |
| `backend/scripts/task_i_segmenter_eval.py` (edited), `results/task-i-segmentation/segmenter_eval.json` | Span filter now uses the 11 benchmark labels only (excludes renewal, auto_renewal, pricing), matching the paper protocol. Heading 654/832 = 0.786; fine 528/832 = 0.635 (one-clause containment artifact, windows split spans); document-level P/R/F1 unchanged (heading 0.748/0.601/0.667; fine 0.618/0.941/0.746). | Use one extraction set (74 contracts, 832 spans, 654 found); stop presenting 0.635 as worse extraction. |
| `backend/scripts/task_i_reconcile.py` (edited), `results/task-i-reconcile/01_extraction_document.json`, `reconcile_item1_rerun.log` | Same benchmark-label filter in `evaluate()`; added `--only` item selection and conditional summary. Item 1 rerun: 74 and 75 contract views both give 654/832 = 0.786; explanation now names the 33 extra spans in the 865 denominator. | Remove the 74-vs-75 and 681/865 ambiguity. |
| `scratch/capture_task_i_ui_more.py`, `results/task-i-ui/ui_review_filter_more.json`, `ui_review_filter_more.log`, screenshots `01b-`, `04-`, `05-clauses-review-filter-more.png` | Playwright (installed Chrome, headless) check of the Needs review filter on three study contracts: f45dd7a5 291/350 (270 priority badges), 560d6730 308/335 (288), 439f7e3b 80/123 (76); reason text on every filtered card; toggle off restores full list; one favicon 404 only. | Verify the review-filter UI on more than one contract. |
| `Paper302_Paper_Update_2026-12-20.docx`, `scratch/build_paper_update_2026-12-20.py` | New paste-ready submission update pack: trimmed 181-word abstract; transformer rows (SVM 2,000 0.844, LEGAL-BERT 0.847, DistilBERT 0.804); fixed threshold row; replacement ablation text (A 14/30, B 30/30, C 15/30, D 30/30, controls 5/5); real-contract study section; reconciled values table (654/832, 25 ORM vs 27 application tables, 106 policy-mapped / 102 generic); full-clause liability table; cut list; human evidence plan with times. 20 headings, 9 tables. | Manuscript .tex/PDF is still absent from the project; collects every paper edit in one file. |
| `Paper302_Master_Project_Document_2026-12-20.docx` (builder edited), `Paper302_Updated_Values_2026-12-19.docx` (builder edited) | Wording and values updated in both data books: one extraction set (654/832, 74 contracts), fine-recall artifact caveat, full-clause liability re-test and real-contract results, 106 policy-mapped / 102 generic wording everywhere, 25 ORM vs 27 application tables (28 with `alembic_version`), three-contract UI check, trimmed abstract, new 8.5 pointer to the update pack, human evidence time table. | Keep the data books consistent with the evidence and the paper update. |
| `PAPER_NUMBERS_AUDIT.md`, `results/task-r6-paper/REVISION_EDIT_PACK.md` | Added section 1.2 (Task I 20 Dec values), updated extraction and static-count rows; marked the 2026-12-16 edit pack as superseded. | Traceability; prevent use of the stale pack. |

Checks: scripts compile (`py_compile`); targeted Task I tests pass; the three docx files were reopened to check structure (master 59 headings / 32 tables; update pack 20 headings / 9 tables; values 19 headings / 13 tables); abstract word count 181. No application code changed, so the full backend suite was not re-run (last run: 426 passed, 54 skipped, 22 warnings in 24.74 s; results/task-i-fullsuite.log). The docx files were not viewed in Word. Backend/frontend dev servers used for the UI check were stopped afterwards; PostgreSQL/Redis/MinIO containers were left running.

## Review fixes: liability reader, mitigation map, full RLS (2026-12-20)

| File | What | Why |
|---|---|---|
| `backend/app/services/ai/liability.py` | Deterministic reader rewrite: better sentence splitting (decimals, newlines, abbreviations), broader cap wording (shall not exceed, aggregate liability, in no event exceed, limited to, amount greater than, capped at), exclusion-only damages, word amounts, named and specific carve-outs. New basis `stated_base` for limited to <base>. New finding type `liability_carve_outs` (P2, medium/high) from `enrich_liability_findings` for `capped_with_carve_outs`. Defaults and the analyzer flag are unchanged. | Read cap language that the old reader missed; surface caps with carve-outs. |
| `backend/scripts/task_i_liability_full_clause.py`, `results/task-i-reconcile/07_liability_full_clause.json`, `07_liability_full_clause.log` | Re-run: CUAD Uncapped Liability 15 spans -> capped_with_carve_outs 14, uncapped 1; strict grouped 1/15 (0.0667), carve-out-aware 15/15 (1.0); flagged analyzer off 0/15, on 15/15. CUAD Cap On Liability 93 -> capped_with_carve_outs 33, capped 24, unclear 36; grouped 57/93 (0.6129); flagged on 32/93. Real 313 liability clauses -> unclear 283, capped 19, capped_with_carve_outs 11; flagged off 0, on 11; cap-language subset 63 -> 17 capped, 9 carve-outs, 37 unclear. | Evidence for the reader change; no accuracy claim. |
| `backend/scripts/task_i_liability_eval.py`, `results/task-i-reconcile/liability_eval.json`, `liability_eval.log` | Flag set now includes `liability_carve_outs`. Re-run: Uncapped group 15 -> capped_with_carve_outs 10, unclear 4, uncapped 1; flagged on 11/15. Cap group 93 -> capped_with_carve_outs 15, capped 27, unclear 51; flagged on 15/93. Seeded sample 120 spans, 21 categories. | Keep the older evaluation consistent with the full-clause script. |
| `backend/app/policies/mitigation_map_v1.json` (new), `backend/app/services/risk_playbook.py`, `backend/scripts/task_i_mitigation_coverage.py`, `results/task-i-mitigation/mitigation_coverage_after_map.json` + `.log` | Additive file: finding-type aliases plus supplementary policies P9-P15 (governing law/jury trial, warranty, term, confidentiality, assignment, audit rights, insurance). The 8 core policies P1-P8 are unchanged. `high_risk_language_density` and `conflict:payment_terms` stay generic. Re-run on 208 findings: blocks complete 208/208, mapped 203, generic 5/208 (2.4%, all `high_risk_language_density`); P1:1, P2:17, P3:32, P4:6, P5:3, P6:34, P7:21, P8:28, P9:31, P10:12, P11:7, P12:5, P13:4, P14:1, P15:1. | Replace generic mitigation text for the remaining finding types without editing the core playbook. |
| `backend/alembic/versions/0027_rls_full_coverage.py` (new), `backend/tests/test_tenant_rls_migration.py`, `results/task-f4-tenancy/matrix.json`, `README.md` | Migration 0027 covers the 9 remaining tables (27 total). Tenant-scoped: users (company_id), qa_sessions and customer_profiles (through the user), customer_organizations (through a profile; INSERT needs a company setting). Audit tables: global SELECT, INSERT needs the company setting (audit_log actor must be in that company), no UPDATE/DELETE policy. Shared catalogs (approval_workflows, contract_templates, risk_playbook_policies): global SELECT, writes need a company setting. Redefines the 0026 policies with NULL company_id treated as the default company, matching the service layer; downgrade restores the 0026 form. SECURITY DEFINER function `clm_auth_lookup_user(email, user_id, auth_user_id)` returns only (user_id, company_id), executable by clm_app only. | Close the RLS coverage gap and allow login and token lookup under RLS. |
| `backend/scripts/tenant_rls_attack.py` | Rewritten for 27 tables: 28 attacks (23 statements + 5 WITH CHECK), owner_default 4 blocked (audit append-only triggers) / 24 allowed, app_role_rls_off same, app_role_rls_on 28/28 blocked; 11 legitimate controls allowed; fail-closed 0 rows; global-by-design checks pass (audit/anchor and shared-catalog reads allowed; shared writes without company setting blocked). RLS enabled on 27 tables; 0 uncovered. Probe audit rows and their users stay because the audit tables are append-only. | Attack evidence on the disposable contracts_tenancy database. |
| `backend/app/core/config.py`, `backend/app/db/session.py`, `backend/app/api/deps.py`, `backend/app/api/v1/auth.py`, `backend/app/api/v1/websockets.py`, `backend/app/main.py`, `.env.example` | `DB_TENANT_RLS` default True; `APP_DATABASE_URL` empty derives a clm_app URL from `DATABASE_URL` using `APP_DATABASE_USER`/`APP_DATABASE_PASSWORD`; login, refresh, token auth and WebSocket auth resolve the company through `clm_auth_lookup_user` and bind `app.company_id`; startup DDL/seeding skipped when RLS is on. `.env.example` documents the keys. | Run the app on the non-superuser role by default. |
| `results/task-f4-tenancy/app_smoke_rls_on.txt` | Smoke test with DB_TENANT_RLS=on on a clean disposable `contracts_tenancy_app` (migrated to 0027, seeded as owner): login 200, /auth/me 200, contracts list 200 (7 rows, including legacy NULL-company rows), refresh 200, audit verify valid, audit anchor 200, verify after anchor valid and anchor_matches true, notifications 200. | End-to-end check of the app role with RLS on. |
| `backend/scripts/h_real_setup_db.py`, `make_demo_db.py`, `anchor_tamper_test.py`, `reproduce/15_demo_db.sh`, `reproduce/16_external_anchor.sh` | Owner-intent scripts now set `DB_TENANT_RLS=off` (and the demo builder disables it in-process) instead of removing the key. | With the default on, these scripts must keep using the owner role. |

Checks: 48 passed, 5 skipped for the targeted tests (`test_liability.py`, `test_task_i_liability.py`, `test_task_i_finding_blocks.py`, `test_risk_mitigation.py`, `test_tenant_rls_migration.py`, with no `DATABASE_URL`); `py_compile` passed on the changed Python files; attack script exit 0; smoke test API statuses above; uvicorn smoke server stopped afterwards. The live `contracts` database was not migrated or tested. The full backend suite was not re-run (last run: 426 passed, 54 skipped, `results/task-i-fullsuite.log`), so full test-suite parity with `DB_TENANT_RLS=on` is not claimed. To run the app against the live database, apply migration 0027 and enable `clm_app` login first (set its password with `CLM_APP_DB_PASSWORD` and set `APP_DATABASE_URL`).

## Review fixes data book (2026-12-21)

| File | What | Why |
|---|---|---|
| `Paper302_Review_Fixes_Values_2026-12-21.docx` (builder: `scratch/build_review_fixes_doc_2026-12-21.py`) | Word data book for the three review fixes: what changed, all measured values, test matrix, app smoke test, what to quote and what not to claim, evidence files and commands. 7 sections and 15 tables. Values copied from `results/task-i-reconcile/07_liability_full_clause.json` and `liability_eval.json`, `results/task-i-mitigation/mitigation_coverage.json` and `mitigation_coverage_after_map.json`, `results/task-f4-tenancy/matrix.json`, `README.md` and `app_smoke_rls_on.txt`, and `CHANGES.md`. | User asked for the values and tested data in Word format. |

Only the document builder and document were added. No application code, schema, test or data changed. The document was reopened to check structure; it was not viewed in Word.

## Priority follow-up: full suite with RLS on, live migration, mitigation backfill (2026-12-21)

| File / action | What | Why |
|---|---|---|
| `backend/tests/test_pending_assignment.py` | Added `@unittest.skipUnless(os.getenv("DATABASE_URL"), ...)` to the test class. | This was the only DB test file without the skip guard. Without `DATABASE_URL` it connected to the default app engine, which with RLS on is `clm_app@localhost/contracts` (the live database). It must skip like other DB tests. |
| `results/review-fixes-fullsuite-rls-on.log` | Full backend suite with `env -u DATABASE_URL -u APP_DATABASE_URL DB_TENANT_RLS=on`: **433 passed, 59 skipped, 0 failed, 0 errors** in 12.80 s. | Item 1: full suite with RLS on and no `DATABASE_URL` exported. First run had 5 errors from the connection above; after the guard the run is clean. |
| `backups_contracts_pre_0027_20261221.dump` (4.9 MB, 358 TOC entries, `pg_dump -Fc`), `CLM_env_backup_2026-12-21.bak` | Backups taken before the live database and `.env` changes. | Safe live migration. |
| Live database `contracts` | Migrated 0026 → **0027_rls_full_coverage**; 27 tables with RLS, 0 uncovered; `clm_auth_lookup_user` present; `clm_app` login true, not superuser, no BYPASSRLS; row counts unchanged at backup time (110 contracts, 234 users, 371 findings, 22,773 audit rows). | Item 2. |
| `backend/.env` | Added `DB_TENANT_RLS=on`, `APP_DATABASE_URL=postgresql+psycopg2://clm_app:clm_app_local@localhost:5432/contracts`, `APP_DATABASE_USER=clm_app`, `APP_DATABASE_PASSWORD=clm_app_local` (local-only values). | App runs as the non-superuser role on the live database. |
| `results/review-fixes-live-smoke-rls-on.txt` | Live read-only smoke test with RLS on: login 200, `/auth/me` 200, `/contracts/?limit=100` 200 (count=100), `/audit/verify` 200 valid=True anchored=True anchor_matches=True (total_entries 22774), notifications 200, refresh 200, contract detail 200. No token is stored in the file. | Item 2 smoke test. uvicorn on port 8124 was stopped after the test. |
| `backend/scripts/backfill_mitigation_map.py` | New deterministic backfill. Dry run by default; `--apply` writes only `policy_id`, `policy_key`, `business_impact`, `mitigation`, `mitigation_steps`, `alternative_wording`, `wording_disclaimer` in one transaction; refuses live `contracts` without `--allow-live`; verifies every row against `finding_blocks` and rolls back on mismatch. Keeps an existing valid stored `policy_key` (fix after the first run dropped mappings for `playbook:*` findings; both databases were restored from backup and redone). | Item 3. |
| `results/review-fixes/backfill_copy_dryrun.json`, `backfill_copy_apply.json` | Copy `contracts_realstudy_bfcopy` (from the pre-backfill dump): 220 findings, 154 rows changed, blocks complete 66 → 220, policy_key set 106 → 213, generic 7 (5 `high_risk_language_density`, 1 `force_majeure_overbroad`, 1 `non_compete_restriction`), verified true, 0 mismatches. 60-contract subset check: 208/208 stored findings now have mitigation, 203 mapped, 5 generic. | Item 3 test on a copy first. |
| `backups_contracts_realstudy_pre_backfill_20261221.dump` (2.8 MB) | Backup of the study database before the backfill. | Restore point. |
| `results/review-fixes/backfill_realstudy_apply.json` | Study database `contracts_realstudy`: 220/220 findings complete, 213 mapped, 7 generic, verified true, 0 mismatches. `mitigation_coverage_after_backfill.json` on the 60-contract set: stored_with_mitigation 208/208 (100%), mapped 203, generic 5. | Item 3 applied to the study database. |
| `results/review-fixes/backfill_live_apply.json` | Live database `contracts` (restored from the pre-0027 dump, migrated to 0027 again, then backfilled): 371/371 findings complete, 287 mapped, 84 generic, verified true, 0 mismatches. | Item 3 applied to the live database after the copy test. |

Notes:
- The first backfill run cleared stored `policy_key` values on 8 findings in the 60-contract subset (playbook finding types). The copy check caught it (generic 13 instead of 5). Both databases were restored from the dumps above and the corrected script was applied; the final numbers are in the table.
- The live database was restored from the pre-0027 backup once to undo that first backfill, then migrated to 0027 again and backfilled again; the smoke test was rerun after the final state.
- The live database now has 27 RLS tables and a passed live smoke test. The paper can now say "migrated to 0027 and smoke-tested on the live database (read-only endpoints)", while the 28-attack matrix remains from the disposable database `contracts_tenancy`.
- Items 4-9 from the priority list were not started: liability review on unclear real clauses, frontend click-through, classifier retraining (needs human labels), two-clause retrieval, RLS-on load test with 2-4 workers, OCR for scanned PDFs.

### Updated data book (2026-12-21)

| File | What | Why |
|---|---|---|
| `Paper302_Review_Fixes_Values_2026-12-21.docx` (builder `scratch/build_review_fixes_doc_2026-12-21.py` refreshed) | Added section 8 with the 21 Dec follow-up: full suite with RLS on (433 passed, 59 skipped), live migration to 0027 with backups and smoke test, mitigation backfill on copy/study/live (220/220, 220/220, 371/371 complete; live dry run after apply: 0 rows to change). Updated the stale statements and tables that said the live DB was not migrated and the suite was not re-run with RLS on. 22 headings, 20 tables, 166 rows, 52,753 bytes. | User asked for the updated file with details. |

Only the builder, the Word file, the live after-apply dry-run JSON/log, and this log entry were added. The document was reopened to check structure; it was not viewed in Word.

## Demo-safe follow-up: live write flows, frontend click-through, generic findings (2026-12-21)

| File / action | What | Why |
|---|---|---|
| `backend/app/db/session.py` | `bind_company` stores the company id on `db.info["company_id"]`; the `after_begin` listener uses `session.info` before the ContextVar; `get_db` clears it. | Live upload returned 500 at `db.refresh(contract)` after `commit()`: the ContextVar could be missing in the new transaction across FastAPI worker threads, so RLS hid the just-inserted row. |
| `backend/app/api/v1/ai.py`, `backend/app/api/v1/contracts.py` | `process_contract_background(contract_id, version_id, company_id=None)` calls `bind_company` before its first query when RLS is on. Upload, upload-version and the manual analyze endpoint pass the contract's `company_id`. | The background analysis worker uses its own Session and ran without a company, so under RLS it saw no rows and left analysis stuck at PROCESSING. |
| `scratch/live_write_smoke_2026_12_21.py`, `results/review-fixes/live_write_smoke_rls_on.txt` | Live HTTP write test with RLS on: upload 201, analysis COMPLETED, findings 2, submit 200 (4 steps), legal approval 200, manager rejection with comment 200, contract rejected, finding review with comment 200, `/audit/verify` valid=True total_entries=22790 anchor_matches=True. No token is stored. | Item 1: test the live write flows. Probe contracts `[RLS-SMOKE ...]` stay labelled in the live DB (one draft from the failed first attempt, one rejected from the passing run). |
| `results/review-fixes/frontend_build_rls_on.log`, `frontend_build_rls_on_after_general_review_badge.log` | `npm run build` passed before and after the badge edit. | Item 2. |
| `scratch/ui_clickthrough_rls_2026_12_21.py`, `results/review-fixes/ui_clickthrough_rls_on.json`, `ui_01..ui_06*.png` | Playwright click-through on the rebuilt frontend (served on 127.0.0.1:3001 because `npm run start` hit EADDRINUSE on an internal port): login 200 + token stored, contracts list 100 rows, upload dialog created `[UI-SMOKE 20261221T181525Z]` probe (analysis_complete), approvals 100 cards, audit hash-chain text, Q&A answer shown. One console error only (favicon 404); no page errors; no failed API responses. | Item 2. Test servers were stopped afterwards. |
| `../CLM_backup_2026-12-21/env_backup.bak` | Moved `CLM_env_backup_2026-12-21.bak` out of the project root to the sibling backup folder. | Item 3: no `.env` backup copy inside the project. |
| `backend/app/policies/mitigation_map_v1.json` | Added P16 (non-compete and restrictive covenants) and P17 (force majeure), plus aliases: `playbook:no_unilateral_termination_for_convenience` -> P6, `playbook:no_exclusive_licence_grant` -> P8, `non_compete_restriction` -> P16, `force_majeure_overbroad` -> P17, `conflict:liability_cap_vs_unlimited` -> P1. `high_risk_language_density` and `conflict:payment_terms` stay generic. P1-P8 unchanged; validation errors: 0. | Item 4: live generic findings were 84: high_risk_language_density 60, playbook:no_unilateral_termination_for_convenience 9, playbook:no_exclusive_licence_grant 6, non_compete_restriction 4, conflict:payment_terms 3, force_majeure_overbroad 1, conflict:liability_cap_vs_unlimited 1. |
| `frontend/components/RiskFindingsPanel.tsx` | Generic mitigation blocks show a `General review` badge and the note "No specific company policy matched this finding. These are general review steps." | Mark generic findings honestly in the interface. |
| `results/review-fixes/backfill_live_map_v1_1_apply.json`, `backfill_realstudy_map_v1_1_apply.json` | After the map update, backfill applied: live 374/374 complete, 311 mapped, 63 generic (60 high_risk_language_density, 3 conflict:payment_terms), 21 rows changed, verified true, 0 mismatches; study 220/220 complete, 215 mapped, 5 generic, 2 rows changed, verified true, 0 mismatches. | Write the new mappings into stored rows. |
| `Paper302_Review_Fixes_Values_2026-12-21.docx` (builder `scratch/build_review_fixes_doc_2026-12-21.py`) | Added section 9: live write flows and the two RLS write fixes, frontend click-through, generic findings by type and before/after, checks. | Keep the data book current. |

Checks: targeted tests (`test_risk_mitigation`, `test_liability`, `test_task_i_liability`, `test_task_i_finding_blocks`, `test_tenant_rls_migration`) 48 passed, 5 skipped; full backend suite with `DB_TENANT_RLS=on` and no `DATABASE_URL`: `433 passed, 59 skipped, 4 warnings in 30.37 s` (`results/review-fixes-fullsuite-rls-on-after-write-fixes.log`); `py_compile` passed on the changed Python files; frontend build passed. No git command was run.

## Updated master project document (2026-12-22)

| File | What | Why |
|---|---|---|
| `Paper302_Master_Project_Document_2026-12-22.docx` (builder `scratch/build_master_doc_2026-12-22.py`, copied from the 20 December builder and edited) | New master project document dated 22 December. Adds section 3.14 (review fixes and demo-safe follow-up: 0027 RLS matrix, live migration, two RLS write fixes, live write-flow test, frontend click-through, map v1.1 and backfill), a new chapter 10 "Project status and what can be improved" (10.1 what is done, 10.2 the remaining review items 5-14 in suggested order, 10.3 decisions and housekeeping), and updates stale values: tests 433 passed / 59 skipped with RLS on, RLS on 27 tables with DB_TENANT_RLS on, rewritten liability reader values (14/15 carve-outs, 57/93 grouped, 19 capped / 11 carve-outs / 283 unclear on real), mitigation after backfill (live 311 mapped / 63 generic; study 215 mapped / 5 generic), abstract 197 words, open-item table, retired values and evidence map. Reopened: 67 headings, 35 tables, 318 rows, 90,707 bytes. | User asked for an updated file with a detailed explanation of what is done and what can be improved. |

Only the document builder and the Word file were added. No application code, schema, test or data changed. The document was reopened to check structure and values; it was not viewed in Word. No git command was run.

## Three-part review fixes 2: DB tests under RLS, generic finding split, retrieval index (2026-12-22)

Backups before any change: project copy `../CLM_backup_2026-12-22` (no `.env`, keys, node_modules or `.venv`); live database dump `backups_contracts_pre_review2_20261222.dump` (`pg_dump -Fc`, 5,209,639 bytes). No git command was run. Passwords are not written to logs or results.

### Part C: database tests under row-level security

| File | What | Why |
|---|---|---|
| `backend/scripts/run_db_tests_rls.py` | New runner. Creates `contracts_rlstest_<timestamp>` with an allow-list name guard checked before create, migrate, seed, tests and drop; migrates and seeds as owner (`DB_TENANT_RLS=off`); runs the 3 database test files that work as `clm_app` with `DB_TENANT_RLS=on` (URL only in the child process environment); runs the 12 files that fail only at fixture setup as owner on the same disposable database (each listed in `OWNER_FIXTURE_FILES` with the reason); drops the database at the end, also on failure. | Part C. Previously 49 database tests skipped without `DATABASE_URL`; they were never run as the real app role. |
| `results/review-fixes-2/db_tests_rls_on.log`, `results/review-fixes-2/db_tests_rls_on.json` | Result: 162 tests total, 161 passed, 1 failed, 0 skipped. The 49 previously skipped tests now run: 48 passed, 1 failed. As `clm_app` with RLS on: `test_filename_clues.py` 29, `test_schema_indexes_db.py` 1, `test_tenant_rls_migration.py` 19 = 49/49 passed. Owner-fixture group on the same disposable database: 112 passed, 1 failed. Disposable database dropped (none left). | Evidence. The single failure is `tests.test_api.ApiEndToEndTests::test_full_flow`, a pre-existing fixture failure at `Base.metadata.drop_all` (`DependentObjectsStillExist: cannot drop table users because other objects depend on it`) because the test drops and recreates all tables; it needs the owner role and runs last. No application-code RLS bug was found, so no app code was changed for Part C. |

### Part B: split generic `high_risk_language_density` findings by trigger

| File | What | Why |
|---|---|---|
| `backend/app/services/ai/language_triggers.py` | New module: moves the high-risk lexicon and adds `density_triggers`, `primary_density_trigger`, `trigger_from_evidence` with `TRIGGER_PRIORITY` (punitive, liquidated damages, irrevocable, as is, no warranty, sole discretion, ... without limitation). | One place for the trigger words and deterministic trigger choice. |
| `backend/app/services/ai/risk.py` | Imports the lexicons from `language_triggers`; `_aggregate_nlp_findings` adds ` Trigger word: X.` to the density finding description and `; trigger: X` to evidence when a known high-risk trigger is found. Type, severity, score and detection logic are unchanged. | Part B: more specific trigger in the explanation only. |
| `backend/app/services/risk_playbook.py` | `policy_for_finding` / `enrichment_for_finding` take a trigger for `high_risk_language_density` (trigger-only lookup, no category fallback); unknown or absent trigger stays generic. `enrich_hit` and `finding_blocks` pass the trigger. | Map each density trigger to a policy only when one fits. |
| `backend/app/services/ai/finding_store.py` | Density fallback lookup is trigger-aware. | Same rule for stored findings. |
| `backend/app/policies/mitigation_map_v1.json` | 19 new `high_risk_language_density:<trigger>` aliases: without limitation -> P1; unlimited/uncapped/punitive/liquidated damages/forfeiture/penalty/penalties -> P1; sole discretion/unilaterally/immediately terminate -> P6; as is/no warranty -> P10; irrevocable/assigns all/exclusively/perpetual -> P8; worldwide/non-compete -> P16. Triggers with no fitting policy (for example `notwithstanding`, no high-risk term) stay generic. `conflict:payment_terms` stays generic (no single trigger). Draft mitigation text for legal review; no accuracy is claimed. | Part B mapping. |
| `backend/scripts/backfill_mitigation_map.py` | Extended: updates `evidence` and `description` for density rows, reads the full clause body from `clauses` to find triggers beyond the 400-char excerpt, adds `density_trigger_counts`, `density_rows_without_trigger` and P9-P17 to the payload. | Write the trigger label into stored rows. |
| `backend/scripts/review2_generic_triggers.py`, `backend/scripts/review2_generic_summary.py` | New read-only analysis and before/after summary scripts. | Evidence for trigger counts and generic counts. |
| `backend/tests/test_risk_mitigation.py` | New `DensityTriggerSplitTests`: 19 aliases, generic cases, detection unchanged, legacy row mapping. | Tests for each new alias. |
| `results/review-fixes-2/generic_triggers_before.json` | Read-only trigger counts before change. Live 60 density findings: without limitation 22, sole discretion 15, worldwide 10, as is 6, irrevocable 2, punitive 2, 10 with no high-risk term; 3 `conflict:payment_terms`. Study (contracts_realstudy) 5 generic density findings; 6 density findings total. | Before counts. |
| `results/review-fixes-2/backfill_copy_dryrun.json`, `backfill_copy_apply.json` | Copy `contracts_realstudy_bfcopy`: 8 rows changed, generic 7 -> 0, verified true, 0 mismatches. | Dry run then apply on the copy. |
| `results/review-fixes-2/backfill_realstudy_dryrun.json`, `backfill_realstudy_apply.json` | Study `contracts_realstudy`: 6 rows changed, generic 5 -> 0, verified true, 0 mismatches. | Dry run then apply on the study DB. |
| `results/review-fixes-2/backfill_live_dryrun.json`, `backfill_live_apply.json`, `backfill_live_dryrun_after.json` | Live `contracts`: dry run planned 54 rows, generic 63 -> 12, policy_key set 311 -> 362; applied with the pg_dump backup present, verified true, 0 mismatches; dry run after: 0 rows to change, generic 12 (`high_risk_language_density` 9: 6 no trigger + 3 `notwithstanding`; `conflict:payment_terms` 3). | Safe live backfill only after copy and study. |
| `results/review-fixes-2/generic_findings_before_after.json` | Headline: live generic 63 -> 12, study 5 -> 0, copy 7 -> 0; rows changed live 54, study 6, copy 8; stored check mapped 362 live, 220 study, 220 copy. | Final Part B evidence. |

Density trigger mapping after backfill (live stored rows): without limitation and related triggers were mapped through P1/P6/P10/P8/P16 aliases; `conflict:payment_terms` (3) and 9 density rows (6 without a recognised high-risk trigger, 3 `notwithstanding`) remain generic. No severity or detection code was changed.

### Part A: unscoped retrieval speed (HNSW + company filter)

| File | What | Why |
|---|---|---|
| `backend/alembic/versions/0028_clause_embedding_hnsw.py` | New reversible migration: creates `ix_clauses_embedding_hnsw` on `clauses USING hnsw (embedding vector_cosine_ops)` (matches the `<=>` cosine-distance operator the code uses); downgrade drops it. Uses normal `CREATE INDEX` (SHARE lock, blocks writes during build); the docstring notes the `CREATE INDEX CONCURRENTLY` route for live. Not applied to the live database. | Part A index. |
| `backend/app/services/ai/rag.py` | `retrieve_clauses` now gets dense candidates from SQL (`ORDER BY embedding <=> :query LIMIT 400`) in the same query as the company, ownership and contract filters, instead of loading every clause into Python. Company filter: `contracts.company_id = actor company OR company_id IS NULL` (same rule as `company_scope.is_same_company`). Filtered HNSW search uses pgvector iterative scan (`hnsw.iterative_scan = strict_order`, `hnsw.ef_search = 400`, `hnsw.max_scan_tuples = 100000`) set per transaction in a savepoint; 400 was chosen because recall@10 against the exact reference was below 0.95 at a smaller ef_search. BM25 and RRF then rank the 400-row candidate pool. `RAG_VECTOR_POOL` and `RAG_HNSW_EF_SEARCH` env overrides. | Part A: make the vector search use the index and apply the company filter with it. |
| `backend/scripts/review2_retrieval_bench.py` | New benchmark script for disposable `contracts_scale_<timestamp>` only (allow-list guard). Loads 3,000 x 10 = 30,000 clauses in company A (with unique context words so embeddings are not duplicates, and 10 planted target clauses per query carrying a unique project codename) plus 2,000 keyword-stuffed distractor clauses in company B, all with local encoder embeddings; times before (exact copy of old retrieval) and after, 20 queries, warm-up call noted, clm_app + RLS on; saves reference top-10 lists, recall@10, EXPLAIN plans, company filter checks and migration build/reversibility times; drops the database at the end. | Part A measurement. Results in `results/review-fixes-2/retrieval_before.json`, `retrieval_after.json`, `retrieval_bench.log`. |
| `results/review-fixes-2/retrieval_before.json`, `retrieval_after.json`, `retrieval_scoped_compare.json`, `full_suite_after_part_a.log` | Disposable `contracts_scale_20261222_222519`, 32,000 clauses total (30,000 company A, 2,000 company B), clm_app + RLS on. Unscoped 20-query median/p95: before 10,801.658 / 11,185.842 ms; after 106.096 / 159.754 ms (101.81x median speed-up). Recall@10 vs exact reference top-10: mean 1.0, min 1.0, 20/20 queries full (all 10 planted targets in both reference and new result). Every query returned 10/10 rows. Scoped to 1 contract: top-10 clause sets identical to before (mean recall 1.0) but timing 13.831 / 18.775 ms -> 24.636 / 53.067 ms (slower by ~10.8 ms median; SQL distance sort and per-transaction HNSW settings; still fast, k=10). Index `ix_clauses_embedding_hnsw` (`vector_cosine_ops`) built in 8.79 s by downgrade/upgrade reversibility test (63 MB); index absent after downgrade, present after upgrade. EXPLAIN as clm_app: company A unscoped uses `Index Scan using ix_clauses_embedding_hnsw` (no seq scan on clauses); company B unscoped (2,000 of 32,000 rows) uses a planner prefilter and returns 400 rows; company filter checks returned k=10, all from the actor company, 0 leaks. Role clm_app (not superuser, no bypassrls), RLS on for clauses/contracts. Live `contracts` stayed at 0027_rls_full_coverage with no HNSW index. Full backend suite (no DATABASE_URL, DB_TENANT_RLS=on): 439 passed, 59 skipped. | Part A final evidence; live migration is a separate step (CREATE INDEX CONCURRENTLY outside a transaction avoids the SHARE-lock write block; measured index build on 30,000 synthetic clauses was 8.79 s). |


### Updated master project document (22 December 2026, after the three-part pass)

| File | What | Why |
|---|---|---|
| `Paper302_Master_Project_Document_2026-12-22.docx` (builder `scratch/build_master_doc_2026-12-22.py`) | Updated master document: new section 3.15 (Part C RLS database tests: 49 previously skipped run 48 pass/1 fail, 49/49 as clm_app; Part B density trigger split and backfill: live 63 -> 12 generic, study 5 -> 0, copy 7 -> 0; Part A HNSW index and SQL vector retrieval: unscoped median 10,801.658 -> 106.096 ms, p95 11,185.842 -> 159.754 ms, 101.81x, recall@10 1.0, scoped 13.831 -> 24.636 ms with same top-10 sets, live not migrated). Added migration 0028 to section 2.5; new retrieval row in 3.8; updated test counts to 439 passed, 59 skipped in 3.1, 10.1 and chapter 6; added the new values to chapter 6; added the evidence-map row in chapter 7; updated chapter 10 status and housekeeping; added results/review-fixes-2/ to the closing evidence list. Reopened: 72 headings, 40 tables, 355 rows, 97,242 bytes. | User asked for an updated file of everything done in the three-part pass. |

Only the builder and the Word file were changed. The document was reopened to check structure and key values; it was not viewed in Word.

### Review fixes 3: five measurable improvements (22-23 December 2026)

Backups before any change: `../CLM_backup_20261222_b` (project copy, no `.env`, secrets, keys, node_modules or .venv) and `backups_contracts_pre_review3_20261222.dump` (pg_dump custom format of live `contracts`, 5,206,562 bytes). No secret value is written below.

| Part | File | What | Why |
|---|---|---|---|
| 1 | `backend/scripts/review3_cluster_bootstrap.py`, `results/review-fixes-3/cluster_bootstrap.json`, `cluster_bootstrap.md` | New read-only script. Resamples whole contracts with replacement (10,000 resamples, seed 20261222) for CUAD 74 contracts / 1,000 clauses and the 60 real EDGAR contracts / 3,156 clauses. Percentile cluster CI and old Wilson CI side by side; paired differences use the same resample. Macro-F1 has an extra outside-label column so an out-of-set prediction is a false negative, not a new class. | Part 1: report CIs that respect contract clustering. Served strict 0.799 (cluster 0.7688-0.8271) vs SVM 0.893 (0.8716-0.9133); paired served-SVM -0.094 (CI -0.1220 to -0.0688). Real-study point estimates reproduced; document-level extraction CI not possible because only pooled counts were saved. |
| 2 | `backend/scripts/review3_retrieval_quality.py`, `results/review-fixes-3/retrieval_quality_old_vs_new.json`, `retrieval_quality_pool_1000.json`, `retrieval_quality_pool_2000.json`, `retrieval_quality_ef_100.json`, `retrieval_quality_ef_800.json`, logs | Measured the exact pre-change full-scan retrieval against current SQL + HNSW on a disposable copy of live `contracts` (4,608 clauses, 113 contracts), same 120 saved questions, same split path, clm_app + RLS on. Knob runs use `--new-only --reuse-old`; the summary and conclusion are in `knob_sensitivity` in the main JSON. | Part 2: quality old vs new. No tested setting restores old quality. Phrase-grounded recall is unchanged (0.9125 at 5); heading scoped falls 0.700 -> 0.625 and two-clause both-found scoped 0.275 -> 0.200. Pool 1,000/2,000 and ef_search 100/800 do not fix it; pool 5,000 did not finish in 30 minutes and is not reported. Scoped contracts are smaller than every tested pool and dense scores match exactly, so the loss is in fusion/de-duplication order, not missing candidate rows. |
| 3 | `backend/app/services/ai/rag.py`, `backend/scripts/review3_two_clause_split_merge.py`, `backend/tests/test_rag_split_merge.py`, `results/review-fixes-3/two_clause_split_merge.json`, log | `RAG_SPLIT_MERGE` (default off) splits a two-clause question, retrieves each part with full top-k and merges the parts with the existing balanced component merge. Flag-off keeps append. Targeted tests cover split/merge, flag default, no duplicate citations and the single-clause path. | Part 3: measurable gain. Two-clause scoped both-found 0.200 -> 0.350 (7 gained, 1 lost), heading scoped recall@5 0.625 -> 0.675, phrase-grounded unchanged. Unscoped two-clause both-found stays 0 (corpus/company filter limits). Median scoped latency 126.4 -> 156.0 ms. |
| 4 | `backend/tests/test_api.py`, `backend/scripts/run_db_tests_rls.py`, `results/review-fixes-3/db_tests_rls_on_v2.json`, `.log`, `.run.log` | `test_api.py` refuses a database name outside the allow-list, then resets the public schema with CASCADE (policies, SECURITY DEFINER helper, dependent FKs) and recreates the vector extension; it runs last. Runner keeps app-role and owner groups and writes JSON. | Part 4: all DB tests pass under RLS, none skipped. 168/168 passed (49 app role + 119 owner), 0 failed, 0 skipped; all 49 previously skipped now pass, including the `tests/test_api.py` end-to-end test. |
| 5 | `backend/scripts/paper_numbers_audit.py`, `results/review-fixes-3/PAPER_NUMBERS_AUDIT.md`, root `PAPER_NUMBERS_AUDIT.md` (+ `.md.bak`) | New read-only audit: 74 quantities from saved files, each with source path and file date; missing values say MISSING. A Conflicts section answers the requested cases. | Part 5: automatic number audit. 6 conflicts: tamper matrix is 9 cases (7 tamper + intact + wrong key), not 7; RLS legitimate controls 13, not 11; no-lock concurrency is 1/12 and 10/50 in the saved trigger-fixed run, not 3 and 29; sustained load sums to 65,956, not 60,956; contract-type accuracy must name the artifact (v3-cuad 0.740 / v2 0.520 / candidate 0.880); p95 latency protocols must not be mixed. |

Part 2 default run: old -> new heading unscoped recall@5 0.2625 -> 0.100, heading scoped 0.700 -> 0.625, phrase scoped 0.9125 -> 0.9125, two-clause scoped both 0.275 -> 0.200; median unscoped latency 3,726 -> 265 ms, scoped 97 -> 32 ms. The quality drop is real and is reported, not hidden.

Database state: live `contracts` unchanged at `0027_rls_full_coverage`, 4,608 clauses, 113 contracts, no HNSW index. All `contracts_scale_*` and `contracts_rlstest_*` databases created by these runs were dropped; no disposable database remains. No classifier default, segmenter default, approval trigger, row lock, audit chain, migration or live schema was changed. No app server was started; the pre-existing Docker Postgres, Redis and MinIO containers stayed up.

### Updated master project document (23 December 2026, after review fixes 3)

| File | What | Why |
|---|---|---|
| `Paper302_Master_Project_Document_2026-12-23.docx` (builder `scratch/build_master_doc_2026-12-23.py`) | New master document based on the 22 December version. Adds section 3.16 (review fixes 3: contract cluster confidence intervals, retrieval quality old vs new with the real scoped drop, RAG_SPLIT_MERGE results, 168/168 database tests under RLS, paper-number audit with 6 conflicts, files/databases/servers). Adds retrieval rows to section 3.8, a paste-ready paragraph in section 8.6, review-fixes-3 evidence to chapter 7, a correction note in section 3.15, and updates chapter 9 open items, chapter 10 status, retired values, footer and closing evidence list. Reopened: 80 headings, 46 tables, 403 rows. | User asked for an updated document with the new values and paper content. |

### Review fixes 4 (23 December 2026): retrieval parity, load with RLS, contract-type candidate, liability patterns

Safety: fresh copy backup `../CLM_backup_20261222_c` (no `.env`, secrets, keys, `node_modules`, `.venv`) and `backups_contracts_pre_review4_20261222.dump` (5,206,562 bytes) before the first change. No git command. Live `contracts` was read only and is unchanged. No secret was printed or copied.

| File | What | Why |
|---|---|---|
| `backend/app/services/ai/rag.py` | SQL candidate query now selects `ctid`; candidates are deduplicated by `_fingerprint`, ordered by heap position (`_heap_key`), and dense scores are recomputed with the old numpy `dense_scores` before rank fusion. `RAG_VECTOR_POOL` default raised 400 -> 1200. SQL still only supplies candidates; BM25/RRF ranking stays in Python. | Part 1: reproduce the old path's tie order exactly. |
| `backend/scripts/review4_retrieval_parity.py` | New 120-question parity runner (old vs new, scoped/unscoped), stable reuse of the old lists, pool/ef knob sweep. | Part 1 evidence. |
| `backend/tests/test_rag_ranking_parity.py` | New tests: heap-order tie-break, dedup before ranking, identical candidate set. 5 tests; 19 ranking/split/legal tests passed without `DATABASE_URL`. | Part 1 unit tests. |
| `results/review-fixes-4/retrieval_parity.json`, `.md`, `knobs_pool_*.json` | Scoped parity: heading 80/80, phrase 80/80, two-clause 40/40 identical (240/240). Unscoped recall@5/@10 new .275/.425 vs old .2625/.4125 at pool 1200; median 626.8 ms vs 2,339.3 ms. The MD lists every difference, the fix, the quality/latency trade-off and the live-apply steps (`CREATE INDEX CONCURRENTLY`, then stamp 0028). | Part 1 numbers. |
| `backend/scripts/review4_load_rls.py`, `backend/scripts/load_test_sustained.py` | New orchestrator for disposable `contracts_load_*`: seed, migrate, four configs, stop every server, drop the DB. Load script accepts `--api-pids`, `--api-base`, `--workers` and samples the process tree. | Part 2. |
| `results/review-fixes-4/load_rls_workers.json`, `.md`, `load_full.log` | 180 s per level x 1/5/20 x four configs: a=1 worker RLS off, b=1 RLS on, c=2 RLS on, d=4 RLS on. All 12 runs: 0 errors. Example concurrency 20: b 55.41 rps / p95 514.85 ms; c 126.63 / 203.99; d 153.57 / 143.29. RLS at 1 worker costs 9-10% throughput at 20 clients. API CPU and RSS, Postgres CPU, server pids and the database drop are recorded. | Part 2 numbers. |
| `backend/scripts/review4_contract_type_candidate.py`, `backend/app/services/ai/ml_contract_type.py` | Evaluator/trainer for a v4 candidate; engine now honours `CONTRACT_TYPE_MODEL_PATH` and an artifact `skip_title_override` flag. Served default stays `ml/models/contract_type_model.joblib` (`contract-type-clf-v3-cuad`). | Part 3. |
| `results/review-fixes-4/contract_type_candidate.json`, `.md`, `contract_type_candidate.log` | Hand-written 13: served 7/13 -> candidate 9/13. CUAD 50 with titles: .7400/.5131 -> .8800/.8387; titles stripped .4000/.3546 -> .8800/.8387; duplicate removed 49: .7347/.4525 -> .8776/.7554. Paired served-only/candidate-only: 1/3 hand, 3/10 CUAD. Leakage: id overlap 0, one duplicate test id. Artifact `backend/ml/models/contract_type_model_v4_candidate.joblib`, version `contract-type-clf-v4-cuad-candidate`, not installed. Switch: `CONTRACT_TYPE_MODEL_PATH=ml/models/contract_type_model_v4_candidate.joblib` and restart; rollback: unset and restart. Both load paths were checked (candidate version and `skip_title_override=True`, default version and `False`). | Part 3 numbers and switch/rollback. |
| `backend/app/services/ai/liability.py` | `_EXCLUSION_GENERAL` now reads comma/`or` adjective lists and the forms "in no event is X liable ... for" and "under no circumstances ... liable ... for"; new cap pattern "shall/will not in the aggregate exceed"; "exceed the" counts as a stated base. No default or flag changed. | Part 4. |
| `backend/tests/test_liability_patterns.py` | 4 short-phrase tests for the new patterns and one plain insurance sentence. | Part 4 tests. |
| `backend/scripts/review4_liability_patterns.py` | Population, frozen 40-clause sample (30 dev, 10 hold-out), re-check. Uses `liability_sample_baseline.json` so the sample cannot move when the reader changes. | Part 4. |
| `results/review-fixes-4/liability_real_patterns.json`, `.md`, `liability_unclear_population.json`, `liability_sample_baseline.json`, `liability_after.log`, `liability_population.log`, `liability_full_clause_after.json`, `liability_full_clause_after.log` | 313 real clauses, 283 unclear -> 278; sample 40 -> 37 unclear (dev 1/30 read, hold-out 2/10); CUAD Uncapped Liability unchanged (15), Cap On Liability grouped correct 57/93 -> 60/93, unclear 36 -> 33. No CUAD count worse. No accuracy claim. | Part 4 numbers. |

Database state after review fixes 4: live `contracts` at `0027_rls_full_coverage`, 4,608 clauses, 113 contracts, no HNSW index. Disposable `contracts_scale_*` and `contracts_load_*` databases were dropped; none remains. All API servers started for the load test were stopped (config pids a 21888/14956, b 7516/38160, c 27308/36900/23336/36332, d 40020/9004/17196/18572/28816/31352); port 8000 is free. No migration, backfill, approval trigger, row lock or audit change on the live database.

### Metric verification run (23 December 2026)

| Change | File | Notes |
|---|---|---|
| Added `scratch/verify_metrics.py` and `scratch/computed_metrics_verification.json` | New files | Computed macro precision and macro recall from saved ground-truth labels and per-clause/per-document predictions for 19 classification model variants; verified accuracy and macro-F1 match reported values (all match); verified scoped retrieval parity counts against `retrieval_parity.json` (200/200 identical scoped lists). No model retraining, no dataset changes, no artifact overwrites. |

## Updated master project document (23 December 2026, after review fixes 4)

| File | What | Why |
|---|---|---|
| `Paper302_Master_Project_Document_2026-12-23_review4.docx` (builder `scratch/build_master_doc_2026-12-23_review4.py`) | New master document based on the review-fixes-3 version. Adds section 3.17 (review fixes 4: exact scoped retrieval parity 240/240 at 67.2/61.3/98.9 ms vs 70.1/55.2/93.7; unscoped recall 0.275/0.425 vs 0.2625/0.4125 at 626.8 vs 2,339.3 ms; 12-run RLS/worker load test with 0 errors, 20 clients 61.61 -> 55.41 -> 126.63 -> 153.57 req/s; contract-type candidate 9/13 hand-written, 0.880 CUAD, 8-label caveat, not installed; liability patterns 283 -> 278 unclear, sample 40 -> 37, CUAD 57/93 -> 60/93). Adds section 8.7 paste-ready paragraph, a retrieval row in 3.8, four retired-value rows in chapter 6, the review-fixes-4 evidence row in chapter 7, a closure note in chapter 9, updated 10.1 rows, and the closing evidence list. Reopened: 88 headings, 51 tables, 362 paragraphs, 113,445 bytes. | User asked for an updated document on what has been done and the values. |

## Unified enforcement-correctness and transactional-reliability evaluation (r8, 23-24 December 2026)

Backup before any change: `../CLM_backup_2026-12-23_pre_r8` (593 MB copy without `.env`, secrets, `.venv`, `node_modules`, `.next`, caches or `.git`). No Git command was run. No secret value is in the new files. The IEEE manuscript was not edited.

| File | What | Why |
|---|---|---|
| `backend/app/api/v1/approvals.py` | Approval decision endpoint now uses one transaction: `audit_append(..., commit=False)`, tracking event, one `db.commit()`, `db.rollback()` on error. | Requirement 2: final approval, contract status and audit entry commit together. |
| `backend/app/services/workflow/atomic_finalization.py` | New `decide_atomic` (single commit, failure hooks, optional version-binding and blocking-risk checks), `decide_legacy` comparator, binding/risk helpers. | Isolate atomic vs legacy behavior and stale-version/risk checks. |
| `backend/app/models/experimental.py`, `backend/alembic/versions/0029_exp_approval_version_binding.py` | New `approval_version_bindings` model and migration revision `0029_exp_ver_bind` (applied to disposable template only, not live). | Requirement 2: bind approvals to contract versions. |
| `backend/requirements-testing.txt` | Pins `hypothesis==6.98.15` (newer versions fail to import in this `.venv`). | Reproducible Hypothesis runs. |
| `backend/scripts/exp_r8_adversarial_worker.py`, `exp_r8_adversarial_runner.py` | Hypothesis worker with independent `RefState`, 4 enforcement configs, 15 SQL attacks, concurrency bursts; runner clones template DBs, creates isolated temp app mutant copies, drops clones. | Requirement 1: automated adversarial and mutation testing. |
| `backend/scripts/exp_r8_atomic.py` | Failure injection at four stages, retries, 12/50-thread concurrency, stale-version/risk scenarios, audit verification, transaction latency. | Requirement 2 measurements. |
| `backend/scripts/exp_r8_consolidate.py` | Builds `consolidated_results.json/csv`, compact `paper_table.md` and five PNG figures. | Requirement 3 evidence. |
| `results/exp-r8-unified/` | `REPORT.md`, `README.md`, `adversarial/`, `atomic/`, `figures/`, `consolidated_results.json/csv`, `paper_table.md`. | New evidence folder; prior results untouched. |

Measured outcomes: base configs A/C violation rate 57/100 (57.0%), legitimate rejection 0/52, SQL attack kinds allowed 14/15; A concurrency fails (12/12 at 12 threads, 29-30/50 fixed), C passes; B/D 0/100 violations, 0/15 SQL allowed, concurrency passes. Mutation testing: 16/16 detected (12 DB + 4 app mutants). Atomic vs legacy: inconsistent states 0/25 vs 10/20; retry still inconsistent 0/12 vs 6/9; duplicate concurrent decisions 0 vs 0; stale approvals authorized 0/6 vs 6/6; stale risk findings shown 0 vs 3; unsafe approvals with open critical risk 0/3 vs 3/3; audit chain valid, 0 duplicate/orphan entries; success median/p95 latency 62.00/85.30 vs 75.47/97.23 ms (rollback median/p95 36.08/60.10 vs 42.42/51.06 ms).

Database state: live `contracts` unchanged at `0027_rls_full_coverage`, 113 contracts, no `approval_version_bindings` table. Disposable template `contracts_exp_r8_template` remains (head `0029_exp_ver_bind`); all other `contracts_exp_r8_*` clones were dropped. Existing approval tests rerun after the endpoint change: `30 passed, 6 skipped`.

## Live rollout r9: migrations 0028 and 0029 on live, off-server anchor signing (24 December 2026)

Backup before any change: `backups_contracts_pre_r9_20261225.dump` (pg_dump custom format of live `contracts`, 5,206,562 bytes). No Git command was run. No secret value is in the new files.

| File | What | Why |
|---|---|---|
| `backend/scripts/r9_live_rollout.py` | New guarded rollout script. Takes the pg_dump backup, restores the dump into disposable `contracts_r9_copy`, builds the HNSW index with `CREATE INDEX CONCURRENTLY`, stamps 0028, runs `alembic upgrade head` (0029), runs the 4 approval test files on the copy (38/38 passed), verifies counts and audit chain, then applies the same steps to live and drops the copy. | Apply the pending migrations on a copy and check them before touching live. |
| `results/task-r9-rollout/rollout.json`, `approval_tests.xml` | Evidence: copy before/after state, test counts 38 passed / 0 failed / 0 skipped in 25.35 s, migration steps, live before/after state, live chain valid (22,800 entries) and anchor matches. | Saved evidence. |
| `backend/scripts/export_signed_anchor.py`, `backend/scripts/verify_anchor_standalone.py`, `backend/tests/test_external_anchor_export.py` | Optional Ed25519 anchor signatures (`--algorithm ed25519`, `--public-key`, `--public-key-file`). The private key stays with the external auditor; the server needs only the public key to verify. Old HMAC anchor files still verify. 3 new tests (11 total in the file, all passed). | Move the anchor signing key off the server. |
| `docs/AUDIT_ANCHOR_PROCEDURE.md` | New section on Ed25519 off-server key custody, generate/export/verify commands. | Operational procedure. |

Live result: `contracts` moved from `0027_rls_full_coverage` to `0029_exp_ver_bind`. `ix_clauses_embedding_hnsw` exists and is valid (built in 0.885 s on live, 4,608 clauses). `approval_version_bindings` table exists (no binding enforcement enabled; the served approval endpoint already used the single transaction from r8). Row counts before/after: contracts 113, clauses 4,608, audit_log 22,800. Audit chain valid, anchor matches; approval trigger still present. Disposable copy `contracts_r9_copy` dropped. Version binding and blocking-risk gate remain off. `contracts_exp_r8_template` and prior evidence folders are unchanged.

Not done from the suggestion list: human labels, legal review and a user study need people; OCR remains a documented gap (`results/task-3.5-ocr/`); classifier switch stays `served` per `results/task-f2-ml/RECOMMENDATION.md` (fair 12-label comparison served 0.799 vs SVM 0.787; the 0.893 is the 29-label score of the retrained candidate); CI pipeline was not added.

## Experimental r10: database-enforced version binding and risk gate (25 December 2026)

Safety: fresh project backup `../CLM_backup_20261225_pre_r10` (excludes `.env`, secrets, `*.pem`, `*.key`, `node_modules`, `.venv`, `.git`, caches, dumps). No Git command was run. Live `contracts` was not written, reset or migrated: it stays at `0029_exp_ver_bind` with 113 contracts, 4,608 clauses, 22,800 audit entries, no `risk_gate_overrides` table and no new triggers. Template `contracts_exp_r8_template` stays at `0029_exp_ver_bind`. All disposable clones and the read-only copy `contracts_exp_r10_data` were dropped. No secret value is in the new files. IEEE manuscript untouched.

| File | What | Why |
|---|---|---|
| `backend/alembic/versions/0030_exp_risk_gate.py` | New migration (revision `0030_exp_risk_gate`). Adds table `risk_gate_overrides` and triggers: `trg_enforce_approval_version_gate` (R1 binding must equal current contract version; R2 last step blocked by open critical finding without valid override), `trg_enforce_risk_override_insert` (R3 finding/contract match, admin role, not submitter, non-empty reason), `trg_enforce_risk_override_immutable` (no update/delete), `trg_append_risk_override_audit` (append one hash-chain audit entry in same transaction, no duplicate if app appended). Existing triggers unchanged. | Part 1: database enforcement of R1-R3. Disposable DBs only; not applied to live. |
| `backend/app/models/experimental.py`, `backend/app/services/workflow/risk_gate.py` | Added `RiskGateOverride` model and experimental application checks for R1-R3 plus `create_override` (validates role/submitter/reason, appends one audit entry). Not called by the served endpoint. | Application-layer checks for configs A/C/D and app mutants. |
| `backend/scripts/exp_r10_worker.py`, `exp_r10_runner.py` | New Hypothesis worker extending `RefState` with R1-R3 and generator operations (version bumps, stale approvals, open critical findings, overrides by authorized/unauthorized/submitter/blank, override edits/deletes, direct SQL attacks). Runner clones template, applies 0030 only to clones, runs 4 base configs x r10 triggers off/on (100 sequences each) plus 11 mutants, drops clones. | Part 2 evidence. |
| `backend/scripts/exp_r10_audit.py`, `exp_r10_audit_db.py` | Override events added to tamper matrix using existing internal/standalone verifiers; real DB probe checks trigger-written override audit entry, full chain and signed anchor on a disposable clone (test key only). | Part 3a. |
| `backend/scripts/exp_r10_latency.py`, `exp_r10_false_block.py`, `exp_r10_consolidate.py` | Latency n=120 per condition on a disposable clone; read-only false-block count on restored copy of latest backup; consolidation into results.json and 10-row paper table. | Parts 3b, 3c and report. |
| `results/exp-r10-risk-gate/` | `REPORT.md`, `results.json`, `paper_table.md`, `adversarial/` (8 base JSON + 11 mutant JSON, summary, CSV), `latency.json`, `false_block.json`, `audit_matrix.json`, `audit_db_probe.json`, `audit_probe_anchor_11d9eb.jsonl`. | Saved evidence. |

Results: base configs with r10 triggers off had 4/100 violations (A, C, D) and 15/100 (B), 8/8 SQL attacks allowed, 0 legitimate rejections; with r10 triggers on all 8 configurations had 0/100 violations, 0/8 SQL attacks and 0 legitimate rejections. Mutation detection 11/11 (8 DB + 3 app). No attack succeeded with all layers on. Audit matrix: override modify/delete/reorder detected by all verifiers; truncate tail by DB anchor and signed external (not chain only); replace anchor by DB anchor only; replace chain+anchor by signed external only. Latency (one local run): median/p95 82.479/112.374 ms checks off vs 102.538/142.060 ms checks on (added 20.059/29.686 ms; one 12.7 s off outlier; 0 errors). False blocks on read-only copy: 0/113 at final approved step; 1/113 at any approved step; 8 contracts have current open critical findings but none with an approved final step. Live DB re-checked read-only after the runs: unchanged.

## Paper evidence update document (2026-12-25)

New file `docs/R10_PAPER_EVIDENCE_UPDATE.md`. It collects the measured values from R1-R3, r8, r9 and r10 in one paper-ready record: layered ablation, tamper matrix and audit cost, adversarial and mutation results, atomicity, live rollout, version binding and risk gate, latency, false-block count, classifier and retrieval values, real SEC study, consolidated tables, live state, limits and the list of manuscript updates to decide. No database, code, test or manuscript file was changed by this step.

## Word copy of the paper evidence document (2026-12-25)

- Added `docs/R10_PAPER_EVIDENCE_UPDATE.docx`: Word (.docx) copy of `docs/R10_PAPER_EVIDENCE_UPDATE.md`. Same content and values as the Markdown file. No value was changed or added.
- Added `scratch/build_r10_paper_doc.py`: converts the Markdown file to Word (Calibri, dark blue headings, grid tables with shaded header, page number footer). Uses `python-docx` 1.1.2, because pandoc is not installed.
- Check: Word file has 25 tables, and each table has the same row count as the Markdown. 32 headings. No Markdown symbols (`**`, backticks, `|`) remain in the text.
- No experiment was run. No manuscript, live database or application code was changed.

## r11: served version binding and risk gate, live migration 0030, CI (2026-12-30)

Live rollout script: `backend/scripts/r11_live_risk_gate.py`. It writes a pg_dump backup, restores the dump into disposable `contracts_r11_copy`, applies migration 0030, binds the 64 current approval steps to their contract's current version, runs 42 approval/risk-gate tests on the copy (42 passed, 0 failed, 0 skipped), verifies the audit chain, then applies the same steps to live and drops the copy. Backups: `backups_contracts_pre_r11_20261230.dump` and `backups_contracts_pre_r11_20261230_b.dump`. No secret value is in the new files.

| File | What | Why |
|---|---|---|
| `backend/app/services/workflow/risk_gate.py` | Production module: added `bind_current_version`, table-existence guards for SQLite/legacy test schemas. | Bind steps to the reviewed version; serve R1-R3 checks. |
| `backend/app/services/workflow/engine.py` | `start_workflow` binds every new step to the contract's current version. | Every new chain reviews the current version. |
| `backend/app/api/v1/approvals.py` | `/approvals/{id}/decide` calls R1/R2 checks before `decide` and returns 409 `STALE_VERSION` or `BLOCKING_RISK`. | Served endpoint now enforces the r10 rules. |
| `backend/app/api/v1/reviews.py` | Role review approval calls the same checks and keeps the review with `approval_note` when blocked. | Second decision path is covered. |
| `backend/app/api/v1/contracts.py` | New version upload while approval is pending closes undecided steps as skipped and starts a new chain bound to the new version. | Decisions on old text do not count; step-order trigger stays happy. |
| `backend/app/api/v1/governance.py` | New `POST /governance/risks/{id}/override` (admin only, reason required, append-only, one audit entry); compliance response adds `gate_override`. | R3 override path and UI state. |
| `frontend/components/RiskFindingsPanel.tsx` | Admin-only "Override gate" action on open critical findings with a reason box; shows recorded overrides. | Reviewer/admin can act on the gate. |
| `backend/tests/test_risk_gate_flow.py` | New 4 HTTP tests: bindings on submit, stale version 409 then rebound, critical blocks final step + override flow + audit chain, new version restarts chain. | Cover the served rules. |
| `backend/tests/test_approval_http.py`, `test_approval_sod.py`, `test_approval_trigger_db.py` | Probe fixtures create a v1 version and bindings; trigger test creates missing role users inside its rolled-back transaction. | Test data must satisfy migration 0030; test runs on a fresh CI database. |
| `backend/tests/test_api.py` | Allow-list adds `contracts_ci`. | CI database name for the schema-reset test. |
| `backend/alembic/versions/0029_exp_approval_version_binding.py`, `0030_exp_risk_gate.py` | Docstrings updated: 0029 applied 2026-12-24, 0030 applied 2026-12-30. | Docs match live state. |
| `backend/scripts/r11_live_risk_gate.py` | New guarded rollout script. | Repeatable live rollout with copy test and backup. |
| `results/task-r11-live-risk-gate/rollout.json`, `approval_tests.xml` | Rollout evidence. | Saved result. |
| `.github/workflows/ci.yml` | New CI: Postgres 16 + pgvector service; migrate; unit tests without DB; 5 approval/risk-gate test files with DB; `test_api.py` last; frontend `tsc --noEmit` + `npm run build`. | Automated checks. |
| `docs/SECURITY.md` | New "Approval gate" section. | Document the enforced rules and override. |

## Usability and functionality audit of all 30 pages (2026-12-30)

Read-only audit. No application code, schema, data or manuscript was changed. New file `docs/USABILITY_FUNCTIONALITY_AUDIT.md`: page-by-page status for all 30 `page.tsx` files, backend features not exposed in the UI, gap table against the improvement plan, usability defects (fake dashboard AI claims, dead `/risk` link, dead search box, 100-contract cap with no pagination, missing states, workflow stub), reuse notes and suggested order. Findings come from source reading; no browser click-through was done.

## r12: auth and error hardening (2026-12-30)

| File | What | Why |
|---|---|---|
| `backend/app/api/v1/auth.py` | Demo password fallback now needs `DEMO_PASSWORD_FALLBACK=true` (default false). New `POST /auth/logout` revokes the access token and optional refresh token, audits `auth.logout`. | No password bypass by default; server-side logout. |
| `backend/app/core/security.py` | Access tokens now carry a unique `jti`. | Tokens can be revoked by id. |
| `backend/app/services/token_revocation.py` | New revocation helper: `revoked_tokens` table when present, process-local set otherwise. | Shared by all workers after migration 0031. |
| `backend/app/api/deps.py` | `get_current_user` and `get_current_user_optional` refuse revoked tokens with 401. New `current_token` dependency. | Revoked tokens stop working on every route. |
| `backend/app/models/models.py`, `backend/alembic/versions/0031_token_revocation.py` | New `RevokedToken` model and additive migration 0031 (table, index, grants, RLS read/insert policies, no update/delete). | Persist revocations; applied to live. |
| `backend/app/core/rate_limit.py`, `backend/app/main.py` | New in-process rate limit middleware: `RATE_LIMIT_PER_MIN=120`, `LOGIN_RATE_LIMIT_PER_MIN=20`, 429 with `Retry-After`; `/health` and docs exempt. Config switch `RATE_LIMIT_ENABLED`. | Limit abuse and login guessing. |
| `backend/app/main.py` | Unhandled error response no longer includes the exception text or type. | Do not leak internal details to clients. |
| `frontend/lib/api.ts` | `logout()` sends `/auth/logout` with the current token and refresh token before it clears local storage. | Revoke tokens on sign out. |
| `backend/app/core/config.py`, `backend/.env.example` | New settings `DEMO_PASSWORD_FALLBACK`, `RATE_LIMIT_ENABLED`, `LOGIN_RATE_LIMIT_PER_MIN`. | Document the switches. |
| `backend/tests/__init__.py` | Sets `RATE_LIMIT_ENABLED=false` for the test run only. | TestClient calls from one address must not hit the limit. |
| `backend/tests/test_security_hardening.py` | New tests: limiter 429 and health exemption; demo fallback off; logout revokes access and refresh tokens. | Cover the changes. |
| `.github/workflows/ci.yml` | Adds `test_security_hardening.py` to the database test step. | Run the new tests in CI. |
| `docs/SECURITY.md` | Documents logout revocation, demo fallback, rate limit; checklist updated. | Keep the security model current. |

Checks: unit suite without `DATABASE_URL` `459 passed, 65 skipped` (after the refresh check: rerun below); new + approval HTTP + risk gate tests on fresh disposable `contracts_r12_test` at head 0031: `9 passed`; `npx tsc --noEmit` exit 0; `npm run build` exit 0. Live check: all seven demo accounts match their listed passwords with real hashes, so `DEMO_PASSWORD_FALLBACK=false` keeps demo logins working. Live migration: backup `backups_contracts_pre_r12_20261230.dump` (5,230,162 bytes); `contracts` moved from `0030_exp_risk_gate` to `0031_token_revocation`; `revoked_tokens` table present; counts unchanged (113 contracts, 4,608 clauses, 22,801 audit entries). Disposable `contracts_r12_test` dropped. Live API server was not restarted and the new logout/rate-limit behaviour was not tried through a running server or browser.

Results: live `contracts` moved from `0029_exp_ver_bind` to `0030_exp_risk_gate`. Counts unchanged: 113 contracts, 4,608 clauses, 22,800 audit entries; 64 current approval steps now have bindings; 8 pending contracts (all have a version); 0 override rows; gate trigger present. Audit chain valid, anchor matches. Copy dropped. Local CI simulation on fresh disposable `contracts_ci`: migrate exit 0; unit 458 passed / 63 skipped; approval set 37 passed / 5 skipped (seed-dependent SoD live tests skip on a fresh DB); `test_api.py` 1 passed; frontend build exit 0. The workflow file itself was not run on GitHub. The admin override button was not viewed in a browser.

## r13: usability and functionality pass (2026-12-31)

Backup before changes: project copy `../CLM_backup_2026-12-31_pre_ux` and DB dump `backups_contracts_pre_ux_20261231.dump`. No research paper or `results/` files were changed. No Git operations were done.

### Backend and data

| File | What | Why |
|---|---|---|
| `backend/alembic/versions/0032_ux_automation.py` | Additive migration: `approval_delegations` table with RLS policy, grants, indexes (`delegator_id`, `delegatee_id`, `created_by`) and `reassigned_approval_ids`; obligation columns `recurrence_interval`, `payment_amount`, `payment_currency`, `is_payment_milestone`, `breach_notified_at`. | Delegation and obligation automation. Applied to live `contracts` on 2026-12-31; counts unchanged (113 contracts, 234 users, 590 obligations, 22,801 audit entries). |
| `backend/app/models/models.py`, `backend/app/schemas/schemas.py` | `ApprovalDelegation` model; obligation new columns and `owner_name`; `ObligationUpdate`, `WorkflowUpdate`, `DelegationCreate`, extended `ObligationOut`. | API contracts for the new fields. |
| `backend/app/services/workflow/engine.py` | Workflow `match` rules and `_rule_ok`; step `condition` filter (`_matches_condition`); specificity-based `select_workflow_for`; step filtering in `start_workflow`. `HIGH_VALUE` gets `match.min_value=100000`; `LOW_RISK` becomes 2-step with value/risk match. | Workflow by value/risk and conditional steps; never zero steps. Verified by disposable script. |
| `backend/app/api/v1/approvals.py` | Workflow validation (sequential, unique roles, 1-10 steps, SLA 1-720h), create-default handling, `PATCH /approvals/workflows/{id}`; delegation endpoints `GET delegation-candidates`, `GET delegations`, `POST delegations`, `POST delegations/{id}/cancel`; pseudo steps filtered by conditions. | Expose workflow editing and same-role delegation; existing DB role/SoD/risk-gate/version-binding controls still apply. |
| `backend/app/api/v1/obligations.py` | Rewritten API: `GET /obligations/assignees`, `PATCH /obligations/{id}`, assignment role/target checks, recurring completion advances due date and keeps item open, notifications and audit. | Expose existing assign endpoint and add automation fields. |
| `backend/app/api/v1/analytics.py` | `GET /analytics/system-status` with real DB, LLM provider/configured, OCR engine/availability, RLS and rate-limit flags. | Replace fake dashboard AI status. |
| `backend/app/api/v1/redlines.py` | `GET /redlines/suggestions/{contract_id}` (risk findings/policy wording first, regex fallback, disclaimer, evidence); legacy generate scoped; `POST /redlines/apply/{contract_id}` creates a new DOCX version from revised text, updates clauses, restarts pending approval chain and queues analysis; whitespace-normalized replacement processed back-to-front; owner/role checks. | Clause-level editing into a new version with re-analysis. |
| `backend/app/api/v1/contracts.py` | Server-side pagination (`skip`, `limit`), accurate `X-Total-Count`, status aliases, sort options, existing search. | Remove 100-row cap and expose real totals. |
| `backend/app/api/v1/governance.py` | Rescan restricted to admin/legal/compliance_security/manager. | Protect re-analysis endpoint. |
| `backend/app/services/ocr.py`, `backend/app/services/parser.py`, `backend/requirements.txt` | Local RapidOCR with headless OpenCV, lazy-loaded; PDF/image fallback when PDF text has fewer than 40 alphanumeric characters or upload is an image. Added `rapidocr_onnxruntime==1.4.4`, `opencv-python-headless>=4.10.0`. | OCR for scans without a paid service. Verified on a clear 1000x200 image (`SERVICEAGREEMENTLIABILITYCAP50000`). |
| `backend/app/workers/tasks.py`, `backend/app/workers/celery_app.py` | Added `obligation_breach_sweep`, `delegation_expiry_sweep`; admin escalation in `approval_overdue_sweep`; beat schedule updated. | Breach flags, delegation expiry restore and overdue escalation. |

### Frontend

| File | What | Why |
|---|---|---|
| `frontend/app/api/proxy/[...path]/route.ts` | Forward `request.nextUrl.search` to backend. | Browser pagination, filters and search were silently losing query strings. |
| `frontend/app/(app)/dashboard/page.tsx` | Real `/analytics/system-status`, working search redirect, `/contracts?status=high_risk` link, role-specific shortcut panel. | Remove fake claims and dead controls. |
| `frontend/app/(app)/contracts/page.tsx` | Server pagination 25 per page, debounced search, status/type/sort controls, summary counts, deep-link params, realtime invalidation, page controls, bulk upload dialog with progress/status and per-file errors. Fixed bulk create payload omitting empty `company_role`. | Accurate list and bulk upload. |
| `frontend/app/(app)/obligations/page.tsx` | Rewritten page with filters/counts, edit modal (owner, due date, priority, status, recurrence, payment milestone/amount/currency), complete, loading/error/empty states. | Expose obligation editing and automation. |
| `frontend/app/(app)/admin/users/page.tsx` | Loading/error/empty states; edit modal (name, role, department, active); dialog ARIA. | Expose user editing. |
| `frontend/app/(app)/approvals/page.tsx` | Summary counts, client pagination 20 per page, workflow editor link, delegation dialog + active banner, read-only notice for non-reviewers, loading/error states. | Delegation and inbox usability. |
| `frontend/app/(app)/workflows/page.tsx` | New workflow editor: list, create, edit, match rules, steps reorder/conditions; admin/legal only. | Workflow configuration UI. |
| `frontend/app/(app)/audit/page.tsx` | Signed bundle download, publish anchor modal, anchor history (note/hash/time/actor), role-gated publish. | Expose audit export and external verification. |
| `frontend/app/(app)/contracts/[id]/page.tsx`, `frontend/components/ClauseRedlineEditor.tsx` | Clause redlines tab (original vs proposed, accept/reject/manual edit, disclaimer, confirm save-as-new-version), Rescan risks button, Internal sign button + clear SHA-256 attestation warning modal/certificate link. | Clause editing, rescan and internal signature UI. |
| `frontend/app/customer/contracts/[contractId]/page.tsx` | New "Your Response" tab calling `submitCustomerContractResponse`, with validation, length limit, status/error feedback. | Expose customer response endpoint. |
| `frontend/components/Sidebar.tsx` | Workflows nav; reviewer nav adds Approvals & Delegation, Obligations, Renewals, Audit for legal/compliance; audit nav roles expanded. | Role navigation for new pages. |

### Checks

- Frontend: `npx tsc --noEmit` exit 0; `npm run build` exit 0. Backend app compile check OK.
- Unit suite without DB: `459 passed, 65 skipped`.
- Fresh disposable DB at 0032: `499 passed, 21 skipped, 4 failed`. The 4 failures are test-environment issues: `contracts_ux_test` not in `test_api` DB allow-list, no seeded admin in the empty DB for audit concurrency, `DB_TENANT_RLS` forced off by env for the default-flag test, and the FK index failure was fixed by adding `ix_approval_delegations_created_by`; `tests/test_schema_indexes_db.py` passes on a fresh 0032 DB.
- API smoke script `scratch/ux_api_smoke.py` on disposable demo DB: 33/35; the 2 failures were test-target issues (rescan target had no clauses; test account owned no contract). Verified separately: legal rescan returned 200 with findings; customer login + `/my-contracts` + `submit-response` returned 200 with recorded message; redline apply returned 201 with new version and 403 for unauthorized role; OCR test image returned expected text.
- Browser journeys `scratch/ux_browser_journeys.py` (Playwright + Chrome) on disposable demo DB: `34/34 checks passed` covering admin, legal, finance and customer flows. No uncaught page errors in the admin journey.
- Live rollout: backup `backups_contracts_pre_ux_20261231.dump`; live `contracts` moved from `0031_token_revocation` to `0032_ux_automation`; RLS policy `delegation_company_isolation`, all 4 indexes and obligation columns present; counts unchanged (113 contracts, 234 users, 590 obligations, 22,801 audit entries). Live API server was not restarted.
- Cleanup: disposable DBs `contracts_ux_test`, `contracts_ux_fk`, `contracts_demo_ux` dropped; test backend on 8001 and frontend dev server on 3100 stopped.

### Limits

- Internal signature is a SHA-256 attestation record, not a qualified/third-party e-signature; UI says so.
- Customer response records a note and notifies admins; it does not approve, sign or change the contract.
- Delegation requires the same role and company; one active delegation per delegator; admin can view/cancel but only reviewers create.
- OCR works on clear text; tiny or low-quality scans can return empty text.
- Clause apply writes a new DOCX version from revised text; complex original formatting is not preserved.
- Bulk upload is sequential and titles come from filenames; duplicate-title protection applies per file.
- Approval overview still fetches up to 500 contracts and paginates client-side at 20 per page.
- Not done: email delivery, 2FA, session/device list, central Redis rate limit, true external counterparty identity, e-sign provider integration, natural-language RAG search UI, metadata auto-suggest UI, analytics export, full focus-trap/keyboard audit of unchanged dialogs.
- No Git operations were done.
