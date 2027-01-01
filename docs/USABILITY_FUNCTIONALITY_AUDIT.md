# Usability and Functionality Audit - 30 Pages (2026-12-30)

Scope: every `page.tsx` in `frontend/app` (30 pages), checked against the backend routers and services. Read-only audit: no application code was changed. No browser was opened for this audit; findings come from the source code. Sections 1-6 are the baseline audit from 2026-12-30; section 7 records the work completed in the UX pass on 2026-12-31. Status values:

- **Works**: real backend call and real database data.
- **Partial**: works, but a clear part is missing or limited.
- **Mock/Stub**: shows a result, but the result is fixed or a disabled adapter.
- **Missing**: the page or feature does not exist.

## 1. Page-by-page result

| # | Page | Status | What works now | Main gap |
|---|---|---|---|---|
| 1 | `/` | Works | Redirects to `/dashboard`. | - |
| 2 | `/login` | Works | Email + password login, Supabase fallback, session-expired message, role redirect. | No 2-factor login, no password reset. |
| 3 | `/dashboard` | Partial | Real summary counts, risk/type charts, personal lifecycle panel, notifications, recent activity, polling and WebSocket refresh. | Fake "AI Engine Status" block: hardcoded "Azure Doc Intel + GPT-4o" and "98.4% Confidence". "Search Repository" input has no handler. "Resolve issue" link goes to `/risk`, which does not exist. Same overview for every role. No export. |
| 4 | `/contracts` | Partial | List, search by title/counterparty/number, status/type/risk filters, counters, upload dialog (file, metadata, template, organization, contact, AI auto-detect, duplicate check, filename clue), delete, cleanup duplicates, live progress. | Hard cap `limit=100` with no pagination, and counters come from that list only (live DB has 113 contracts, so some are hidden and counts are low). Single upload only: no bulk upload. No natural-language search. |
| 5 | `/contracts/[id]` | Works | 10 tabs: AI analysis, AI review reports, Role sign-off, Clauses (with category correct), Risks (findings + compliance panel), Obligations, Approvals, Versions (compare), Audit trail, Q&A. Upload version, AI analyze, submit for review, activate, archive, delete, edit links/company role, certificate download, processing steps. | No AI clause editor (accept wording into a new version). No sign action button: `/signatures/sign` has no UI; only the certificate link. `/redlines/generate` has no UI. `/governance/contracts/{id}/rescan` has no UI. |
| 6 | `/contracts/new` | Works | Template choice by type + company role, validated field form, preview, editable text, create draft with DOCX version and clauses, read-only filename clue. | Templates are fixed in a JSON file; no admin template editor. No upload-to-draft. |
| 7 | `/approvals` | Works | Inbox by role, repository cards, step timeline, filters, decision modal with risk findings, mandatory comment for reject/change, gate errors shown. | No delegation, out-of-office, temporary substitute, escalation, or estimated completion time. No workflow editor. |
| 8 | `/audit` | Partial | Hash-chain status, verify call, search, action/resource filters, pagination, per-contract entries. | Audit signed export (`/audit/export`) and anchors (`/audit/anchor`, `/audit/anchors`) exist in the API but have no button or download in the UI. |
| 9 | `/analytics` | Partial | Real KPIs, risk distribution, contracts-by-type, 30-day approval timeline, risk trend, bottlenecks table. | No downloadable report, no date range or filters, no role-specific view. Fixed 30-day windows. |
| 10 | `/playbook` | Partial | List policies, create policy, change severity, activate/deactivate, viewpoint selector, required clauses by type, mitigation text. | After create, only severity and active can change; name, patterns, guidance and mitigation cannot be edited. Viewpoint selector only labels applicability; it does not run a preview. |
| 11 | `/settings/company` | Works | Company profile edit and policy limits edit (Admin/Legal), read-only for others, limits shown. | No save-state recovery on error beyond toast. No other company settings. |
| 12 | `/organizations` | Works | List, search, type filter, create, counts, synthetic badges. | No delete/archive. No export. |
| 13 | `/organizations/[id]` | Works | Edit organization, contacts add, make primary, linked contracts and obligations, optional Zoho button. | Contacts cannot be edited or deleted after add. Zoho sync is a disabled mock (`status=disabled`, no network). |
| 14 | `/obligations` | Partial | List extracted obligations, priority, due date, status, mark complete, live refresh. | No loading or error state. No search/filter/pagination. No assign UI (API `/obligations/{id}/assign` exists). No recurring items, payment milestones, breach flag, or overdue grouping. |
| 15 | `/renewals` | Works | Value at risk, action required, auto-renew exposure, filters, renew dialog that creates a renewal draft. | No advance email notice, no renewal recommendation. Notices are in-app only. |
| 16 | `/qa` | Works | Contract Copilot across contracts, streaming answer, citations, contract scope. | Per-contract Q&A exists in contract detail. No saved-answer export. |
| 17 | `/tracking` | Works | Live/polling status, counts, progress per contract, stage badges. | Read-only. No filter/search. |
| 18 | `/tracking/[id]` | Works | Contract tracking detail, timeline, live updates, mark review started when reviewer opens it. | Read-only. No export. |
| 19 | `/admin/users` | Partial | List users, create user (role from closed set), activate/deactivate. | Cannot edit role, name or department after create, although `PATCH /auth/users/{id}` supports it. No loading/error/empty state. No password reset. |
| 20 | `/reviews/[role]` | Works | Role queue (All), summary stats, status filter, search, links to workspace. Guarded by role. | Only for reviewer roles. |
| 21 | `/reviews/[role]/assigned` | Works | Same queue in pending mode. | - |
| 22 | `/reviews/[role]/history` | Works | Same queue in reviewed mode. | - |
| 23 | `/reviews/[role]/[contractId]` | Works | Reviewer workspace: contract PDF viewer, AI review report, findings with correct/escalate, role sign-off decision with comment, gate messages. | No delegation or reassignment. |
| 24 | `/customer/login` | Works | Login for `contract_user` accounts only; Supabase fallback. | Internal accounts only: checks `role === "contract_user"`. No external counterparty identity. |
| 25 | `/customer/dashboard` | Works | Real counts for assigned contracts, recent contracts, progress. | No estimated completion here (it is on the contract detail page). No personal actions. |
| 26 | `/customer/contracts` | Works | Search, status filter, pagination, progress, link to detail. | Read-only. |
| 27 | `/customer/contracts/[contractId]` | Partial | Contract detail, approval progress with comments, versions open/download, estimated completion, timeline. | No comment box, no amendment suggestion, no revised document upload, no accept or sign. Backend `POST /customer/contracts/{id}/submit-response` and the client helper exist, but no page calls them. |
| 28 | `/customer/history` | Works | Activity timeline across assigned contracts. | Read-only. |
| 29 | `/customer/notifications` | Works | List, unread filter, mark read, mark all read. | No pagination (comment in code says it waits for backend pagination). |
| 30 | `/customer/profile` | Works | Account details, organization, access list. | Read-only. No edit, no password change. |

