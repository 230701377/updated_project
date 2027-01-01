"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ClipboardList,
  Clock,
  Gauge,
  Loader2,
  Search,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { useMemo, useState } from "react";
import { api, getErrorMessage } from "@/lib/api";
import {
  analysisBadge,
  REVIEWER_LABELS,
  ReviewerQueueResponse,
  ReviewerRole,
} from "@/lib/reviewer";
import { cn, formatCurrency, formatDateTime, riskColor } from "@/lib/utils";

const MODE_COPY: Record<"all" | "pending" | "reviewed", { title: string; subtitle: string }> = {
  all: {
    title: "Contract Reviewer",
    subtitle: "AI-assisted department review. Findings are decision support; you make the decision.",
  },
  pending: {
    title: "My Assigned Reviews",
    subtitle: "Contracts currently waiting for your department's review decision.",
  },
  reviewed: {
    title: "Review History",
    subtitle: "Contracts you have already reviewed in your department.",
  },
};

function StatCard({
  label,
  value,
  icon: Icon,
  tone,
}: {
  label: string;
  value: number;
  icon: typeof ClipboardList;
  tone: string;
}) {
  return (
    <div className="card flex items-center gap-3 p-4">
      <div className={cn("rounded-lg p-2", tone)}>
        <Icon className="h-5 w-5" />
      </div>
      <div>
        <div className="text-2xl font-bold leading-none text-slate-900">{value}</div>
        <div className="mt-1 text-[11px] font-medium uppercase tracking-wide text-slate-500">
          {label}
        </div>
      </div>
    </div>
  );
}

