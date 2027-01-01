/** Customer Portal API helpers.

Reuses the existing API client in @/lib/api and the existing customer
backend endpoints registered in backend/app/main.py under API_V1_PREFIX.

These are thin wrappers over the existing customer endpoints; they do not
introduce new backend routes or duplicate ownership/estimate/timeline logic.
*/

import { api } from "@/lib/api";
import type { User } from "@/lib/types";

/** Customer dashboard response shape (matches backend customer.py :customer_dashboard). */
export interface CustomerDashboard {
  customer: {
    id: string;
    full_name: string;
    email: string;
  };
  stats: {
    total_contracts: number;
    pending: number;
    in_progress: number;
    approved: number;
    rejected: number;
    changes_requested: number;
    active: number;
  };
  recent_contracts: CustomerContract[];
}

/** Minimal contract shape used by the customer portal list/detail pages. */
export interface CustomerContract {
  id: string;
  title: string;
  contract_number: string;
  contract_type: string;
  status: string;
  counterparty?: string;
  owner_id: string;
  owner_name?: string | null;
  owner_email?: string | null;
  department?: string;
  value_amount?: number;
  value_currency: string;
  effective_date?: string;
  expiration_date?: string;
  auto_renew: boolean;
  renewal_notice_days: number;
  risk_level: string;
  risk_score: number;
  processing_status: string;
  processing_step?: string;
  processing_progress?: number;
  created_at: string;
  updated_at: string;
  approval_steps: unknown[];
  current_approval_step?: string;
}

/** Customer profile response shape (matches backend customer.py :customer_profile). */
export interface CustomerProfile {
  id: string;
  full_name: string;
  email: string;
  role: string;
  department?: string;
  account_status: string;
  organization: {
    id: string;
    name: string;
    email_domain?: string | null;
  } | null;
  created_at?: string;
}

/** Contract detail response shape (matches backend customer.py :customer_contract_detail). */
export interface CustomerContractDetail extends CustomerContract {
  description?: string | null;
  tags?: string[];
  lifecycle_status?: string;
  analysis_status?: string;
  approval_status?: string;
  processing_error?: string | null;
  versions_count?: number;
  latest_version?: CustomerVersion | null;
  estimate?: {
    current_stage_waiting_hours?: number | null;
    remaining_business_days_estimate?: number | null;
    estimated_completion_at?: string | null;
    estimate_note?: string;
  };
}

/** Contract timeline response shape (matches backend customer.py :customer_contract_timeline). */
export interface CustomerContractTimeline {
  contract_id: string;
  contract_number: string;
  contract_title: string;
  status: string;
  current_stage: string;
  progress_pct: number;
  total_steps: number;
  completed_steps: number;
  timeline: {
    step_index: number;
    step_name: string;
    department: string;
    status: string;
    customer_status: string;
    received_at?: string;
    completed_at?: string;
    due_at?: string;
    duration_days?: number;
    sla_hours?: number;
    assignee_name?: string;
  }[];
}

/** Notifications list response shape (matches backend customer.py :customer_notifications). */
export interface CustomerNotifications {
  notifications: {
    id: string;
    title: string;
    body: string;
    level: string;
    link?: string;
    is_read: boolean;
    created_at: string;
  }[];
  total: number;
  unread_count: number;
}

/** API base used by the customer portal.
 *
 * The shared axios client already prefixes each request with `/api/proxy` in
 * local development (the Next.js route then forwards to the backend under
 * `/api/v1`) or with `<host>/api/v1` when a direct API URL is configured.
 * Adding `/api/v1` here would double the prefix and 404 every customer call.
 */
const base = "";

/** Fetch the current customer profile. */
export async function fetchCustomerProfile(): Promise<CustomerProfile> {
  const res = await api.get<CustomerProfile>(`${base}/profile`);
  return res.data;
}

/** Fetch the customer dashboard stats and recent contracts. */
export async function fetchCustomerDashboard(): Promise<CustomerDashboard> {
  const res = await api.get<CustomerDashboard>(`${base}/dashboard`);
  return res.data;
}

