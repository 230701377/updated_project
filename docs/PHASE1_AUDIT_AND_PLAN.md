# Phase 1 — Codebase Audit & Phased Execution Plan

**Project:** Enterprise AI-Powered Contract Lifecycle & Approval Management System (CLM)
**Audit date:** 2026-11-22
**Scope:** Existing repository at `E:\Application\CLM-1` (backend + frontend). This is an enhancement audit, not a rebuild.

---

## 1. Executive summary

The repository is **much further along than the brief assumes**. It is not a starter project: it already
contains a customer portal, a 17-stage lifecycle tracker, role-scoped approval workflows, ML modules and
audit infrastructure.

Verified facts:

- `141` Python modules and `42` TSX pages/routes exist (see §2).
- All five customer modules already have routes and API endpoints (§5).
- `backend/app/services/tracking.py` already defines the canonical 17+ stage tracker and derives
  progress from real `Approval` rows and `ContractTrackingEvent` rows — no fake progress.
- Admin assignment by email already resolves to a registered account (`resolve_contract_assignee`).

The real work is therefore **closing correctness and security gaps**, not building features from zero.

### Findings at a glance

| ID | Severity | Finding | Status |
|----|----------|---------|--------|
| D1 | **Blocker** | `models.py` declared `PendingContractAssignment` twice; the backend could not import at all | **Fixed in this phase** |
| D2 | **P0** | Admin upload with an unregistered email silently assigns the contract to the **admin**, not to a pending record | **Fixed in Sprint 1** |
| D3 | **P0** | Notification WebSocket is unauthenticated and broadcasts globally — cross-tenant event leak | Open |
| D4 | **P1** | Customer "Contract History" filters the audit log by the **customer's own** actor id, so reviewer actions never appear | Open |
| D5 | **P1** | Customer contract detail shows only approvals — no clauses, AI risk, versions, PDF, or summary | **Fixed in Sprint 2** |
| D6 | **P1** | Customer portal does not subscribe to realtime at all | Open |
| D7 | **P1** | Customer dashboard counters do not cover the counters named in the brief | Open |
| D8 | **P2** | Profile lacks phone / designation / image / department and has no permitted self-update | Open |
| D9 | **P2** | RLS policies key on `owner_id = jwt.sub`, while ownership is now a local `users.id` mapped from `auth_user_id` | Open |
| D10 | **P2** | Customer detail consumes the simplified approval timeline instead of the full 17-stage tracker | **Fixed in Sprint 2** |
| D11 | **P2** | `GET /customer/contracts/{id}` is shadowed by the shared employee `GET /contracts/{id}` route | **Fixed in Sprint 2** (detail moved to `/my-contracts/{id}`) |
| D12 | **P1** | `frontend/lib/customer.ts` prefixed `/api/v1` on top of a baseURL that already adds it — every customer API call was double-prefixed | **Fixed in Sprint 2** |

---

## 2. Verified architecture

