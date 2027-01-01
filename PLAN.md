# PLAN.md - company-oriented CLM improvement plan

Date: 2026-12-16. Project not a git repo. Backup before new work:
`../CLM_backup_2026-12-16`. Recon: `RECON.md`.
Baseline tests with Postgres up: **302 passed, 16 skipped** (14.21s); alembic head
`0019_approval_truncate_delete`.

**This file is a plan only. No application code is changed until the user says "go".**

## 1. Mentor feedback in plain words

The mentor wants the project to look and work like a real company contract tool,
not mainly an AI/ML project. The value must be in business workflow: risk
advice a reviewer can act on, contracts written from company templates, company
policies that know which side of the deal we are on, a simple customer/vendor
address book, and predictable demo data. AI stays as a supporting feature only
(clause classification and contextual risk). Rules, templates and settings do
the repeatable work. Every automated suggestion must say where it came from and
must wait for a person to act on it.

How it applies here: the system already has strong governance (sequential
approval, database trigger, row lock, audit chain), upload parsing, playbook
policies and a risk panel beside Approve/Reject. What is missing is the company
layer around those mechanics: actionable mitigation text, company role and
settings, template-based drafting, organization records, filename clue
validation, labelled demo data, and a documented comparison with a commercial
CLM. We add those without rebuilding the base.

## 2. Existing versus missing (from RECON.md)

| Area | Exists now | Missing now |
|---|---|---|
| Approval and governance | 4-step sequential approval, role checks, row lock, trigger guards, separation of duties, audit hash chain | Nothing required; must stay unchanged |
| Risk findings | Rules + NLP + ML findings, severity, confidence, excerpt, page, one recommendation, confirm/dismiss | Source type, policy id, structured clause evidence, business impact, mitigation steps, draft alternate wording, accepted/escalated review states, three separate UI blocks |
| Playbook | 8 DB policies with regex/requirement/severity and a basic editor page | Versioned playbook file with impact/mitigation/wording, legal-review label, role applicability, policy settings |
| Company | App roles, user ownership, free-text counterparty | `company_profile`, `contract.company_role`, company settings, company-level scoping |
| Contract creation | Create record + upload file, parser, clause classifier, 3 plain text templates | Structured forms and deterministic draft generation for NDA/MSA/SOW/Vendor/Service, template choice by type + company role |
| CRM-lite | Customer portal accounts (`customer_organizations`/`customer_profiles`) | Counterparty organizations, contacts, links to contracts/obligations, list/detail pages |
| Filename clue | Filename prefills title; ML classifies from document text | Filename parser and agree/disagree/unknown comparison; never overrides user choice |
| Synthetic data | Unlabelled `seed.py` demo rows | `is_synthetic` flags + badges, deterministic business seed (5 companies, 10 counterparties, 5 templates, 20 contracts, 5 approval scenarios), DEMO.md |
| Zoho study | Nothing | Official-docs study in `ZOHO_REFERENCE.md` |

## 3. Recommended improvements, ranked

| Rank | Improvement | Business value | Effort | Reason |
|---|---|---|---|---|
| 1 | Phase 1: actionable risk mitigation (playbook file + three blocks + review actions) | High | Medium | Turns findings into a reviewer decision; fixes the main gap between "detect" and "act". |
| 2 | Phase 2: company profile, company role, side-aware policies, settings page | High | Medium | Same clause has different risk for buyer and seller; required for real company use. |
| 3 | Phase 3: structured contract creation for 5 types | High | Medium-High | Most visible company workflow; reduces free-form drafting errors. |
| 4 | Phase 4: CRM-lite organizations and contacts | High | Medium | Connects contracts and obligations to real counterparties; supports renewals and vendor management. |
| 5 | Phase 5: filename clue with validation | Medium | Low | Cheap accuracy and usability gain with clear safety rule (never overrides user). |
| 6 | Phase 6: deterministic synthetic business data + DEMO.md | Medium | Low | Required for reliable viva/demo and safe sharing; no fake real data. |
| 7 | Phase 7: Zoho reference study | Medium (research) | Low code, medium reading | Gives evidence for design choices and a clear adopt/skip list. Can run in parallel. |

## 4. Company-based end-to-end workflow (target)

Example: our company is a **purchaser** buying services from a vendor.

