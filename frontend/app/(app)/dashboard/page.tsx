"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Workflow, Users, ClipboardCheck, Gavel } from "lucide-react";
import {
  FileText, CheckSquare, AlertCircle, Calendar, Shield, BarChart3,
  RotateCw, Plus, Search, MessageSquare, AlertTriangle, Clock,
  Sparkles, ArrowUpRight, Filter
} from "lucide-react";
import { PieChart, Pie, Cell, BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, Legend } from "recharts";
import { useRealtimeContracts, useRealtimeTracking } from "@/lib/realtime";

const TYPE_COLORS: Record<string, string> = {
  vendor: "#3b82f6",
  supplier: "#10b981",
  customer: "#8b5cf6",
  business_partner: "#f59e0b",
  other: "#64748b",
};

const RISK_COLORS: Record<string, string> = {
  low: "#10b981",
  medium: "#f59e0b",
  high: "#f97316",
  critical: "#ef4444",
};

export default function DashboardPage() {
  const qc = useQueryClient();
  const router = useRouter();
  const { user } = useAuth();
  const [search, setSearch] = useState("");
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [lastUpdated, setLastUpdated] = useState(new Date().toLocaleTimeString());

  const { data: systemStatus } = useQuery({
    queryKey: ["system-status"],
    queryFn: async () => (await api.get("/analytics/system-status")).data,
    staleTime: 60_000,
  });

  const { data: summary, isLoading, error, refetch, dataUpdatedAt, isFetching } = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: async () => (await api.get("/analytics/summary")).data,
    // Poll steadily rather than aggressively: every poll is ~15 aggregate
    // queries, and a 5s cadence turns any transient blip into a visible error.
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
  });

  // A failed poll should not blank the screen. Once we have rendered data we
  // keep showing it (stale) and surface a quiet banner, because the numbers
  // are still the last known good values. A hard error is reserved for the
  // case where we have never had data at all.
  const hasData = summary !== undefined && summary !== null;
  const isStale = hasData && !!error;
  const isColdFailure = !hasData && !!error;

  useRealtimeContracts([], {
    onEvent: () => {
      refetch();
      setLastUpdated(new Date().toLocaleTimeString());
    },
  });

  const handleRefresh = async () => {
    setIsRefreshing(true);
    await refetch();
    qc.invalidateQueries({ queryKey: ["contracts"] });
    setLastUpdated(new Date().toLocaleTimeString());
    setTimeout(() => setIsRefreshing(false), 500);
  };

  if (isLoading) {
    return (
      <div className="p-8 space-y-6 animate-pulse">
        <div className="h-8 bg-slate-200 rounded w-1/4"></div>
        <div className="h-14 bg-slate-200 rounded-lg"></div>
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
          {[...Array(6)].map((_, i) => <div key={i} className="h-28 bg-slate-200 rounded-xl"></div>)}
        </div>
      </div>
    );
  }

  if (isColdFailure) {
    return (
      <div className="p-8 text-center py-20 card bg-rose-50/50 border-rose-200">
        <AlertTriangle className="h-12 w-12 text-rose-500 mx-auto mb-3" />
        <h2 className="text-lg font-semibold text-slate-900">Unable to load dashboard</h2>
        <p className="text-slate-500 text-sm mt-1">{getErrorMessage(error)}</p>
        <button className="btn btn-primary mt-4" onClick={() => refetch()}>
          <RotateCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} /> Try again
        </button>
      </div>
    );
  }

  // Derived metrics for UI matching the screenshot
  const totalContracts = summary?.total_contracts || 0;
  const pendingInbox = summary?.approval_inbox?.length || 0;
  const globalPending = summary?.pending_approvals || 0;
  
  // The backend returns risk_distribution and contract_types as key-value objects, e.g. {"low": 1, "medium": 0}
  const riskDist = summary?.risk_distribution || {};
  const highRisk = riskDist.high || 0;
  const criticalRisk = riskDist.critical || 0;

  const typeDist = summary?.contract_types || {};
  const typeData = Object.keys(typeDist)
    .filter(key => typeDist[key] > 0)
    .map(key => ({
      name: key.replace("_", " ").toUpperCase(),
      value: typeDist[key]
    }));
  
  // If no contracts exist, show empty state data so chart renders
  if (typeData.length === 0) {
    typeData.push({ name: "NO DATA", value: 1 });
  }

  const riskData = [
    { name: 'LOW', value: riskDist.low || 0 },
    { name: 'MEDIUM', value: riskDist.medium || 0 },
    { name: 'HIGH', value: highRisk },
    { name: 'CRITICAL', value: criticalRisk },
  ];

  return (
    <div className="p-6 max-w-[1400px] mx-auto space-y-6">
      
      {/* HEADER */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 flex items-center gap-2">
            Dashboard 
            {/* Status reflects real connectivity rather than always claiming live. */}
            <span
              className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider border flex items-center gap-1.5 shadow-sm ${
                isStale
                  ? "bg-amber-100 text-amber-700 border-amber-200"
                  : "bg-emerald-100 text-emerald-700 border-emerald-200"
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  isStale ? "bg-amber-500" : "bg-emerald-500 animate-pulse"
                }`}
              ></span>
              {isStale ? "Reconnecting" : "Live Database"}
            </span>
          </h1>
          <p className="text-slate-500 text-sm mt-1">Real-time operational overview of your contract portfolio.</p>
        </div>

        <div className="flex items-center gap-4">
          <span className="text-xs text-slate-500 font-medium">Last updated: {lastUpdated}</span>
          <button 
            onClick={handleRefresh}
            disabled={isRefreshing}
            className="btn btn-outline bg-white shadow-sm flex items-center gap-2 text-sm px-4 py-2 border-slate-200 hover:bg-slate-50 text-slate-700"
          >
            <RotateCw className={`h-4 w-4 ${isRefreshing ? 'animate-spin' : ''}`} /> 
            Refresh
          </button>
        </div>
      </div>

      {/* QUICK ACTIONS */}
      <div className="card p-2 flex flex-wrap items-center gap-2 bg-white shadow-sm border border-slate-200 rounded-xl">
        <span className="text-[11px] font-bold text-slate-400 px-3 tracking-widest uppercase">Quick Actions:</span>
        <Link href="/contracts" className="btn btn-primary bg-blue-600 hover:bg-blue-700 shadow-sm text-white flex items-center gap-2 text-sm px-4 py-2 rounded-lg">
          <Plus className="h-4 w-4" /> New contract
        </Link>
        <Link href="/approvals" className="btn btn-outline bg-white shadow-sm border-slate-200 flex items-center gap-2 text-sm px-4 py-2 rounded-lg text-slate-700 hover:bg-slate-50">
          <CheckSquare className="h-4 w-4 text-amber-500" /> View Approvals ({pendingInbox})
        </Link>
        <Link href="/renewals" className="btn btn-outline bg-white shadow-sm border-slate-200 flex items-center gap-2 text-sm px-4 py-2 rounded-lg text-slate-700 hover:bg-slate-50">
          <Calendar className="h-4 w-4 text-orange-500" /> Expiring Contracts ({summary?.expiring_soon || 0})
        </Link>
        <Link href="/qa" className="btn btn-outline bg-white shadow-sm border-slate-200 flex items-center gap-2 text-sm px-4 py-2 rounded-lg text-slate-700 hover:bg-slate-50">
          <MessageSquare className="h-4 w-4 text-brand-500" /> AI Q&A Assistant
        </Link>
        <form
          className="ml-auto relative min-w-[240px]"
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            const term = search.trim();
            router.push(term ? `/contracts?q=${encodeURIComponent(term)}` : "/contracts");
          }}
        >
          <Search className="h-4 w-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
          <input
            type="search"
            aria-label="Search contracts"
            placeholder="Search contracts, then press Enter"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full pl-9 pr-4 py-2 text-sm bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 transition-all"
          />
        </form>
      </div>

      <LifecyclePanel />

      {/* METRICS ROW */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
        {[
          { label: "Total contracts", value: totalContracts, icon: FileText },
          { label: "Active contracts", value: summary?.active_contracts || 0, icon: Shield },
          { label: "Pending approvals", value: globalPending, icon: CheckSquare },
          { label: "High / Critical risk", value: highRisk + criticalRisk, icon: AlertCircle },
          { label: "Obligations (30d)", value: summary?.obligations_due_30_days || 0, icon: Clock },
          { label: "Renewals (60d)", value: summary?.renewals_due_60_days || 0, icon: Calendar },
        ].map((m, i) => (
          <div key={i} className="card p-5 flex flex-col items-start bg-white shadow-sm border border-slate-200 rounded-xl relative group hover:border-brand-200 transition-colors">
            <div className="h-10 w-10 rounded-lg bg-slate-50 border border-slate-100 flex items-center justify-center mb-4 group-hover:bg-brand-50 group-hover:border-brand-100 transition-colors">
              <m.icon className="h-5 w-5 text-slate-600 group-hover:text-brand-600 transition-colors" />
            </div>
            <div className="text-2xl font-bold text-slate-900 tracking-tight">{m.value}</div>
            <div className="text-xs text-slate-500 font-medium mt-1">{m.label}</div>
            <ArrowUpRight className="h-3.5 w-3.5 text-slate-300 absolute top-4 right-4 opacity-0 group-hover:opacity-100 transition-opacity" />
          </div>
        ))}
      </div>

      {/* NEEDS ATTENTION */}
      <div className="card p-6 bg-white shadow-sm border border-slate-200 rounded-xl">
        <div className="flex items-center justify-between mb-5">
          <h3 className="font-bold text-slate-900 flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-amber-500" /> Needs Attention ({globalPending + (summary?.needs_human_review || 0) + criticalRisk + highRisk})
          </h3>
          <span className="text-xs font-medium text-slate-400">Real-time database triggers</span>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="border border-slate-200 rounded-xl p-5 hover:border-amber-200 hover:bg-amber-50/30 transition-colors">
            <div className="flex items-start gap-2.5 mb-4">
              <div className="h-2 w-2 rounded-full bg-amber-500 mt-1.5 shrink-0 shadow-sm"></div>
              <div className="text-sm font-semibold text-slate-800 leading-snug">{globalPending} contract(s) awaiting approval decision</div>
            </div>
            <Link href="/approvals" className="text-xs text-brand-600 hover:text-brand-700 hover:underline font-semibold ml-4.5 flex items-center gap-1">Resolve issue <ArrowUpRight className="h-3 w-3" /></Link>
          </div>
          
          <div className="border border-slate-200 rounded-xl p-5 hover:border-amber-200 hover:bg-amber-50/30 transition-colors">
            <div className="flex items-start gap-2.5 mb-4">
              <div className="h-2 w-2 rounded-full bg-amber-500 mt-1.5 shrink-0 shadow-sm"></div>
              <div className="text-sm font-semibold text-slate-800 leading-snug">{summary?.needs_human_review || 0} contract(s) require legal classification or review</div>
            </div>
            <Link href="/contracts" className="text-xs text-brand-600 hover:text-brand-700 hover:underline font-semibold ml-4.5 flex items-center gap-1">Resolve issue <ArrowUpRight className="h-3 w-3" /></Link>
          </div>

          <div className="border border-slate-200 rounded-xl p-5 hover:border-amber-200 hover:bg-amber-50/30 transition-colors">
            <div className="flex items-start gap-2.5 mb-4">
              <div className="h-2 w-2 rounded-full bg-amber-500 mt-1.5 shrink-0 shadow-sm"></div>
              <div className="text-sm font-semibold text-slate-800 leading-snug">{highRisk + criticalRisk} high or critical risk contract(s) detected</div>
            </div>
            <Link href="/contracts?status=high_risk" className="text-xs text-brand-600 hover:text-brand-700 hover:underline font-semibold ml-4.5 flex items-center gap-1">Resolve issue <ArrowUpRight className="h-3 w-3" /></Link>
          </div>
        </div>
      </div>

      {/* CHARTS ROW */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Pie Chart */}
        <div className="card p-6 bg-white shadow-sm border border-slate-200 rounded-xl">
          <div className="flex items-start justify-between mb-2">
            <div>
              <h3 className="font-bold text-slate-900 text-sm">Contract Type Distribution</h3>
              <p className="text-[11px] font-medium text-slate-400 mt-0.5">Live AI Classification Breakdown</p>
            </div>
            <Filter className="h-4 w-4 text-slate-300" />
          </div>
          <div className="h-56 mt-4">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={typeData} innerRadius={60} outerRadius={85} paddingAngle={2} dataKey="value">
                  {typeData.map((e: any, index: number) => (
                    <Cell key={`cell-${index}`} fill={TYPE_COLORS[e.name.toLowerCase()] || TYPE_COLORS.other} />
                  ))}
                </Pie>
                <Tooltip 
                  contentStyle={{ borderRadius: '8px', border: '1px solid #e2e8f0', boxShadow: '0 4px 6px -1px rgb(0 0 0 / 0.1)' }}
                  itemStyle={{ fontSize: '12px', fontWeight: 600 }}
                />
                <Legend iconType="circle" wrapperStyle={{ fontSize: '10px', fontWeight: 600, color: '#64748b' }} />
              </PieChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Bar Chart */}
        <div className="card p-6 bg-white shadow-sm border border-slate-200 rounded-xl">
          <div className="flex items-start justify-between mb-2">
            <div>
              <h3 className="font-bold text-slate-900 text-sm">Risk Profile Distribution</h3>
              <p className="text-[11px] font-medium text-slate-400 mt-0.5">AI Risk Intelligence Categories</p>
            </div>
            <Shield className="h-4 w-4 text-slate-300" />
          </div>
          <div className="h-56 mt-4">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={riskData} margin={{ top: 10, right: 10, left: -25, bottom: 0 }}>
                <XAxis dataKey="name" axisLine={false} tickLine={false} tick={{ fontSize: 10, fontWeight: 600, fill: '#94a3b8' }} />
                <YAxis axisLine={false} tickLine={false} tick={{ fontSize: 10, fill: '#94a3b8' }} />
                <Tooltip 
                  cursor={{ fill: '#f8fafc' }}
                  contentStyle={{ borderRadius: '8px', border: '1px solid #e2e8f0', boxShadow: '0 4px 6px -1px rgb(0 0 0 / 0.1)' }}
                />
                <Bar dataKey="value" radius={[4, 4, 0, 0]}>
                  {riskData.map((entry, index) => (
                    <Cell key={`cell-${index}`} fill={RISK_COLORS[entry.name.toLowerCase()]} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* AI Engine Status */}
        <div className="card p-6 bg-white shadow-sm border border-slate-200 rounded-xl flex flex-col">
          <div className="flex items-start justify-between mb-6">
            <div>
              <h3 className="font-bold text-slate-900 text-sm">Processing Status</h3>
              <p className="text-[11px] font-medium text-slate-400 mt-0.5">Live pipeline counts and actual runtime configuration</p>
            </div>
            <Sparkles className="h-4 w-4 text-brand-500" />
          </div>
          
          <div className="grid grid-cols-2 gap-3 mb-auto">
            <div className="bg-emerald-50/50 rounded-xl p-3 border border-emerald-100/60">
              <div className="text-[11px] font-bold text-emerald-800 mb-1">Processed</div>
              <div className="text-2xl font-black text-emerald-700 tracking-tight">{summary?.ai_processing?.processed || 0}</div>
            </div>
            <div className="bg-blue-50/50 rounded-xl p-3 border border-blue-100/60">
              <div className="text-[11px] font-bold text-blue-800 mb-1">Processing</div>
              <div className="text-2xl font-black text-blue-700 tracking-tight">{summary?.ai_processing?.processing || 0}</div>
            </div>
            <div className="bg-amber-50/50 rounded-xl p-3 border border-amber-100/60">
              <div className="text-[11px] font-bold text-amber-800 mb-1">Needs Review</div>
              <div className="text-2xl font-black text-amber-700 tracking-tight">{summary?.ai_processing?.needs_review || 0}</div>
            </div>
            <div className="bg-rose-50/50 rounded-xl p-3 border border-rose-100/60">
              <div className="text-[11px] font-bold text-rose-800 mb-1">Failed</div>
              <div className="text-2xl font-black text-rose-700 tracking-tight">{summary?.ai_processing?.failed || 0}</div>
            </div>
          </div>
          
          <div className="space-y-3 pt-6 border-t border-slate-100 mt-6">
            <div className="flex items-center justify-between text-xs gap-2">
              <span className="text-slate-500 font-medium">Language engine:</span>
              <span className="font-bold text-slate-800 text-right">
                {systemStatus
                  ? `${systemStatus.llm_provider}${systemStatus.llm_configured ? "" : " (key needed)"}`
                  : "Loading..."}
              </span>
            </div>
            <div className="flex items-center justify-between text-xs gap-2">
              <span className="text-slate-500 font-medium">OCR engine:</span>
              <span className="font-bold text-slate-800 text-right">{systemStatus?.ocr_engine || "Loading..."}</span>
            </div>
            <div className="flex items-center justify-between text-xs gap-2">
              <span className="text-slate-500 font-medium">Database:</span>
              <span className={`font-bold ${systemStatus?.database === "connected" ? "text-emerald-600" : "text-rose-600"}`}>
                {systemStatus?.database || "Loading..."}{systemStatus ? ` · RLS ${systemStatus.tenant_rls ? "on" : "off"}` : ""}
              </span>
            </div>
            <div className="flex items-center justify-between text-xs gap-2">
              <span className="text-slate-500 font-medium">Deduplication:</span>
              <span className="font-bold text-emerald-600">SHA-256 + similarity check</span>
            </div>
          </div>
        </div>
      </div>
      
    </div>
  );
}

function LifecyclePanel() {
  const { user } = useAuth();
  const { data, isLoading } = useQuery({
    queryKey: ["my-dashboard"],
    queryFn: async () => (await api.get("/analytics/my-dashboard")).data,
    refetchInterval: 30_000,
  });
  const { data: roleCounts } = useQuery({
    queryKey: ["role-counts"],
    queryFn: async () => (await api.get("/approvals/role-counts")).data,
    refetchInterval: 30_000,
  });
  const { data: myObligations } = useQuery({
    queryKey: ["dashboard-obligations"],
    queryFn: async () => (await api.get("/obligations")).data,
    refetchInterval: 60_000,
  });
  useRealtimeTracking();

  const role = user?.role || "";
  const openObligations = (myObligations ?? []).filter((o: any) => o.status !== "completed");
  const overdueObligations = openObligations.filter((o: any) =>
    o.due_date && new Date(o.due_date).getTime() < Date.now());
  const paymentMilestones = openObligations.filter((o: any) => o.is_payment_milestone);
  const roleShortcuts: { label: string; value?: string | number; href: string; hint: string }[] = [];
  if (role === "admin") {
    roleShortcuts.push(
      { label: "All pending approvals", value: roleCounts?.all ?? 0, href: "/approvals", hint: "Review decisions and delegations" },
      { label: "Workflow editor", href: "/workflows", hint: "Edit conditional approval steps" },
      { label: "User management", href: "/admin/users", hint: "Roles, departments, access" },
    );
  } else if (["legal", "manager", "finance", "compliance_security"].includes(role)) {
    roleShortcuts.push(
      { label: "My approval inbox", value: roleCounts?.[role] ?? 0, href: "/approvals", hint: "Decide or delegate your steps" },
      { label: "My assigned reviews", value: data?.legal_review_pending ?? data?.ai_in_progress ?? 0, href: `/reviews/${role}/assigned`, hint: "Open the department review workspace" },
      { label: role === "finance" ? "Payment milestones open" : "Open obligations", value: role === "finance" ? paymentMilestones.length : openObligations.length, href: "/obligations", hint: "Deadlines and recurring duties" },
    );
  } else if (role === "contract_user") {
    roleShortcuts.push(
      { label: "My contracts", value: data?.total_assigned_contracts ?? 0, href: "/contracts", hint: "Requests you own" },
      { label: "My open obligations", value: openObligations.length, href: "/obligations", hint: "Duties on your contracts" },
      { label: "Renewals to watch", value: data?.expiring_contracts ?? 0, href: "/renewals", hint: "Notice-period reminders" },
    );
  } else if (role === "executive") {
    roleShortcuts.push(
      { label: "Portfolio reports", href: "/analytics", hint: "Cycle time and risk trends" },
      { label: "Audit export", href: "/audit", hint: "Signed bundle and anchors" },
      { label: "Open approvals", value: roleCounts?.all ?? 0, href: "/approvals", hint: "Portfolio-wide pending steps" },
    );
  }

  const stats = [
    { label: "Assigned contracts", value: data?.total_assigned_contracts ?? 0, tone: "text-slate-900" },
    { label: "AI analysis in progress", value: data?.ai_in_progress ?? 0, tone: "text-blue-700" },
    { label: "Analysis completed", value: data?.analysis_completed ?? 0, tone: "text-emerald-700" },
    { label: "Legal review pending", value: data?.legal_review_pending ?? 0, tone: "text-amber-700" },
    { label: "Waiting for manager", value: data?.waiting_for_manager ?? 0, tone: "text-amber-700" },
    { label: "Waiting for finance", value: data?.waiting_for_finance ?? 0, tone: "text-amber-700" },
    { label: "Waiting for compliance", value: data?.waiting_for_compliance ?? 0, tone: "text-amber-700" },
    { label: "Approved contracts", value: data?.approved_contracts ?? 0, tone: "text-emerald-700" },
    { label: "Rejected contracts", value: data?.rejected_contracts ?? 0, tone: "text-rose-700" },
    { label: "Changes requested", value: data?.changes_requested ?? 0, tone: "text-orange-700" },
    { label: "Expiring contracts", value: data?.expiring_contracts ?? 0, tone: "text-purple-700" },
  ];

  const activity = data?.recent_activity ?? [];
  const notifications = data?.notifications ?? [];

  return (
    <div className="space-y-4">
      {roleShortcuts.length > 0 && (
        <div className="card p-4 bg-white border border-brand-100 rounded-xl">
          <div className="flex items-center gap-2 mb-3">
            <ClipboardCheck className="h-4 w-4 text-brand-600" />
            <h2 className="text-sm font-bold text-slate-900">Your work for {role.replace("_", " ")}</h2>
            {overdueObligations.length > 0 && (
              <span className="badge bg-rose-50 text-rose-700 border-rose-200">
                {overdueObligations.length} overdue obligation(s)
              </span>
            )}
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {roleShortcuts.map((s) => (
              <Link key={s.href + s.label} href={s.href}
                className="rounded-lg border border-slate-200 p-3 hover:border-brand-300 hover:bg-brand-50/30 transition-colors">
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-slate-800">{s.label}</span>
                  {s.value !== undefined && <span className="text-lg font-bold text-brand-700">{s.value}</span>}
                </div>
                <div className="text-xs text-slate-500 mt-1">{s.hint}</div>
              </Link>
            ))}
          </div>
        </div>
      )}
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
            My contract lifecycle
            <span className="badge bg-blue-50 text-blue-700 border-blue-200 text-[10px] uppercase tracking-wide">
              Live
            </span>
          </h2>
          <p className="text-xs text-slate-500 mt-0.5">
            Live database values for the contracts assigned to you.
          </p>
        </div>
        <Link href="/tracking" className="text-xs font-semibold text-brand-600 hover:text-brand-700 flex items-center gap-1">
          Open live tracking <ArrowUpRight className="h-3 w-3" />
        </Link>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        {stats.map((s) => (
          <div key={s.label} className="card p-4 bg-white border border-slate-200 rounded-xl">
            <div className={`text-2xl font-bold tracking-tight ${s.tone}`}>
              {isLoading ? "…" : s.value}
            </div>
            <div className="text-[11px] text-slate-500 font-medium mt-1 leading-snug">{s.label}</div>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="card p-5 bg-white border border-slate-200 rounded-xl">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-bold text-slate-900">Recent activity</h3>
            <span className="text-[10px] text-slate-400">From tracking events</span>
          </div>
          {activity.length === 0 ? (
            <p className="text-xs text-slate-500 py-4">No lifecycle activity recorded yet.</p>
          ) : (
            <ul className="space-y-3">
              {activity.slice(0, 6).map((a: any) => (
                <li key={a.id} className="text-xs">
                  <Link href={`/tracking/${a.contract_id}`} className="font-medium text-slate-800 hover:text-brand-600">
                    {a.contract_title}
                  </Link>
                  <div className="text-slate-500 mt-0.5">
                    {a.description || a.event_type}
                    {a.actor_name ? ` · ${a.actor_name}` : ""}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="card p-5 bg-white border border-slate-200 rounded-xl">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-bold text-slate-900">
              Notifications
              {(data?.unread_notifications ?? 0) > 0 && (
                <span className="ml-2 badge bg-brand-50 text-brand-700 border-brand-200 text-[10px]">
                  {data.unread_notifications} unread
                </span>
              )}
            </h3>
          </div>
          {notifications.length === 0 ? (
            <p className="text-xs text-slate-500 py-4">No notifications yet.</p>
          ) : (
            <ul className="space-y-2.5">
              {notifications.slice(0, 6).map((n: any) => (
                <li key={n.id}>
                  <Link
                    href={n.link || (n.contract_id ? `/tracking/${n.contract_id}` : "/dashboard")}
                    className={`block rounded-lg border px-3 py-2 text-xs ${
                      n.is_read ? "border-slate-100 bg-white" : "border-brand-100 bg-brand-50/40"
                    } hover:border-brand-200`}
                  >
                    <div className="font-semibold text-slate-800">{n.title}</div>
                    {n.description && <div className="text-slate-500 mt-0.5 line-clamp-2">{n.description}</div>}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