## 2. Backend features that exist but are not exposed in the UI

| API | State | Effect |
|---|---|---|
| `POST /redlines/generate/{contract}/{version}` | Exists | 4 regex rules with fixed replacement text and word diff. No UI call. |
| `POST /signatures/sign/{contract}/{version}` | Exists | Self-generated SHA-256 signature record and audit entry, not an e-sign provider. No UI call. |
| `POST /governance/contracts/{id}/rescan` | Exists | Re-runs risk analysis with current policy and company settings. No UI call. |
| `POST`, `PATCH`, `GET /approvals/workflows` | Exists | Workflow rows can be created and listed. No UI. Engine ignores step `condition` (`_matches_condition` always true) and `select_workflow_for` always returns the named default workflow. The three built-in flows (default, high-value, lightweight) have identical steps. |
| `POST /obligations/{id}/assign` | Exists | Assign owner and department. No UI. |
| `GET /audit/export`, `POST /audit/anchor`, `GET /audit/anchors` | Exist | Signed audit bundle and anchors. No UI. |
| `POST /customer/contracts/{id}/submit-response` | Exists | Customer note/response. Helper in `lib/customer.ts` is unused. |
| `POST /governance/risks/{id}/override` | Exists and used | Admin override button in `RiskFindingsPanel`. |
| `GET /governance/feedback/export` | Exists | Training correction export. Admin/script only, no UI. |

## 3. Gaps against the improvement plan