1. **Counterparty record.** The purchaser creates organization "Northstar Cloud"
   (type `vendor`) and contact "Priya Nair, Account Manager" in CRM-lite.
2. **Request and template choice.** Requester selects contract type
   `Vendor Agreement` (or `Service Agreement`), company role `purchaser`, and
   counterparty. The system chooses the matching structured template for that
   type and role. No ML is used for choice.
3. **Structured draft.** Requester fills parties, dates, fees, term, governing
   law, payment days and liability cap preference. Deterministic filling
   produces an editable text/DOCX draft. If the requester uploads a PDF
   instead, the current upload path still works; the filename clue is shown
   only as a checked hint.
4. **Analysis.** The draft is saved as a contract version. The existing parser,
   clause classifier and risk detectors run. ML is used only for clause
   classification and contextual risk.
5. **Risk decision.** Each finding shows three blocks: (1) model prediction with
   confidence or "not a model prediction" for rule/policy matches, (2) company
   policy violation with cited clause text and location, (3) suggested
   mitigation: business impact, steps, alternative wording marked "draft, for
   legal review", and "from the viewpoint of: <company role>". The reviewer can
   accept, dismiss or escalate. The contract/version/clause text never changes
   from a mitigation action.
6. **Approval.** Requester submits. Legal -> Manager -> Finance -> Security &
   Compliance approve in order. The existing trigger, row lock, separation of
   duties and audit chain remain the enforcement.
7. **Execution and obligations.** Contract is activated. Obligations appear on
   `/obligations`; renewal notice date appears on `/renewals`. Organization page
   shows this contract and its obligations.
8. **Audit.** Every create, update, policy review, template draft, organization
   edit and link writes an audit-chain entry.

Other cases: supplier selling to a customer, service provider delivering to a
customer, customer buying goods/services. The same clause (for example
unlimited liability or long payment terms) gets different severity from each
company role's viewpoint.

## 5. Roles and UI pages

### Role separation (no new login role)

| Layer | Values | Rule |
|---|---|---|
| App permission roles (existing) | `admin`, `legal`, `manager`, `finance`, `compliance_security`, `executive`, `contract_user` | Only these control login, route access and actions. |
| Approval roles (existing) | `legal`, `manager`, `finance`, `compliance_security` | Only these fill workflow `required_role`; unchanged. |
| Company roles (new data field) | `supplier`, `service_provider`, `customer`, `purchaser` | Stored on `company_profile.default_role` and `contract.company_role`. Used for template choice and side-aware policy findings. Never grants or denies login/access. |

### Proposed pages

| Phase | Page | Purpose |
|---|---|---|
| 1 | Existing `/approvals` and `/contracts/[id]` risk panels; existing `/playbook` detail view | Show three separate blocks per finding; Accept / Dismiss / Escalate actions; show playbook mitigation and wording (read-only, marked draft). |
| 2 | New `/settings/company` | Edit company profile (name, industry, default company role) and deterministic policy settings (liability cap rule, maximum payment days). |
| 2 | Existing `/playbook` | Show role applicability and "from the viewpoint of" preview. |
| 3 | New `/contracts/new` | Choose contract type + company role, fill structured fields, preview/edit generated draft, save as draft contract. Existing upload in `/contracts` stays. |
| 4 | New `/organizations`, `/organizations/[id]` | List/create organizations; detail page with contacts, contracts and obligations. |
| 5 | Embedded in `/contracts/new` and upload dialog | Filename clue result: agrees / disagrees / unknown with reason; never changes user's choice automatically. |
| 6 | Existing pages + new `/organizations` | Visible "Synthetic demo data" badge on synthetic contracts, organizations and templates. |
| 7 | Documentation only | `ZOHO_REFERENCE.md`. |

Not built now: external counterparty portal. It needs a separate limited identity
or magic-link token design, read-only projection, rate limiting and its own
security tests. Add it as future work unless approved separately.

## 6. Required database, backend and frontend changes

Migrations are additive and start at `0020`. Existing columns and endpoints stay.

### Phase 1 - actionable risk mitigation