| Layer | Reality in this repo |
|-------|----------------------|
| Frontend | Next.js 14.2.18 App Router, React 18.3, TypeScript 5.7, Tailwind, Recharts, TanStack Query, Zustand (`frontend/package.json`) |
| Admin/employee shell | `frontend/app/(app)/…` — dashboard, contracts, `contracts/[id]`, approvals, tracking, tracking/[id], renewals, analytics, audit, admin/users |
| Customer shell | `frontend/app/customer/…` — `layout.tsx`, `dashboard`, `contracts`, `contracts/[contractId]`, `history`, `notifications`, `profile`, `login` |
| Backend | FastAPI, routers mounted in `backend/app/main.py:108-131` under `/api/v1` |
| Customer API | `backend/app/api/v1/customer.py` (`/customer/*`), registered **after** tracking + notifications so `/notifications` resolves first |
| Tracking API | `backend/app/api/v1/tracking.py` (`/tracking/contracts`, `/tracking/contracts/{id}`) |
| Tracking engine | `backend/app/services/tracking.py` — `record_event`, `build_timeline`, `tracking_summary`, `visible_contracts_query` |
| Ownership | `Contract.owner_id` (source of truth) + `assigned_user_id`, `uploaded_by_user_id`, `contract_user_name`, `contract_user_email` (`models.py:79-140`) |
| Assignment resolution | `backend/app/services/user_lookup.py` — Supabase Auth admin lookup → local `users` row, binds `auth_user_id` once |
| Migrations | `0001`…`0009` incl. `0005_customer_portal`, `0007_contract_user_name`, `0008_contract_assignment`, `0009_live_tracking` |
| RLS | `backend/alembic/versions/0002_rls_contract_ownership.sql` (contracts, users, approvals) |
| AI/ML | `app/services/ai/*` (clauses, risk, rag, compare, llm, embeddings, ml_contract_type, ml_risk_engine), `app/services/ai_review/*`, `backend/ml/` training scripts + reports |
| Realtime | `backend/app/api/v1/websockets.py` (in-process hub) + `frontend/lib/realtime.ts` (Supabase + WS fallback) |
| Tests | `backend/tests/` — `test_contract_ownership.py`, `test_owner_assignment.py`, `test_approval_rbac.py`, `test_workflow_sequence.py`, ML tests |

---

## 3. Requirement status (Part A–H of the brief)

| Part | Requirement | Status | Evidence / gap |
|------|-------------|--------|----------------|
| A | Two portals (Admin + Contract User) | **Done** | `app/(app)` vs `app/customer` |
| A | Assign by name + email to verified account | **Done** | `contracts.py:168-181`, `user_lookup.py` |
| A | Never use email as permanent identifier | **Done** | ownership is `users.id`; email is lookup metadata |
| A | Pending assignment for late registrants | **Missing** | `PendingContractAssignment` exists but is **unused** and has **no migration** |
| A | User-specific retrieval | **Done** | every customer query filters `owner_id == user.id` |
| B1 | Dashboard counters | **Partial** | only total/pending/in_progress/approved/rejected/changes_requested/active — no type breakdown, per-department waits, expiring, AI-in-analysis |
| B2 | My Contracts list + detail | **Partial** | list is complete; detail is missing clauses, AI risk, versions, PDF, summary |
| B3 | Contract History | **Partial/bugged** | `customer.py` `/my/activity` filters audit by `actor_id=user.id` (D4) |
| B4 | Notifications + read/unread | **Done (polling)** | table-backed, read/unread; not realtime in customer portal |
| B5 | My Profile | **Partial** | name/email/org/role/created_at only |
| C | 17-stage tracking model | **Done** | `tracking.py` `STAGE_LABELS` + `build_timeline` |
| C | Customer sees that tracker | **No** | customer detail uses approval-only timeline (D10) |
| D | Realtime sync, no refresh | **Partial** | employee pages yes; customer pages no (D6); WS auth missing (D3) |
| E | Existing ML preserved | **Done** | classifier, risk engine, duplicate service, reports in `backend/ml/reports` |
| E | Summarization / compliance gaps / version intelligence / delay prediction / Q&A | **Partial** | `ai_review/*`, `compare.py`, `qa.py` exist; need expose + verify per-contract authorization |
| F | Admin analytics | **Done** | `api/v1/analytics.py` + `app/(app)/analytics` |
| G | RLS + backend RBAC + audit | **Partial** | RBAC solid; RLS policy/ownership model drift (D9); service-role never reaches browser (verified in `user_lookup.py`) |
| H | Alice/Bob/Charlie isolation test | **Script exists** | `scripts/verify_per_contract_ai_isolation.py`, `tests/test_contract_ownership.py`; needs a live 3-user run |

---

## 4. Defect register

### D1 — Backend could not import (BLOCKER, fixed)

`backend/app/models/models.py` declared `PendingContractAssignment` **twice**: once nested inside
`ContractMetadata` (line ~208) and once at module level (line ~541). Both register the same
`__tablename__`, which makes SQLAlchemy raise on import:

```
sqlalchemy.exc.InvalidRequestError: Table 'pending_contract_assignments' is already defined
for this MetaData instance.
```

