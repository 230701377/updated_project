# ZOHO_REFERENCE.md - official Zoho study (Phase 7)

Research only. No code, API call, credential or integration was added in this
phase.

Access date for every source below: **2026-12-17**. Only official Zoho help
pages (`help.zoho.com`) were used. All source pages listed below were fetched
and readable on 2026-12-17. Each statement carries a source ID and the access
date. The Source index at the end gives the exact URL for each ID.

## Source index

| ID | Official page | URL | Access date |
|---|---|---|---|
| S1 | Working with Accounts - Zoho CRM | https://help.zoho.com/portal/en/kb/crm/sales-force-automation/accounts/articles/manage-accounts | 2026-12-17 |
| S2 | Standard Modules & Fields - Zoho CRM | https://help.zoho.com/portal/en/kb/crm/customize-crm-account/customizing-fields/articles/standard-modules-fields | 2026-12-17 |
| S3 | Modifying Special Fields (Contact Roles) - Zoho CRM | https://help.zoho.com/portal/en/kb/crm/customize-crm-account/customizing-fields/articles/modify-special-fields | 2026-12-17 |
| S4 | Contract Types Overview - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/admin-guide/contract-types/creation-and-management/articles/contract-types-overview | 2026-12-17 |
| S5 | Creating Contract Types and Building Templates - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/admin-guide/contract-types/creation-and-management/articles/creating-contract-types-and-building-templates | 2026-12-17 |
| S6 | Creating and Authoring a Contract - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/user-guide/contracts/articles/creating-and-authoring-a-contract | 2026-12-17 |
| S7 | Clause Library Overview - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/admin-guide/clause-library/articles/clause-library-overview | 2026-12-17 |
| S8 | Zoho Contracts for Zoho CRM - Zoho CRM | https://help.zoho.com/portal/en/kb/crm/extensions/sales/articles/zoho-contracts-for-zoho-crm | 2026-12-17 |
| S9 | Initiating Contract Requests from Zoho CRM - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/user-guide/integrations/zoho-crm/articles/initiating-contract-requests-from-zoho-crm | 2026-12-17 |
| S10 | Approval Overview - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/user-guide/approvals/articles/approval-overview | 2026-12-17 |
| S11 | Approval Workflow Settings - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/admin-guide/contract-types/contract-settings/articles/approval-workflow-settings | 2026-12-17 |
| S12 | Adding an Approval Process - Zoho CRM | https://help.zoho.com/portal/en/kb/crm/process-management/approval-process/articles/add-approval-process | 2026-12-17 |
| S13 | Contract Obligations Overview - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/user-guide/obligations-management/articles/obligation-overview | 2026-12-17 |
| S14 | Adding Contract Obligations - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/user-guide/obligations-management/articles/adding-obligations | 2026-12-17 |
| S15 | Renewing a Contract - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/user-guide/renewals-and-extensions/articles/renewing-a-contract-15-6-2020 | 2026-12-17 |
| S16 | Renewal and Extension Settings - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/admin-guide/contract-types/contract-settings/articles/renewal-and-extension-settings-27-8-2026 | 2026-12-17 |
| S17 | Zoho Contracts Overview - Zoho Contracts | https://help.zoho.com/portal/en/kb/contracts/introduction/articles/zoho-contracts-overview | 2026-12-17 |

## 1. Accounts and contacts model

- An Account is a company or a department within a company that your
  organization does business with, or plans to do business with [S1, accessed
  2026-12-17]. An Account stores the company address, employee count, annual
  revenue and other details [S1, accessed 2026-12-17].
- An Account can be associated with Contacts (persons) in the company and with
  potentials (business opportunities) during pre-sales [S1, accessed
  2026-12-17].
- In the standard Contacts fields, `Account Name` is a lookup field that
  selects the account related to the contact [S2, accessed 2026-12-17].
  Contacts also have a `Vendor Name` lookup field [S2, accessed 2026-12-17].
  The `Last Name` field is mandatory on Contacts, and `Account Name` is
  mandatory on Deals [S2, accessed 2026-12-17].