**Files**
- `backend/app/policies/risk_playbook_v1.json` (JSON chosen because PyYAML is not
  in `requirements.txt`). Version `1.0`, 8 policies (P1-P8), each with:
  id, name, clause_category, requirement, applies_to_types, prohibited_patterns,
  severity, guidance, business_impact, mitigation_steps, alternative_wordings
  (1-2, each marked `"draft, for legal review"`), applies_to_company_roles.
  Example: unlimited liability -> cap linked to fees paid in last 12 months,
  carve-outs for fraud and wilful misconduct, "set according to company policy".
  Example: unfavourable payment terms -> shorter payment period, late-fee limit
  or milestone schedule.
- `backend/app/services/risk_playbook.py`: loads and validates the file; merges
  file content with DB policy by stable key/name; never drops existing DB rows.
- `backend/app/services/ai/risk.py`, `playbook.py`, `finding_store.py`: enrich
  each generated finding with source, policy key/id, evidence and mitigation.

**DB migration `0020_risk_finding_mitigation`**
- `risk_findings` new nullable/defaulted columns:
  `finding_source` (`model_prediction` | `policy_violation` | `rule_match`),
  `policy_id` (FK to `risk_playbook_policies.id`, nullable),
  `policy_key` (e.g. `P1`), `clause_evidence` JSONB
  (`{text, page, clause_id, heading, start_offset, end_offset}`),
  `business_impact` TEXT, `mitigation` TEXT, `alternative_wording` TEXT,
  `wording_disclaimer` TEXT default "Draft, for legal review"; keep existing
  `source_excerpt`, `source_page`, `recommendation`, `reviewed_by`, `reviewed_at`.
- Extend allowed `review_status` values to `open`, `accepted`, `dismissed`,
  `escalated`; keep legacy `confirmed`/`corrected` accepted for old callers and
  tests.

**Endpoints**
- Extend `GET /governance/contracts/{id}/compliance` and `GET /ai/risks/{id}` to
  return complete blocks:
  `source`, `policy` (id/key/name or null), `policy_violation`,
  `clause_evidence`, `business_impact`, `mitigation_steps`,
  `alternative_wording`, `wording_disclaimer`, `viewpoint` (default company
  role, Phase 2 refines), `review_status`, `reviewed_by`, `reviewed_at`,
  `model_prediction` (`{label, confidence}` or null with reason).
- Extend `POST /governance/risks/{id}/review` to accept `accepted`,
  `dismissed`, `escalated` and optional comment. Role check: same existing
  reviewer/admin roles; `contract_user` refused. Audit action `risk.review`
  records old/new status and comment. Endpoint only updates the finding's review
  fields; it never writes to `contract_versions`, `clauses` or contract text.
- `GET /governance/playbook` returns mitigation, wording, business impact and
  role applicability from the file.

**Frontend**
- `RiskFindingsPanel.tsx`: for each finding render three labelled blocks:
  1. "Model prediction" with label + confidence, or "Rule/policy match - no
     model prediction" with source badge.
  2. "Company policy violation" with policy id/name, clause evidence text and
     page/clause location.
  3. "Suggested mitigation" with business impact, steps and alternative wording
     plus "Draft, for legal review".
- Buttons: Accept, Dismiss, Escalate (replace Confirm wording; keep backwards
  compatible API values). Panel stays beside Approve/Reject in the decision
  modal and cards.
- `/playbook` shows the new fields read-only.

**Tests / measurable outcome**
- 8 of 8 policies in file have mitigation and at least one wording with the
  legal-review label (test fails if any is missing).
- Every finding response has all three blocks (allow null content with reason).
- Three-layer separation test: model prediction, policy violation and rule
  match have distinct source values and do not overwrite each other.
- Mitigation/review action tests: stored `contract_versions.content_text`,
  `content_text` hash and `clauses.body` are byte-identical before and after
  accept/dismiss/escalate; audit entry exists.
- RBAC test: `contract_user` cannot review a finding (403). Review action by
  allowed role succeeds.
- Full suite must be >= baseline green (302 passed, 16 skipped).

### Phase 2 - company perspective

**DB migration `0021_company_profile_role`**
- New table `company_profiles`: `id`, `name`, `industry`, `default_role`
  (`supplier` | `service_provider` | `customer` | `purchaser`),
  `settings` JSONB (for example `{"max_payment_days": 45,
  "liability_cap_months": 12, "liability_cap_multiplier": 1,
  "allow_fraud_carveout": true}`), `is_synthetic` boolean default false,
  `created_at`, `updated_at`. Add `company_id` FK on new owned tables and on
  `contracts`, and a company link for users (for example `users.company_id`
  nullable and backfilled to a default company).