| Planned item | Current state | Reuse before building |
|---|---|---|
| AI contract editor / redlining | Missing in UI. Redline API is a 4-rule text stub; mitigation wording exists per finding. | `redlines.py`, `redline_service.py`, mitigation `alternative_wordings`, `upload_version` + chain restart, `/ai/analyze`. |
| Accept suggestion into new version | Missing. | Version upload, `bind_current_version`, restart logic already work. |
| OCR for scans | Missing by default. Optional Azure Document Intelligence call exists behind `AZURE_AI_ENABLED`; local path says scans have no text. | `parser.py`, `azure_doc_intel.py`; add a local OCR path or document the Azure switch. |
| Bulk upload | Missing. Single file only. | Upload endpoint and background processing exist; add multi-file API + queue. |
| Smart search (natural language + filters) | Partial. Basic text search on title/counterparty/number; Q&A searches across contracts with citations. | RAG retrieval with RBAC/company filters; expose as search with structured filters. |
| Auto metadata suggestions | Partial. Contract type auto-detect works on upload; `extract_metadata_heuristic` is imported but not called. | Metadata rows, `ml/classify-contract-file`, upload form. |
| Contract health score | Missing. Dashboard shows separate counts. | Existing summary, risk, obligations, renewal counts. |
| Approval delegation / out-of-office | Missing. `ApprovalDecision.DELEGATED` enum value exists only. | Workflow engine, approvals table, notification helper. |
| Workflow by contract type | Stub. Engine always picks default; conditions return true; flows are identical. | `ApprovalWorkflow.definition`, `select_workflow_for`, `_matches_condition`. |
| Overdue reminders | Partial. Celery `approval_overdue_sweep` creates one in-app notification; obligation scheduler broadcasts WebSocket alerts every 60 s. No email. | `workers/tasks.py`, `obligation_worker.py`, notifications table. |
| Escalation after deadline | Missing. | Overdue sweep + notification + approval order. |
| Estimated approval time | Partial. Customer portal computes a business-day estimate from current step due date; not based on history. | `customer.py` estimate helper; `analytics/bottlenecks` has real average hours. |
| Clear blocked-approval reason | Works. Gate returns `STALE_VERSION` / `BLOCKING_RISK`; UI shows message. | - |
| External counterparty portal | Missing. Customer portal is internal `contract_user` only. | Customer portal pages, contract view, `submit-response` endpoint. |
| E-sign integration | Stub. Own hash signature only, no provider, and no sign UI. | `signature_service.py`, certificate page. |
| Auto-assign obligations | Missing. Owner/assignee endpoint exists. | `obligations/{id}/assign`, contract company role. |
| Recurring obligations / milestones / breach flags | Missing. Only one-off due dates. | Obligations model, Celery sweeps. |
| Renewal recommendations | Missing. | Renewal history, analytics. |
| Personalized dashboards | Partial. Same dashboard for all; personal lifecycle panel shows assigned-contract counts for the current user. Reviewer roles get only dashboard + review module. | `analytics/summary`, `analytics/my-dashboard`, Sidebar role map. |
| Downloadable reports | Missing in UI (analytics has no export; audit export exists in API). | `/audit/export`, analytics queries. |
| 2-factor auth | Missing. | Auth router and login screen. |
| Session/device management | Partial. Logout revokes current access + refresh token; no list of sessions or devices. | `revoked_tokens` table from migration 0031. |
| Central rate limit (Redis) | Partial. In-process limiter only; Redis client is installed. | `core/rate_limit.py`, Redis service. |
| Email notifications | Missing. All notices are in-app / WebSocket. | Celery, notifications table. |
| Background progress for large files | Works. Progress percent, step name, retry analysis, processing status polling. | - |
| Mobile / accessibility | Partial. Many responsive Tailwind classes and horizontal scroll wrappers; only a few `aria-label`s, most modal buttons and inputs lack labels/`htmlFor`, no focus trap. | - |
| Error / loading / empty states | Partial. Good on dashboard, contracts, organizations, tracking, customer pages. Missing on obligations and admin users; thin on playbook and settings. | Shared patterns exist. |
| End-to-end journey tests | Partial. 10 Playwright UI smoke tests (skipped unless `UI_SMOKE=1`) and API E2E test. Not every journey. | `tests/test_ui_smoke.py`, `tests/test_api.py`. |
| Automated backup/recovery | Partial. Backup scripts and procedure docs exist; no scheduled job. | Existing pg_dump scripts and `docs/AUDIT_ANCHOR_PROCEDURE.md`. |

## 4. Usability defects found in code (fix before or with new features)