function DecisionBadge({ decision }: { decision: string }) {
  const meta =
    decision === "pending"
      ? { label: "Pending review", cls: "bg-amber-50 text-amber-800 border-amber-200" }
      : decision === "approved"
      ? { label: "Approved", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" }
      : decision === "rejected"
      ? { label: "Rejected", cls: "bg-rose-50 text-rose-700 border-rose-200" }
      : decision === "changes_requested"
      ? { label: "Changes requested", cls: "bg-orange-50 text-orange-800 border-orange-200" }
      : { label: decision.replace(/_/g, " "), cls: "bg-slate-100 text-slate-600 border-slate-200" };
  return <span className={cn("badge text-[11px]", meta.cls)}>{meta.label}</span>;
}

function RiskBadge({ level, score }: { level: string; score?: number | null }) {
  return (
    <span className={cn("badge text-[11px]", riskColor(level))}>
      {level?.toUpperCase()}
      {score != null ? ` · ${Math.round(score)}` : ""}
    </span>
  );
}

export default function ReviewerQueue({
  role,
  mode,
}: {
  role: ReviewerRole;
  mode: "all" | "pending" | "reviewed";
}) {
  const [search, setSearch] = useState("");

  const { data, isLoading, error } = useQuery<ReviewerQueueResponse>({
    queryKey: ["reviewer-queue", role, mode],
    queryFn: async () =>
      (await api.get("/reviews/queue", { params: { status: mode } })).data,
    refetchInterval: 30000,
  });

  const items = useMemo(() => {
    const list = data?.items ?? [];
    const term = search.trim().toLowerCase();
    if (!term) return list;
    return list.filter((item) =>
      [item.contract_title, item.contract_number, item.counterparty]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(term))
    );
  }, [data?.items, search]);

  const copy = MODE_COPY[mode];
  const stats = data?.stats;

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-24 text-sm text-slate-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Loading your review queue…
      </div>
    );
  }

  if (error) {
    return (
      <div className="p-8">
        <div className="card border-rose-200 bg-rose-50 p-6 text-sm text-rose-700">
          <div className="flex items-center gap-2 font-semibold">
            <XCircle className="h-4 w-4" /> Review queue unavailable
          </div>
          <p className="mt-1 text-xs">
            {getErrorMessage(error, "Could not load your assigned reviews.")}
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-screen-2xl space-y-6 p-6 lg:p-8">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight text-slate-900">
            <ShieldCheck className="h-7 w-7 text-brand-600" />
            {REVIEWER_LABELS[role]} {copy.title}
          </h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-500">{copy.subtitle}</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs text-slate-500">
          <div className="font-semibold text-slate-800">Department</div>
          {REVIEWER_LABELS[role]} only
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        <StatCard
          label="Total assigned"
          value={stats?.total_assigned ?? 0}
          icon={ClipboardList}
          tone="bg-brand-50 text-brand-700"
        />
        <StatCard
          label="Pending reviews"
          value={stats?.pending ?? 0}
          icon={Clock}
          tone="bg-amber-50 text-amber-700"
        />
        <StatCard
          label="Reviewed"
          value={stats?.reviewed ?? 0}
          icon={CheckCircle2}
          tone="bg-emerald-50 text-emerald-700"
        />
        <StatCard
          label="High-risk contracts"
          value={stats?.high_risk ?? 0}
          icon={AlertTriangle}
          tone="bg-rose-50 text-rose-700"
        />
        <StatCard
          label="Recently assigned"
          value={stats?.recent ?? 0}
          icon={Gauge}
          tone="bg-slate-100 text-slate-600"
        />
      </div>

      <div className="card flex flex-wrap items-center justify-between gap-3 p-4">
        <div className="flex min-w-[240px] flex-1 items-center gap-2">
          <Search className="h-4 w-4 shrink-0 text-slate-400" />
          <input
            className="input w-full text-xs"
            placeholder="Search by contract name, number or counterparty…"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        <div className="text-xs text-slate-500">
          {items.length} contract{items.length === 1 ? "" : "s"}
        </div>
      </div>

      <div className="card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[900px] text-sm">
            <thead className="bg-slate-50 text-[11px] uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-3 text-left font-semibold">Contract</th>
                <th className="px-4 py-3 text-left font-semibold">Type</th>
                <th className="px-4 py-3 text-left font-semibold">Submitted</th>
                <th className="px-4 py-3 text-left font-semibold">Risk</th>
                <th className="px-4 py-3 text-left font-semibold">AI analysis</th>
                <th className="px-4 py-3 text-left font-semibold">Review status</th>
                <th className="px-4 py-3 text-right font-semibold">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((item) => {
                const analysis = analysisBadge(item.analysis_status);
                return (
                  <tr key={item.approval_id} className="hover:bg-slate-50/60">
                    <td className="px-4 py-3">
                      <Link
                        href={`/reviews/${role}/${item.contract_id}`}
                        className="font-semibold text-slate-900 hover:text-brand-700"
                      >
                        {item.contract_title}
                      </Link>
                      <div className="mt-0.5 font-mono text-[11px] text-slate-400">
                        {item.contract_number}
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-500">
                        {item.counterparty || "—"}
                        {item.value_amount != null
                          ? ` · ${formatCurrency(item.value_amount, item.value_currency || "USD")}`
                          : ""}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-xs capitalize text-slate-600">
                      {item.contract_type?.replace(/_/g, " ")}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-600">
                      {formatDateTime(item.submitted_at)}
                      {item.due_at && (
                        <div className="text-[11px] text-slate-400">
                          Due {formatDateTime(item.due_at)}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <RiskBadge level={item.risk_level} score={item.risk_score} />
                    </td>
                    <td className="px-4 py-3">
                      <span className={cn("badge text-[11px]", analysis.cls)}>
                        {analysis.label}
                      </span>
                      {item.findings_total > 0 && (
                        <div className="mt-1 text-[11px] text-slate-500">
                          {item.findings_total} findings
                          {item.blocking_findings > 0
                            ? ` · ${item.blocking_findings} blocking`
                            : ""}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <DecisionBadge decision={item.decision} />
                      {item.decided_at && (
                        <div className="mt-1 text-[11px] text-slate-400">
                          {formatDateTime(item.decided_at)}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <Link
                        href={`/reviews/${role}/${item.contract_id}`}
                        className="btn btn-secondary inline-flex text-xs"
                      >
                        View Review <ArrowRight className="h-3.5 w-3.5" />
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {items.length === 0 && (
          <div className="p-12 text-center">
            <CheckCircle2 className="mx-auto h-10 w-10 text-emerald-500" />
            <h3 className="mt-2 text-sm font-semibold text-slate-800">
              Nothing waiting for you
            </h3>
            <p className="mt-1 text-xs text-slate-500">
              {mode === "reviewed"
                ? "You have not completed any reviews in this department yet."
                : `No ${REVIEWER_LABELS[role]} review is assigned to you right now. New contracts appear here when they reach your stage.`}
            </p>
          </div>
        )}
      </div>

      <p className="text-[11px] text-slate-400">
        AI findings are assessments, not approvals. Absence of a finding does not mean a
        contract is legally compliant; verify the cited clauses before deciding.
      </p>
    </div>
  );
}