- `contracts` add `company_role` (nullable; validated enum), `company_id`
  nullable FK.
- `risk_findings` add `viewpoint_role` if not covered by contract role lookup.

**Backend**
- `app/services/company_scope.py`: single helper `scope_query(query, actor)` and
  `ensure_same_company(actor, row)`; every new and changed query filters by
  actor's company. Existing single-company rows are backfilled to the default
  company so current data remains visible to current users.
- `GET/PATCH /company/profile` (read for authenticated company users; edit for
  admin/legal or admin-only as chosen in implementation; audit entry).
- Update playbook evaluation to take `company_role` and settings:
  - Role-conditional policy checks. Examples:
    - Uncapped liability on counterparty vs our side: high risk when our company
      bears it (supplier/service_provider for indemnity, customer/purchaser for
      uncapped payment) and low/acceptable when it protects our side.
    - Payment days above `max_payment_days`: high for supplier/service_provider
      receiving payment; policy violation for customer/purchaser paying late.
    - One-sided termination for convenience: high risk for the party without the
      right, low for the party holding it.
  - Every finding states `from the viewpoint of: <role>` and returns the role.
- `GET/PATCH /company/policy-settings` or same profile endpoint updates settings;
  changes are validated (for example max payment days 1-180, cap months 1-36)
  and audited. New analyses/rescans use new settings; saved findings are not
  silently rewritten except by explicit rescan.
- Extend `POST /contracts` / `PATCH /contracts/{id}` to accept `company_role`
  with validation and audit.

**Frontend**
- New `/settings/company` page: profile form and policy settings form; visible
  "from the viewpoint of" selector on contract pages.
- `/playbook` shows role applicability.
- Contract create/detail pages show "Our role in this contract" badge.

**Tests / measurable outcome**
- Six worked examples with same clause, different company role, different
  result (at least two each for uncapped liability, payment terms, termination
  rights; expected risk/severity recorded in test).
- Company settings change deterministically changes policy-violation output.
- Company scoping tests: two companies, two users; user A cannot list/read/
  update company B's profile, contracts, findings or settings (403/404).
- Forbidden role test for settings edit and cross-company access.
- Audit entry exists for profile/settings/company-role changes.
- Limitation in RECON.md updated; do not claim DB RLS isolation.

### Phase 3 - contract creation by type

**Templates**
- JSON definitions (for example `backend/app/templates/contract_templates_v1.json`)
  for five types: NDA, MSA, SOW, Vendor Agreement, Service Agreement. Each has
  fields schema (parties, effective date, expiration/term, fees, currency,
  payment days, governing law, company/counterparty names, role-specific
  optional fields), deterministic clause blocks and expected clause categories.
- Template choice map by `(contract_type, company_role)`; deterministic fallback
  to standard template for that type.
- Additive columns to `contract_templates` if DB storage is reused:
  `template_key`, `company_roles`, `fields_schema` JSONB, `is_synthetic` bool;
  keep existing `body`, `required_clauses`, `recommended_clauses`.
  Alternatively new table `contract_draft_templates`; prefer extending existing
  table to avoid duplicate concepts.

**Backend**
- `app/services/template_drafts.py`: validate fields, render deterministic text
  and DOCX using existing `python-docx`, no ML, no LLM.
- Endpoints under new router `/contract-drafts`:
  `GET /contract-drafts/templates?contract_type=&company_role=`,
  `POST /contract-drafts/preview`, `POST /contract-drafts` (creates draft
  Contract + version from generated document, audits, links template, owner
  resolution rules unchanged). Do not change existing upload endpoints or parser.
- Additive request fields to `POST /contracts` stay optional; new draft route
  can create the contract and version together or return fields for the existing
  create + version flow.

**Frontend**
- New `/contracts/new` page: type + company role select, template summary,
  structured field form with validation, preview/edit text, create draft.
- Keep existing "New contract" upload dialog and parser path working.
- Show links on `/contracts` page.

**Tests / measurable outcome**
- For each of 5 templates: generated text and DOCX pass existing
  `parse_document`, clause extraction and classifier; test reports found clause
  categories/counts and asserts all expected categories are present.
