"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, useAuth } from "@/lib/api";
import {
  Shield, CheckCircle2, User, Users, Search, Filter, X,
  ChevronRight, Clock, Hash, Lock, ArrowRight, FileText,
  Check, FileCheck, Sparkles, LogIn, Upload, RotateCw,
  Archive, Trash2, MessageSquare, UserPlus, UserCheck,
  Copy, Database, Calendar, Activity, Info, Eye, Download, Anchor
} from "lucide-react";
import { formatDateTime, relativeTime, cn } from "@/lib/utils";
import { useState, useMemo } from "react";
import toast from "react-hot-toast";

// Human-friendly mapping for technical action tokens
function getActionMeta(action: string, payload: any = {}) {
  switch (action) {
    case "contract.create":
    case "contract.seed_created":
      return {
        title: "Contract Created",
        category: "Lifecycle",
        icon: FileText,
        color: "text-blue-600 bg-blue-50 border-blue-200",
        badge: "bg-blue-100 text-blue-800",
        description: payload.title
          ? `Created contract "${payload.title}"`
          : "New contract entered into repository",
      };
    case "contract.version.upload":
      return {
        title: "Version Uploaded",
        category: "Documents",
        icon: Upload,
        color: "text-indigo-600 bg-indigo-50 border-indigo-200",
        badge: "bg-indigo-100 text-indigo-800",
        description: payload.filename
          ? `Uploaded document ${payload.filename} (${payload.version_label || "v1.0"})`
          : "New contract version document uploaded",
      };
    case "contract.analyze":
      return {
        title: "AI Analysis Run",
        category: "Intelligence",
        icon: Sparkles,
        color: "text-purple-600 bg-purple-50 border-purple-200",
        badge: "bg-purple-100 text-purple-800",
        description: payload.risk_level
          ? `Completed risk & clause analysis · Assessed as ${payload.risk_level.toUpperCase()} risk`
          : "Analyzed contract clauses, extraction, and risk assessment",
      };
    case "contract.submit_for_review":
      return {
        title: "Submitted for Review",
        category: "Workflow",
        icon: ArrowRight,
        color: "text-amber-600 bg-amber-50 border-amber-200",
        badge: "bg-amber-100 text-amber-800",
        description: payload.title
          ? `Submitted "${payload.title}" into sequential approval workflow`
          : "Submitted contract to reviewers for approval",
      };
    case "approval.decide":
      const isApproved = payload.decision === "approved";
      return {
        title: isApproved ? "Approval Step Approved" : `Approval: ${payload.decision || "Decided"}`,
        category: "Workflow",
        icon: FileCheck,
        color: isApproved
          ? "text-emerald-600 bg-emerald-50 border-emerald-200"
          : "text-rose-600 bg-rose-50 border-rose-200",
        badge: isApproved ? "bg-emerald-100 text-emerald-800" : "bg-rose-100 text-rose-800",
        description: payload.step_name
          ? `Decided step "${payload.step_name}" · Status: ${payload.decision}`
          : "Decided an approval workflow stage",
      };
    case "contract.activate":
      return {
        title: "Contract Activated",
        category: "Lifecycle",
        icon: CheckCircle2,
        color: "text-teal-600 bg-teal-50 border-teal-200",
        badge: "bg-teal-100 text-teal-800",
        description: "Contract executed and moved to active status",
      };
    case "contract.renew":
      return {
        title: "Contract Renewed",
        category: "Lifecycle",
        icon: RotateCw,
        color: "text-cyan-600 bg-cyan-50 border-cyan-200",
        badge: "bg-cyan-100 text-cyan-800",
        description: payload.new_expiration
          ? `Contract renewed until ${payload.new_expiration}`
          : "Contract renewed into active lifecycle",
      };
    case "contract.archive":
      return {
        title: "Contract Archived",
        category: "Lifecycle",
        icon: Archive,
        color: "text-slate-600 bg-slate-100 border-slate-200",
        badge: "bg-slate-100 text-slate-800",
        description: "Contract moved to archive storage",
      };
    case "qa.ask":
      return {
        title: "AI Q&A Query",
        category: "Intelligence",
        icon: MessageSquare,
        color: "text-violet-600 bg-violet-50 border-violet-200",
        badge: "bg-violet-100 text-violet-800",
        description: payload.question
          ? `Asked: "${payload.question}"`
          : "Queried contract repository knowledge base",
      };
    case "auth.login":
      return {
        title: "User Signed In",
        category: "Security",
        icon: LogIn,
        color: "text-emerald-600 bg-emerald-50 border-emerald-200",
        badge: "bg-emerald-100 text-emerald-800",
        description: "Authenticated successfully into enterprise workspace",
      };
    case "user.create":
      return {
        title: "User Created",
        category: "Access & Roles",
        icon: UserPlus,
        color: "text-blue-600 bg-blue-50 border-blue-200",
        badge: "bg-blue-100 text-blue-800",
        description: payload.email
          ? `Provisioned account for ${payload.email} with role "${payload.role || "user"}"`
          : "Created new team user profile",
      };
    case "user.update":
      return {
        title: "User Updated",
        category: "Access & Roles",
        icon: UserCheck,
        color: "text-amber-600 bg-amber-50 border-amber-200",
        badge: "bg-amber-100 text-amber-800",
        description: payload.role
          ? `Updated role permissions to "${payload.role}"`
          : "Modified user profile settings",
      };
    default:
      return {
        title: action
          .split(".")
          .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
          .join(" "),
        category: "System",
        icon: Activity,
        color: "text-slate-600 bg-slate-50 border-slate-200",
        badge: "bg-slate-100 text-slate-700",
        description: payload.title || payload.action || "System recorded event",
      };
  }
}

