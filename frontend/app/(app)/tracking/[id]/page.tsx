"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft, Activity, User, Building2, CalendarClock, Shield,
  RefreshCw, ExternalLink,
} from "lucide-react";
import { api, useAuth } from "@/lib/api";
import { useRealtimeTracking } from "@/lib/realtime";
import TrackingTimeline from "@/components/TrackingTimeline";
import {
  TrackingDetail,
  formatTrackingDate,
} from "@/lib/tracking";

export default function ContractTrackingPage({ params }: { params: { id: string } }) {
  const { id } = params;
  const qc = useQueryClient();
  const { user } = useAuth();
  const reviewMarked = useRef(false);

  const { data, isLoading, isFetching, refetch } = useQuery<TrackingDetail>({
    queryKey: ["tracking", id],
    queryFn: async () => (await api.get(`/tracking/contracts/${id}`)).data,
    refetchInterval: 30_000,
  });

  const { isConnected } = useRealtimeTracking(id);

  // When the reviewer whose stage is active opens the tracker, record the real
  // "Review Started" event. The backend validates that the caller owns the
  // pending step, so a non-reviewer visiting the page cannot mark it.
  useEffect(() => {
    if (!data || !user || reviewMarked.current) return;
    const rolePrefix: Record<string, string> = {
      legal: "Legal",
      manager: "Manager",
      finance: "Finance",
      compliance_security: "Compliance",
    };
    const own = rolePrefix[user.role];
    if (!own || own !== data.current_department) return;
    reviewMarked.current = true;
    api
      .post(`/tracking/contracts/${id}/review-started`)
      .then(() => qc.invalidateQueries({ queryKey: ["tracking", id] }))
      .catch(() => {});
  }, [data, user, id, qc]);

  if (isLoading) {
    return <div className="p-8 text-slate-500">Loading live tracking…</div>;
  }
  if (!data) {
    return (
      <div className="p-8">
        <div className="card p-8 text-center">
          <div className="font-semibold text-slate-800">Tracking unavailable</div>
          <p className="text-sm text-slate-500 mt-1">
            This contract does not exist or you are not authorized to track it.
          </p>
          <Link href="/tracking" className="btn btn-secondary mt-4 inline-flex">
            Back to tracking
          </Link>
        </div>
      </div>
    );
  }

  const c = data.contract;
  const progress = data.progress;

  return (
    <div className="p-6 max-w-6xl mx-auto space-y-6">
      <div className="flex items-center justify-between">
        <Link href="/tracking" className="text-xs text-slate-500 hover:text-brand-600 flex items-center gap-1">
          <ArrowLeft className="h-3.5 w-3.5" /> Back to live tracking
        </Link>
        <div className="flex items-center gap-3">
          <span
            className={`px-2.5 py-1 rounded-full text-[10px] font-bold uppercase tracking-wider border flex items-center gap-1.5 ${
              isConnected
                ? "bg-emerald-100 text-emerald-700 border-emerald-200"
                : "bg-amber-100 text-amber-700 border-amber-200"
            }`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${isConnected ? "bg-emerald-500 animate-pulse" : "bg-amber-500"}`} />
            {isConnected ? "Live updates" : "Polling"}
          </span>
          <button onClick={() => refetch()} className="btn btn-outline bg-white border-slate-200 text-slate-700 text-xs px-3 py-1.5">
            <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} /> Refresh
          </button>
          <Link href={`/contracts/${id}`} className="btn btn-secondary text-xs px-3 py-1.5 inline-flex">
            <ExternalLink className="h-3.5 w-3.5" /> Open contract
          </Link>
        </div>
      </div>

      {/* Order-header style summary */}
      <div className="card bg-white border border-slate-200 rounded-2xl overflow-hidden">
        <div className="p-6 bg-gradient-to-r from-slate-50 via-white to-white border-b border-slate-100">
          <div className="flex flex-col md:flex-row md:items-start justify-between gap-4">
            <div>
              <div className="text-[11px] font-mono text-slate-400">{data.contract_number}</div>
              <h1 className="text-xl font-bold text-slate-900 mt-0.5">{data.title}</h1>
              <div className="flex flex-wrap items-center gap-2 mt-2">
                <span className="badge bg-indigo-50 text-indigo-700 border-indigo-200 capitalize text-[11px]">
                  {(data.contract_type || "").replace(/_/g, " ")}
                </span>
                <span className="badge bg-slate-100 text-slate-700 border-slate-200 text-[11px] capitalize">
                  {data.status.replace(/_/g, " ")}
                </span>
                <span className="badge bg-blue-50 text-blue-700 border-blue-200 text-[11px]">
                  {data.current_stage || "Awaiting upload"}
                </span>
              </div>
            </div>

            <div className="md:w-64">
              <div className="flex items-center justify-between text-xs mb-1.5">
                <span className="font-semibold text-slate-600">Lifecycle progress</span>
                <span className="font-bold text-slate-900">{progress.percent}%</span>
              </div>
              <div className="h-2.5 bg-slate-100 rounded-full overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${
                    progress.percent >= 100 ? "bg-emerald-500" : "bg-brand-600"
                  }`}
                  style={{ width: `${progress.percent}%` }}
                />
              </div>
              <div className="text-[10px] text-slate-400 mt-1.5">
                {progress.completed} of {progress.total} workflow stages completed
              </div>
            </div>
          </div>
        </div>

        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4 p-5 text-xs">
          <div>
            <div className="text-slate-400 flex items-center gap-1"><User className="h-3 w-3" /> Assigned user</div>
            <div className="font-semibold text-slate-800 mt-1 truncate">
              {c.assigned_user_name || "—"}
            </div>
            {c.assigned_user_email && (
              <div className="text-slate-400 truncate">{c.assigned_user_email}</div>
            )}
          </div>
          <div>
            <div className="text-slate-400 flex items-center gap-1"><Activity className="h-3 w-3" /> Current stage</div>
            <div className="font-semibold text-slate-800 mt-1">{data.current_stage || "—"}</div>
          </div>
          <div>
            <div className="text-slate-400 flex items-center gap-1"><Building2 className="h-3 w-3" /> Department</div>
            <div className="font-semibold text-slate-800 mt-1">{data.current_department || "—"}</div>
          </div>
          <div>
            <div className="text-slate-400 flex items-center gap-1"><User className="h-3 w-3" /> Reviewer</div>
            <div className="font-semibold text-slate-800 mt-1">{data.current_reviewer || "—"}</div>
          </div>
          <div>
            <div className="text-slate-400 flex items-center gap-1"><Shield className="h-3 w-3" /> Risk</div>
            <div className="font-semibold text-slate-800 mt-1 capitalize">{c.risk_level}</div>
          </div>
          <div>
            <div className="text-slate-400 flex items-center gap-1"><CalendarClock className="h-3 w-3" /> Last updated</div>
            <div className="font-semibold text-slate-800 mt-1">{formatTrackingDate(data.updated_at)}</div>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 card p-6 bg-white border border-slate-200 rounded-2xl">
          <div className="flex items-center justify-between mb-5">
            <h2 className="font-bold text-slate-900 text-sm">Track your contract</h2>
            <span className="text-[11px] text-slate-400">
              {data.milestones.filter((m) => m.status === "completed").length} completed ·{" "}
              {data.milestones.filter((m) => m.status === "active").length} active
            </span>
          </div>
          <TrackingTimeline milestones={data.milestones} />
        </div>

        <div className="space-y-6">
          <div className="card p-6 bg-white border border-slate-200 rounded-2xl">
            <h2 className="font-bold text-slate-900 text-sm mb-3">Contract details</h2>
            <dl className="space-y-2.5 text-xs">
              {[
                ["Contract ID", data.contract.id],
                ["Counterparty", data.counterparty || "—"],
                ["Value", data.value_amount != null
                  ? `${data.value_currency || ""} ${data.value_amount.toLocaleString()}`
                  : "—"],
                ["Effective", formatTrackingDate(data.effective_date)],
                ["Expires", formatTrackingDate(data.expiration_date)],
                ["Uploaded", formatTrackingDate(data.created_at)],
                ["Analysis", data.analysis_status],
                ["Approval", data.approval_status.replace(/_/g, " ")],
              ].map(([label, value]) => (
                <div key={label as string} className="flex justify-between gap-3">
                  <dt className="text-slate-400 shrink-0">{label}</dt>
                  <dd className={`text-right font-medium text-slate-700 ${label === "Contract ID" ? "font-mono text-[10px] break-all" : ""}`}>
                    {value}
                  </dd>
                </div>
              ))}
            </dl>
          </div>

          <div className="card p-6 bg-white border border-slate-200 rounded-2xl">
            <h2 className="font-bold text-slate-900 text-sm mb-3">Recent activity</h2>
            {data.events.length === 0 ? (
              <p className="text-xs text-slate-500">No events recorded yet.</p>
            ) : (
              <ul className="space-y-3">
                {[...data.events].reverse().slice(0, 8).map((e) => (
                  <li key={e.id} className="text-xs">
                    <div className="font-medium text-slate-800">{e.event_description || e.event_type}</div>
                    <div className="text-[10px] text-slate-400 mt-0.5">
                      {formatTrackingDate(e.created_at)}
                      {e.performed_by_name ? ` · ${e.performed_by_name}` : ""}
                      {e.department ? ` · ${e.department}` : ""}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