- Template choice test by type + role.
- Draft creation writes audit entry; forbidden role refused.
- Existing upload tests remain green.
- Report actual clause count per template (no invented numbers).

### Phase 4 - CRM-lite

**DB migration `0022_crm_lite`**
- `organizations`: `id`, `company_id` FK, `name`, `type` (`customer`,
  `supplier`, `vendor`, `partner`), `registration_ref` optional, `notes`,
  `is_synthetic` bool, `created_at`, `updated_at`. Unique per company + name
  where appropriate.
- `contacts`: `id`, `organization_id` FK, `name`, `email`, `phone`, `title`,
  `is_primary` bool, `is_synthetic` bool, timestamps.
- `contracts` add nullable `organization_id`, `primary_contact_id` FKs. Keep
  existing `counterparty` text; optionally backfill link only when explicitly
  matched, never guess.
- Optionally `zoho_external_id` columns only if adapter needs them; no required
  network call.

**Backend**
- New router `/organizations` (list/create/read/update, contacts nested or
  separate), role checks: write for admin/manager? Decide and document; at
  minimum admin/legal/manager/contract_user own-company create as allowed, read
  scoped by company; reviewers read within company. Forbidden role tests.
- New router `/contacts` or nested `/organizations/{id}/contacts`.
- `GET /organizations/{id}` returns organization, contacts, contracts (scoped
  by actor visibility) and obligations for those contracts.
- Extend contract create/update with optional `organization_id` and
  `primary_contact_id`, validated to be in the same company.
- Zoho adapter: `app/services/integrations/zoho.py` with interface
  `get_organization`, `sync_contact`; default config `ZOHO_ENABLED=false`;
  disabled path never calls network and returns mock/not-configured clearly.
  Add `.env.example` variable names only (no secrets).
- Audit every create/update/link.

**Frontend**
- New `/organizations` list and `/organizations/[id]` detail with contacts,
  contracts and obligations; nav item for allowed roles.
- Contract create/detail fields to pick organization and contact.
- Synthetic badge support.

**Tests / outcome**
- CRUD + permission tests, cross-company isolation tests, audit tests.
- Contract linkage validation (cannot link another company's org/contact).
- Zoho disabled test proves no network call; mock adapter test.
- External counterparty portal: **not built**; list as future work with reason.

### Phase 5 - filename clue with validation

**Backend**
- Pure module `app/services/filename_clues.py`:
  parse extension and stem for contract type keywords (NDA, MSA, SOW, vendor,
  service), company name candidates, and ISO/short dates; return clues with
  confidence/rules used.
- Compare clue with document text title/first page (first ~1500 chars) and with
  user's selected contract type/company. Output `agrees`, `disagrees` or
  `unknown`, with reason string. Never mutates selection; never overrides.
- Endpoint `POST /contracts/filename-clue` (or multipart helper) accepting file
  name + optional selected type/company; optional text preview if available.
  Same validation/size limits as upload; no file persistence.
- Integrate result into upload dialog/create flow as read-only hint.

**Frontend**
- Show clue card in upload dialog and `/contracts/new` if a file is selected:
  suggested type/company/date, match status, reason, and "not applied" rule.

**Tests / measurable outcome**
- Unit tests for at least 20 filenames (include misleading names such as
  `NDA_vendor_msa_2025.pdf`, wrong dates, no type, multi-company) with counts of
  `agrees`, `disagrees`, `unknown` reported from actual test run.
- Test proves user-selected type stays unchanged after clue result.
- No hidden side effects; audit not required for read-only clue (if UI submits
  contract, existing create audit covers it).

### Phase 6 - synthetic business data

**DB migration** (can be combined with earlier if timing fits, but keep additive)
- Add `is_synthetic` boolean default false to `contracts`, `contract_templates`,
  `organizations`, `contacts`, `company_profiles`, and optionally `approvals`
  or tracking events if synthetic scenario marking needs it. Existing rows stay
  false unless clearly demo? Do not relabel existing data silently; new seed sets
  true on its own rows.

**Backend script**
- New deterministic script `backend/scripts/seed_synthetic_demo.py` (fixed seed
  constant, idempotent by stable synthetic keys):
  5 company profiles, 10 counterparties (organizations + contacts), 5 templates
  (NDA/MSA/SOW/Vendor/Service), 20 contracts covering supplier, service
  provider, customer and procurement cases, and 5 approval scenarios including
  at least one rejection with comment and one change request. Every created row
  has `is_synthetic=true` and a recognizable demo marker/prefix.
- Runs locally only; no external calls; does not delete existing data.

**Frontend**
- Reusable `SyntheticBadge` component shown on contracts, detail, organizations
  and templates where `is_synthetic` is true.
- `DEMO.md` at project root: click-by-click viva walkthrough (login, org,
  template draft, risk blocks, approval including reject/change request,
  activation, obligations, renewal, audit).

**Tests / measurable outcome**
- Seeder test/run twice: same counts and no duplicates; every created row
  flagged synthetic; exact counts 5/10/5/20/5.
- Demo checklist can be followed with existing pages after implementation.
- Full suite green; report counts.

### Phase 7 - Zoho study (research only, can run in parallel)

- Read official Zoho CRM and Zoho Contracts documentation only.
- Write `ZOHO_REFERENCE.md`: accounts/contacts model, template-based contract
  creation, approvals, obligations and renewals; "ideas worth adopting", "ideas
  we skip and why"; every statement has source URL + access date (2026-12-16 or
  actual access date). If a page cannot be fetched, say so and do not guess.