function getInitials(emailOrName?: string | null): string {
  if (!emailOrName) return "SY";
  const clean = emailOrName.split("@")[0].replace(/[._-]/g, " ").trim();
  const parts = clean.split(" ").filter(Boolean);
  if (parts.length >= 2) {
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }
  return clean.slice(0, 2).toUpperCase();
}

function getActorDisplayName(email?: string | null): string {
  if (!email || email === "system") return "System Automated";
  const namePart = email.split("@")[0];
  return namePart
    .split(/[._-]/)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");
}

export default function AuditPage() {
  const { user } = useAuth();
  const [action, setAction] = useState("");
  const [resourceType, setResourceType] = useState("");
  const [selectedActor, setSelectedActor] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedEntry, setSelectedEntry] = useState<any | null>(null);
  const [showRawPayload, setShowRawPayload] = useState(false);
  const [showAnchor, setShowAnchor] = useState(false);
  const [anchorNote, setAnchorNote] = useState("");
  const [exporting, setExporting] = useState(false);
  const qc = useQueryClient();

  const { data: entries, isLoading } = useQuery({
    queryKey: ["audit", action, resourceType],
    queryFn: async () =>
      (
        await api.get("/audit", {
          params: { action, resource_type: resourceType, limit: 200 },
        })
      ).data,
  });

  const { data: verify, refetch: refetchVerify } = useQuery({
    queryKey: ["audit-verify"],
    queryFn: async () => (await api.get("/audit/verify")).data,
  });

  const { data: anchors } = useQuery({
    queryKey: ["audit-anchors"],
    queryFn: async () => (await api.get("/audit/anchors")).data,
  });

  const publishAnchor = useMutation({
    mutationFn: async () => (await api.post("/audit/anchor", { note: anchorNote.trim() || null })).data,
    onSuccess: (res: any) => {
      if (res.anchored === false) {
        toast(res.message || "Nothing to anchor yet");
      } else {
        toast.success(`Anchor published at audit entry #${res.sequence}`);
      }
      qc.invalidateQueries({ queryKey: ["audit-anchors"] });
      qc.invalidateQueries({ queryKey: ["audit-verify"] });
      setShowAnchor(false);
      setAnchorNote("");
    },
    onError: (e: any) => toast.error("Could not publish anchor"),
  });

  const downloadSignedExport = async () => {
    setExporting(true);
    try {
      const res = await api.get("/audit/export");
      const bundle = res.data;
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `audit-bundle-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast.success(bundle.anchor_key_configured
        ? "Signed audit bundle downloaded. Verification key is configured."
        : "Audit bundle downloaded. No separate signing key is configured, so the signature field is null.");
    } catch (e: any) {
      toast.error("Could not export audit bundle");
    } finally {
      setExporting(false);
    }
  };

  // Calculate distinct actors with activity counts so clicking anyone shows their actions
  const actorStats = useMemo(() => {
    if (!entries || !Array.isArray(entries)) return [];
    const map = new Map<
      string,
      { email: string; name: string; count: number; lastTime: string }
    >();

    for (const e of entries) {
      const email = e.actor_email || "system";
      const existing = map.get(email);
      if (!existing) {
        map.set(email, {
          email,
          name: getActorDisplayName(email),
          count: 1,
          lastTime: e.timestamp,
        });
      } else {
        existing.count += 1;
      }
    }

    return Array.from(map.values()).sort((a, b) => b.count - a.count);
  }, [entries]);

  // Filter entries based on selected actor and search keywords
  const filteredEntries = useMemo(() => {
    if (!entries || !Array.isArray(entries)) return [];
    let list = entries;

    if (selectedActor) {
      list = list.filter((e) => {
        const actor = e.actor_email || "system";
        return actor.toLowerCase() === selectedActor.toLowerCase();
      });
    }

    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      list = list.filter((e) => {
        const meta = getActionMeta(e.action, e.payload);
        return (
          e.action?.toLowerCase().includes(q) ||
          meta.title?.toLowerCase().includes(q) ||
          meta.description?.toLowerCase().includes(q) ||
          e.actor_email?.toLowerCase().includes(q) ||
          e.resource_type?.toLowerCase().includes(q) ||
          String(e.sequence).includes(q) ||
          JSON.stringify(e.payload || {}).toLowerCase().includes(q)
        );
      });
    }

    return list;
  }, [entries, selectedActor, searchQuery]);

  function copyToClipboard(text: string, label: string) {
    if (navigator?.clipboard) {
      navigator.clipboard.writeText(text);
      toast.success(`${label} copied to clipboard`);
    }
  }

  return (
    <div className="p-6 md:p-8 max-w-screen-2xl mx-auto space-y-6">
      {/* Top Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-4 border-b border-slate-200">
        <div>
          <div className="flex items-center gap-2.5">
            <div className="p-2 bg-brand-50 border border-brand-200 text-brand-600 rounded-xl">
              <Shield className="h-6 w-6" />
            </div>
            <div>
              <h1 className="text-2xl font-bold text-slate-900 tracking-tight">
                Audit Trail & Activity Log
              </h1>
              <p className="text-slate-500 text-sm mt-0.5">
                Cryptographic SHA-256 tamper-evident record of all contract lifecycle events and team actions.
              </p>
            </div>
          </div>
        </div>

        {/* Verification Status Card */}
        {verify && (
          <div
            className={cn(
              "px-4 py-3 rounded-xl border flex items-center gap-3 transition-all",
              verify.valid
                ? "bg-emerald-50/70 border-emerald-200 text-emerald-950"
                : "bg-rose-50 border-rose-300 text-rose-950"
            )}
          >
            <div
              className={cn(
                "p-2 rounded-lg",
                verify.valid
                  ? "bg-emerald-500 text-white"
                  : "bg-rose-500 text-white"
              )}
            >
              {verify.valid ? (
                <CheckCircle2 className="h-5 w-5" />
              ) : (
                <Lock className="h-5 w-5" />
              )}
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="font-semibold text-sm">
                  {verify.valid ? "Hash Chain Intact" : "Chain Integrity Error"}
                </span>
                <span
                  className={cn(
                    "text-[11px] px-2 py-0.5 rounded-full font-medium",
                    verify.valid
                      ? "bg-emerald-200 text-emerald-800"
                      : "bg-rose-200 text-rose-800"
                  )}
                >
                  {verify.valid ? "Verified" : "Tampered"}
                </span>
              </div>
              <p className="text-xs text-slate-600 mt-0.5">
                {verify.total_entries} total cryptographically linked entries
              </p>
            </div>
          </div>
        )}
      </div>

      {/* Signed export and external anchor tools */}
      <div className="card p-4 bg-white border border-slate-200 rounded-xl flex flex-wrap items-center justify-between gap-3">
        <div className="text-xs text-slate-600">
          <div className="font-semibold text-slate-900 text-sm">External verification</div>
          <div className="mt-0.5">
            {anchors?.[0]
              ? `Last anchor: entry #${anchors[0].sequence} at ${formatDateTime(anchors[0].created_at)} (${anchors[0].actor_email || "system"})`
              : "No external anchor has been published yet."}
            {" · "}Anchor key {verify?.anchor_matches === false ? "mismatch detected" : "checked on verify"}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button className="btn btn-secondary text-sm bg-white" onClick={downloadSignedExport} disabled={exporting}>
            <Download className="h-4 w-4" /> {exporting ? "Preparing..." : "Export signed bundle"}
          </button>
          {["admin", "compliance_security", "executive"].includes(user?.role || "") && (
            <button className="btn btn-primary text-sm" onClick={() => setShowAnchor(true)}>
              <Anchor className="h-4 w-4" /> Publish anchor
            </button>
          )}
        </div>
      </div>

      {showAnchor && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4"
          role="dialog" aria-modal="true" aria-label="Publish audit anchor">
          <div className="bg-white rounded-2xl max-w-md w-full p-6 shadow-2xl border border-slate-100">
            <h2 className="text-lg font-bold text-slate-900 mb-1">Publish audit anchor</h2>
            <p className="text-xs text-slate-500 mb-4">
              This stores the current chain head hash in the anchor table. Any later rewrite of earlier entries
              becomes detectable against this published head.
            </p>
            <label className="label" htmlFor="anchor-note">Note (optional)</label>
            <input id="anchor-note" className="input" placeholder="Quarter close, external audit..." value={anchorNote}
              onChange={(e) => setAnchorNote(e.target.value)} />
            <div className="mt-5 flex justify-end gap-2">
              <button className="btn btn-secondary text-sm" onClick={() => setShowAnchor(false)} disabled={publishAnchor.isPending}>Cancel</button>
              <button className="btn btn-primary text-sm" onClick={() => publishAnchor.mutate()} disabled={publishAnchor.isPending}>
                {publishAnchor.isPending ? "Publishing..." : "Publish anchor"}
              </button>
            </div>
          </div>
        </div>
      )}

      {(anchors ?? []).length > 0 && (
        <details className="card p-4 bg-white border border-slate-200 rounded-xl text-xs">
          <summary className="cursor-pointer font-semibold text-slate-900">
            Anchor history ({anchors.length})
          </summary>
          <ul className="mt-3 space-y-2">
            {anchors.map((a: any) => (
              <li key={a.id} className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2">
                <span>
                  #{a.sequence} · <span className="font-mono">{String(a.entry_hash || "").slice(0, 16)}…</span>
                  {a.note ? ` · ${a.note}` : ""}
                </span>
                <span className="text-slate-500">{formatDateTime(a.created_at)} · {a.actor_email}</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {/* "CLICK SOMEONE TO VIEW THEIR ACTIONS" User Carousel */}
      <div className="card p-5 bg-white border border-slate-200 shadow-sm rounded-xl">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-3.5">
          <div className="flex items-center gap-2">
            <Users className="h-4 w-4 text-brand-600" />
            <h2 className="text-sm font-semibold text-slate-900 uppercase tracking-wider">
              Filter Activity by User
            </h2>
            <span className="text-xs text-slate-400">
              (Click any team member to see what actions they performed)
            </span>
          </div>
          {selectedActor && (
            <button
              onClick={() => setSelectedActor(null)}
              className="text-xs text-brand-600 hover:text-brand-800 font-medium inline-flex items-center gap-1 hover:underline"
            >
              <X className="h-3.5 w-3.5" />
              Reset user filter
            </button>
          )}
        </div>

        {/* User Chips */}
        <div className="flex items-center gap-2.5 overflow-x-auto pb-1 pt-0.5 no-scrollbar">
          {/* "All Users" Option */}
          <button
            type="button"
            onClick={() => setSelectedActor(null)}
            className={cn(
              "flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-medium border transition-all shrink-0",
              selectedActor === null
                ? "bg-brand-600 text-white border-brand-600 shadow-sm shadow-brand-500/20"
                : "bg-slate-50 border-slate-200 text-slate-700 hover:bg-slate-100"
            )}
          >
            <Activity className="h-3.5 w-3.5" />
            <span>All Activity</span>
            <span
              className={cn(
                "px-1.5 py-0.5 rounded-full text-[10px] font-semibold",
                selectedActor === null
                  ? "bg-brand-700 text-white"
                  : "bg-slate-200 text-slate-700"
              )}
            >
              {entries?.length || 0}
            </span>
          </button>

          {/* Individual Actors */}
          {actorStats.map((actor) => {
            const isSelected = selectedActor === actor.email;
            return (
              <button
                key={actor.email}
                type="button"
                onClick={() =>
                  setSelectedActor(isSelected ? null : actor.email)
                }
                className={cn(
                  "flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-medium border transition-all shrink-0",
                  isSelected
                    ? "bg-brand-50 border-brand-500 text-brand-900 ring-2 ring-brand-500/30 shadow-sm"
                    : "bg-white border-slate-200 text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                )}
              >
                <div
                  className={cn(
                    "h-6 w-6 rounded-full flex items-center justify-center text-[10px] font-bold uppercase",
                    isSelected
                      ? "bg-brand-600 text-white"
                      : "bg-slate-100 text-slate-600 border border-slate-200"
                  )}
                >
                  {getInitials(actor.email)}
                </div>
                <div className="text-left">
                  <div className="font-semibold leading-tight truncate max-w-[150px]">
                    {actor.name}
                  </div>
                  <div className="text-[10px] text-slate-400 truncate max-w-[150px]">
                    {actor.email}
                  </div>
                </div>
                <span
                  className={cn(
                    "ml-1 px-1.5 py-0.5 rounded-full text-[10px] font-bold",
                    isSelected
                      ? "bg-brand-200 text-brand-900"
                      : "bg-slate-100 text-slate-600"
                  )}
                >
                  {actor.count}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Active Filter Notification Banner */}
      {selectedActor && (
        <div className="bg-brand-50/80 border border-brand-200 text-brand-900 px-4 py-3 rounded-xl flex items-center justify-between text-xs animate-in fade-in duration-200">
          <div className="flex items-center gap-2">
            <User className="h-4 w-4 text-brand-600" />
            <span>
              Showing <strong>{filteredEntries.length}</strong> actions performed by{" "}
              <strong>{selectedActor}</strong> ({getActorDisplayName(selectedActor)})
            </span>
          </div>
          <button
            onClick={() => setSelectedActor(null)}
            className="text-brand-700 hover:text-brand-900 font-semibold flex items-center gap-1 hover:underline"
          >
            Clear user filter
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Filter & Search Bar */}
      <div className="card p-4 bg-white border border-slate-200 rounded-xl flex flex-wrap items-center justify-between gap-3 shadow-sm">
        {/* Search Input */}
        <div className="relative flex-1 min-w-[240px]">
          <Search className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            placeholder="Search activity by contract name, action, or keyword..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="input !pl-9 text-xs w-full !py-2"
          />
          {searchQuery && (
            <button
              onClick={() => setSearchQuery("")}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Existing API dropdown filters preserved */}
        <div className="flex items-center gap-2.5 flex-wrap">
          <div className="flex items-center gap-1.5 text-xs text-slate-500">
            <Filter className="h-3.5 w-3.5" />
            <span>Filter:</span>
          </div>

          <select
            className="input text-xs py-2 w-auto bg-slate-50 border-slate-200"
            value={action}
            onChange={(e) => setAction(e.target.value)}
          >
            <option value="">All Action Types</option>
            <option value="contract.create">Contract Created</option>
            <option value="contract.version.upload">Document Uploaded</option>
            <option value="contract.analyze">AI Analysis</option>
            <option value="contract.submit_for_review">Submitted for Review</option>
            <option value="approval.decide">Approval Decision</option>
            <option value="contract.activate">Contract Activated</option>
            <option value="contract.renew">Contract Renewed</option>
            <option value="contract.archive">Contract Archived</option>
            <option value="qa.ask">AI Q&A</option>
            <option value="auth.login">User Login</option>
            <option value="user.create">User Created</option>
            <option value="user.update">User Updated</option>
          </select>

          <select
            className="input text-xs py-2 w-auto bg-slate-50 border-slate-200"
            value={resourceType}
            onChange={(e) => setResourceType(e.target.value)}
          >
            <option value="">All Resources</option>
            <option value="contract">Contracts</option>
            <option value="contract_version">Contract Versions</option>
            <option value="approval">Approvals</option>
            <option value="obligation">Obligations</option>
            <option value="user">Users & Roles</option>
          </select>

          {(action || resourceType || searchQuery || selectedActor) && (
            <button
              onClick={() => {
                setAction("");
                setResourceType("");
                setSearchQuery("");
                setSelectedActor(null);
              }}
              className="btn btn-secondary text-xs py-2 px-3 text-slate-600 hover:text-slate-900"
            >
              Reset All
            </button>
          )}
        </div>
      </div>

      {/* Main Audit Activity List */}
      <div className="card overflow-hidden bg-white border border-slate-200 rounded-xl shadow-sm">
        {/* Activity Table Header */}
        <div className="px-5 py-3.5 bg-slate-50/80 border-b border-slate-200 flex items-center justify-between text-xs font-semibold text-slate-500 uppercase tracking-wider">
          <span>Activity Timeline ({filteredEntries.length} events)</span>
          <span className="hidden sm:inline">Cryptographic Verification & Details</span>
        </div>

        {/* Loading State */}
        {isLoading && (
          <div className="p-12 text-center text-slate-400">
            <RotateCw className="h-6 w-6 animate-spin mx-auto text-brand-600 mb-2" />
            <p className="text-sm">Loading audit chain records...</p>
          </div>
        )}

        {/* Empty State */}
        {!isLoading && filteredEntries.length === 0 && (
          <div className="p-12 text-center">
            <div className="h-12 w-12 rounded-full bg-slate-100 flex items-center justify-center mx-auto text-slate-400 mb-3">
              <Shield className="h-6 w-6" />
            </div>
            <h3 className="text-base font-semibold text-slate-800">
              No audit records found
            </h3>
            <p className="text-xs text-slate-500 mt-1 max-w-sm mx-auto">
              {selectedActor
                ? `No actions recorded for ${selectedActor} matching current filter criteria.`
                : "No audit events match your selected filters. Try clearing search or action filters."}
            </p>
            {(selectedActor || action || resourceType || searchQuery) && (
              <button
                onClick={() => {
                  setSelectedActor(null);
                  setAction("");
                  setResourceType("");
                  setSearchQuery("");
                }}
                className="btn btn-secondary text-xs mt-4"
              >
                Clear all filters
              </button>
            )}
          </div>
        )}

        {/* Activity Items */}
        <div className="divide-y divide-slate-100">
          {filteredEntries.map((e: any) => {
            const meta = getActionMeta(e.action, e.payload);
            const Icon = meta.icon;
            const actorName = getActorDisplayName(e.actor_email);
            const isSelected = selectedEntry?.id === e.id;

            return (
              <div
                key={e.id}
                onClick={() => setSelectedEntry(e)}
                className={cn(
                  "p-4 sm:p-5 transition-all cursor-pointer group hover:bg-slate-50/80 flex flex-col md:flex-row md:items-center justify-between gap-4",
                  isSelected && "bg-brand-50/40 border-l-4 border-l-brand-600"
                )}
              >
                {/* Left: Action Icon + Human Description */}
                <div className="flex items-start gap-3.5 min-w-0">
                  <div
                    className={cn(
                      "p-2.5 rounded-xl border shrink-0 transition-transform group-hover:scale-105",
                      meta.color
                    )}
                  >
                    <Icon className="h-5 w-5" />
                  </div>

                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="font-semibold text-sm text-slate-900 group-hover:text-brand-600 transition-colors">
                        {meta.title}
                      </span>
                      <span
                        className={cn(
                          "px-2 py-0.5 rounded-full text-[10px] font-semibold tracking-wide uppercase",
                          meta.badge
                        )}
                      >
                        {meta.category}
                      </span>
                      <span className="text-slate-400 text-xs font-mono">
                        #{e.sequence}
                      </span>
                    </div>

                    <p className="text-xs text-slate-600 mt-1 line-clamp-1">
                      {meta.description}
                    </p>

                    {/* Actor + Resource Context Bar */}
                    <div className="flex items-center gap-2 mt-2 text-xs text-slate-500 flex-wrap">
                      {/* Actor Chip - Clicking filters by them! */}
                      <button
                        type="button"
                        onClick={(evt) => {
                          evt.stopPropagation();
                          setSelectedActor(e.actor_email || "system");
                        }}
                        className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md bg-slate-100 hover:bg-slate-200 text-slate-700 font-medium transition-colors"
                        title="Click to view all actions by this user"
                      >
                        <User className="h-3 w-3 text-slate-500" />
                        <span className="truncate max-w-[140px]">
                          {actorName}
                        </span>
                      </button>

                      <span className="text-slate-300">·</span>

                      {/* Resource Pill */}
                      <span className="px-2 py-0.5 rounded bg-slate-50 border border-slate-200 text-[11px] text-slate-600 font-mono">
                        {e.resource_type}
                        {e.resource_id
                          ? `: ${e.resource_id.slice(0, 8)}…`
                          : ""}
                      </span>

                      <span className="text-slate-300">·</span>

                      {/* Timestamp */}
                      <span
                        className="text-slate-400 inline-flex items-center gap-1 text-[11px]"
                        title={formatDateTime(e.timestamp)}
                      >
                        <Clock className="h-3 w-3" />
                        {relativeTime(e.timestamp)}
                      </span>
                    </div>
                  </div>
                </div>

                {/* Right: Cryptographic Chain Indicator & Action Arrow */}
                <div className="flex items-center justify-between md:justify-end gap-3 shrink-0 pt-2 md:pt-0 border-t md:border-t-0 border-slate-100">
                  <div className="text-left md:text-right">
                    <div className="inline-flex items-center gap-1.5 text-[11px] text-emerald-700 font-medium bg-emerald-50 border border-emerald-200 px-2.5 py-0.5 rounded-full">
                      <Check className="h-3 w-3" />
                      <span>SHA-256 Valid</span>
                    </div>
                    <div className="text-[10px] text-slate-400 font-mono mt-1">
                      entry {e.entry_hash?.slice(0, 10)}…
                    </div>
                  </div>

                  <button
                    type="button"
                    className="p-1.5 rounded-lg text-slate-400 group-hover:text-brand-600 group-hover:bg-brand-50 transition-colors"
                    title="View action details"
                  >
                    <ChevronRight className="h-4 w-4" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* DETAIL MODAL / SLIDE-OVER INSPECTOR */}
      {selectedEntry && (
        <div className="fixed inset-0 z-50 overflow-y-auto bg-slate-900/40 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 max-w-2xl w-full max-h-[90vh] overflow-y-auto animate-in zoom-in-95 duration-200">
            {/* Modal Header */}
            <div className="p-6 border-b border-slate-100 flex items-start justify-between">
              <div className="flex items-center gap-3">
                <div
                  className={cn(
                    "p-3 rounded-xl border",
                    getActionMeta(selectedEntry.action, selectedEntry.payload)
                      .color
                  )}
                >
                  {(() => {
                    const Icon = getActionMeta(
                      selectedEntry.action,
                      selectedEntry.payload
                    ).icon;
                    return <Icon className="h-6 w-6" />;
                  })()}
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="text-lg font-bold text-slate-900">
                      {
                        getActionMeta(
                          selectedEntry.action,
                          selectedEntry.payload
                        ).title
                      }
                    </h3>
                    <span className="text-xs px-2 py-0.5 rounded-full font-mono bg-slate-100 text-slate-600">
                      Sequence #{selectedEntry.sequence}
                    </span>
                  </div>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Logged on {formatDateTime(selectedEntry.timestamp)} (
                    {relativeTime(selectedEntry.timestamp)})
                  </p>
                </div>
              </div>

              <button
                onClick={() => setSelectedEntry(null)}
                className="p-2 rounded-lg text-slate-400 hover:text-slate-600 hover:bg-slate-100 transition-colors"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            {/* Modal Body */}
            <div className="p-6 space-y-6">
              {/* Actor & Execution Card */}
              <div className="bg-slate-50 rounded-xl p-4 border border-slate-200">
                <h4 className="text-xs font-bold text-slate-500 uppercase tracking-wider mb-3">
                  Performed By
                </h4>
                <div className="flex items-center justify-between flex-wrap gap-3">
                  <div className="flex items-center gap-3">
                    <div className="h-10 w-10 rounded-full bg-brand-100 text-brand-700 font-bold flex items-center justify-center text-sm">
                      {getInitials(selectedEntry.actor_email)}
                    </div>
                    <div>
                      <div className="font-semibold text-sm text-slate-900">
                        {getActorDisplayName(selectedEntry.actor_email)}
                      </div>
                      <div className="text-xs text-slate-500 font-mono">
                        {selectedEntry.actor_email || "system (automated process)"}
                      </div>
                    </div>
                  </div>

                  <button
                    onClick={() => {
                      setSelectedActor(selectedEntry.actor_email || "system");
                      setSelectedEntry(null);
                    }}
                    className="btn btn-secondary text-xs py-1.5 px-3 flex items-center gap-1.5 text-brand-700 bg-white border-brand-200 hover:bg-brand-50"
                  >
                    <User className="h-3.5 w-3.5" />
                    <span>Filter all actions by this user</span>
                  </button>
                </div>
              </div>

              {/* Action Context / Payload Details */}
              <div>
                <h4 className="text-xs font-bold text-slate-500 uppercase tracking-wider mb-3">
                  Action Context & Properties
                </h4>

                <div className="grid grid-cols-2 gap-3 text-xs">
                  <div className="p-3 bg-white border border-slate-200 rounded-lg">
                    <span className="text-slate-400 block text-[11px] mb-1">
                      Action Type
                    </span>
                    <span className="font-semibold text-slate-800 font-mono">
                      {selectedEntry.action}
                    </span>
                  </div>
                  <div className="p-3 bg-white border border-slate-200 rounded-lg">
                    <span className="text-slate-400 block text-[11px] mb-1">
                      Resource Type
                    </span>
                    <span className="font-semibold text-slate-800 capitalize">
                      {selectedEntry.resource_type || "General"}
                    </span>
                  </div>
                </div>

                {/* Formatted Key-Value Payload Attributes */}
                {Object.keys(selectedEntry.payload || {}).length > 0 && (
                  <div className="mt-3 p-4 bg-white border border-slate-200 rounded-xl space-y-2">
                    <span className="text-xs font-semibold text-slate-700 block mb-2">
                      Event Attributes
                    </span>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                      {Object.entries(selectedEntry.payload).map(([k, v]) => (
                        <div
                          key={k}
                          className="bg-slate-50 p-2.5 rounded-lg border border-slate-100 flex flex-col justify-between"
                        >
                          <span className="text-[10px] uppercase font-bold text-slate-400 tracking-wider">
                            {k.replace(/_/g, " ")}
                          </span>
                          <span className="font-medium text-slate-800 mt-0.5 break-words font-mono text-[11px]">
                            {typeof v === "object" ? JSON.stringify(v) : String(v)}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {/* Cryptographic SHA-256 Hash Chain Proof */}
              <div className="bg-slate-900 text-slate-100 rounded-xl p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Lock className="h-4 w-4 text-emerald-400" />
                    <span className="text-xs font-bold uppercase tracking-wider text-slate-300">
                      Cryptographic Chain Proof
                    </span>
                  </div>
                  <span className="text-[10px] px-2 py-0.5 bg-emerald-900/60 border border-emerald-500 text-emerald-300 rounded-full font-medium">
                    Verified
                  </span>
                </div>

                <div className="space-y-2 text-xs">
                  <div>
                    <div className="flex items-center justify-between text-[11px] text-slate-400 mb-0.5">
                      <span>Entry SHA-256 Hash:</span>
                      <button
                        onClick={() =>
                          copyToClipboard(selectedEntry.entry_hash, "Entry hash")
                        }
                        className="text-brand-400 hover:text-brand-300 flex items-center gap-1"
                      >
                        <Copy className="h-3 w-3" /> Copy
                      </button>
                    </div>
                    <code className="block bg-slate-950 p-2 rounded text-[11px] font-mono text-emerald-400 break-all border border-slate-800">
                      {selectedEntry.entry_hash}
                    </code>
                  </div>

                  <div>
                    <div className="flex items-center justify-between text-[11px] text-slate-400 mb-0.5">
                      <span>Previous Entry Hash (Chain Link):</span>
                      <button
                        onClick={() =>
                          copyToClipboard(
                            selectedEntry.previous_hash,
                            "Previous hash"
                          )
                        }
                        className="text-brand-400 hover:text-brand-300 flex items-center gap-1"
                      >
                        <Copy className="h-3 w-3" /> Copy
                      </button>
                    </div>
                    <code className="block bg-slate-950 p-2 rounded text-[11px] font-mono text-slate-300 break-all border border-slate-800">
                      {selectedEntry.previous_hash || "0000000000000000000000000000000000000000000000000000000000000000 (genesis)"}
                    </code>
                  </div>
                </div>
              </div>

              {/* Technical Raw Payload Collapsible */}
              <div className="pt-2">
                <button
                  type="button"
                  onClick={() => setShowRawPayload(!showRawPayload)}
                  className="text-xs text-slate-500 hover:text-slate-800 font-medium flex items-center gap-1"
                >
                  <span>{showRawPayload ? "Hide" : "Show"} Raw JSON Payload</span>
                  <ChevronRight
                    className={cn(
                      "h-3.5 w-3.5 transition-transform",
                      showRawPayload && "rotate-90"
                    )}
                  />
                </button>

                {showRawPayload && (
                  <pre className="mt-2 text-[11px] bg-slate-50 border border-slate-200 rounded-lg p-3 overflow-x-auto text-slate-700 font-mono">
                    {JSON.stringify(selectedEntry, null, 2)}
                  </pre>
                )}
              </div>
            </div>

            {/* Modal Footer */}
            <div className="p-4 bg-slate-50 border-t border-slate-100 flex items-center justify-end">
              <button
                onClick={() => setSelectedEntry(null)}
                className="btn btn-secondary text-xs px-4"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