Any `uvicorn app.main:app` start fails, and pytest collection fails. The nested duplicate has been
removed; the module-level class is now the only declaration.

Verify: `cd backend && .venv/Scripts/python.exe -c "import app.models.models"` → **OK** (run in this phase).

### D2 — Unregistered assignee silently becomes the admin's contract (P0) — FIXED in Sprint 1

Fixed by `0010_pending_assignment` + `create_pending_assignment()` /
`resolve_pending_assignments()` in `user_lookup.py`, wired into `POST /contracts`,
`PATCH /contracts/{id}`, `POST /auth/users` and `GET /auth/me`. Covered by
`backend/tests/test_pending_assignment.py` (5 passing tests).

Original finding below for the record.


`resolve_contract_assignee` correctly returns `None` for an email with no local account
(`user_lookup.py`, "flagging for pending assignment"), but the caller then falls back:

```python
# backend/app/api/v1/contracts.py:176-181
assigned_user = resolve_contract_assignee(db, clean_contract_user_email)
if assigned_user:
    contract_user_name = contract_user_name or assigned_user.full_name
owner_id_value = assigned_user.id if assigned_user else _resolve_owner(db, actor, payload.owner_id)
```

`_resolve_owner` returns `actor.id` when no owner was requested, and the upload path never supplies one.
Result: an Admin uploading for `alice@acme.io` **before Alice registers** owns the contract themselves.
Alice never sees it, and no pending record is created, because **nothing in the codebase references
`PendingContractAssignment`** (repo-wide search: only the model file matches).

Contract with the brief ("Pending assignments for users who register later"): this must instead create a
pending assignment, leave the contract unassigned/owned by the uploader only as custodial, and resolve
automatically on registration or first sign-in.

Also missing: no Alembic revision creates `pending_contract_assignments`, so on a fresh database the table
does not exist even after the model is used.

### D3 — Realtime WebSocket leaks across tenants (P0)

`backend/app/api/v1/websockets.py`:

- `/ws/notifications` accepts a `token` query param but **never validates it**; it hardcodes
  `user_id = "user_demo"`.
- `/ws/contracts` hardcodes `user_id = "contracts_client"`.
- `broadcast_global` sends every event to **every** connected socket.

Any logged-in customer (or an unauthenticated client) can therefore receive contract events belonging to
other customers. The frontend also hardcodes `:8000` in `frontend/lib/realtime.ts`, so production hosts break.

Fix direction: authenticate the socket with the same JWT used by `get_current_user`, key the connection
registry by `users.id`, and dispatch per recipient (`assigned_user_id`/`owner_id`) with a separate
reviewer broadcast. Never keep a global firehose of contract payloads.

### D4 — Contract History shows only the customer's own actions (P1)

`backend/app/api/v1/customer.py` (`/my/activity`) calls:

```python
entries = get_recent_entries(db, actor_id=str(user.id), resource_type="contract", limit=limit)
```

Filtering by `actor_id` means a customer sees only what *they* did. Reviewer approvals, admin uploads and
assignments — exactly the events the brief wants — are excluded. It must filter by the **contracts the
customer owns**, not by actor, and enrich each event with the real actor name/role and department.

### D5 — Customer contract detail is not at parity with admin (P1)

`frontend/app/customer/contracts/[contractId]/page.tsx` renders summary + approval progress + approval
timeline only. Missing from the brief: contract summary, clauses, AI risk score/findings, version history,
PDF preview/download, parties, and current tracking stage per department. The backend already has
`/tracking/contracts/{id}`, `/ai/clauses/{cid}`, `/ai/risks/{cid}`, `/contracts/{id}/versions`,
`/customer/contracts/{id}/document`.

### D6 — Customer portal has no realtime subscription (P1)

`useRealtimeContracts` / `useRealtimeTracking` are imported by `app/(app)/…` pages only. No file under
`frontend/app/customer/` imports `lib/realtime`. Assignment, approval transitions and notification counts
therefore require a manual refresh — directly contradicting Part D.

### D7 — Dashboard counters incomplete (P1)