- No code or API integration required by this phase.

## 7. Security and quality rules applied to every phase

- New endpoints use existing `get_current_user` and role checks; add negative
  tests for a role that must not read/change.
- Company scoping in service layer with two-company tests. DB role bypasses RLS
  (documented in RECON.md); do not claim database isolation.
- Every create/update/review/link action calls `audit_chain.append` with actor,
  action, resource and payload; test audit row exists.
- Pydantic validation on all new fields; enum checks; file uploads use existing
  `validate_upload` limits and extension checks; never trust client type/role.
- Suggestions text only; no auto-change of contract text.
- No secrets in files, logs, backups or results; no paid API; no new LLM call.
- Log every changed file in `CHANGES.md` (file, what, why).
- Test counts before/after each phase; full suite at phase end; frontend
  `npm run build` after frontend changes.

## 8. Phased execution and checks

| Phase | Work | End-of-phase check | Expected demo script |
|---|---|---|---|
| Baseline | Recon, backup, plan | `302 passed, 16 skipped`; head 0019 | Show current approval + risk panel |
| 1 | Playbook file, migration 0020, finding fields, 3 blocks, review actions | New risk tests + full suite >= baseline; 8/8 policies covered; unchanged-text test | Open approval modal on a risky contract; show 3 blocks; accept/dismiss/escalate a finding; show contract text unchanged |
| 2 | Company profile + role + settings, migration 0021, service scoping | 6 worked role examples; cross-company and forbidden tests; full suite | Switch company role; show same clause different result; edit max payment days and rescan |
| 3 | 5 structured templates + drafts + `/contracts/new` | 5 template generator/parser/classifier tests; full suite; frontend build | Create Vendor Agreement draft from form, edit, save, see extracted clauses |
| 4 | Organizations/contacts, links, Zoho mock, migration 0022 | CRUD, RBAC, isolation, audit, Zoho-off tests; full suite; frontend build | Create vendor org + contact; open org page; link contract; see obligations |
| 5 | Filename clue module + UI hint | 20+ filename tests with agreement counts; non-override test; full suite | Select misleading filename; see disagrees/unknown reason; user choice kept |
| 6 | Synthetic seed, badges, DEMO.md | Deterministic seed test/counts; synthetic flags; full suite; frontend build | Run seed; follow DEMO.md click path; show synthetic badge |
| 7 | Zoho reference doc | Source URL + date check; missing pages stated | Show adoption/skip table and source links |

## 9. Decisions needed before/at "go"

1. Confirm this plan order and scope.
2. Confirm company scoping model: single company per user (`users.company_id`)
   with migration-created default company for existing rows. This keeps current
   data visible and allows two-company isolation tests.
3. Confirm who may edit `/settings/company` and CRM-lite organizations:
   proposed `admin` and `legal` edit company settings; `admin`, `manager`,
   `contract_user` may create/edit organizations they own; reviewers read within
   company. I can use existing role rules if you prefer another choice.
4. External counterparty portal stays future work unless you ask for it
   separately.
5. Phase 7 research can run in parallel with Phase 1 after "go".
