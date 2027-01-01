# DEMO.md - click-by-click viva walkthrough

All demo data below is **synthetic sample data**. It is marked in the database
with `is_synthetic = true`, in titles/names with the `[SYNTHETIC]` prefix, and
in contract numbers with `SYN-DEMO-`. It is not real business or legal data.
The demo never calls a paid API, external service or LLM for the seeded rows.

## 0. Prepare the local demo data

Run from the project root (Git Bash on Windows):

```bash
cd backend
.venv/Scripts/python.exe -m alembic upgrade head
# Only needed if the standard demo users are missing:
.venv/Scripts/python.exe scripts/seed.py
.venv/Scripts/python.exe scripts/seed_synthetic_demo.py
```

The seed script is deterministic and idempotent. It creates:

- 5 synthetic company profiles (`[SYNTHETIC] ...`)
- 10 counterparties: 10 organizations, each with 1 primary contact
- 5 synthetic templates: NDA, MSA, SOW, Vendor, Service
- 20 synthetic contracts (`SYN-DEMO-001` to `SYN-DEMO-020`), 5 for each
  company role: `supplier`, `service_provider`, `customer`, `purchaser`
- 5 approval scenarios:
  - `SYN-DEMO-001`: pending Legal
  - `SYN-DEMO-002`: Legal approved, waiting for Manager
  - `SYN-DEMO-003`: all steps approved, ready to activate
  - `SYN-DEMO-004`: rejected at Legal with a mandatory comment
  - `SYN-DEMO-005`: changes requested at Legal with a mandatory comment

It does not delete existing data. Running it again creates no duplicates.
If you change a seeded scenario during the demo (for example, approve
`SYN-DEMO-001` or activate `SYN-DEMO-003`), the seed does not reset it.

Start the backend and frontend as usual. Open the frontend URL (normally
`http://localhost:3000`).

Demo logins (from `scripts/seed.py`):

| Role | Email | Password |
|---|---|---|
| Admin | `admin@acme.io` | `admin1234!` |
| Contract requester / owner | `requester@acme.io` | `Demo1234!` |
| Legal reviewer | `legal@acme.io` | `legal1234!` |
| Manager reviewer | `manager@acme.io` | `manager1234!` |
| Finance reviewer | `finance@acme.io` | `finance1234!` |
| Compliance reviewer | `compliance@acme.io` | `compliance1234!` |

## 0b. Clean demo database (repeatable, recommended for counts)

The live `contracts` database has test and probe residue. For demos and for
numbers you cite, build a clean separate database `contracts_demo`:

```bash
cd backend
.venv/Scripts/python.exe scripts/make_demo_db.py --recreate
```

The script only accepts names that start with `contracts_demo`, creates a
fresh database, migrates it to alembic head, runs `scripts/seed.py`, runs
`scripts/seed_synthetic_demo.py`, then runs the risk analysis on the 15
synthetic contracts that have no findings yet. The 5 approval-scenario
contracts already carry the seeded detector findings. It writes the counts to
`results/task-f5-demo-counts.json`. It never modifies the live `contracts`
database.

Clean demo counts (2026-12-18): 27 contracts (20 synthetic), 10 organizations,
10 contacts, 6 company profiles, 8 templates, 3 workflows, 26 contract
versions, 211 clauses, 77 risk findings (65 on synthetic contracts), 24
approvals, 49 obligations, 13 notifications, 79 audit entries, 10 users.

To run the app against the clean demo database, set
`DATABASE_URL=postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_demo`
for the backend process. The demo logins are the same (password `Demo1234!`,
except `admin@acme.io` / `admin1234!` as listed in section 1).

## 1. Login

1. Open `/login`.
2. Enter `admin@acme.io` and `admin1234!`.
3. Click **Sign in**.
4. The Dashboard opens.

All synthetic rows are visible to this default-company admin login because the
synthetic operational rows use the existing default company. The five
synthetic company profiles exist as separate scenario profiles and do not
grant or deny login access.

## 2. Organizations

1. In the left sidebar, click **Organizations**.
2. Find rows starting with `[SYNTHETIC]`, for example
   `[SYNTHETIC] Northstar Components Ltd`.
3. Point out the amber **Synthetic demo data** badge on each seeded row.
4. Click a synthetic organization name to open its detail page.
5. On the detail page, check:
   - the amber **Synthetic demo data** badge beside the organization name;
   - **Contacts (1)** with the contact name `[SYNTHETIC] ...` and its own badge;
   - the linked synthetic contracts and obligations below.
6. Optional: click **Zoho CRM sync (optional)**. Zoho is off by default. The
   result shows `status: disabled` and `network called: false`; it is a mock
   preview and nothing is sent to an external service.

## 3. Contract creation from a template

1. In the left sidebar, click **Contracts**.
2. Click **New from template** (top right).
3. On `/contracts/new`, choose:
   - **Contract type**: `SOW (Statement of Work)`;
   - **Our role in this contract**: `supplier` (or another role);
   - fill the required fields, for example a synthetic counterparty name and
     dates;
   - optional: choose a reference document in **Reference document for
     filename clue (optional)** to see the read-only filename clue card. The
     clue never changes your selected type or fields and the file is not saved.
4. Click **Preview draft**. The deterministic generated text appears in
   **3. Preview and edit**.
5. Optional: edit the preview text.
6. Click **Create draft contract**. The app stores the draft, a DOCX version
   and extracted clauses, then opens the new contract detail page.