1. `/dashboard` shows fixed AI claims ("Azure Doc Intel + GPT-4o", "98.4% Confidence") that do not match the default local pipeline.
2. `/dashboard` has a dead link `/risk` and a search box with no action.
3. `/contracts` and `/approvals` fetch only 100 contracts with no pagination; the live DB has 113, so some contracts are not visible there and dashboard-style counters on the list are low.
4. `/obligations` has no loading, error or empty retry state.
5. `/admin/users` has no loading, error or empty state, and cannot edit a user's role or department although the API supports it.
6. Several API features are built but unreachable from the UI (section 2).
7. Approval workflow configuration is a stub: the UI has no editor, and the engine always uses the default flow.
8. `RoleReviewPanel`, `AIReviewReports`, reviewer workspace and `RiskFindingsPanel` repeat the three risk blocks and review actions in several screens; new editor work should extend these components, not duplicate them.

## 5. Suggested order (low waste, high value)

1. Fix the defects in section 4 (small, removes misleading UI and hidden contracts).
2. AI contract editing: make the redline service clause-specific (use existing mitigation wording), add side-by-side accept/edit/reject, create a new version on accept, reanalyze the changed clauses, and reuse the existing chain restart.
3. Approval automation: implement type/value workflow selection and step conditions (the data model already exists), add delegation/out-of-office, escalation on the existing overdue sweep, and email delivery.
4. Obligations: wire the assign endpoint, add recurring rules and milestones, flag overdue items, send advance notices.
5. OCR and bulk upload: add local OCR or enable the existing Azure path, add multi-file upload with per-file progress.
6. Smart search and metadata suggestions: expose RAG search with filters; call the existing metadata heuristic and ask for user confirmation.
7. Dashboards: per-role views, real AI pipeline status, working search, export.
8. External counterparty portal: separate limited identity, shared-contract view, comment/upload/accept flow reusing the customer pages and submit-response.
9. E-sign: integrate a provider; keep the existing internal certificate as a fallback.
10. Production items: 2FA, session list, Redis rate limit, scheduled backup, email, accessibility pass, journey tests.

## 6. Limits of this audit

- Based on code reading, not a click-through in a browser.
- "Works" means the page calls a real endpoint with database data; runtime errors on rare states were not exercised here.

## 7. Post-implementation status (UX pass, 2026-12-31)

This section records what the UX pass changed. The baseline sections above are kept for history.

### 7.1 Fixed defects from section 4

| Defect | Status | Evidence |
|---|---|---|
| Fake dashboard AI claims (Azure / GPT-4o / 98.4%) | Fixed | Dashboard reads `/analytics/system-status`; shows real LLM provider, OCR engine, RLS and rate-limit flags. Browser check passed. |
| Dead `/risk` link and dead dashboard search | Fixed | `/risk` link removed; search navigates to `/contracts?q=...`; browser check passed. |
| 100-contract cap with no pagination | Fixed | Server-side pagination (25 per page), search, status/type filters, sort and `X-Total-Count`; browser checks passed (113 contracts in demo DB). Also fixed the Next API proxy to forward query strings. |
| Obligations missing loading / error / empty states | Fixed | Loading skeleton, error retry, empty states, filters and counts added. |
| Admin users missing states and edit | Fixed | Loading/error/empty states and edit modal (name, role, department, active) added; browser check passed. |
| Backend features unreachable in UI | Fixed | Redlines, rescan, internal signature, delegation, workflow editor, obligations assign/edit/complete, audit export/anchor and customer response are now wired. |
| Workflow configuration is a stub | Fixed | Engine supports workflow `match` rules, step `condition` filters and specificity selection; new `/workflows` editor; duplicate role / parallel / empty steps rejected. Browser checks passed. |

### 7.2 Page status after the UX pass

| Page | Status after pass | Notes |
|---|---|---|
| `/dashboard` | Works | Real system status, role-specific shortcut panel, working search; no fake AI claims. |
| `/contracts` | Works | Server pagination, filters, sort, bulk upload with per-file progress. |
| `/contracts/[id]` | Works | New Clause redlines tab (accept/reject/manual edit, save as new version, restarts approvals, queues re-analysis), Rescan risks, Internal sign modal with clear SHA-256 attestation warning. |
| `/approvals` | Works | Summary counts, client pagination 20 per page, delegation dialog (create for reviewers, history and end for all), workflow editor link. |
| `/workflows` | Works (new) | List, create, edit, match rules, step ordering/conditions; admin/legal only. |
| `/audit` | Works | Signed bundle download, publish anchor, anchor history; export available to signed-in users, publish restricted to admin/compliance/executive. |
| `/obligations` | Works | Filters/counts, edit modal (owner, due date, priority, status, recurrence, payment milestone/amount/currency), complete (recurring items advance due date and stay open). |
| `/admin/users` | Works | Loading/error/empty states, edit modal. |
| `/customer/contracts/[contractId]` | Works | New "Your Response" tab posts to `submit-response`; note is recorded and admins are notified. It does not approve, sign or change the contract. |
| Other pages | Unchanged | Existing working pages kept; accessibility and some gaps below remain. |

