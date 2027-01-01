"use client";

export type MilestoneStatus =
  | "completed"
  | "active"
  | "upcoming"
  | "rejected"
  | "changes_requested";

export interface TrackingMilestone {
  key: string;
  label: string;
  status: MilestoneStatus;
  occurred_at: string | null;
  actor_name: string | null;
  actor_role: string | null;
  department: string | null;
  comments: string | null;
  description: string | null;
  step_index: number | null;
}

export interface TrackingProgress {
  completed: number;
  total: number;
  percent: number;
  is_complete?: boolean;
}

export interface TrackingSummary {
  id: string;
  title: string;
  contract_number: string;
  contract_type: string;
  status: string;
  lifecycle_status: string;
  analysis_status: string;
  approval_status: string;
  current_stage: string | null;
  current_stage_key: string | null;
  current_department: string | null;
  current_reviewer: string | null;
  progress: TrackingProgress;
  assigned_user_name: string | null;
  assigned_user_email: string | null;
  risk_level: string;
  updated_at: string | null;
  created_at: string | null;
  expiration_date: string | null;
}

export interface TrackingDetail {
  contract: TrackingSummary;
  title: string;
  contract_number: string;
  contract_type: string;
  status: string;
  counterparty: string | null;
  value_amount: number | null;
  value_currency: string | null;
  effective_date: string | null;
  expiration_date: string | null;
  created_at: string | null;
  updated_at: string | null;
  milestones: TrackingMilestone[];
  events: {
    id: string;
    event_type: string;
    stage: string | null;
    event_description: string | null;
    performed_by_name: string | null;
    performed_by_role: string | null;
    department: string | null;
    comments: string | null;
    created_at: string | null;
  }[];
  progress: TrackingProgress;
  current_stage: string | null;
  current_department: string | null;
  current_reviewer: string | null;
  approval_status: string;
  analysis_status: string;
  lifecycle_status: string;
}

export interface NotificationItem {
  id: string;
  contract_id: string | null;
  notification_type: string;
  title: string;
  description: string | null;
  level: string;
  link: string | null;
  is_read: boolean;
  created_at: string | null;
}

export const MILESTONE_STYLES: Record<MilestoneStatus, {
  dot: string;
  ring: string;
  label: string;
  text: string;
  icon: "check" | "active" | "upcoming" | "rejected" | "changes";
}> = {
  completed: {
    dot: "bg-emerald-500 border-emerald-500",
    ring: "ring-emerald-100",
    label: "bg-emerald-50 text-emerald-700 border-emerald-200",
    text: "text-slate-900",
    icon: "check",
  },
  active: {
    dot: "bg-blue-600 border-blue-600",
    ring: "ring-blue-100",
    label: "bg-blue-50 text-blue-700 border-blue-200",
    text: "text-blue-900",
    icon: "active",
  },
  upcoming: {
    dot: "bg-white border-slate-300",
    ring: "ring-slate-100",
    label: "bg-slate-50 text-slate-500 border-slate-200",
    text: "text-slate-500",
    icon: "upcoming",
  },
  rejected: {
    dot: "bg-rose-500 border-rose-500",
    ring: "ring-rose-100",
    label: "bg-rose-50 text-rose-700 border-rose-200",
    text: "text-rose-900",
    icon: "rejected",
  },
  changes_requested: {
    dot: "bg-orange-500 border-orange-500",
    ring: "ring-orange-100",
    label: "bg-orange-50 text-orange-700 border-orange-200",
    text: "text-orange-900",
    icon: "changes",
  },
};

export function milestoneLabel(status: MilestoneStatus): string {
  switch (status) {
    case "completed":
      return "Completed";
    case "active":
      return "In progress";
    case "rejected":
      return "Rejected";
    case "changes_requested":
      return "Changes requested";
    default:
      return "Upcoming";
  }
}

export function formatTrackingDate(value?: string | null): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString(undefined, {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