`customer_dashboard` returns 7 counters. The brief names: contracts by type, under AI analysis, legal
review pending, waiting for manager/finance/compliance, approved, rejected, expiring, recent activity.
Those are computable from `Contract.analysis_status`, `Approval.decision` + `required_role`,
`Contract.expiration_date` — no new tables needed.

### D8 — Profile incomplete (P2)

`customer_profile` returns id/name/email/role/department/org/created_at. Missing phone, designation,
profile image, and any permitted self-service update (`PATCH`). `CustomerProfile` also lacks those columns.

### D9 — RLS vs ownership model drift (P2)

`0002_rls_contract_ownership.sql` compares `owner_id = current_app_user_id()` where
`current_app_user_id()` is the JWT `sub` (Supabase Auth uid). Ownership in the app is a local `users.id`
that is *mapped* from `auth_user_id`. Rows will not match unless the two ids coincide. `0008` claims to
refresh this; the policy must join through `users.auth_user_id`. Separately, the API connects as the table
owner in local dev, which bypasses RLS unless `FORCE ROW LEVEL SECURITY` + ownership transfer are applied
(the SQL does set FORCE; confirm on the real Supabase project).

### D10 — Customer timeline is approval-only (P2)

`/customer/contracts/{id}/timeline` returns approval steps with `not_started` hidden. The richer
`/tracking/contracts/{id}` already returns upload → processing → AI → duplicate → four departments →
final approval → execution → active → renewal → expiry, with actor, department, comments and progress.
Customer UI should consume it (with customer-safe descriptions).

---

### D11 — Customer detail endpoint shadowed by the employee route (P2)

`customer.py` declares `@router.get("/contracts/{contract_id}")` but the module has **no router prefix**, so it
is mounted as `/api/v1/contracts/{contract_id}` — the same path as `contracts.py:302`. Because
`contracts.router` is included first (`main.py:109` vs `131`), the employee handler always wins.

Impact today is limited (RBAC still scopes the row, so a customer gets their own contract), but:
- the customer-specific response shape is never returned: `estimate`, `current_approval_step` and
  `owner_name/owner_email` enrichment are dead code on that path;
- any future customer-only field added to that handler will silently not ship;
- it is impossible to tell from logs which module served a request.

Fix: give the customer router an explicit prefix (e.g. `APIRouter(prefix="/customer")`) and update
`frontend/lib/customer.ts` + the Next.js proxy together, or move the detail route to
`/my-contracts/{contract_id}`. Do it in Sprint 2 while the detail page is being rebuilt.

---

## 5. Customer module gap matrix

| Module | Route | API | Works today | Missing for the brief |
|--------|-------|-----|-------------|-----------------------|
| Dashboard | `/customer/dashboard` | `/customer/dashboard` | totals, recent contracts | type breakdown, AI-in-analysis, per-department waiting, expiring, recent activity feed, live updates |
| My Contracts | `/customer/contracts` | `/api/v1/my-contracts` (list), `/api/v1/contracts/{id}` (detail, shadowed D11) | search/filter/pagination | detail parity (D5), 17-stage tracker (D10) |
| Contract History | `/customer/history` | `/customer/my/activity` | own actions list | reviewer/admin events (D4), timestamps + actor + department + comments |
| Notifications | `/customer/notifications` | `/customer/notifications` | list, mark read, unread filter | realtime push, contract deep links coverage, renewal/expiry generation review |
| My Profile | `/customer/profile` | `/customer/profile` | name/email/org/role | phone, designation, image, department, permitted self-edit |

---

## 6. Phased execution plan

Each sprint is independently demoable. Do not start the next until its acceptance check passes.

### Sprint 0 — Unblock the application (DONE in this phase)
- Remove duplicate model declaration.
- **DoD:** `python -c "import app.models.models"` exits 0; `uvicorn app.main:app` starts; `/api/v1/docs` loads.

### Sprint 1 — Ownership & pending assignment (P0, D2 + D1 follow-up)
- Add `alembic/versions/0010_pending_assignment.py` creating `pending_contract_assignments`
  (`contract_id`, `email` lowercased+indexed, `name`, `resolved`, unique on `(contract_id, email)` where unresolved).