- Contact Roles are defined on the **Deals** module, not on the Account or
  Contact record itself [S3, accessed 2026-12-17]. Contact Roles show the role
  of a contact in a prospective organization during a sales deal, for example
  Decision Maker, Product Management or Purchasing [S3, accessed
  2026-12-17]. Users add contacts to a deal and give each contact a role from
  the Contact Role dropdown [S3, accessed 2026-12-17].
- Contacts can have a `Reporting To` lookup to another contact on the same
  account [S3, accessed 2026-12-17]. The `Reporting To` list only shows
  contacts associated with the same account [S3, accessed 2026-12-17]. Zoho
  CRM can show the reporting hierarchy in the related lists of Accounts and
  Contacts [S3, accessed 2026-12-17].
- The documented standard Zoho CRM modules include Leads, Accounts, Contacts,
  Deals, Quotes, Invoices, Vendors, Tasks, Documents and Meetings [S2,
  accessed 2026-12-17]. **Not found:** no native `Contracts` standard module
  is listed in the standard modules table [S2, accessed 2026-12-17]. Zoho
  Contracts is documented as a separate product and as an extension for Zoho
  CRM [S8, accessed 2026-12-17].

## 2. Template-based contract creation

- Zoho Contracts has 14 built-in contract types with predefined contract
  templates, for example NDA and MSA [S4, accessed 2026-12-17]. Users can also
  create new contract types and build their own templates [S4, accessed
  2026-12-17].
- A contract type carries primary attributes such as contract category,
  intent and the approval workflow to associate [S4, accessed 2026-12-17].
  The contract owner picks the contract type at creation time instead of
  defining those attributes for each contract [S4, accessed 2026-12-17].
- A contract type template has five parts: Title, Intro Text, Clauses, Ending
  Text and Attachments [S4, accessed 2026-12-17]. Intro Text has two variants
  based on the effective date: On Specific Date or On Execution [S4, accessed
  2026-12-17]. Attachments can be Appendix, Schedule or Exhibit documents
  [S4, accessed 2026-12-17].
- An admin can build a contract type from scratch or upload an existing MS
  Word template [S5, accessed 2026-12-17]. The page warns that an uploaded
  Word template misses native-template features: clause reuse across contract
  types, document assembly with standard and alternative clause language,
  conditional selection of Intro Text and Term clause from effective date and
  term details, clause-level change capture in amendment letters, and
  clause-based reports [S5, accessed 2026-12-17].
- To build a native template, the admin inserts clauses from the Clause
  Library or adds a new clause directly; a newly added clause is also stored
  in the Clause Library [S5, accessed 2026-12-17]. The admin can reorder
  clauses, edit field default values, add ending text and insert signatory
  blocks, then preview and publish the template [S5, accessed 2026-12-17].
- Each Clause Library clause has a standard language and can also have
  alternative languages [S7, accessed 2026-12-17]. A clause can be associated
  with several contract type templates, which reduces duplication and keeps
  language consistent across contracts [S7, accessed 2026-12-17]. Clauses
  created on the fly while building a template are also stored in the Clause
  Library [S7, accessed 2026-12-17].
- To create a contract, the owner selects a contract type, fills the New
  Contract form and saves [S6, accessed 2026-12-17]. In the document editor,
  the owner selects or deselects clauses, chooses the standard or an
  alternative clause language, fills fields in a form, and clicks **Draft
  Complete** [S6, accessed 2026-12-17].
- With the **Zoho Contracts for Zoho CRM** extension, users draft contracts
  from templates and auto-populate CRM field data into the contract [S8,
  accessed 2026-12-17]. A CRM user can click **Request Contract** on a record
  [S9, accessed 2026-12-17]. The request goes to Zoho Contracts, the CRM
  account is automatically added as the counterparty, and a contract is
  created and assigned to a contract owner based on the extension assignment
  setting [S9, accessed 2026-12-17]. A PDF contract document is then
  available on the CRM record [S9, accessed 2026-12-17]. If mapped CRM fields
  are empty, the generated document does not have those values [S9, accessed
  2026-12-17].
