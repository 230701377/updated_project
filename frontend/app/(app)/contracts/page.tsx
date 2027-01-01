"use client";

import { useState, useEffect, useMemo } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, getErrorMessage } from "@/lib/api";
import { fetchCustomerAdminOrganizations, fetchCustomerAdminProfiles } from "@/lib/customer";
import Link from "next/link";
import toast from "react-hot-toast";
import {
  Plus, Search, Filter, Upload, Sparkles, Trash2, FileText,
  CheckCircle2, Clock, AlertTriangle, ShieldCheck, Radio,
  RotateCw, ArrowRight, Check, X, AlertCircle, Layers, Pencil
} from "lucide-react";
import { useAuth } from "@/lib/api";
import { formatCurrency, formatDate, statusColor, riskColor, contractTypeLabel, CONTRACT_TYPES } from "@/lib/utils";
import { useRealtimeContracts, ContractItem } from "@/lib/realtime";
import { hasCapability } from "@/lib/roles";
import FilenameClueCard, { type FilenameClueResult } from "@/components/FilenameClueCard";
import SyntheticBadge from "@/components/SyntheticBadge";

/** Mirrors ALLOWED_UPLOAD_EXTENSIONS in backend/app/services/parser.py */
const ACCEPTED_UPLOAD_TYPES =
  ".pdf,.docx,.doc,.txt,.md,.markdown,.rtf,.html,.htm,.csv,.xml,.json,.png,.jpg,.jpeg,.tif,.tiff,.bmp";
const PAGE_SIZE = 25;