/** Fetch the customer contract list with optional filters/pagination.

Uses the dedicated customer route ``/api/v1/my-contracts`` so it is not shadowed
by the shared employee contracts list endpoint at ``/api/v1/contracts``.
*/
export async function fetchCustomerContracts(params?: {
  q?: string;
  status?: string;
  contract_type?: string;
  page?: number;
  page_size?: number;
}): Promise<{
  items: CustomerContract[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}> {
  const res = await api.get<{
    items: CustomerContract[];
    total: number;
    page: number;
    page_size: number;
    pages: number;
  }>(`${base}/my-contracts`, { params });
  return res.data;
}

/** Fetch a single customer contract detail.
 *
 * Uses `/my-contracts/{id}`: the shared `/contracts/{id}` route is registered
 * first by the employee router and would shadow a customer-specific handler.
 */
export async function fetchCustomerContract(
  contractId: string
): Promise<CustomerContractDetail> {
  const res = await api.get<CustomerContractDetail>(`${base}/my-contracts/${contractId}`);
  return res.data;
}

/** Fetch the contract approval timeline. */
export async function fetchCustomerContractTimeline(
  contractId: string
): Promise<CustomerContractTimeline> {
  const res = await api.get<CustomerContractTimeline>(`${base}/contracts/${contractId}/timeline`);
  return res.data;
}

/** Fetch the contract estimate. */
export async function fetchCustomerContractEstimate(
  contractId: string
): Promise<{
  contract_id: string;
  current_stage: string;
  status: string;
  estimate: CustomerContractDetail["estimate"];
  config: {
    sla_defaults_hours: Record<string, number>;
    business_days_only: boolean;
    weekends_excluded: boolean;
    holidays_configured: boolean;
    estimate_note: string;
  };
}> {
  const res = await api.get<{
    contract_id: string;
    current_stage: string;
    status: string;
    estimate: CustomerContractDetail["estimate"];
    config: {
      sla_defaults_hours: Record<string, number>;
      business_days_only: boolean;
      weekends_excluded: boolean;
      holidays_configured: boolean;
      estimate_note: string;
    };
  }>(`${base}/contracts/${contractId}/estimate`);
  return res.data;
}

/** One stage of the Amazon-style contract tracker. */
export interface CustomerTrackingMilestone {
  key: string;
  label: string;
  status: "completed" | "active" | "upcoming" | "rejected" | "changes_requested";
  occurred_at: string | null;
  actor_name: string | null;
  actor_role: string | null;
  department: string | null;
  comments: string | null;
  description: string | null;
  step_index: number | null;
}

/** Full lifecycle tracker for one contract. */
export interface CustomerTracking {
  contract_id: string;
  contract_number: string;
  title: string;
  status: string;
  contract_type: string;
  counterparty?: string | null;
  milestones: CustomerTrackingMilestone[];
  progress: { completed: number; total: number; percent: number; is_complete: boolean };
  current_stage: string | null;
  current_stage_key: string | null;
  current_department: string | null;
  current_reviewer: string | null;
  approval_status: string | null;
  analysis_status: string | null;
  lifecycle_status: string | null;
}

export interface CustomerClause {
  id: string;
  clause_number: string | null;
  heading: string | null;
  body: string;
  category: string | null;
  confidence: number | null;
  page_number: number | null;
  risk_level: string | null;
}

export interface CustomerRiskFinding {
  id: string;
  finding_type: string;
  severity: string;
  title: string;
  description: string;
  evidence: string | null;
  recommendation: string | null;
  source_page: number | null;
  score_rule: number;
  score_nlp: number;
  score_llm: number;
  score_total: number;
}

export interface CustomerAnalysis {
  contract_id: string;
  version_id: string | null;
  version_number?: number;
  risk_score: number;
  risk_level: string;
  analysis_status: string;
  processing_status: string;
  processing_step?: string | null;
  processing_error?: string | null;
  summary: string | null;
  clauses: CustomerClause[];
  risks: CustomerRiskFinding[];
}

export interface CustomerVersion {
  id: string;
  version_number: number;
  version_label: string | null;
  original_filename: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  page_count: number | null;
  change_summary: string | null;
  risk_delta: number;
  created_at: string | null;
}

/** Fetch the full 17-stage lifecycle tracker for one contract. */
export async function fetchCustomerContractTracking(
  contractId: string
): Promise<CustomerTracking> {
  const res = await api.get<CustomerTracking>(
    `${base}/my-contracts/${contractId}/tracking`
  );
  return res.data;
}

/** Fetch the version history metadata for one contract. */
export async function fetchCustomerContractVersions(
  contractId: string
): Promise<{ contract_id: string; versions: CustomerVersion[]; total: number }> {
  const res = await api.get<{ contract_id: string; versions: CustomerVersion[]; total: number }>(
    `${base}/my-contracts/${contractId}/versions`
  );
  return res.data;
}

/** Fetch persisted AI clauses and risk findings for one contract version. */
export async function fetchCustomerContractAnalysis(
  contractId: string,
  versionId?: string
): Promise<CustomerAnalysis> {
  const res = await api.get<CustomerAnalysis>(
    `${base}/my-contracts/${contractId}/analysis`,
    { params: versionId ? { version_id: versionId } : undefined }
  );
  return res.data;
}

/** Download the contract PDF (latest version unless one is specified). */
export async function fetchCustomerContractDocument(
  contractId: string,
  versionId?: string
): Promise<Blob> {
  const res = await api.get(`${base}/contracts/${contractId}/document`, {
    params: versionId ? { version_id: versionId } : undefined,
    responseType: "blob",
  });
  return res.data as Blob;
}

/** Fetch the notifications list. */
export async function fetchCustomerNotifications(params?: {
  unread?: boolean;
}): Promise<CustomerNotifications> {
  const res = await api.get<CustomerNotifications>(`${base}/notifications`, {
    params: { unread: params?.unread ?? undefined },
  });
  return res.data;
}

/** Mark a notification as read. */
export async function markCustomerNotificationRead(
  notificationId: string
): Promise<{ id: string; is_read: boolean }> {
  const res = await api.patch<{ id: string; is_read: boolean }>(
    `${base}/notifications/${notificationId}/read`
  );
  return res.data;
}

/** Submit a customer response on a contract (when workflow permits). */
export async function submitCustomerContractResponse(
  contractId: string,
  note: string
): Promise<{
  contract_id: string;
  status: string;
  message: string;
  recorded_at: string;
}> {
  const res = await api.post<{
    contract_id: string;
    status: string;
    message: string;
    recorded_at: string;
  }>(`${base}/contracts/${contractId}/submit-response`, { note });
  return res.data;
}

/** Minimal customer-facing user shape returned by the customer profile endpoint. */
export function customerUserFromProfile(profile: CustomerProfile): Pick<User, "id" | "email" | "full_name" | "role"> & { account_status: string } {
  return {
    id: profile.id,
    email: profile.email,
    full_name: profile.full_name,
    role: profile.role as User["role"],
    account_status: profile.account_status,
  };
}

/**
 * Admin-only customer administration helpers.
 *
 * These call the new backend endpoints under /api/v1/customer-admin/*.
 * They are used by the admin contract upload dialog to populate the
 * customer organization and contact (profile) dropdowns.
 */

export interface CustomerAdminOrganization {
  id: string;
  name: string;
  email_domain?: string | null;
}

export interface CustomerAdminProfile {
  id: string;
  user_id: string;
  full_name: string;
  email: string;
  organization_id?: string | null;
  organization_name?: string | null;
}

export async function fetchCustomerAdminOrganizations(): Promise<CustomerAdminOrganization[]> {
  const res = await api.get<CustomerAdminOrganization[]>("/customer-admin/organizations");
  return res.data;
}

export async function fetchCustomerAdminProfiles(params?: {
  organization_id?: string;
}): Promise<CustomerAdminProfile[]> {
  const res = await api.get<CustomerAdminProfile[]>("/customer-admin/profiles", {
    params: params && params.organization_id ? { organization_id: params.organization_id } : undefined,
  });
  return res.data;
}