- **Not found:** I did not find an official page that documents creating a
  contract from a CRM Quote, or a native CRM Contracts module separate from
  the extension [S2, accessed 2026-12-17; S8, accessed 2026-12-17; S9,
  accessed 2026-12-17]. Do not assume that path exists.

## 3. Approvals

- Zoho Contracts sets approval workflows by contract type [S10, accessed
  2026-12-17]. An administrator can create several workflows and choose one
  per contract type [S10, accessed 2026-12-17]. A workflow is not mandatory for
  every contract type; without one, the owner can send the contract directly
  to negotiation after the draft is complete [S10, accessed 2026-12-17].
- Zoho Contracts has two workflow types: Sequential and Parallel [S10,
  accessed 2026-12-17]. In a Sequential workflow, the approval order is
  defined and the contract moves to the next level only after one approver in
  the current level approves it; the contract becomes Approved after the final
  level approves [S10, accessed 2026-12-17]. In a Parallel workflow, the
  request goes to all approvers at the same time and the contract becomes
  Approved only after all approvers approve [S10, accessed 2026-12-17].
- Approvers can add contextual comments in the document and approve or reject
  the contract [S10, accessed 2026-12-17]. The contract owner can see the
  comments and edit the document based on them [S10, accessed 2026-12-17].
- While a contract is in Approval Pending, the contract owner cannot change
  the contract document [S10, accessed 2026-12-17]. In a parallel workflow,
  the owner also cannot edit the document if any approver rejects, until the
  remaining approvers approve or reject [S10, accessed 2026-12-17].
- In Contract Settings for a contract type, the Approval Workflow option for
  original contracts and amendments can be **None**, **Fixed** or
  **Conditional** [S11, accessed 2026-12-17]. A **Fixed** workflow sends every
  contract of that type through the same workflow [S11, accessed 2026-12-17].
  A **Conditional** workflow selects a workflow from criteria defined by the
  admin [S11, accessed 2026-12-17].
- Zoho CRM has its own Approval Process with approval criteria, stages and
  approvers [S12, accessed 2026-12-17]. Approvers can be selected by user,
  role, group, hierarchy level or manager, and stage actions can update a
  field or assign a task [S12, accessed 2026-12-17]. The setup can also define
  which fields a pending or rejected record can edit, actions on overall
  approval and rejection, webhooks, functions and rule admins who can take
  over records [S12, accessed 2026-12-17]. The CRM page says records waiting
  for approval have Convert and Delete disabled, approvers get email
  notifications, and a role with no users is automatically approved at that
  level [S12, accessed 2026-12-17].

## 4. Obligations

- Contract obligations are duties that each party is responsible for in a
  contract [S13, accessed 2026-12-17]. In Zoho Contracts, obligations are
  tracked and managed on the **Obligations** tab inside each contract [S13,
  accessed 2026-12-17].
- The contract owner can create obligations, assign them to organization
  members and set reminders [S13, accessed 2026-12-17]. An obligation owner
  can notify the contract owner when an obligation needs attention and can
  delegate the obligation to other members [S13, accessed 2026-12-17].
  Dashboards and reports show obligation progress across contracts [S13,
  accessed 2026-12-17].
- Zoho Contracts has two obligation types: Task Obligations and Non-Task
  Obligations [S13, accessed 2026-12-17]. Task Obligations are one-time or
  recurring [S13, accessed 2026-12-17]. When an owner marks one due recurring
  obligation complete, the next one is generated automatically from the
  configured repeat pattern [S13, accessed 2026-12-17].
- Adding a Non-Task Obligation uses the Add Obligation form with **Add this
  obligation as a task** unchecked [S14, accessed 2026-12-17]. A One-Time Task
  checks that box and selects **One Time** [S14, accessed 2026-12-17]. A
  Recurring Task checks the box, selects **Recurring**, and sets **Starts
  From**, **Due Every** and **Ends** [S14, accessed 2026-12-17]. If **Starts
  From** is Contract Effective Date, recurrence starts when the contract
  becomes active [S14, accessed 2026-12-17].