export default function ContractsPage() {
  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [status, setStatus] = useState("");
  const [type, setType] = useState("");
  const [sort, setSort] = useState("updated_desc");
  const [page, setPage] = useState(1);
  const [showNew, setShowNew] = useState(false);
  const [showBulk, setShowBulk] = useState(false);
  const { user } = useAuth();
  const qc = useQueryClient();

  // Deep links: /contracts?q=term&status=high_risk (used by dashboard search).
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const initialQ = params.get("q") || "";
    const initialStatus = params.get("status") || "";
    const initialType = params.get("contract_type") || "";
    if (initialQ) { setQ(initialQ); setDebouncedQ(initialQ); }
    if (initialStatus) setStatus(initialStatus);
    if (initialType) setType(initialType);
  }, []);

  useEffect(() => {
    const t = setTimeout(() => { setDebouncedQ(q.trim()); setPage(1); }, 300);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => { setPage(1); }, [status, type, sort]);

  const { data: contractsPage, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ["contracts", page, debouncedQ, status, type, sort],
    queryFn: async () => {
      const res = await api.get("/contracts", {
        params: {
          skip: (page - 1) * PAGE_SIZE,
          limit: PAGE_SIZE,
          sort,
          q: debouncedQ || undefined,
          status: status || undefined,
          contract_type: type || undefined,
        },
      });
      const header = res.headers?.["x-total-count"];
      const total = header !== undefined ? Number(header) : (res.data?.length ?? 0);
      return { rows: res.data as ContractItem[], total: Number.isFinite(total) ? total : 0 };
    },
  });
  const contracts = contractsPage?.rows ?? [];
  const total = contractsPage?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // Realtime events invalidate the active page query instead of merging rows.
  const { isConnected } = useRealtimeContracts([], {
    onEvent: () => qc.invalidateQueries({ queryKey: ["contracts"] }),
  });

  const { data: templates } = useQuery({
    queryKey: ["templates"],
    queryFn: async () => (await api.get("/templates")).data,
  });

  // Accurate portfolio counters come from the aggregate analytics endpoint,
  // not from the current page of rows.
  const { data: summary } = useQuery({
    queryKey: ["contracts-summary"],
    queryFn: async () => (await api.get("/analytics/summary")).data,
    refetchInterval: 60_000,
  });
  const counts = {
    total: summary?.total_contracts ?? 0,
    draft: summary?.draft ?? 0,
    processing: summary?.processing ?? 0,
    ready_for_review: summary?.ready_for_review ?? 0,
    pending_approval: summary?.pending_approvals ?? 0,
    approved: summary?.approved ?? 0,
    active: summary?.active_contracts ?? 0,
    rejected: summary?.rejected ?? 0,
    changes_requested: summary?.changes_requested ?? 0,
    high_risk: summary?.high_risk ?? 0,
    expiring_soon: summary?.expiring_soon ?? 0,
    expired: summary?.expired ?? 0,
  };
  const filteredContracts = contracts;

  const create = useMutation({
    mutationFn: async ({ payload, file, autoDetect }: { payload: any; file?: File; autoDetect?: boolean }) => {
      toast.loading("Creating contract record...", { id: "create-contract-toast" });
      const c = (await api.post("/contracts", payload)).data;

      if (file) {
        try {
          toast.loading("Uploading document & queuing AI processing...", { id: "create-contract-toast" });
          const formData = new FormData();
          formData.append("file", file);
          formData.append("version_label", "initial");
          formData.append("force_duplicate", "true");
          formData.append("auto_detect_ai", autoDetect === false ? "false" : "true");
          await api.post(`/contracts/${c.id}/versions`, formData);
        } catch (fileErr: any) {
          try {
            await api.delete(`/contracts/${c.id}`);
          } catch (_) {}
          throw fileErr;
        }
      }
      return c;
    },
    onSuccess: (c) => {
      toast.success("Contract uploaded! AI Processing running in background.", { id: "create-contract-toast" });
      qc.invalidateQueries({ queryKey: ["contracts"] });
      qc.invalidateQueries({ queryKey: ["analytics-overview"] });
      setShowNew(false);
      window.location.href = `/contracts/${c.id}`;
    },
    onError: (e: any) => {
      const errMsg = getErrorMessage(e, "Contract creation failed");
      toast.error(errMsg, { id: "create-contract-toast", duration: 8000 });
    },
  });

  const cleanupDuplicates = useMutation({
    mutationFn: async () => (await api.post("/contracts/cleanup-duplicates")).data,
    onSuccess: (data: any) => {
      toast.success(data.message || "Duplicate contracts cleaned up!");
      qc.invalidateQueries({ queryKey: ["contracts"] });
      qc.invalidateQueries({ queryKey: ["analytics-overview"] });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Cleanup failed")),
  });

  const deleteContract = useMutation({
    mutationFn: async (contractId: string) => (await api.delete(`/contracts/${contractId}`)).data,
    onSuccess: (data: any) => {
      toast.success(data.message || "Contract deleted successfully");
      qc.invalidateQueries({ queryKey: ["contracts"] });
      qc.invalidateQueries({ queryKey: ["analytics-overview"] });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Delete failed")),
  });

  return (
    <div className="p-8 max-w-screen-2xl mx-auto space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-semibold text-slate-900">Contracts</h1>
            <span
              className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium border ${
                isConnected
                  ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                  : "bg-amber-50 text-amber-700 border-amber-200"
              }`}
              title={isConnected ? "Realtime connected via Supabase/WebSocket" : "Connecting to realtime channel..."}
            >
              <span className={`w-2 h-2 rounded-full ${isConnected ? "bg-emerald-500 animate-pulse" : "bg-amber-500"}`}></span>
              {isConnected ? "Live Realtime Active" : "Connecting..."}
            </span>
          </div>
          <p className="text-slate-500 text-sm mt-1">
            Showing {contracts.length} of {total} matching contracts. Filters, sorting and pages are applied by the server.
          </p>
        </div><div className="flex items-center gap-2">
          {/* Admin-only destructive maintenance action. */}
          {hasCapability(user?.role, "contract:delete") && (
            <button
              className="btn bg-slate-100 text-slate-700 hover:bg-slate-200 border border-slate-300 text-xs font-semibold"
              onClick={() => cleanupDuplicates.mutate()}
              disabled={cleanupDuplicates.isPending}
            >
              <Sparkles className="h-4 w-4 text-brand-600" />
              {cleanupDuplicates.isPending ? "Purging Duplicates..." : "Clean Duplicates"}
            </button>
          )}
          {hasCapability(user?.role, "contract:create") && (
            <Link href="/contracts/new" className="btn bg-white text-brand-700 border border-brand-200 hover:bg-brand-50">
              <FileText className="h-4 w-4" /> New from template
            </Link>
          )}
          {hasCapability(user?.role, "contract:create") && (
            <button className="btn bg-white text-slate-700 border border-slate-300 hover:bg-slate-50" onClick={() => setShowBulk(true)}>
              <Layers className="h-4 w-4" /> Bulk upload
            </button>
          )}
          {hasCapability(user?.role, "contract:create") && (
            <button className="btn btn-primary" onClick={() => setShowNew(true)}>
              <Plus className="h-4 w-4" /> New contract
            </button>
          )}
        </div>
      </div>

      {/* Recalculated Live Status Bar (Requirement 12 & 13) */}
      <div className="card p-3 bg-slate-50 border border-slate-200 overflow-x-auto">
        <div className="flex items-center gap-2 min-w-max text-xs">
          <span className="font-semibold text-slate-600 mr-1">Live Database Metrics:</span>
          <button
            onClick={() => setStatus("")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "" ? "bg-slate-900 text-white border-slate-900" : "bg-white text-slate-700 border-slate-200 hover:bg-slate-100"
            }`}
          >
            All ({counts.total})
          </button>
          <button
            onClick={() => setStatus(status === "draft" ? "" : "draft")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "draft" ? "bg-slate-700 text-white border-slate-700" : "bg-white text-slate-700 border-slate-200 hover:bg-slate-100"
            }`}
          >
            Draft ({counts.draft})
          </button>
          <button
            onClick={() => setStatus(status === "processing" ? "" : "processing")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "processing" ? "bg-blue-600 text-white border-blue-600" : "bg-white text-blue-700 border-blue-200 hover:bg-blue-50"
            }`}
          >
            Processing ({counts.processing})
          </button>
          <button
            onClick={() => setStatus(status === "ready_for_review" ? "" : "ready_for_review")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "ready_for_review" ? "bg-indigo-600 text-white border-indigo-600" : "bg-white text-indigo-700 border-indigo-200 hover:bg-indigo-50"
            }`}
          >
            Ready for Review ({counts.ready_for_review})
          </button>
          <button
            onClick={() => setStatus(status === "pending_approval" ? "" : "pending_approval")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "pending_approval" ? "bg-amber-600 text-white border-amber-600" : "bg-white text-amber-700 border-amber-200 hover:bg-amber-50"
            }`}
          >
            Pending Approval ({counts.pending_approval})
          </button>
          <button
            onClick={() => setStatus(status === "approved" ? "" : "approved")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "approved" ? "bg-emerald-600 text-white border-emerald-600" : "bg-white text-emerald-700 border-emerald-200 hover:bg-emerald-50"
            }`}
          >
            Approved ({counts.approved})
          </button>
          <button
            onClick={() => setStatus(status === "active" ? "" : "active")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "active" ? "bg-teal-600 text-white border-teal-600" : "bg-white text-teal-700 border-teal-200 hover:bg-teal-50"
            }`}
          >
            Active ({counts.active})
          </button>
          <button
            onClick={() => setStatus(status === "changes_requested" ? "" : "changes_requested")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "changes_requested" ? "bg-orange-600 text-white border-orange-600" : "bg-white text-orange-700 border-orange-200 hover:bg-orange-50"
            }`}
          >
            Changes Req ({counts.changes_requested})
          </button>
          <button
            onClick={() => setStatus(status === "rejected" ? "" : "rejected")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "rejected" ? "bg-rose-600 text-white border-rose-600" : "bg-white text-rose-700 border-rose-200 hover:bg-rose-50"
            }`}
          >
            Rejected ({counts.rejected})
          </button>
          <button
            onClick={() => setStatus(status === "high_risk" ? "" : "high_risk")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "high_risk" ? "bg-red-700 text-white border-red-700" : "bg-white text-red-700 border-red-200 hover:bg-red-50"
            }`}
          >
            High Risk ({counts.high_risk})
          </button>
          <button
            onClick={() => setStatus(status === "expiring_soon" ? "" : "expiring_soon")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "expiring_soon" ? "bg-amber-700 text-white border-amber-700" : "bg-white text-amber-700 border-amber-200 hover:bg-amber-50"
            }`}
          >
            Expiring Soon ({counts.expiring_soon})
          </button>
          <button
            onClick={() => setStatus(status === "expired" ? "" : "expired")}
            className={`px-2.5 py-1 rounded-md font-medium border transition-colors ${
              status === "expired" ? "bg-slate-600 text-white border-slate-600" : "bg-white text-slate-600 border-slate-200 hover:bg-slate-100"
            }`}
          >
            Expired ({counts.expired})
          </button>
        </div>
      </div>

      {/* Filter and Search controls */}
      <div className="card p-4">
        <div className="flex flex-wrap gap-3">
          <div className="flex-1 min-w-[240px] relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
            <input
              className="input !pl-9"
              placeholder="Search title, counterparty, number..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <select className="input w-auto" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            <option value="draft">Draft</option>
            <option value="ready_for_review">Ready for review</option>
            <option value="pending_approval">Pending approval</option>
            <option value="approved">Approved</option>
            <option value="active">Active</option>
            <option value="changes_requested">Changes requested</option>
            <option value="rejected">Rejected</option>
            <option value="renewed">Renewed</option>
            <option value="expiring_soon">Expiring soon</option>
            <option value="expired">Expired</option>
            <option value="archived">Archived</option>
          </select>
          <select className="input w-auto" aria-label="Filter by contract type" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="">All types</option>
            {CONTRACT_TYPES.filter((t) => t.value !== "auto_detect").map((t) => (
              <option key={t.value} value={t.value}>{t.label}</option>
            ))}
          </select>
          <select className="input w-auto" aria-label="Sort contracts" value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="updated_desc">Newest activity</option>
            <option value="updated_asc">Oldest activity</option>
            <option value="title_asc">Title A-Z</option>
            <option value="title_desc">Title Z-A</option>
            <option value="value_desc">Highest value</option>
            <option value="value_asc">Lowest value</option>
            <option value="expiration_asc">Expiring first</option>
            <option value="risk_desc">Highest risk</option>
          </select>
          {(q || status || type) && (
            <button
              onClick={() => { setQ(""); setStatus(""); setType(""); }}
              className="btn bg-slate-100 hover:bg-slate-200 text-slate-600 text-xs"
            >
              Reset Filters
            </button>
          )}
        </div>
      </div>

      {/* Contract Repository Table */}
      <div className="card overflow-hidden">
        {isLoading ? (
          <div className="p-12 text-center text-slate-500">
            <RotateCw className="h-8 w-8 animate-spin mx-auto text-brand-600 mb-3" />
            Loading contracts from database...
          </div>
        ) : error ? (
          <div className="p-12 text-center">
            <AlertTriangle className="h-8 w-8 text-rose-500 mx-auto mb-2" />
            <p className="text-slate-900 font-semibold">Failed to load contracts</p>
            <p className="text-slate-500 text-sm mt-1 mb-4">{getErrorMessage(error, "Connection error")}</p>
            <button className="btn btn-primary" onClick={() => refetch()}>Retry</button>
          </div>
        ) : (
          <div className="overflow-x-auto">
          <table className="w-full text-sm min-w-[1180px]">
            <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
              <tr>
                <th className="text-left px-5 py-3 font-semibold">Contract</th>
                <th className="text-left px-5 py-3 font-semibold">Type</th>
                <th className="text-left px-5 py-3 font-semibold">Counterparty</th>
                  <th className="text-left px-5 py-3 font-semibold">Owner</th>
                <th className="text-right px-5 py-3 font-semibold">Value</th>
                <th className="text-left px-5 py-3 font-semibold">Status</th>
                <th className="text-left px-5 py-3 font-semibold">Risk</th>
                <th className="text-left px-5 py-3 font-semibold">Current Step</th>
                <th className="text-left px-5 py-3 font-semibold">Approval Progress</th>
                <th className="text-left px-5 py-3 font-semibold">Expires</th>
                <th className="text-right px-5 py-3 font-semibold">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filteredContracts.map((c: ContractItem) => (
                <tr key={c.id} className="hover:bg-slate-50 transition-colors">
                  {/* Title & Number */}
                  <td className="px-5 py-3.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Link href={`/contracts/${c.id}`} className="font-medium text-slate-900 hover:text-brand-600">
                        {c.title}
                      </Link>
                      {c.is_synthetic && <SyntheticBadge />}
                    </div>
                    <div className="text-xs text-slate-500 mt-0.5">{c.contract_number}</div>
                  </td>

                  {/* Contract Type */}
                  <td className="px-5 py-3.5">
                    <span className="badge bg-indigo-50 text-indigo-700 border-indigo-200 text-xs font-semibold">
                      {contractTypeLabel(c.contract_type)}
                    </span>
                    {(c as any).company_role && (
                      <div className="text-[11px] text-emerald-700 mt-1">
                        Our role: {String((c as any).company_role).replace(/_/g, " ")}
                      </div>
                    )}
                  </td>

                  {/* Counterparty */}
                  <td className="px-5 py-3.5 text-slate-700">{c.counterparty || "—"}</td>

                  {/* Who the contract belongs to. Reviewers see the owner so
                      they know whose contract they are approving. */}
                  <td className="px-5 py-3.5">
                    <div className="text-slate-800 font-medium">{c.owner_name || "—"}</div>
                    {c.owner_email && (
                      <div className="text-xs text-slate-500">{c.owner_email}</div>
                    )}
                  </td>

                  {/* Value */}
                  <td className="px-5 py-3.5 text-right text-slate-700 font-medium">
                    {formatCurrency(c.value_amount, c.value_currency)}
                  </td>

                  {/* Status */}
                  <td className="px-5 py-3.5">
                    {c.processing_status === "PROCESSING" || c.processing_status === "QUEUED" ? (
                      <span className="badge bg-blue-50 text-blue-700 border-blue-200 text-xs font-semibold animate-pulse inline-flex items-center gap-1.5">
                        <span className="w-2 h-2 rounded-full bg-blue-600 animate-ping"></span>
                        {c.processing_step || "Processing"} ({c.processing_progress || 0}%)
                      </span>
                    ) : c.processing_status === "FAILED" ? (
                      <span className="badge bg-red-50 text-red-700 border-red-200 text-xs font-semibold">
                        Failed
                      </span>
                    ) : (
                      <span className={`badge ${statusColor(c.status || "draft")}`}>{(c.status || "draft").replace("_", " ")}</span>
                    )}
                  </td>

                  {/* Risk */}
                  <td className="px-5 py-3.5">
                    <span className={`badge ${riskColor(c.risk_level || "low")}`}>
                      {c.risk_level || "low"} · {Math.round(c.risk_score || 0)}
                    </span>
                  </td>

                  {/* Current Approval Step (Requirement 9) */}
                  <td className="px-5 py-3.5">
                    <span className="text-xs px-2 py-1 rounded bg-slate-100 text-slate-800 font-semibold border border-slate-200 inline-block">
                      {c.current_approval_step || (
                        c.status === "approved" ? "Approved" :
                        c.status === "active" ? "Active" :
                        c.status === "rejected" ? "Rejected" :
                        c.status === "changes_requested" ? "Changes Requested" :
                        c.status === "draft" ? "Draft" :
                        c.status === "analysis_complete" ? "Ready for Review" :
                        c.status.replace("_", " ")
                      )}
                    </span>
                  </td>

                  {/* Approval Progress Flow: Legal → Manager → Finance → Compliance (Requirement 10) */}
                  <td className="px-5 py-3.5">
                    {c.approval_steps && c.approval_steps.length > 0 ? (
                      <div className="flex items-center flex-wrap gap-1 text-[11px]">
                        {c.approval_steps.map((step, idx) => {
                          const isApproved = step.decision === "approved";
                          const isActive = step.decision === "pending";
                          const isRejected = step.decision === "rejected";
                          const isChanges = step.decision === "changes_requested";
                          const roleName = step.required_role === "legal" ? "Legal" :
                                           step.required_role === "manager" ? "Manager" :
                                           step.required_role === "finance" ? "Finance" :
                                           step.required_role === "compliance" ? "Compliance" :
                                           step.step_name.replace(" Review", "");

                          return (
                            <span key={step.id || idx} className="inline-flex items-center">
                              {idx > 0 && <span className="text-slate-300 mx-0.5">→</span>}
                              <span
                                className={`px-1.5 py-0.5 rounded font-medium ${
                                  isApproved
                                    ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                                    : isActive
                                    ? "bg-blue-50 text-blue-700 border border-blue-300 animate-pulse font-semibold"
                                    : isRejected
                                    ? "bg-rose-50 text-rose-700 border border-rose-200"
                                    : isChanges
                                    ? "bg-amber-50 text-amber-700 border border-amber-200"
                                    : "bg-slate-100 text-slate-500 border border-slate-200"
                                }`}
                                title={`Step ${idx + 1}: ${step.step_name} - ${step.decision.toUpperCase()}`}
                              >
                                {isApproved ? "✓ " : isActive ? "● " : isRejected ? "✕ " : isChanges ? "⚠ " : "○ "}
                                {roleName}
                              </span>
                            </span>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="flex items-center gap-1 text-[11px] text-slate-400">
                        <span>Legal</span>
                        <span>→</span>
                        <span>Manager</span>
                        <span>→</span>
                        <span>Finance</span>
                        <span>→</span>
                        <span>Compliance</span>
                      </div>
                    )}
                  </td>

                  {/* Expires */}
                  <td className="px-5 py-3.5 text-slate-700">{formatDate(c.expiration_date)}</td>

                  {/* Actions */}
                  <td className="px-5 py-3.5 text-right">
                    {hasCapability(user?.role, "contract:delete") && (
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          if (confirm(`Permanently delete "${c.title}"? This destroys its approval history and versions. Archiving preserves history and is usually the safer option.`)) {
                            deleteContract.mutate(c.id);
                          }
                        }}
                        className="p-1.5 text-slate-400 hover:text-red-600 hover:bg-red-50 rounded-md transition-colors inline-flex items-center gap-1"
                        title="Delete Contract (Admin only)"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </td>
                </tr>
              ))}
              {filteredContracts.length === 0 && !isLoading && (
                <tr>
                  <td colSpan={11} className="text-center text-slate-500 py-12">
                    No contracts match current search or filter criteria.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          </div>
        )}
        {!isLoading && !error && total > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-4 py-3 text-xs text-slate-600">
            <span>
              Showing {(page - 1) * PAGE_SIZE + 1}-{Math.min(page * PAGE_SIZE, total)} of {total}
              {isFetching ? " · updating..." : ""}
            </span>
            <div className="flex items-center gap-1.5">
              <button className="btn btn-secondary text-xs" disabled={page <= 1} onClick={() => setPage(1)}>First</button>
              <button className="btn btn-secondary text-xs" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>Previous</button>
              <span className="px-2 font-medium">Page {page} of {totalPages}</span>
              <button className="btn btn-secondary text-xs" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>Next</button>
              <button className="btn btn-secondary text-xs" disabled={page >= totalPages} onClick={() => setPage(totalPages)}>Last</button>
            </div>
          </div>
        )}
      </div>

      {showBulk && (
        <BulkUploadDialog
          onClose={() => setShowBulk(false)}
          onDone={() => {
            qc.invalidateQueries({ queryKey: ["contracts"] });
            qc.invalidateQueries({ queryKey: ["contracts-summary"] });
          }}
        />
      )}

      {showNew && (
        <NewContractDialog
          templates={templates ?? []}
          currentUser={user}
          onClose={() => setShowNew(false)}
          onCreate={(payload, file, autoDetect) => create.mutate({ payload, file, autoDetect })}
        />
      )}
    </div>
  );
}

function BulkUploadDialog({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [files, setFiles] = useState<{ file: File; status: "pending" | "uploading" | "done" | "error"; message?: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [doneCount, setDoneCount] = useState(0);
  const [progress, setProgress] = useState(0);

  const addFiles = (list: FileList | null) => {
    if (!list) return;
    const next = Array.from(list).map((file) => ({ file, status: "pending" as const }));
    setFiles((prev) => [...prev, ...next]);
  };

  const uploadAll = async () => {
    if (files.length === 0 || busy) return;
    setBusy(true);
    setDoneCount(0);
    let success = 0;
    let failed = 0;
    for (let i = 0; i < files.length; i++) {
      const item = files[i];
      if (item.status === "done") { success++; setDoneCount(i + 1); continue; }
      setFiles((prev) => prev.map((f, idx) => idx === i ? { ...f, status: "uploading", message: undefined } : f));
      try {
        const title = item.file.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").trim() || "Untitled contract";
        const created = (await api.post("/contracts", {
          title: title.slice(0, 200),
          contract_type: "auto_detect",
          counterparty: "",
          auto_detect_ai: true,
        })).data;
        const formData = new FormData();
        formData.append("file", item.file);
        formData.append("version_label", "initial");
        formData.append("force_duplicate", "true");
        formData.append("auto_detect_ai", "true");
        await api.post(`/contracts/${created.id}/versions`, formData, {
          onUploadProgress: (evt) => {
            const fraction = evt.total ? evt.loaded / evt.total : 0;
            setProgress(Math.round(((i + fraction) / files.length) * 100));
          },
        });
        success++;
        setFiles((prev) => prev.map((f, idx) => idx === i ? { ...f, status: "done", message: "Uploaded and queued for analysis" } : f));
      } catch (e: any) {
        failed++;
        setFiles((prev) => prev.map((f, idx) => idx === i ? { ...f, status: "error", message: getErrorMessage(e, "Upload failed") } : f));
      }
      setDoneCount(i + 1);
      setProgress(Math.round(((i + 1) / files.length) * 100));
    }
    setBusy(false);
    onDone();
    if (failed === 0) toast.success(`Uploaded ${success} document(s)`);
    else toast.error(`${success} uploaded, ${failed} failed. Check each file for details.`);
  };

  return (
    <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center p-4 z-50"
      role="dialog" aria-modal="true" aria-label="Bulk upload documents">
      <div className="card w-full max-w-xl p-6 max-h-[90vh] overflow-y-auto">
        <div className="flex items-start justify-between mb-2">
          <h2 className="text-lg font-semibold text-slate-900">Bulk document upload</h2>
          <button className="p-1 rounded hover:bg-slate-100" onClick={onClose} aria-label="Close bulk upload">
            <X className="h-4 w-4" />
          </button>
        </div>
        <p className="text-sm text-slate-500 mb-4">
          Each file becomes a new contract. PDFs, DOCX, text and images are accepted. Scanned PDFs use local OCR when available.
        </p>
        <label className="label" htmlFor="bulk-files">Choose documents</label>
        <input id="bulk-files" type="file" multiple accept={ACCEPTED_UPLOAD_TYPES} disabled={busy}
          onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }}
          className="block w-full text-sm text-slate-700 file:mr-3 file:py-2 file:px-3 file:rounded-md file:border-0 file:bg-brand-50 file:text-brand-700 hover:file:bg-brand-100" />
        {files.length > 0 && (
          <div className="mt-4 space-y-2">
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span>{files.length} file(s) selected · {doneCount} processed</span>
              {!busy && <button className="text-slate-500 hover:text-rose-600" onClick={() => { setFiles([]); setProgress(0); setDoneCount(0); }}>Clear list</button>}
            </div>
            {busy && (
              <div className="h-2 w-full bg-slate-100 rounded-full overflow-hidden" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}>
                <div className="h-full bg-brand-600 transition-all" style={{ width: `${progress}%` }} />
              </div>
            )}
            <ul className="max-h-56 overflow-y-auto divide-y divide-slate-100 border border-slate-200 rounded-lg">
              {files.map((f, idx) => (
                <li key={idx} className="flex items-start justify-between gap-3 px-3 py-2 text-xs">
                  <div className="min-w-0">
                    <div className="font-medium text-slate-800 truncate">{f.file.name}</div>
                    {f.message && <div className={`mt-0.5 ${f.status === "error" ? "text-rose-600" : "text-slate-500"}`}>{f.message}</div>}
                  </div>
                  <span className={`badge shrink-0 ${f.status === "done" ? "bg-emerald-50 text-emerald-700 border-emerald-200" : f.status === "error" ? "bg-rose-50 text-rose-700 border-rose-200" : f.status === "uploading" ? "bg-blue-50 text-blue-700 border-blue-200" : "bg-slate-100 text-slate-600 border-slate-200"}`}>
                    {f.status}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="mt-5 flex justify-end gap-2">
          <button className="btn btn-secondary" onClick={onClose} disabled={busy}>{doneCount > 0 ? "Close" : "Cancel"}</button>
          <button className="btn btn-primary" onClick={uploadAll} disabled={busy || files.length === 0 || files.every((f) => f.status === "done")}>
            {busy ? `Uploading (${doneCount}/${files.length})...` : "Upload all"}
          </button>
        </div>
      </div>
    </div>
  );
}

function NewContractDialog({
  templates, currentUser, onClose, onCreate,
}: { templates: any[]; currentUser?: any; onClose: () => void; onCreate: (payload: any, file?: File, autoDetect?: boolean) => void }) {
  // Only an Admin may provision a contract on behalf of another user. The
  // backend re-validates this, so it is a convenience, not the control.
  const isAdmin = currentUser?.role === "admin";

  // Candidate owners: Admins and Contract Users may own a contract.
  const { data: ownerCandidates } = useQuery({
    queryKey: ["owner-candidates"],
    queryFn: async () => (await api.get("/auth/users")).data,
    enabled: isAdmin,
  });
  const owners = (ownerCandidates ?? []).filter(
    (u: any) => u.is_active && (u.role === "contract_user" || u.role === "admin")
  );

  // Customer-organization / contact assignment (new customer-portal assignment path).
  const [customerOrgId, setCustomerOrgId] = useState<string>("");
  const { data: customerOrgs } = useQuery({
    queryKey: ["customer-admin-organizations"],
    queryFn: async () => fetchCustomerAdminOrganizations(),
    enabled: isAdmin,
  });
  const { data: customerProfiles } = useQuery({
    queryKey: ["customer-admin-profiles", customerOrgId],
    queryFn: async () =>
      fetchCustomerAdminProfiles(customerOrgId ? { organization_id: customerOrgId } : undefined),
    enabled: isAdmin && !!customerOrgId,
  });
  // CRM-lite counterparty organizations and their contacts.
  const { data: organizations } = useQuery({
    queryKey: ["organizations"],
    queryFn: async () => (await api.get("/organizations")).data as any[],
  });
  const [form, setForm] = useState<any>({
    title: "", contract_type: "auto_detect", counterparty: "", company_role: "",
    contract_user_name: "", contract_user_email: "", auto_detect_ai: true,
    value_amount: "", value_currency: "USD",
    description: "", template_id: "", owner_id: "",
    organization_id: "", primary_contact_id: "",
    customer_assignment_mode: "direct",
    customer_org_id: "",
    customer_profile_id: "",
  });
  const { data: linkedOrgDetail } = useQuery({
    queryKey: ["organization", form.organization_id],
    queryFn: async () => (await api.get(`/organizations/${form.organization_id}`)).data,
    enabled: !!form.organization_id,
  });
  const linkedContacts: any[] = linkedOrgDetail?.contacts ?? [];

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [duplicateWarning, setDuplicateWarning] = useState<string | null>(null);
  // Result of the trained ML contract-type model for the selected file. The
  // prediction only pre-fills the form; the user can still change the select.
  const [mlPrediction, setMlPrediction] = useState<any>(null);
  const [mlStatus, setMlStatus] = useState<"idle" | "loading" | "done" | "error">("idle");

  // Phase 5: read-only filename clue. It never changes the form values.
  const [filenameClue, setFilenameClue] = useState<FilenameClueResult | null>(null);
  const [clueLoading, setClueLoading] = useState(false);
  const [clueError, setClueError] = useState<string | null>(null);
  const [selectedTextPreview, setSelectedTextPreview] = useState<string | null>(null);

  const selectedClueCompany = useMemo(() => {
    const picked = (organizations ?? []).find((o: any) => o.id === form.organization_id);
    return picked?.name || form.counterparty || "";
  }, [organizations, form.organization_id, form.counterparty]);

  useEffect(() => {
    let cancelled = false;
    setSelectedTextPreview(null);
    if (!selectedFile) return;
    if (/\.(txt|md|markdown|csv|json|xml|html?)$/i.test(selectedFile.name)) {
      selectedFile
        .text()
        .then((text) => {
          if (!cancelled) setSelectedTextPreview(text.slice(0, 1500));
        })
        .catch(() => {});
    }
    return () => {
      cancelled = true;
    };
  }, [selectedFile]);

  useEffect(() => {
    if (!selectedFile) {
      setFilenameClue(null);
      setClueError(null);
      setClueLoading(false);
      return;
    }
    let cancelled = false;
    setClueLoading(true);
    setClueError(null);
    const timer = setTimeout(() => {
      api
        .post("/contracts/filename-clue", {
          filename: selectedFile.name,
          size_bytes: selectedFile.size,
          selected_contract_type: form.contract_type || null,
          selected_company: selectedClueCompany || null,
          text_preview: selectedTextPreview || null,
        })
        .then((res) => {
          if (!cancelled) setFilenameClue(res.data);
        })
        .catch((err) => {
          if (!cancelled) {
            setFilenameClue(null);
            setClueError(getErrorMessage(err, "Could not read filename clues"));
          }
        })
        .finally(() => {
          if (!cancelled) setClueLoading(false);
        });
    }, 300);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [selectedFile, selectedTextPreview, form.contract_type, selectedClueCompany]);

  // Run the trained contract-type model on the selected document. Only the
  // prediction/provenance is fetched here; the authoritative analysis still
  // runs server-side against the saved contract id.
  const classifyWithModel = async (file: File) => {
    setMlStatus("loading");
    setMlPrediction(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await api.post("/ml/classify-contract-file", formData);
      setMlPrediction(res.data);
      setMlStatus("done");
      if (res.data?.predicted_class) {
        setForm((prev: any) => ({ ...prev, contract_type: res.data.predicted_class }));
      }
    } catch (err: any) {
      setMlStatus("error");
      setMlPrediction({
        error:
          err?.response?.data?.detail ||
          "Contract type could not be predicted for this document.",
      });
    }
  };

  const handleFile = async (file: File) => {
    setSelectedFile(file);
    setDuplicateWarning(null);

    const cleanName = file.name.replace(/\.[^/.]+$/, "").replace(/[-_]/g, " ");
    setForm((prev: any) => ({ ...prev, title: prev.title || cleanName }));

    // Instant backend pre-flight duplicate check (works for PDF, DOCX, TXT)
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await api.post("/ai/detect-duplicates-file", formData);
      if (res.data?.has_duplicate && res.data?.matches?.length > 0) {
        const top = res.data.matches[0];
        setDuplicateWarning(`DUPLICATE CONTRACT DETECTED (${top.similarity_percentage} Match): This document matches existing contract '${top.matched_contract_name}' (${top.matched_contract_number}). Creating this contract will be blocked by system rules.`);
      }
    } catch (err) {
      console.warn("Pre-flight duplicate check error:", err);
    }

    // Ask the trained model to predict the contract type from the document
    // itself, only when "Auto Detect Using AI" is enabled.
    if (form.auto_detect_ai) {
      void classifyWithModel(file);
    }
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragActive(false);
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleFile(e.dataTransfer.files[0]);
    }
  };

  const handleSubmit = async () => {
    if (!form.title.trim()) {
      toast.error("Please enter a contract title");
      return;
    }
    setIsUploading(true);
    try {
      const contractUserEmail = String(form.contract_user_email || "").trim();
      if (contractUserEmail && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(contractUserEmail)) {
        toast.error("Enter a valid Contract User Email");
        return;
      }
      if (!contractUserEmail && String(form.contract_user_name || "").trim()) {
        toast.error("Enter the Contract User Email so the contract can be assigned to the registered account.");
        return;
      }
      let payloadOwnerId: string | null = null;
      if (isAdmin) {
        if ((form as any).customer_assignment_mode === "customer") {
          const profile =
            (customerProfiles ?? []).find(
              (p: any) => p.id === (form as any).customer_profile_id
            );
          if (!profile) {
            toast.error("Please select a customer contact.");
            return;
          }
          payloadOwnerId = profile.user_id;
          if (!profile.organization_id) {
            toast.error("The selected contact is not linked to an organization.");
            return;
          }
          if (profile.organization_id !== (form as any).customer_org_id) {
            toast.error("The selected contact does not belong to the selected organization.");
            return;
          }
        } else {
          payloadOwnerId = (form as any).owner_id || null;
        }
      }

      const { auto_detect_ai: _autoDetect, ...contractPayload } = form;
      await onCreate({
        ...contractPayload,
        company_role: form.company_role || null,
        value_amount: form.value_amount === "" ? null : Number(form.value_amount),
        template_id: form.template_id || null,
        organization_id: form.organization_id || null,
        primary_contact_id: form.primary_contact_id || null,
        // Admin-only; the server ignores it for everyone else.
        owner_id: payloadOwnerId,
        contract_user_email: contractUserEmail || null,
      }, selectedFile || undefined, Boolean(form.auto_detect_ai));
    } catch (e) {
      setIsUploading(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-slate-900/50 backdrop-blur-sm flex items-center justify-center p-4 z-50 animate-in fade-in duration-200">
      <div className="card w-full max-w-3xl p-6 bg-white shadow-2xl rounded-2xl border border-slate-200 max-h-[90vh] flex flex-col">
        <div className="flex items-center justify-between mb-4 border-b pb-3 shrink-0">
          <div>
            <h2 className="text-xl font-bold text-slate-900">Upload & Create Contract</h2>
            <p className="text-xs text-slate-500 mt-0.5">Upload any supported contract format or fill in details for AI processing.</p>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-700 text-2xl font-semibold">×</button>
        </div>

        <div className="space-y-4 overflow-y-auto flex-1 pr-1 -mr-1">
          {/* File Upload Dropzone */}
          <div>
            <label className="block text-xs font-semibold text-slate-700 mb-1">Contract Document (PDF, DOCX, DOC, TXT, MD, RTF, HTML, CSV, Images)</label>
            <div
              onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
              onDragLeave={() => setDragActive(false)}
              onDrop={handleDrop}
              className={`border-2 border-dashed rounded-xl p-6 text-center transition-all cursor-pointer ${
                dragActive ? "border-brand-500 bg-brand-50/50" : selectedFile ? "border-emerald-500 bg-emerald-50/30" : "border-slate-300 hover:border-brand-400 bg-slate-50/50"
              }`}
              onClick={() => {
                const el = document.getElementById("file-input");
                if (el) el.click();
              }}
            >
              <input
                id="file-input"
                type="file"
                accept={ACCEPTED_UPLOAD_TYPES}
                className="hidden"
                onChange={(e) => {
                  if (e.target.files && e.target.files[0]) handleFile(e.target.files[0]);
                }}
              />
              {selectedFile ? (
                <div className="flex items-center justify-center gap-3">
                  <Upload className="h-6 w-6 text-emerald-600 animate-bounce" />
                  <div className="text-left">
                    <div className="text-sm font-semibold text-slate-900">{selectedFile.name}</div>
                    <div className="text-xs text-emerald-600 font-medium">
                      {(selectedFile.size / (1024 * 1024)).toFixed(2)} MB · Ready for Azure AI Parsing
                    </div>
                  </div>
                </div>
              ) : (
                <div className="space-y-1">
                  <Upload className="h-8 w-8 text-slate-400 mx-auto" />
                  <div className="text-sm font-medium text-slate-700">Drag & drop your contract file here, or browse</div>
                  <div className="text-xs text-slate-400">
                    PDF, DOCX, DOC, TXT, MD, RTF, HTML, CSV, XML, JSON (Max 50MB)
                  </div>
                </div>
              )}
            </div>

            {duplicateWarning && (
              <div className="mt-3 p-3 bg-red-50 border border-red-200 rounded-xl text-red-700 text-xs flex items-start gap-2 animate-in fade-in">
                <span className="font-bold text-red-800 shrink-0">⚠️ DUPLICATE BLOCKED:</span>
                <div>{duplicateWarning}</div>
              </div>
            )}

            {mlStatus === "loading" && (
              <div className="mt-3 p-3 bg-slate-50 border border-slate-200 rounded-xl text-slate-600 text-xs flex items-center gap-2">
                <Sparkles className="h-4 w-4 animate-pulse text-brand-500" />
                Running the trained model on the extracted text…
              </div>
            )}

            {mlStatus === "error" && mlPrediction?.error && (
              <div className="mt-3 p-3 bg-amber-50 border border-amber-200 rounded-xl text-amber-800 text-xs">
                AI classification unavailable: {mlPrediction.error}
              </div>
            )}

            {mlStatus === "done" && mlPrediction?.predicted_class && (
              <div
                className={`mt-3 p-3 rounded-xl border text-xs space-y-1 ${
                  mlPrediction.needs_manual_review
                    ? "bg-amber-50 border-amber-200 text-amber-900"
                    : "bg-emerald-50 border-emerald-200 text-emerald-900"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="font-semibold flex items-center gap-1.5">
                    <Sparkles className="h-3.5 w-3.5" />
                    Predicted Contract Type: {mlPrediction.predicted_label}
                  </div>
                  <div className="font-mono">
                    {Math.round((mlPrediction.confidence ?? 0) * 100)}%
                  </div>
                </div>
                <div>
                  Confidence: {Math.round((mlPrediction.confidence ?? 0) * 100)}% ·
                  Status:{" "}
                  {mlPrediction.needs_manual_review
                    ? "Needs Manual Review"
                    : "AI Classification Completed"}
                </div>
                <div className="text-[11px] opacity-80">
                  Model {mlPrediction.model_version} · threshold{" "}
                  {Math.round((mlPrediction.threshold ?? 0) * 100)}% · you can correct the type
                  below before saving.
                </div>
                {mlPrediction.category_label &&
                  mlPrediction.category_label !== mlPrediction.predicted_label && (
                    <div className="text-[11px] opacity-80">
                      Category: {mlPrediction.category_label}
                    </div>
                  )}
              </div>
            )}

            <FilenameClueCard clue={filenameClue} loading={clueLoading} error={clueError} />
          </div>

          <label className="flex items-start gap-2.5 p-3 border border-slate-200 rounded-xl bg-slate-50 cursor-pointer">
            <input
              type="checkbox"
              className="h-4 w-4 mt-0.5 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
              checked={Boolean(form.auto_detect_ai)}
              onChange={(e) => {
                const enabled = e.target.checked;
                setForm({ ...form, auto_detect_ai: enabled });
                if (enabled && selectedFile) {
                  void classifyWithModel(selectedFile);
                } else if (!enabled) {
                  setMlPrediction(null);
                  setMlStatus("idle");
                }
              }}
            />
            <span>
              <span className="text-sm font-semibold text-slate-800 flex items-center gap-1.5">
                <Sparkles className="h-4 w-4 text-brand-600" /> Auto Detect Using AI
              </span>
              <span className="block text-xs text-slate-500 mt-0.5">
                Runs the existing trained contract-type model, clause classifier and risk analysis on this document.
                Leave off to store the contract without any AI predictions.
              </span>
            </span>
          </label>

          <div>
            <label className="label">Contract Title *</label>
            <input className="input" placeholder="e.g. Master Services Agreement 2026" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          </div>

          {isAdmin && (
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="label">Contract User Name</label>
                <input
                  className="input"
                  placeholder="e.g. Priya Sharma"
                  value={form.contract_user_name}
                  onChange={(e) => setForm({ ...form, contract_user_name: e.target.value })}
                />
              </div>
              <div>
                <label className="label">Contract User Email</label>
                <input
                  className="input"
                  type="email"
                  placeholder="user@company.com"
                  value={form.contract_user_email}
                  onChange={(e) => setForm({ ...form, contract_user_email: e.target.value })}
                />
              </div>
              <p className="text-xs text-slate-500 col-span-2">
                Optional display name and the registered email of the account that should see this contract. The email must already exist in Supabase Auth and User &amp; Roles.
              </p>
            </div>
          )}

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="label">Relationship & Contract Type</label>
              <select className="input" value={form.contract_type}
                      onChange={(e) => setForm({ ...form, contract_type: e.target.value })}>
                {CONTRACT_TYPES.map((t) => (
                  <option key={t.value} value={t.value}>{t.label}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="label">Counterparty</label>
              <input className="input" placeholder="e.g. Acme Corp" value={form.counterparty}
                     onChange={(e) => setForm({ ...form, counterparty: e.target.value })} />
            </div>
            <div>
              <label className="label">Our role in this contract</label>
              <select className="input" value={form.company_role}
                      onChange={(e) => setForm({ ...form, company_role: e.target.value })}>
                <option value="">Company default</option>
                {["supplier", "service_provider", "customer", "purchaser"].map((r) => (
                  <option key={r} value={r}>{r.replace(/_/g, " ")}</option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="label">Counterparty organization (optional)</label>
              <select
                className="input"
                value={form.organization_id}
                onChange={(e) => {
                  const orgId = e.target.value;
                  const picked = (organizations ?? []).find((o: any) => o.id === orgId);
                  setForm((prev: any) => ({
                    ...prev,
                    organization_id: orgId,
                    primary_contact_id: "",
                    counterparty: orgId && picked ? picked.name : prev.counterparty,
                  }));
                }}
              >
                <option value="">No linked organization</option>
                {(organizations ?? []).map((o: any) => (
                  <option key={o.id} value={o.id}>{o.name} ({o.type})</option>
                ))}
              </select>
            </div>
            <div>
              <label className="label">Primary contact (optional)</label>
              <select
                className="input"
                value={form.primary_contact_id}
                disabled={!form.organization_id}
                onChange={(e) => setForm({ ...form, primary_contact_id: e.target.value })}
              >
                <option value="">{form.organization_id ? "No contact selected" : "Select an organization first"}</option>
                {linkedContacts.map((c: any) => (
                  <option key={c.id} value={c.id}>
                    {c.name}{c.title ? ` — ${c.title}` : ""}{c.email ? ` (${c.email})` : ""}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {isAdmin && (
            <div>
              <div className="flex gap-3">
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="radio"
                    name="customer_assignment_mode"
                    value="direct"
                    checked={form.customer_assignment_mode === "direct"}
                    onChange={(e) => setForm({ ...form, customer_assignment_mode: e.target.value, customer_profile_id: "" })}
                    className="h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                  />
                  Assign owner directly (existing)
                </label>
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="radio"
                    name="customer_assignment_mode"
                    value="customer"
                    checked={form.customer_assignment_mode === "customer"}
                    onChange={(e) => setForm({ ...form, customer_assignment_mode: e.target.value, owner_id: "", customer_profile_id: "" })}
                    className="h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                  />
                  Assign via customer organization
                </label>
              </div>

              {form.customer_assignment_mode === "direct" ? (
                <div>
                  <label className="label">Contract Owner (Contract User)</label>
                  <select className="input" value={form.owner_id}
                          onChange={(e) => setForm({ ...form, owner_id: e.target.value, customer_profile_id: "" })}>
                    <option value="">Me ({currentUser?.full_name || currentUser?.email})</option>
                    {owners.map((u: any) => (
                      <option key={u.id} value={u.id}>{u.full_name} ({u.email})</option>
                    ))}
                  </select>
                  <p className="text-xs text-slate-500 mt-1">
                    Assign a Contract User so the contract appears in their repository.
                    They can then upload versions, submit it for approval, and track progress.
                  </p>
                </div>
              ) : (
                <div className="space-y-3">
                  <div>
                    <label className="label">Customer Organization</label>
                    <select className="input" value={form.customer_org_id}
                            onChange={(e) => setForm({ ...form, customer_org_id: e.target.value, customer_profile_id: "" })}>
                      <option value="">Select organization</option>
                      {(customerOrgs ?? []).map((o: any) => (
                        <option key={o.id} value={o.id}>{o.name}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="label">Customer Contact</label>
                    <select
                      className="input"
                      value={form.customer_profile_id}
                      onChange={(e) => setForm({ ...form, customer_profile_id: e.target.value })}
                      disabled={!form.customer_org_id}
                    >
                      <option value="">Select contact</option>
                      {(customerProfiles ?? []).map((p: any) => (
                        <option key={p.id} value={p.id}>
                          {p.full_name} ({p.email}) — {p.organization_name || "(no org)"}
                        </option>
                      ))}
                    </select>
                    <p className="text-xs text-slate-500 mt-1">
                      The contact must belong to the selected organization. The contract will be owned by the contact’s user account, so it appears in that customer’s portal.
                    </p>
                  </div>
                </div>
              )}
            </div>
          )}

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="label">Contract Value</label>
              <div className="flex gap-2">
                <select className="input w-24" value={form.value_currency} onChange={(e) => setForm({ ...form, value_currency: e.target.value })}>
                  <option value="USD">USD ($)</option>
                  <option value="INR">INR (₹)</option>
                  <option value="EUR">EUR (€)</option>
                  <option value="GBP">GBP (£)</option>
                </select>
                <input className="input flex-1" type="number" placeholder="50000" value={form.value_amount}
                       onChange={(e) => setForm({ ...form, value_amount: e.target.value })} />
              </div>
            </div>
            <div>
              <label className="label">Template (optional)</label>
              <select className="input" value={form.template_id}
                      onChange={(e) => setForm({ ...form, template_id: e.target.value })}>
                <option value="">No template</option>
                {templates.map((t: any) => (
                  <option key={t.id} value={t.id}>
                    {t.name}{t.is_synthetic ? " (synthetic demo)" : ""}
                  </option>
                ))}
              </select>
              {templates.some((t: any) => t.is_synthetic) && (
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
                  <span>Synthetic demo templates:</span>
                  {templates.filter((t: any) => t.is_synthetic).map((t: any) => (
                    <span key={t.id} className="inline-flex items-center gap-1">
                      {t.name} <SyntheticBadge />
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div>
            <label className="label">Description / Scope Notes</label>
            <textarea className="input" rows={2} placeholder="Optional notes about contract scope..." value={form.description}
                      onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </div>
        </div>

        <div className="mt-4 flex justify-end gap-2 border-t pt-4 shrink-0 bg-white">
          <button className="btn btn-secondary" onClick={onClose} disabled={isUploading}>Cancel</button>
          <button
            className={`btn min-w-[140px] ${duplicateWarning ? "bg-red-600 hover:bg-red-700 text-white cursor-not-allowed opacity-80" : "btn-primary"}`}
            onClick={handleSubmit}
            disabled={isUploading || Boolean(duplicateWarning)}
          >
            {isUploading ? (
              <span className="flex items-center gap-2">
                <span className="h-4 w-4 border-2 border-white border-t-transparent rounded-full animate-spin"></span>
                Processing...
              </span>
            ) : duplicateWarning ? "Duplicate Blocked" : "Create & Analyze AI"}
          </button>
        </div>
      </div>
    </div>
  );
}
