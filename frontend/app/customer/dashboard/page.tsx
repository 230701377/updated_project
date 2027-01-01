"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { fetchCustomerDashboard } from "@/lib/customer";
import { useAuth } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import { User, FileText, Clock, CheckCircle, XCircle, AlertCircle, ArrowRight } from "lucide-react";

function DashboardPage() {
  const router = useRouter();
  const { user } = useAuth();
  const [dashboard, setDashboard] = useState<Awaited<ReturnType<typeof fetchCustomerDashboard>> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const getErrorMessage = (err: any, fallback = "An unexpected error occurred"): string => {
    if (!err) return fallback;
    if (typeof err === "string") return err;
    const data = err?.response?.data;
    if (data) {
      if (typeof data === "string") return data;
      if (typeof data?.detail === "string") return data.detail;
      if (data?.detail && typeof data.detail === "object") {
        if (typeof data.detail.message === "string") return data.detail.message;
        if (typeof data.detail.error === "string") return data.detail.error;
      }
      if (typeof data?.message === "string") return data.message;
      if (typeof data?.error === "string") return data.error;
    }
    if (typeof err?.message === "string") return err.message;
    try {
      return JSON.stringify(err);
    } catch {
      return fallback;
    }
  };

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        setLoading(true);
        setError(null);
        const data = await fetchCustomerDashboard();
        if (!cancelled) setDashboard(data);
      } catch (err: any) {
        if (!cancelled) setError(getErrorMessage(err, "Unable to load dashboard"));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    load();
    return () => { cancelled = true; };
  }, []);

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500">
        <div className="animate-spin rounded-full h-8 w-8 border-2 border-brand-600 border-t-transparent" />
      </div>
    );
  }

  if (error && !dashboard) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-center">
          <div className="text-slate-500 mb-2">{error}</div>
          <button
            onClick={() => window.location.reload()}
            className="btn btn-primary mt-4"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  const stats = dashboard?.stats;
  const recent = dashboard?.recent_contracts ?? [];

  return (
    <div className="px-6 py-8">
      <div className="mb-8">
        <h1 className="text-2xl font-bold text-slate-900">
          Welcome, {dashboard?.customer.full_name ?? user?.full_name ?? "Customer"}
        </h1>
        <p className="text-slate-500 mt-1">
          Here is an overview of your assigned contracts.
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4 mb-8">
        <StatCard
          icon={FileText}
          label="Total Contracts"
          value={stats?.total_contracts ?? 0}
          color="slate"
        />
        <StatCard
          icon={Clock}
          label="Pending Review"
          value={stats?.pending ?? 0}
          color="amber"
        />
        <StatCard
          icon={User}
          label="In Progress"
          value={stats?.in_progress ?? 0}
          color="blue"
        />
        <StatCard
          icon={CheckCircle}
          label="Approved"
          value={stats?.approved ?? 0}
          color="green"
        />
        <StatCard
          icon={XCircle}
          label="Rejected"
          value={stats?.rejected ?? 0}
          color="red"
        />
        <StatCard
          icon={AlertCircle}
          label="Changes Requested"
          value={stats?.changes_requested ?? 0}
          color="orange"
        />
      </div>

      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Recent Contracts</h2>
        </div>
        <div className="card-body">
          {recent.length === 0 ? (
            <div className="text-center py-8 text-slate-500">
              No contracts assigned yet.
            </div>
          ) : (
            <div className="table-wrap">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-slate-500">
                    <th className="pb-3 pr-4 font-medium">Contract</th>
                    <th className="pb-3 pr-4 font-medium">ID</th>
                    <th className="pb-3 pr-4 font-medium">Submitted</th>
                    <th className="pb-3 pr-4 font-medium">Current Stage</th>
                    <th className="pb-3 pr-4 font-medium">Status</th>
                    <th className="pb-3 pr-4 font-medium">Progress</th>
                    <th className="pb-3 font-medium"></th>
                  </tr>
                </thead>
                <tbody>
                  {recent.map((c) => (
                    <tr key={c.id} className="border-t border-slate-100">
                      <td className="py-3 pr-4 font-medium text-slate-900">
                        {c.title}
                      </td>
                      <td className="py-3 pr-4 text-slate-500 font-mono text-xs">
                        {c.contract_number}
                      </td>
                      <td className="py-3 pr-4 text-slate-500">
                        {formatDate(c.created_at)}
                      </td>
                      <td className="py-3 pr-4">
                        <span className="inline-flex items-center gap-1 text-slate-700">
                          <span className="inline-block h-2 w-2 rounded-full bg-brand-500" />
                          {c.current_approval_step ?? "Awaiting review"}
                        </span>
                      </td>
                      <td className="py-3 pr-4">
                        <StatusBadge status={c.status} />
                      </td>
                      <td className="py-3 pr-4">
                        <ProgressBar value={(c.processing_progress ?? 100) as number} />
                      </td>
                      <td className="py-3">
                        <Link
                          href={`/customer/contracts/${c.id}`}
                          className="inline-flex items-center gap-1 text-brand-600 hover:text-brand-700 text-sm font-medium"
                        >
                          View details
                          <ArrowRight className="h-4 w-4" />
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

function StatCard({ icon: Icon, label, value, color }: {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  value: number;
  color: string;
}) {
  const colorMap: Record<string, string> = {
    slate: "bg-slate-100 text-slate-600",
    amber: "bg-amber-100 text-amber-700",
    blue: "bg-blue-100 text-blue-700",
    green: "bg-green-100 text-green-700",
    red: "bg-red-100 text-red-700",
    orange: "bg-orange-100 text-orange-700",
  };

  return (
    <div className="card">
      <div className="card-body flex items-center gap-4">
        <div className={`inline-flex h-10 w-10 items-center justify-center rounded-lg ${colorMap[color] ?? colorMap.slate}`}>
          <Icon className="h-5 w-5" />
        </div>
        <div>
          <div className="text-2xl font-bold text-slate-900">{value}</div>
          <div className="text-sm text-slate-500">{label}</div>
        </div>
      </div>
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  const cls =
    status === "approved" || status === "active"
      ? "bg-green-100 text-green-800"
      : status === "pending_approval" || status === "in_review"
      ? "bg-amber-100 text-amber-800"
      : status === "rejected"
      ? "bg-red-100 text-red-800"
      : status === "changes_requested"
      ? "bg-orange-100 text-orange-800"
      : "bg-slate-100 text-slate-700";

  return (
    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${cls}`}>
      {statusLabel(status)}
    </span>
  );
}

function statusLabel(status: string): string {
  return (
    {
      draft: "Draft",
      analysis_complete: "Ready for Review",
      pending_approval: "Pending Approval",
      approved: "Approved",
      active: "Active",
      rejected: "Rejected",
      changes_requested: "Changes Requested",
      expired: "Expired",
    } [status] ?? status.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())
  );
}

function ProgressBar({ value }: { value: number }) {
  return (
    <div className="inline-flex items-center gap-2">
      <div className="h-2 w-20 overflow-hidden rounded-full bg-slate-200">
        <div
          className="h-full rounded-full bg-brand-600"
          style={{ width: `${Math.min(100, Math.max(0, value))}%` }}
        />
      </div>
      <span className="text-xs text-slate-500 font-mono">
        {Math.round(Math.min(100, Math.max(0, value)))}%
      </span>
    </div>
  );
}

export default DashboardPage;