- Zoho Contracts lists Obligations Management feature availability as
  Professional and Premium plans [S13, accessed 2026-12-17].

## 5. Renewals

- Zoho Contracts defines renewal as renewing the contract for the same or a
  similar duration as the current term; renewal does not change the scope of
  the contract [S15, accessed 2026-12-17]. The owner can renew only when the
  contract has a definite term [S15, accessed 2026-12-17].
- There are two renewal types: Manual and Evergreen [S15, accessed
  2026-12-17]. In Manual renewal, the owner must renew before the contract
  expires and can set an expiration reminder when creating the contract
  [S15, accessed 2026-12-17]. In Evergreen renewal, the contract renews
  automatically near the end of its term for the duration in the **Renewal
  Term** field set at contract creation [S15, accessed 2026-12-17].
- In the New Contract form, a renewable contract shows **Manual** or
  **Evergreen** renewal details [S6, accessed 2026-12-17]. Manual renewal can
  set a renewal notice period and an expiration reminder [S6, accessed
  2026-12-17]. Evergreen renewal sets a renewal term in months or years and
  can set a non-renewal notice period to end the contract [S6, accessed
  2026-12-17]. Reminder settings can define the first reminder and a repeat
  interval in days or weeks [S6, accessed 2026-12-17].
- When the owner renews, Zoho Contracts generates a renewal letter from a
  predefined template or a template customized by the organization admin
  [S15, accessed 2026-12-17]. The renewal letter shows the contract history in
  chronological order, including past amendments, renewals and extensions, and
  the current renewal details [S15, accessed 2026-12-17].
- The renewal flow is: open the Active contract, choose **Renew Contract**,
  enter **Renewal Details**, then **Save and Continue** [S15, accessed
  2026-12-17]. The contract moves to **Active - Renewal Pending** [S15,
  accessed 2026-12-17]. If the contract has an approval workflow, the owner
  clicks **Submit for Approval**; after approval the contract moves to
  **Active - Renewal Approved** [S15, accessed 2026-12-17]. The primary action
  then depends on the **Sign By** value, such as **Send for Signature** or
  **Mark as Renewed** [S15, accessed 2026-12-17].
- Sending the renewal letter for signature redirects the user to Zoho Sign
  [S15, accessed 2026-12-17]. Zoho Contracts has built-in templates for
  termination, renewal, extension and amendment letters, and an admin can
  customize them [S15, accessed 2026-12-17]. The owner can also download a
  renewal letter, upload a signed renewal letter, view renewal history and
  delete a renewal while it is in the Renewal Pending, Renewal Approval
  Pending or Renewal Approved state [S15, accessed 2026-12-17].
- In Manual renewal, if the owner amends the contract before renewing, the
  amendment applies only to the current term and not to the renewed term
  [S15, accessed 2026-12-17].
- Admin Renewal and Extension Settings per contract type include: allow
  renewal of expired contracts [S16, accessed 2026-12-17]; allow renewal of
  manually renewable contracts after the notice period has elapsed, with an
  optional warning for elapsed days [S16, accessed 2026-12-17]; set renewal
  sign-by options and a default [S16, accessed 2026-12-17]; allow extension of
  non-renewable definite-term contracts with a maximum of up to 99 extensions
  [S16, accessed 2026-12-17]; and set extension sign-by options and a default
  [S16, accessed 2026-12-17].
- The Zoho Contracts overview states that renewal reminders are sent by email
  and in-app notifications on dates chosen by the user [S17, accessed
  2026-12-17]. The overview also describes amendments, renewals, extensions
  and terminations with built-in letter templates, centralized audit
  activity tracking, eSignature with Zoho Sign, counterparty negotiation via
  a password-protected link, and more than 30 standard reports [S17, accessed
  2026-12-17].

## 6. Ideas worth adopting

These are design ideas for later phases. No feature below was implemented in
Phase 7. The "current app" notes describe the existing local project.

