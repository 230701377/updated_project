/**
 * Shared types and labels for the four department reviewer modules.
 *
 * These mirror the backend contract in app/api/v1/reviewer.py. Department
 * isolation is enforced by the API; this file only drives navigation and the
 * display of the caller's own role.
 */

export const REVIEWER_ROLES = [
  "legal",
  "manager",
  "finance",
  "compliance_security",
] as const;

export type ReviewerRole = (typeof REVIEWER_ROLES)[number];

export const REVIEWER_LABELS: Record<ReviewerRole, string> = {
  legal: "Legal",
  manager: "Manager",
  finance: "Finance",
  compliance_security: "Compliance & Security",
};

export function isReviewerRole(value: string): value is ReviewerRole {
  return (REVIEWER_ROLES as readonly string[]).includes(value);
}

export function reviewerModulePath(role: ReviewerRole) {
  return `/reviews/${role}`;
}

export type ReviewerStats = {
  total_assigned: number;
  pending: number;
  reviewed: number;
  high_risk: number;
  recent: number;
};

export type ReviewerQueueItem = {
  contract_id: string;
  contract_title: string;
  contract_number: string;
  contract_type: string;
  contract_status: string;
  risk_level: string;
  risk_score: number;
  value_amount?: number | null;
  value_currency?: string | null;
  counterparty?: string | null;
  owner_name?: string | null;
  approval_id: string;
  step_name: string;
  step_index: number;
  submitted_at?: string | null;
  due_at?: string | null;
  decision: string;
  decided_at?: string | null;
  analysis_status: string;
  analysis_generated_at?: string | null;
  analysis_risk_level?: string | null;
  analysis_risk_score?: number | null;
  analysis_confidence?: number | null;
  findings_total: number;
  blocking_findings: number;
};

export type ReviewerQueueResponse = {
  role: ReviewerRole;
  role_label: string;
  stats: ReviewerStats;
  items: ReviewerQueueItem[];
  filter?: string;
};

export function analysisBadge(status: string) {
  switch (status) {
    case "NOT_GENERATED":
      return { label: "Not analysed", cls: "bg-slate-100 text-slate-600 border-slate-200" };
    case "PENDING_REVIEW":
      return { label: "AI analysis ready", cls: "bg-indigo-50 text-indigo-700 border-indigo-200" };
    case "REVIEWED":
      return { label: "AI report reviewed", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" };
    case "CORRECTED":
      return { label: "AI findings corrected", cls: "bg-sky-50 text-sky-700 border-sky-200" };
    case "ESCALATED":
      return { label: "Escalated", cls: "bg-rose-50 text-rose-700 border-rose-200" };
    default:
      return { label: status.replace(/_/g, " "), cls: "bg-slate-100 text-slate-600 border-slate-200" };
  }
}