7. Return to **Contracts** and click **New contract** to see the upload dialog.
   In the **Template (optional)** dropdown, the synthetic templates are marked
   `(synthetic demo)` and listed with the **Synthetic demo data** badge.
   (The new draft you just created is normal user data, so it has no synthetic
   badge.)

## 4. Risk blocks on a synthetic contract

1. Go to **Contracts** in the sidebar.
2. In the search box, type `SYN-DEMO-001` and open the contract titled
   `[SYNTHETIC] NDA - ... (pending Legal review)`.
3. Point out the amber **Synthetic demo data** badge beside the contract title.
4. Click the **Risks (7)** tab (the number is from the seeded detector output).
5. In the risk findings panel, check the three separate blocks on a finding:
   - **1 · Model prediction** or the rule/policy source line;
   - **2 · Company policy violation** with the clause evidence excerpt and page;
   - **3 · Suggested mitigation** with business impact, mitigation steps and
     alternative wording marked `Draft, for legal review`.
6. Click **Accept**, **Dismiss** or **Escalate** on one finding.
7. Confirm that the review decision is recorded and the contract text did not
   change. Review actions never write suggested wording into the document.

The same findings appear beside the approval controls on the approval screen.

## 5. Approval, rejection and change request

### Show the seeded outcomes first

1. As `admin@acme.io`, open **Contracts** and search `SYN-DEMO-004`.
2. Open the contract. It is `rejected`. Click the **Approvals** tab to see the
   Legal Review step with decision `rejected` and the mandatory rejection
   comment. Later steps are skipped.
3. Go back to **Contracts**, search `SYN-DEMO-005`, and open it. It is
   `changes_requested`. Its Legal Review step has decision `changes_requested`
   and the mandatory comment asking for Net 30 payment terms and mutual data
   protection.
4. Go back to **Contracts**, search `SYN-DEMO-002`, and open it. Legal Review
   is `approved` and Manager Review is `pending`. This shows the sequential
   four-step chain: Legal -> Manager -> Finance -> Security & Compliance.

### Optional live decision as Legal

1. Sign out from the sidebar, then sign in as `legal@acme.io` / `legal1234!`.
2. In the sidebar, open **My Assigned Reviews** (under the Legal reviewer
   module). The route is `/reviews/legal/assigned`.
3. Open `SYN-DEMO-001` (pending Legal). The reviewer workspace shows the
   contract, analysis findings and the **Your decision** card.
4. Choose **Approve**, **Request Changes** or **Reject**. For **Request
   Changes** or **Reject**, enter a comment in **Reviewer comments**; it is
   mandatory.
5. Click **Submit decision**. The status changes to the next stage, or to
   `changes_requested` / `rejected`, and the audit trail gets the decision.

Optional alternative as Admin: Sign in as `admin@acme.io`, open **Approvals**
in the sidebar, find a pending synthetic contract, and use the action buttons
on its card. The decision dialog shows the risk findings beside the comment
box and requires a reason for rejection or change request.

## 6. Activation

1. Sign in as `admin@acme.io` (or continue as admin).
2. Go to **Contracts**, search `SYN-DEMO-003` (approved, ready to activate).
3. Open it. The header shows status `approved`.
4. Click **Activate** at the top right.
5. The status becomes `active`.
6. The **Audit trail** tab and the **Contract History** page record the action.

## 7. Obligations

1. In the sidebar, click **Obligations**.
2. The page lists cards with titles starting `[SYNTHETIC]` for the seeded
   active/approved contracts. Each card shows priority, due date, status and a
   link to its contract.
3. Click **Complete** on one open synthetic obligation. Its status changes to
   `completed`.
4. Click a contract title to open the contract detail and check its
   **Obligations** tab.

## 8. Renewals

1. In the sidebar, click **Renewals**.
2. Find the synthetic MSA `SYN-DEMO-007` (`[SYNTHETIC] MSA - ...`). It is
   active, expires in about 45 days, has `Auto-Renews` and a 60-day notice
   window, so it appears as requiring action/notice attention.
3. Click **Renew** on that row.
4. In the **Initiate Contract Renewal** dialog, check the contract details and
   click **Confirm & Create Renewal**.
5. A renewal draft contract is created from the synthetic contract, with its
   own new contract number. The original record and history stay intact.

## 9. Audit trail

1. In the sidebar, click **Contract History** (`/audit`).
2. Check the audit page heading **Audit Trail & Activity Log** and the hash
   chain status card. It should show **Hash Chain Intact** and **Verified**.
3. Search or filter for synthetic entries. The seeded contracts created audit
   entries such as `contract.synthetic_seed`, and seeded approval decisions
   created `approval.approved`, `approval.rejected` and
   `approval.changes_requested` entries. Your live demo actions (approval,
   activation, obligation completion, renewal) also add entries.
4. Open a contract's **Audit trail** tab to see the entries for that contract.

## 10. Final checks for the viva

- Synthetic badges are visible on Contracts, contract detail, Organizations,
  organization contacts, synthetic templates and synthetic company settings.
- Every synthetic contract is marked `SYNTHETIC` and uses `SYN-DEMO-` numbers.
- The saved count is exactly: 5 company profiles, 10 counterparties (10
  organizations + 10 contacts), 5 templates, 20 contracts and 5 approval
  scenarios.
- Re-running `scripts/seed_synthetic_demo.py` creates 0 new rows and adds no
  duplicate records.
- No real business data, external API call, paid service or LLM call is used
  by the synthetic seed.