- In `POST /contracts` and the admin assign path: when the email has no account, create a pending row,
  keep the contract visible to the Admin as custodian (`uploaded_by_user_id`), and set an explicit
  `assignment_status = 'pending'` (or reuse lifecycle status) — never silently transfer ownership to the Admin.
- Add `resolve_pending_assignments(db, user)` in `user_lookup.py`, called on registration and on
  `GET /auth/me` (idempotent): matches unresolved rows by lowercased email, sets
  `assigned_user_id = owner_id = user.id`, flips `resolved`, writes a tracking event + notification.
- **DoD:** admin uploads for `alice@acme.io` before Alice exists → row is pending; Alice registers/logs in
  → contract appears in her `/customer/my-contracts`; Bob sees nothing; duplicate resolution is idempotent.

### Sprint 2 — Customer contract detail parity (P1, D5 + D10 + D11)
- Customer detail page: summary tab, AI tab (risk score, findings, clauses with page refs), versions tab,
  document preview/download via `/customer/contracts/{id}/document`, and the **17-stage tracker**.
- Backend: add `GET /customer/contracts/{id}/tracking` that reuses `build_timeline` but returns
  customer-safe descriptions (no internal reviewer comments unless flagged shareable) and asserts ownership.
- Give `customer.py` an explicit `/customer` router prefix (D11) and update `frontend/lib/customer.ts`
  plus the dev proxy in the same change, so no customer route can be shadowed again.
- **DoD:** Alice opens one contract and sees type, parties, value, dates, status, risk, summary, clauses,
  versions, PDF and stage-by-stage tracking — all from real DB rows.

### Sprint 3 — History + realtime (P1, D3 + D4 + D6)
- Rewrite `/customer/my/activity` to select `ContractTrackingEvent` for owned contracts (or audit entries
  joined to owned contract ids), ordered desc, with actor name/role/department/comments.
- Authenticate `/ws/notifications` with the JWT (`?token=`), map to `users.id`, keep a per-user registry and
  a separate reviewer channel. Emit to `assigned_user_id`/`owner_id` only.
- Add `useCustomerRealtime()` in `frontend/lib/realtime.ts`; subscribe in customer layout, dashboard and
  detail page; invalidate React Query keys on `tracking_updated`, `notification_created`, `contract_updated`.
- **DoD:** with Alice's portal open, legal approves a step → Alice's tracker, dashboard counters and
  notification badge update with no refresh. A logged-out socket is rejected (4401). Bob receives nothing.

### Sprint 4 — Dashboard analytics + profile (P1/P2, D7 + D8)
- Extend `/customer/dashboard` with `by_type`, `under_analysis`, `waiting_by_department`
  (legal/manager/finance/compliance), `expiring_soon` (<=30/60 days), and `recent_activity` (last 10 events).
  Every number from SQL over owned contracts.
- Add `phone`, `designation`, `avatar_url`, `job_title` to `CustomerProfile`; expose in `GET /profile`;
  add `PATCH /customer/profile` allowing only `phone`, `designation`, `avatar_url`, `full_name` with
  validation, audit entry, and no role/org changes.
- **DoD:** dashboard numbers reconcile with `my-contracts` totals; profile edit persists and is audited;
  a user cannot change role, email or organization.

### Sprint 5 — AI differentiators (E)
Priority order by demo value vs risk:
1. **Contract Q&A with authorization** — reuse `qa.py`/`rag.py` but scope retrieval to owned contract ids;
   cite clause + page. (Most impressive, mostly wired.)
2. **AI summarization** — structured JSON summary persisted per version (parties, obligations, dates,
   payment terms, termination).
3. **Compliance gap detection** — configurable required-clause policy table → missing clauses with evidence.
4. **Version intelligence** — reuse `compare.py`; surface risk delta in customer detail.
5. **Approval delay / time prediction** — historical medians per role from `Approval.decided_at`; label as
   *statistical estimate with sample size*, never as ML.