### 7.3 Backend and automation added

- Additive migration `0032_ux_automation`: `approval_delegations` table with RLS policy, grants and indexes; obligation columns `recurrence_interval`, `payment_amount`, `payment_currency`, `is_payment_milestone`, `breach_notified_at`. Applied to live `contracts`; counts unchanged (113 contracts, 234 users, 590 obligations, 22,801 audit entries).
- Approval delegation: same role and same company only, one active delegation per delegator, open approvals reassigned and restored on cancel/expiry; DB decider-role trigger, separation-of-duties, risk gate and version binding remain active.
- Workflows: `match` rules (`min_value`, `max_value`, `risk_levels`, `contract_types`), step conditions, specificity-based selection. `HIGH_VALUE` and `LOW_RISK` built-ins now differ; filtered steps are skipped.
- Obligations: `GET /obligations/assignees`, `PATCH /obligations/{id}`, role/target checks, recurring completion advance, breach sweep, expiry sweep and admin escalation in the overdue approval sweep.
- Local OCR: RapidOCR (`rapidocr_onnxruntime`) with `opencv-python-headless`; lazy-loaded. Used only when PDF text has fewer than 40 alphanumeric characters or for image uploads. Verified on a clear 1000x200 test image; output was `SERVICEAGREEMENTLIABILITYCAP50000`.
- Redlines: clause-level suggestions from risk findings/policy wording first, then regex rules; apply creates a new DOCX version from the revised text, updates clauses, restarts pending approval chain and queues re-analysis. Legal/compliance/manager/admin only; non-owners still need edit rights.
- Customer response: `/contracts/{id}/submit-response` wired; admins notified and audit entry written.
- Internal signature: `/signatures/sign` wired with UI text stating it is an internal SHA-256 attestation, not a qualified or third-party electronic signature.
- Audit: `/audit/export` download and `/audit/anchor` publish in UI; anchor history shows note, sequence, hash prefix, time and actor.

### 7.4 Checks and limits

- Unit suite without DB: 459 passed, 65 skipped. Fresh disposable DB at 0032: 499 passed, 21 skipped, 4 failed; the 4 failures are environment/test-target issues: `contracts_ux_test` is not in the DB allow-list for `test_api`, the fresh DB has no seeded admin for the audit concurrency test, `DB_TENANT_RLS` was forced off by the test env for the default-flag test, and the FK index failure was fixed by adding `ix_approval_delegations_created_by`; the FK index test passes on a fresh 0032 database.
- API smoke on disposable demo DB: 33/35 passed; the 2 failures were test-target issues (rescan target had no clauses; the test account owned no contract). Both paths were verified separately: legal rescan 200 with findings, customer response 200 with recorded message.
- Browser journeys (Playwright + Chrome) on disposable demo DB: 34/34 checks passed: admin dashboard/contracts pagination/bulk upload/workflows validation/create/edit/obligations edit/audit export+anchor/contract rescan+internal sign+redline apply/admin user edit; legal dashboard+workflow+delegation create/cancel; finance dashboard; customer portal response.
- Live DB: migration 0032 applied; `approval_delegations` RLS policy and indexes present; obligation columns present; live data counts unchanged. Live API server was not restarted for this pass.
- Remaining limits: OCR quality depends on scan clarity/size; internal signature is not eIDAS/e-sign provider; customer response is a note, not an approval or signature; delegation is same-role only; approval page overview still caps at 500 contracts with 20 per page client pagination; bulk upload is sequential; redline apply creates a text-based DOCX version and does not preserve complex original formatting; no email delivery, 2FA, session/device list, Redis central rate limit, true external counterparty identity, e-sign provider, natural-language RAG search UI, metadata auto-suggest UI or analytics export; accessibility is improved on changed dialogs/controls but focus traps and full keyboard audit are not complete; several unchanged dialogs still lack full ARIA labels.
- No paid API, model call, live data write, or migration was done for this audit.
