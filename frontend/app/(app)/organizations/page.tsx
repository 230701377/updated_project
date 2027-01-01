"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { Plus, Search, Building, RotateCw, X } from "lucide-react";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import SyntheticBadge from "@/components/SyntheticBadge";

const ORG_TYPES = ["customer", "supplier", "vendor", "partner"];
const EDIT_ROLES = ["admin", "legal", "manager", "contract_user"];

const TYPE_COLORS: Record<string, string> = {
  customer: "bg-emerald-50 text-emerald-700 border-emerald-200",
  supplier: "bg-indigo-50 text-indigo-700 border-indigo-200",
  vendor: "bg-amber-50 text-amber-700 border-amber-200",
  partner: "bg-slate-100 text-slate-700 border-slate-200",
};

export default function OrganizationsPage() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const canEdit = EDIT_ROLES.includes(user?.role ?? "");

  const [q, setQ] = useState("");
  const [type, setType] = useState("");
  const [showNew, setShowNew] = useState(false);
  const [form, setForm] = useState({ name: "", type: "vendor", registration_ref: "", notes: "" });

  const { data: organizations, isLoading, error, refetch } = useQuery({
    queryKey: ["organizations", q, type],
    queryFn: async () =>
      (
        await api.get("/organizations", {
          params: { q: q || undefined, type: type || undefined },
        })
      ).data as any[],
  });

  const create = useMutation({
    mutationFn: async () =>
      (await api.post("/organizations", {
        name: form.name,
        type: form.type,
        registration_ref: form.registration_ref || null,
        notes: form.notes || null,
      })).data,
    onSuccess: () => {
      toast.success("Organization created");
      setShowNew(false);
      setForm({ name: "", type: "vendor", registration_ref: "", notes: "" });
      qc.invalidateQueries({ queryKey: ["organizations"] });
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not create organization")),
  });

  return (
    <div className="p-8 max-w-6xl mx-auto space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900 flex items-center gap-2">
            <Building className="h-6 w-6 text-brand-600" /> Organizations
          </h1>
          <p className="text-slate-500 text-sm mt-1">
            Counterparty address book for your company. Link organizations to contracts to see contacts,
            contracts and obligations in one place.
          </p>
        </div>
        {canEdit && (
          <button className="btn btn-primary" onClick={() => setShowNew((v) => !v)}>
            {showNew ? <X className="h-4 w-4" /> : <Plus className="h-4 w-4" />}
            {showNew ? "Cancel" : "New organization"}
          </button>
        )}
      </div>

      {showNew && canEdit && (
        <div className="card p-5 space-y-4">
          <h2 className="text-sm font-bold text-slate-900">New organization</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <label className="text-xs font-semibold text-slate-700">
              Name <span className="text-rose-500">*</span>
              <input
                className="input text-sm mt-1 w-full"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="e.g. Northstar Cloud Ltd"
              />
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Type
              <select
                className="input text-sm mt-1 w-full"
                value={form.type}
                onChange={(e) => setForm({ ...form, type: e.target.value })}
              >
                {ORG_TYPES.map((t) => (
                  <option key={t} value={t}>{t}</option>
                ))}
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Registration reference (optional)
              <input
                className="input text-sm mt-1 w-full"
                value={form.registration_ref}
                onChange={(e) => setForm({ ...form, registration_ref: e.target.value })}
                placeholder="Company registration number"
              />
            </label>
            <label className="text-xs font-semibold text-slate-700 md:col-span-2">
              Notes (optional)
              <textarea
                className="input text-sm mt-1 w-full"
                rows={2}
                value={form.notes}
                onChange={(e) => setForm({ ...form, notes: e.target.value })}
              />
            </label>
          </div>
          <button
            className="btn btn-primary"
            onClick={() => create.mutate()}
            disabled={create.isPending || !form.name.trim()}
          >
            {create.isPending ? "Saving…" : "Save organization"}
          </button>
        </div>
      )}

      <div className="card p-4">
        <div className="flex flex-wrap gap-3">
          <div className="flex-1 min-w-[240px] relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
            <input
              className="input !pl-9"
              placeholder="Search name or registration reference..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <select className="input w-auto" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="">All types</option>
            {ORG_TYPES.map((t) => (
              <option key={t} value={t}>{t}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="card overflow-hidden">
        {isLoading ? (
          <div className="p-12 text-center text-slate-500">
            <RotateCw className="h-8 w-8 animate-spin mx-auto text-brand-600 mb-3" />
            Loading organizations...
          </div>
        ) : error ? (
          <div className="p-12 text-center">
            <p className="text-slate-900 font-semibold">Failed to load organizations</p>
            <p className="text-slate-500 text-sm mt-1 mb-4">{getErrorMessage(error, "Connection error")}</p>
            <button className="btn btn-primary" onClick={() => refetch()}>Retry</button>
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
              <tr>
                <th className="text-left px-5 py-3 font-semibold">Organization</th>
                <th className="text-left px-5 py-3 font-semibold">Type</th>
                <th className="text-left px-5 py-3 font-semibold">Registration ref</th>
                <th className="text-right px-5 py-3 font-semibold">Contacts</th>
                <th className="text-right px-5 py-3 font-semibold">Contracts</th>
                <th className="text-left px-5 py-3 font-semibold">Notes</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(organizations ?? []).map((org: any) => (
                <tr key={org.id} className="hover:bg-slate-50 transition-colors">
                  <td className="px-5 py-3.5">
                    <Link href={`/organizations/${org.id}`} className="font-medium text-slate-900 hover:text-brand-600">
                      {org.name}
                    </Link>
                    {org.is_synthetic && <SyntheticBadge className="ml-2 align-middle" />}
                  </td>
                  <td className="px-5 py-3.5">
                    <span className={`badge text-xs border ${TYPE_COLORS[org.type] ?? TYPE_COLORS.partner}`}>
                      {org.type}
                    </span>
                  </td>
                  <td className="px-5 py-3.5 text-slate-700">{org.registration_ref || "—"}</td>
                  <td className="px-5 py-3.5 text-right text-slate-700">{org.contact_count ?? 0}</td>
                  <td className="px-5 py-3.5 text-right text-slate-700">{org.contract_count ?? 0}</td>
                  <td className="px-5 py-3.5 text-slate-500 max-w-xs truncate">{org.notes || "—"}</td>
                </tr>
              ))}
              {(organizations ?? []).length === 0 && (
                <tr>
                  <td colSpan={6} className="text-center text-slate-500 py-12">
                    No organizations found. {canEdit ? "Create one with the button above." : ""}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