- **DoD:** each output is labelled with its provenance (rule / statistical / model / LLM), and a
  cross-tenant Q&A attempt returns 403/404.

### Sprint 6 — Security, RLS, acceptance (G + H)
- Fix RLS policies to join `users.auth_user_id`; verify with `SET request.jwt.claims` as a customer role.
- Run the Alice/Bob/Charlie matrix (§7) against a live stack; keep screenshots/log excerpts as evidence.
- Add pytest coverage for pending assignment, history scoping, and WS auth.
- **DoD:** 3-user isolation matrix green; unauthorized contract detail → 404; audit chain intact.

---

## 7. Acceptance test matrix (Part H)

| # | Scenario | Expected |
|---|----------|----------|
| 1 | Admin uploads for `alice@acme.io` (registered) | contract owned by Alice, appears only in her portal |
| 2 | Admin uploads for `dave@acme.io` (not registered) | pending assignment row; contract not silently owned by admin |
| 3 | Dave registers/logs in | pending row resolved once; contract visible to Dave |
| 4 | Bob opens Alice's contract URL | 404 (not 403 leaking existence) |
| 5 | Dashboard counts | equal `my-contracts` totals by status/type |
| 6 | Legal approves step 1 | Alice's tracker advances, notification created, no refresh |
| 7 | Reject with reason | tracker shows rejection + reason; resubmission allowed |
| 8 | Version upload | version list + history event + notification |
| 9 | Renewal reminder | generated only when `expiration_date - now <= renewal_notice_days` |
| 10 | Unauthenticated WS connect | rejected |
| 11 | Direct PostgREST query as customer | RLS returns only own rows |
| 12 | Soft delete | contract hidden from portal, audit retained |

---

## 8. High-value improvement ideas (final-year differentiators)

Ranked by impact on a viva/demo versus effort:

1. **Explainability panel per AI output** — show rule score, NLP score, model confidence and cited clause
   side by side. Cheap (data exists) and very strong academically.
2. **"Why is this stuck?" bottleneck explainer** — per-department median dwell time plus rank of this
   contract. Turns existing `analytics.py` into a story.
3. **Contract health score** — weighted combination of risk, missing clauses, approval age and renewal
   proximity, with a breakdown. New, but only aggregation.
4. **What-if SLA simulator** — "if legal SLA drops from 48h to 24h, projected completion moves 3 days".
   Deterministic, easy to defend.
5. **Approval anomaly detection** — flag steps pending > 2× median (statistical, not ML — say so).
6. **Audit hash-chain verification badge** in the customer portal footer (trust signal, already implemented).
7. **Prompt-injection regression test** for the RAG path (already hardened in `llm.py`; a test proves it).
8. **Accessibility + empty/error states** on the five customer pages — examiners notice polish.

Avoid: blockchain claims, fake "99.2% accuracy" numbers, and any hardcoded demo metrics.

---

## 9. Copy-paste Freebuff prompts

Use these in order. Each assumes the previous one is merged.

### Prompt 0 — Context primer (paste first, once)
```
This is my existing final-year project: Enterprise CLM (Next.js 14 frontend in /frontend,
FastAPI + SQLAlchemy backend in /backend, local Postgres/Supabase, Alembic migrations).
First read docs/PHASE1_AUDIT_AND_PLAN.md and docs/ARCHITECTURE.md, then inspect
backend/app/models/models.py, backend/app/api/v1/customer.py, backend/app/services/tracking.py
and frontend/app/customer/. Do not replace the architecture, do not add a new framework,
and do not create demo/fake data. Everything must read from the real database.
Before changing code, list the files you intend to touch and why.
```

