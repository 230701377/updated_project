"use client";

import { useMemo, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import Link from "next/link";
import toast from "react-hot-toast";
import {
  CheckCircle2, AlertTriangle, Clock, Pencil, Repeat, Wallet, X, RotateCw,
} from "lucide-react";
import { formatDate, severityColor } from "@/lib/utils";
import { useRealtimeContracts } from "@/lib/realtime";
import { hasCapability } from "@/lib/roles";

const RECURRENCE_OPTIONS = [
  { value: "", label: "One-time" },
  { value: "weekly", label: "Weekly" },
  { value: "monthly", label: "Monthly" },
  { value: "quarterly", label: "Quarterly" },
  { value: "yearly", label: "Yearly" },
];

type FilterKey = "all" | "open" | "overdue" | "completed" | "payments";

export default function ObligationsPage() {
  const qc = useQueryClient();
  const { user } = useAuth();
  const [filter, setFilter] = useState<FilterKey>("all");
  const [editing, setEditing] = useState<any | null>(null);
  const [form, setForm] = useState<any>({});
  const canManage = user?.role === "admin" || user?.role === "legal" || user?.role === "manager";

  useRealtimeContracts([], {
    onEvent: () => qc.invalidateQueries({ queryKey: ["obligations-all"] }),
  });

  const { data: obligations, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ["obligations-all"],
    queryFn: async () => (await api.get("/obligations")).data,
  });

  const { data: assignees } = useQuery({
    queryKey: ["obligation-assignees"],
    queryFn: async () => (await api.get("/obligations/assignees")).data,
    enabled: canManage,
  });

  const complete = useMutation({
    mutationFn: async (id: string) => (await api.post(`/obligations/${id}/complete`, {})).data,
    onSuccess: (data: any) => {
      toast.success(data.status === "open"
        ? `Completed. Next occurrence due ${formatDate(data.due_date)}.`
        : "Obligation completed");
      qc.invalidateQueries({ queryKey: ["obligations-all"] });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not complete obligation")),
  });

  const update = useMutation({
    mutationFn: async ({ id, payload }: { id: string; payload: any }) =>
      (await api.patch(`/obligations/${id}`, payload)).data,
    onSuccess: () => {
      toast.success("Obligation updated");
      qc.invalidateQueries({ queryKey: ["obligations-all"] });
      setEditing(null);
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not update obligation")),
  });

  const now = Date.now();
  const rows = useMemo(() => obligations ?? [], [obligations]);
  const counts = useMemo(() => ({
    all: rows.length,
    open: rows.filter((o: any) => o.status !== "completed").length,
    overdue: rows.filter((o: any) => o.status !== "completed" && o.due_date && new Date(o.due_date).getTime() < now).length,
    completed: rows.filter((o: any) => o.status === "completed").length,
    payments: rows.filter((o: any) => o.is_payment_milestone).length,
  }), [rows, now]);

  const filtered = rows.filter((o: any) => {
    if (filter === "open") return o.status !== "completed";
    if (filter === "completed") return o.status === "completed";
    if (filter === "payments") return o.is_payment_milestone;
    if (filter === "overdue") {
      return o.status !== "completed" && o.due_date && new Date(o.due_date).getTime() < now;
    }
    return true;
  });

  const openEdit = (o: any) => {
    setEditing(o);
    setForm({
      owner_id: o.owner_id || "",
      due_date: o.due_date ? new Date(o.due_date).toISOString().slice(0, 10) : "",
      priority: o.priority || "medium",
      status: o.status || "open",
      recurrence_interval: o.recurrence_interval || "",
      payment_amount: o.payment_amount != null ? String(o.payment_amount) : "",
      payment_currency: o.payment_currency || "USD",
      is_payment_milestone: !!o.is_payment_milestone,
    });
  };

  const saveEdit = () => {
    if (!editing) return;
    const payload: any = {
      owner_id: form.owner_id || null,
      priority: form.priority,
      status: form.status,
      recurrence_interval: form.recurrence_interval || null,
      due_date: form.due_date ? new Date(`${form.due_date}T00:00:00`).toISOString() : null,
      is_payment_milestone: !!form.is_payment_milestone,
      payment_amount: form.payment_amount === "" ? null : Number(form.payment_amount),
      payment_currency: form.payment_currency || null,
    };
    update.mutate({ id: editing.id, payload });
  };

  return (
    <div className="p-4 md:p-8 max-w-screen-2xl mx-auto space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Obligations</h1>
          <p className="text-slate-500 text-sm mt-1">
            Deadlines, recurring duties and payment milestones from your contracts.
          </p>
        </div>
        <button className="btn btn-outline text-sm" onClick={() => refetch()} disabled={isFetching}>
          <RotateCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} /> Refresh
        </button>
      </div>

      <div className="card p-3 bg-slate-50 border border-slate-200 overflow-x-auto">
        <div className="flex items-center gap-2 min-w-max text-xs">
          {([
            ["all", "All"], ["open", "Open"], ["overdue", "Overdue"],
            ["payments", "Payment milestones"], ["completed", "Completed"],
          ] as [FilterKey, string][]).map(([key, label]) => (
            <button
              key={key}
              onClick={() => setFilter(key)}
              aria-pressed={filter === key}
              className={`px-3 py-1.5 rounded-md font-medium border transition-colors ${
                filter === key
                  ? "bg-slate-900 text-white border-slate-900"
                  : "bg-white text-slate-700 border-slate-200 hover:bg-slate-100"
              }`}
            >
              {label} ({counts[key]})
            </button>
          ))}
        </div>
      </div>

      {isLoading && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3" aria-busy="true">
          {[1, 2, 3, 4].map((i) => <div key={i} className="h-36 rounded-xl bg-slate-100 animate-pulse" />)}
        </div>
      )}

      {error && !isLoading && (
        <div className="card p-8 text-center border-rose-200 bg-rose-50/40" role="alert">
          <AlertTriangle className="h-8 w-8 text-rose-500 mx-auto mb-2" />
          <p className="text-sm text-slate-700">{getErrorMessage(error, "Could not load obligations")}</p>
          <button className="btn btn-primary mt-3" onClick={() => refetch()}>Try again</button>
        </div>
      )}

      {!isLoading && !error && filtered.length === 0 && (
        <div className="card p-10 text-center text-slate-500 text-sm">
          {rows.length === 0
            ? "No obligations found. Run AI analysis on a contract to extract them."
            : "No obligations match this filter."}
        </div>
      )}

      {!isLoading && !error && filtered.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {filtered.map((o: any) => {
            const isOverdue = o.status !== "completed" && o.due_date && new Date(o.due_date).getTime() < now;
            return (
              <div key={o.id} className={`card p-4 ${isOverdue ? "border-rose-200" : ""}`}>
                <div className="flex items-start justify-between gap-2 mb-2">
                  <Link href={`/contracts/${o.contract_id}`} className="font-medium text-slate-900 hover:text-brand-600">
                    {o.title.slice(0, 110)}
                  </Link>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {o.is_payment_milestone && (
                      <span className="badge bg-indigo-50 text-indigo-700 border-indigo-200">
                        <Wallet className="h-3 w-3" /> Payment
                      </span>
                    )}
                    <span className={`badge ${severityColor(o.priority === "critical" ? "high" : o.priority === "high" ? "high" : o.priority === "medium" ? "medium" : "low")}`}>
                      {o.priority}
                    </span>
                  </div>
                </div>
                <p className="text-sm text-slate-700 line-clamp-3 mb-3">{o.description}</p>
                {o.is_payment_milestone && o.payment_amount != null && (
                  <p className="text-xs font-semibold text-indigo-700 mb-2">
                    Amount: {o.payment_currency || ""} {Number(o.payment_amount).toLocaleString(undefined, { minimumFractionDigits: 2 })}
                  </p>
                )}
                <div className="text-xs text-slate-600 space-y-1 mb-3">
                  <div className="flex items-center gap-1.5">
                    <Clock className="h-3.5 w-3.5" />
                    {o.due_date ? `Due ${formatDate(o.due_date)}` : "No deadline"}
                    {isOverdue && <span className="badge bg-rose-100 text-rose-700 border-rose-200">Overdue</span>}
                  </div>
                  {o.recurrence_interval && (
                    <div className="flex items-center gap-1.5 text-slate-500">
                      <Repeat className="h-3.5 w-3.5" /> Recurs {o.recurrence_interval}
                      {o.recurrence_count ? ` · ${o.recurrence_count} done` : ""}
                    </div>
                  )}
                  <div className="text-slate-500">
                    Owner: {o.owner_name || "Unassigned"}
                  </div>
                </div>
                <div className="flex items-center justify-between text-xs gap-2">
                  <span className={`badge ${o.status === "completed" ? "bg-emerald-100 text-emerald-800 border-emerald-200" : "bg-slate-100 text-slate-700 border-slate-200"}`}>
                    {o.status}
                  </span>
                  <div className="flex items-center gap-1.5">
                    {canManage && (
                      <button className="btn btn-secondary text-xs" onClick={() => openEdit(o)}>
                        <Pencil className="h-3 w-3" /> Edit
                      </button>
                    )}
                    {o.status !== "completed" && (
                      <button
                        className="btn btn-secondary text-xs"
                        onClick={() => complete.mutate(o.id)}
                        disabled={complete.isPending}
                      >
                        <CheckCircle2 className="h-3 w-3" /> Complete
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {editing && (
        <div
          className="fixed inset-0 bg-slate-900/40 flex items-center justify-center p-4 z-50"
          role="dialog" aria-modal="true" aria-label="Edit obligation"
          onClick={(e) => { if (e.target === e.currentTarget) setEditing(null); }}
        >
          <div className="card w-full max-w-lg p-6 max-h-[90vh] overflow-y-auto">
            <div className="flex items-start justify-between mb-4">
              <h2 className="text-lg font-semibold text-slate-900">Edit obligation</h2>
              <button className="p-1 rounded hover:bg-slate-100" onClick={() => setEditing(null)} aria-label="Close">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-3">
              <div>
                <label className="label" htmlFor="ob-owner">Assignee</label>
                <select id="ob-owner" className="input" value={form.owner_id}
                  onChange={(e) => setForm({ ...form, owner_id: e.target.value })}>
                  <option value="">Unassigned</option>
                  {(assignees ?? []).map((u: any) => (
                    <option key={u.id} value={u.id}>{u.full_name} ({u.role})</option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="label" htmlFor="ob-due">Due date</label>
                  <input id="ob-due" type="date" className="input" value={form.due_date}
                    onChange={(e) => setForm({ ...form, due_date: e.target.value })} />
                </div>
                <div>
                  <label className="label" htmlFor="ob-priority">Priority</label>
                  <select id="ob-priority" className="input" value={form.priority}
                    onChange={(e) => setForm({ ...form, priority: e.target.value })}>
                    {["low", "medium", "high", "critical"].map((p) => (
                      <option key={p} value={p}>{p}</option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="label" htmlFor="ob-status">Status</label>
                  <select id="ob-status" className="input" value={form.status}
                    onChange={(e) => setForm({ ...form, status: e.target.value })}>
                    <option value="open">open</option>
                    <option value="completed">completed</option>
                  </select>
                </div>
                <div>
                  <label className="label" htmlFor="ob-recurrence">Recurrence</label>
                  <select id="ob-recurrence" className="input" value={form.recurrence_interval}
                    onChange={(e) => setForm({ ...form, recurrence_interval: e.target.value })}>
                    {RECURRENCE_OPTIONS.map((r) => (
                      <option key={r.value} value={r.value}>{r.label}</option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="border-t border-slate-100 pt-3">
                <label className="flex items-center gap-2 text-sm text-slate-700 mb-3">
                  <input type="checkbox" checked={form.is_payment_milestone}
                    onChange={(e) => setForm({ ...form, is_payment_milestone: e.target.checked })} />
                  This obligation is a payment milestone
                </label>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="label" htmlFor="ob-amount">Amount</label>
                    <input id="ob-amount" type="number" min="0" step="0.01" className="input"
                      value={form.payment_amount}
                      onChange={(e) => setForm({ ...form, payment_amount: e.target.value })} />
                  </div>
                  <div>
                    <label className="label" htmlFor="ob-currency">Currency</label>
                    <input id="ob-currency" className="input" maxLength={8} value={form.payment_currency}
                      onChange={(e) => setForm({ ...form, payment_currency: e.target.value })} />
                  </div>
                </div>
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button className="btn btn-secondary" onClick={() => setEditing(null)}>Cancel</button>
              <button className="btn btn-primary" onClick={saveEdit} disabled={update.isPending}>
                {update.isPending ? "Saving..." : "Save changes"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