| Idea | Zoho evidence | Current app fit | Suggested next step |
|---|---|---|---|
| Add contact roles on contracts (signer, billing, notice, decision maker) instead of one bare primary contact | Contact Roles are per-deal role labels, not fields on the Account itself [S3, accessed 2026-12-17]; Contacts link to an Account by lookup [S2, accessed 2026-12-17] | We already have organizations, contacts and one `primary_contact_id` on contracts; we do not have a deal object | Add a contract-contact link with a role label and keep one primary contact for compatibility |
| Build a reusable clause library with a standard language and named alternatives | Each clause has a standard language and can have alternative languages; clauses are reused across contract types [S7, accessed 2026-12-17]; native templates support document assembly with standard and alternative language [S5, accessed 2026-12-17] | Our templates hold deterministic clause text; risk findings already hold alternative wording as a suggestion | Store standard and alternative clause language as data; never auto-write a suggestion into the contract body |
| Make templates fuller: intro, ending, schedules/appendices and conditional text for effective date and term | Template has five parts: Title, Intro Text, Clauses, Ending Text, Attachments [S4, accessed 2026-12-17]; Intro Text has variants for On Specific Date and On Execution [S4, accessed 2026-12-17] | We have five structured templates with fields and clause bodies | Add optional appendix/schedule and intro variant fields later, still deterministic |
| Choose an approval workflow by contract type: None, Fixed or Conditional | Approval Workflow per contract type has None, Fixed and Conditional options for originals and amendments [S11, accessed 2026-12-17]; workflows can be sequential or parallel [S10, accessed 2026-12-17] | We have a fixed sequential 4-step chain with row locks, triggers and audit tests | Keep the current chain intact; add optional workflow selection only after a schema/trigger design review |
| Store approver comments with clause context | Approvers add contextual comments in the document; the owner sees them and edits from them [S10, accessed 2026-12-17] | Our approval steps have mandatory step comments, not clause anchors | Add optional clause reference to review comments later, while keeping step-level decisions |
| Add obligation owner, delegation and explicit recurring-task generation | Obligations can be task or non-task; recurring tasks generate the next occurrence when one is completed [S13, accessed 2026-12-17]; task setup uses Starts From, Due Every and Ends [S14, accessed 2026-12-17] | We have obligations with status, due date and recurrence count, but simple completion | Add delegation and generate the next occurrence for recurring obligations with an audit entry |
| Use a clear renewal state model and a renewal summary letter from contract history | Renewal moves Active -> Renewal Pending -> Renewal Approved -> Active and can go through approval [S15, accessed 2026-12-17]; renewal letter shows chronological contract history and current renewal details [S15, accessed 2026-12-17] | Our Renew button creates a renewal draft and preserves version/audit history | Add explicit renewal-pending/approved states and a deterministic renewal summary generated from versions and audit history |
| Add contract-type renewal rules: renew expired contracts, allow late renewal with a warning, limit extensions | Admin can allow renewal of expired contracts, allow renewal after notice elapsed with a warning, and cap extensions at up to 99 [S16, accessed 2026-12-17] | We already compute expiration and notice alerts from `renewal_notice_days` and `auto_renew` | Add explicit settings and a warning for renewing after notice; keep human confirmation |
| Let users set first and repeat renewal reminders, with organization defaults | Manual renewal supports first reminder and repeat interval in days or weeks; contract values can prefill from organization defaults [S6, accessed 2026-12-17] | We use fixed notice days per contract | Add reminder schedule fields later; make values visible on the renewal page |
| Request a contract from a CRM record and map CRM fields into the draft | CRM users click Request Contract; the CRM account becomes the counterparty; mapped CRM fields fill the generated contract [S9, accessed 2026-12-17]; CRM fields auto-populate contracts [S8, accessed 2026-12-17] | We have an optional Zoho adapter that is off by default and makes no network call | Keep Zoho optional; if enabled later, map account/contact/contract fields explicitly and record the external ID |

## 7. Ideas we skip and why