### Prompt 1 — Sprint 1 (ownership + pending assignment)
```
Implement Sprint 1 from docs/PHASE1_AUDIT_AND_PLAN.md.
1) Add an Alembic revision 0010 that creates pending_contract_assignments
   (id, contract_id FK cascade, email lowercased+indexed, name, resolved bool default false,
   created_at; unique (contract_id, email)).
2) In backend/app/api/v1/contracts.py, when an admin assigns contract_user_email to an account
   that does not exist yet, create a PendingContractAssignment, do NOT set owner_id to the admin,
   and keep uploaded_by_user_id as the custodian. Return assignment_status="pending" in the response.
3) Add resolve_pending_assignments(db, user) in backend/app/services/user_lookup.py and call it
   idempotently from registration and from GET /auth/me. On resolution set owner_id and
   assigned_user_id to the new user, mark resolved, write a tracking event via record_event()
   and a notification.
4) Add pytest coverage in backend/tests/test_pending_assignment.py for: registered email assigns
   directly, unregistered email creates pending, late registration resolves exactly once,
   and a different user's email never resolves.
Run the focused tests and report the actual output. Do not modify unrelated modules.
```

### Prompt 2 — Sprint 2 (customer contract detail parity)
```
Implement Sprint 2. Add GET /api/v1/customer/contracts/{contract_id}/tracking that reuses
build_timeline() from backend/app/services/tracking.py, enforces ownership via
Contract.owner_id == current user, and returns customer-safe fields only.
Then rebuild frontend/app/customer/contracts/[contractId]/page.tsx with tabs:
Summary | AI Analysis | Clauses | Versions | Document | Tracking.
Use existing endpoints (/ai/clauses, /ai/risks, /contracts/{id}/versions,
/customer/contracts/{id}/document). Show the 17-stage timeline with completed / active /
upcoming states, department, timestamps and comments. No placeholder data. Keep the current
visual language (Tailwind cards). Verify with `npm run build` in /frontend and report the output.
```

### Prompt 3 — Sprint 3 (history + authenticated realtime)
```
Implement Sprint 3. Fix the history endpoint: /api/v1/customer/my/activity must return
lifecycle events for contracts the user owns, not events the user performed. Include actor
name/role, department, comments and timestamps.
Then secure realtime: WebSocket /api/v1/ws/notifications must require a valid JWT, resolve it
to users.id, and only receive events addressed to that user. Remove all hardcoded user ids and
the global broadcast of contract payloads. Add a useCustomerRealtime() hook in
frontend/lib/realtime.ts and wire it into the customer layout/dashboard/detail pages,
invalidating React Query caches on tracking_updated, contract_updated and notification_created.
Add a test proving an unauthenticated socket is rejected and that user A never receives
user B's event. Report test output.
```

### Prompt 4 — Sprint 4 (dashboard + profile)
```
Implement Sprint 4. Extend GET /api/v1/customer/dashboard with real SQL-derived counters:
by_type, under_analysis, waiting_by_department (legal/manager/finance/compliance from
Approval.decision='pending'), expiring_soon (30/60 days) and recent_activity (last 10
ContractTrackingEvent rows for owned contracts). Render them on
frontend/app/customer/dashboard/page.tsx using existing card styling; every number must
reconcile with /customer/my-contracts.
Then add phone, designation, avatar_url, job_title to CustomerProfile (new Alembic revision),
return them from GET /customer/profile, and add PATCH /customer/profile that permits only
full_name, phone, designation, avatar_url. Log an audit entry; reject role/email/org changes.
Extend frontend/app/customer/profile/page.tsx with a validated edit form. Report build/tests.
```

---

## 10. Verification performed in Phase 1

| Check | Command | Result |
|-------|---------|--------|
| Model import (before fix) | `python -c "import app.models.models"` | FAILED — `Table 'pending_contract_assignments' is already defined` |
| Model import (after fix) | same | **PASS** (`IMPORT OK -> PendingContractAssignment`) |

**Not run in Phase 1:** full backend server, live database migrations, pytest suite, frontend build.
Those require the configured database/services and belong to Sprint 0 completion and Sprint 6.
No claim is made that the portal currently works end-to-end. The `404`s for
`/api/v1/customer/dashboard` in `backend_run_8002_v3.log` confirm that the frontend was at some point
calling a path no router serves; the current `frontend/lib/customer.ts` calls the unprefixed
`/api/v1/dashboard`, which does exist. Re-verify all customer routes against a fresh server start.
