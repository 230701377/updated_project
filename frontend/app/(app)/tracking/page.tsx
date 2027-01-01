"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  Activity, RefreshCw, Truck, PackageCheck, Clock, ArrowRight,
} from "lucide-react";
import { api } from "@/lib/api";
import { useRealtimeTracking } from "@/lib/realtime";
import { TrackingSummary, formatTrackingDate } from "@/lib/tracking";

function StageBadge({ stage, status }: { stage: string | null; status: string }) {
  const cls =
    status === "rejected"
      ? "bg-rose-50 text-rose-700 border-rose-200"
      : status === "changes_requested"
      ? "bg-orange-50 text-orange-700 border-orange-200"
      : status === "active"
      ? "bg-emerald-50 text-emerald-700 border-emerald-200"
      : "bg-blue-50 text-blue-700 border-blue-200";
  return <span className={`badge text-[11px] font-semibold ${cls}`}>{stage || "—"}</span>;
}

export default function TrackingPage() {
  const { data, isLoading, isFetching, refetch } = useQuery({
    queryKey: ["tracking"],
    queryFn: async () => (await api.get("/tracking/contracts")).data,
    refetchInterval: 30_000,
  });

  const { isConnected } = useRealtimeTracking();

  const contracts: TrackingSummary[] = data?.contracts ?? [];
  // Use the server's completion flag, not the rounded percentage: a contract
  // whose approval chain is finished must count as fully approved here exactly
  // as it does on the dashboard.
  const isComplete = (c: TrackingSummary) =>
    c.progress.is_complete ?? c.progress.percent >= 100;
  const completed = contracts.filter(isComplete).length;
  const inFlight = contracts.length - completed;
  const inApproval = contracts.filter(
    (c) => c.approval_status === "pending" || c.approval_status === "in_progress"
  ).length;

  return (
    <div className="p-6 max-w-[1400px] mx-auto space-y-6">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 flex items-center gap-2">
            <Truck className="h-6 w-6 text-brand-600" /> Live Contract Tracking
          </h1>
          <p className="text-slate-500 text-sm mt-1">
            Every contract's lifecycle, exactly as the workflow recorded it.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <span
            className={`px-2.5 py-1 rounded-full text-[10px] font-bold uppercase tracking-wider border flex items-center gap-1.5 ${
              isConnected
                ? "bg-emerald-100 text-emerald-700 border-emerald-200"
                : "bg-amber-100 text-amber-700 border-amber-200"
            }`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${isConnected ? "bg-emerald-500 animate-pulse" : "bg-amber-500"}`} />
            {isConnected ? "Live" : "Polling"}
          </span>
          <button
            onClick={() => refetch()}
            className="btn btn-outline bg-white border-slate-200 text-slate-700 text-sm px-4 py-2"
          >
            <RefreshCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} /> Refresh
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {[
          { label: "Tracked contracts", value: contracts.length, icon: PackageCheck, tone: "text-slate-700" },
          { label: "In progress", value: inFlight, icon: Clock, tone: "text-blue-600" },
          { label: "In approval", value: inApproval, icon: Activity, tone: "text-amber-600" },
          { label: "Fully approved", value: completed, icon: PackageCheck, tone: "text-emerald-600" },
        ].map((m) => (
          <div key={m.label} className="card p-5 bg-white border border-slate-200 rounded-xl">
            <m.icon className={`h-5 w-5 ${m.tone} mb-3`} />
            <div className="text-2xl font-bold text-slate-900">{m.value}</div>
            <div className="text-xs text-slate-500 font-medium mt-1">{m.label}</div>
          </div>
        ))}
      </div>

      {isLoading ? (
        <div className="card p-8 text-center text-slate-500">Loading live tracking…</div>
      ) : contracts.length === 0 ? (
        <div className="card p-10 text-center">
          <PackageCheck className="h-10 w-10 text-slate-300 mx-auto mb-3" />
          <div className="font-semibold text-slate-800">No contracts to track yet</div>
          <p className="text-sm text-slate-500 mt-1">
            Contracts assigned to you will appear here with their full lifecycle.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {contracts.map((c) => (
            <Link
              key={c.id}
              href={`/tracking/${c.id}`}
              className="block card p-5 bg-white border border-slate-200 rounded-xl hover:border-brand-300 hover:shadow-sm transition"
            >
              <div className="flex flex-col lg:flex-row lg:items-center gap-5">
                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-bold text-slate-900 truncate">{c.title}</span>
                    <span className="text-[11px] font-mono text-slate-400">{c.contract_number}</span>
                    <StageBadge stage={c.current_stage} status={c.status} />
                  </div>
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-x-4 gap-y-1 mt-3 text-xs text-slate-500">
                    <div>
                      <span className="text-slate-400">Type: </span>
                      <span className="font-medium text-slate-700 capitalize">
                        {(c.contract_type || "—").replace(/_/g, " ")}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-400">Assigned: </span>
                      <span className="font-medium text-slate-700">
                        {c.assigned_user_name || c.assigned_user_email || "—"}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-400">Department: </span>
                      <span className="font-medium text-slate-700">{c.current_department || "—"}</span>
                    </div>
                    <div>
                      <span className="text-slate-400">Reviewer: </span>
                      <span className="font-medium text-slate-700">{c.current_reviewer || "—"}</span>
                    </div>
                  </div>
                </div>

                <div className="lg:w-72 shrink-0">
                  <div className="flex items-center justify-between text-[11px] mb-1.5">
                    <span className="font-semibold text-slate-600">Overall progress</span>
                    <span className="font-bold text-slate-900">{c.progress.percent}%</span>
                  </div>
                  <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
                    <div
                      className={`h-full rounded-full ${
                        c.progress.percent >= 100 ? "bg-emerald-500" : "bg-brand-600"
                      }`}
                      style={{ width: `${c.progress.percent}%` }}
                    />
                  </div>
                  <div className="flex items-center justify-between mt-1.5 text-[10px] text-slate-400">
                    <span>
                      {c.progress.completed} of {c.progress.total} stages
                    </span>
                    <span>Updated {formatTrackingDate(c.updated_at)}</span>
                  </div>
                </div>

                <ArrowRight className="hidden lg:block h-4 w-4 text-slate-300 shrink-0" />
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