| Idea to skip | Zoho evidence | Why we skip it now |
|---|---|---|
| Full CRM sales suite (leads, forecasts, deals pipeline, sales automation) | Standard CRM modules include Leads, Deals, Campaigns, Forecasts, Quotes and Orders [S2, accessed 2026-12-17] | This project is a contract management platform, not a sales CRM. Adding a sales pipeline would widen scope and add external paid services. |
| CRM approval engine features: field editing during approval, stage tasks, webhooks, functions, rule admins and takeover | CRM Approval Process includes editable fields, tasks, webhooks, functions, rule admins and takeover [S12, accessed 2026-12-17] | Our approval engine has a row-locked step chain, step-order checks, database triggers and audit tests. Replacing that with a broad generic record-approval engine adds risk without helping the core contract flow. |
| Parallel approval workflows | Zoho Contracts supports sequential and parallel workflows [S10, accessed 2026-12-17] | Our current engine, database triggers and tests are built around a strict ordered chain. Parallel approvals need a trigger/schema redesign, so keep this for future work only. |
| Zoho Writer or MS Word live editing and full document assembly | Zoho Contracts authors in Zoho Writer and supports editing in MS Word; MS Word upload loses native assembly features [S5, accessed 2026-12-17; S6, accessed 2026-12-17] | This needs a third-party editor and paid service. Our deterministic DOCX draft path works locally and keeps text suggestions read-only. |
| Zoho Sign eSignature and signed renewal-letter exchange | Zoho Contracts sends renewal letters to Zoho Sign and can upload signed renewal letters [S15, accessed 2026-12-17]; the overview lists eSignature with Zoho Sign [S17, accessed 2026-12-17] | It is an external paid service and adds signature/legal evidence handling. Record manual signed references in our system instead. |
| Counterparty negotiation through a password-protected external link and redlining | The overview describes email notification, a password-protected counterparty link, comments and revised versions [S17, accessed 2026-12-17] | The existing plan keeps an external counterparty portal as future work. It needs a separate security model and is not required for viva scope. |
| Live Zoho CRM sync without credentials and automatic extension setup | The CRM extension needs installation and configuration, and empty mapped fields produce empty contract values [S9, accessed 2026-12-17]; the extension auto-populates CRM data [S8, accessed 2026-12-17] | This project has no credentials, network dependency or paid plan. Keep the adapter off by default with a no-network mock path. |
| Fully automatic Evergreen renewal without a fresh human check | Evergreen contracts renew automatically for the configured Renewal Term [S15, accessed 2026-12-17] | Our workflow needs human activation, approval controls and audit evidence. Adopt reminders and a renewal draft or summary, but keep a person in control of each renewal. |
| Obligations tied to a Professional or Premium plan, plus broad obligation dashboards and reports | Zoho lists Obligations Management availability as Professional and Premium plans [S13, accessed 2026-12-17]; dashboards and reports are part of the product overview [S17, accessed 2026-12-17] | We avoid paid-plan dependencies. The local obligations list, completion and audit trail cover the current requirement. |
| A deal object solely to hold Contact Roles | Contact Roles are configured on the Deals module [S3, accessed 2026-12-17] | We do not have deals. A role label on the contract-contact link gives the useful part without building a sales pipeline. |
| All 14 built-in contract types | Zoho Contracts has 14 built-in contract types with templates [S4, accessed 2026-12-17] | Our five focused templates (NDA, MSA, SOW, Vendor, Service) cover the project scope. More types add test and maintenance load without a user need. |

## 8. Limits of this study and missing pages

- All 17 source pages in the Source index returned readable content on
  2026-12-17. No page fetch failed.
- **Not found:** no official Zoho page was found for a native Zoho CRM
  Contracts module or a Quote-to-Contract path. Zoho CRM's standard module
  list does not include Contracts [S2, accessed 2026-12-17]. The official CRM
  pages describe Zoho Contracts as an extension and as a separate product [S8,
  accessed 2026-12-17; S9, accessed 2026-12-17].
- Some pages show old publish dates (for example 2020 or 2021). The facts
  above come from the page content read on 2026-12-17, not from an assumption
  that the old text is still complete. Zoho can change its pages later.
- This study adds no code, no API integration, no credentials and no network
  call to the running app.
