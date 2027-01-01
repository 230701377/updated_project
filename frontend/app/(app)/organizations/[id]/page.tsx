"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { ArrowLeft, Building, Plus, RefreshCw, Save, Star } from "lucide-react";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import SyntheticBadge from "@/components/SyntheticBadge";
import { formatCurrency, formatDate, riskColor, statusColor } from "@/lib/utils";

const ORG_TYPES = ["customer", "supplier", "vendor", "partner"];
const EDIT_ROLES = ["admin", "legal", "manager", "contract_user"];

const TYPE_COLORS: Record<string, string> = {
  customer: "bg-emerald-50 text-emerald-700 border-emerald-200",
  supplier: "bg-indigo-50 text-indigo-700 border-indigo-200",
  vendor: "bg-amber-50 text-amber-700 border-amber-200",
  partner: "bg-slate-100 text-slate-700 border-slate-200",
};

export default function OrganizationDetailPage() {
  const params = useParams();
  const id = String(params.id);
  const { user } = useAuth();
  const qc = useQueryClient();
  const canEdit = EDIT_ROLES.includes(user?.role ?? "");

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["organization", id],
    queryFn: async () => (await api.get(`/organizations/${id}`)).data,
  });
  const org = data?.organization;

  const [edit, setEdit] = useState({ name: "", type: "vendor", registration_ref: "", notes: "" });
  useEffect(() => {
    if (org) {
      setEdit({
        name: org.name ?? "",
        type: org.type ?? "vendor",
        registration_ref: org.registration_ref ?? "",
        notes: org.notes ?? "",
      });
    }
  }, [org?.id, org?.updated_at]);

  const [contactForm, setContactForm] = useState({
    name: "", email: "", phone: "", title: "", is_primary: false,
  });
  const [showContactForm, setShowContactForm] = useState(false);
  const [zohoResult, setZohoResult] = useState<any>(null);

  const saveOrg = useMutation({
    mutationFn: async () =>
      (await api.patch(`/organizations/${id}`, {
        name: edit.name,
        type: edit.type,
        registration_ref: edit.registration_ref || null,
        notes: edit.notes || null,
      })).data,
    onSuccess: () => {
      toast.success("Organization saved");
      qc.invalidateQueries({ queryKey: ["organization", id] });
      qc.invalidateQueries({ queryKey: ["organizations"] });
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not save organization")),
  });

  const addContact = useMutation({
    mutationFn: async () =>
      (await api.post(`/organizations/${id}/contacts`, {
        name: contactForm.name,
        email: contactForm.email || null,
        phone: contactForm.phone || null,
        title: contactForm.title || null,
        is_primary: contactForm.is_primary,
      })).data,
    onSuccess: () => {
      toast.success("Contact added");
      setShowContactForm(false);
      setContactForm({ name: "", email: "", phone: "", title: "", is_primary: false });
      qc.invalidateQueries({ queryKey: ["organization", id] });
      qc.invalidateQueries({ queryKey: ["organizations"] });
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not add contact")),
  });

  const makePrimary = useMutation({
    mutationFn: async (contactId: string) =>
      (await api.patch(`/organizations/${id}/contacts/${contactId}`, { is_primary: true })).data,
    onSuccess: () => {
      toast.success("Primary contact updated");
      qc.invalidateQueries({ queryKey: ["organization", id] });
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not update contact")),
  });

  const zohoSync = useMutation({
    mutationFn: async () => (await api.post(`/organizations/${id}/zoho-sync`)).data,
    onSuccess: (result: any) => {
      setZohoResult(result);
      toast.success(`Zoho status: ${result.status}`);
      qc.invalidateQueries({ queryKey: ["organization", id] });
    },
    onError: (e) => toast.error(getErrorMessage(e, "Zoho sync failed")),
  });

  if (isLoading) {
    return <div className="p-8 text-slate-500">Loading organization…</div>;
  }
  if (error || !org) {
    return (
      <div className="p-8 max-w-3xl mx-auto">
        <div className="card p-6">
          <p className="font-semibold text-slate-900">Organization not found or not available.</p>
          <p className="text-sm text-slate-500 mt-1">{getErrorMessage(error, "")}</p>
          <button className="btn btn-primary mt-4" onClick={() => refetch()}>Retry</button>
          <Link href="/organizations" className="btn bg-slate-100 text-slate-700 mt-4 ml-2 inline-flex">
            Back to organizations
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="p-8 max-w-6xl mx-auto space-y-6">
      <div>
        <Link href="/organizations" className="text-xs text-slate-500 hover:text-brand-600 inline-flex items-center gap-1">
          <ArrowLeft className="h-3.5 w-3.5" /> Back to organizations
        </Link>
        <div className="flex flex-wrap items-center gap-3 mt-1">
          <h1 className="text-2xl font-semibold text-slate-900 flex items-center gap-2">
            <Building className="h-6 w-6 text-brand-600" /> {org.name}
          </h1>
          <span className={`badge text-xs border ${TYPE_COLORS[org.type] ?? TYPE_COLORS.partner}`}>
            {org.type}
          </span>
          {org.is_synthetic && <SyntheticBadge />}
        </div>
        {org.registration_ref && (
          <div className="text-xs text-slate-500 mt-1">Registration ref: {org.registration_ref}</div>
        )}
      </div>

      {canEdit && (
        <div className="card p-5 space-y-4">
          <h2 className="text-sm font-bold text-slate-900">Organization details</h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <label className="text-xs font-semibold text-slate-700">
              Name
              <input
                className="input text-sm mt-1 w-full"
                value={edit.name}
                onChange={(e) => setEdit({ ...edit, name: e.target.value })}
              />
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Type
              <select
                className="input text-sm mt-1 w-full"
                value={edit.type}
                onChange={(e) => setEdit({ ...edit, type: e.target.value })}
              >
                {ORG_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Registration reference
              <input
                className="input text-sm mt-1 w-full"
                value={edit.registration_ref}
                onChange={(e) => setEdit({ ...edit, registration_ref: e.target.value })}
              />
            </label>
            <label className="text-xs font-semibold text-slate-700 md:col-span-3">
              Notes
              <textarea
                className="input text-sm mt-1 w-full"
                rows={2}
                value={edit.notes}
                onChange={(e) => setEdit({ ...edit, notes: e.target.value })}
              />
            </label>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn btn-primary" onClick={() => saveOrg.mutate()} disabled={saveOrg.isPending}>
              <Save className="h-4 w-4" /> {saveOrg.isPending ? "Saving…" : "Save organization"}
            </button>
            <button
              className="btn bg-white border border-slate-300 text-slate-700 hover:bg-slate-50"
              onClick={() => zohoSync.mutate()}
              disabled={zohoSync.isPending}
            >
              <RefreshCw className="h-4 w-4" /> {zohoSync.isPending ? "Checking Zoho…" : "Zoho CRM sync (optional)"}
            </button>
          </div>
          {zohoResult && (
            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700 space-y-1">
              <div>
                Status: <span className="font-semibold">{zohoResult.status}</span> · network called:{" "}
                <span className="font-semibold">{String(zohoResult.network_called)}</span>
              </div>
              <div>{zohoResult.message || zohoResult.note}</div>
            </div>
          )}
        </div>
      )}

      <div className="card p-5 space-y-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-bold text-slate-900">Contacts ({data.contacts?.length ?? 0})</h2>
          {canEdit && (
            <button
              className="btn bg-white border border-slate-300 text-slate-700 hover:bg-slate-50 text-xs"
              onClick={() => setShowContactForm((v) => !v)}
            >
              <Plus className="h-3.5 w-3.5" /> {showContactForm ? "Cancel" : "Add contact"}
            </button>
          )}
        </div>

        {showContactForm && canEdit && (
          <div className="rounded-md border border-slate-200 p-4 space-y-3 bg-slate-50/50">
            <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
              <label className="text-xs font-semibold text-slate-700">
                Name <span className="text-rose-500">*</span>
                <input
                  className="input text-sm mt-1 w-full"
                  value={contactForm.name}
                  onChange={(e) => setContactForm({ ...contactForm, name: e.target.value })}
                />
              </label>
              <label className="text-xs font-semibold text-slate-700">
                Title
                <input
                  className="input text-sm mt-1 w-full"
                  value={contactForm.title}
                  onChange={(e) => setContactForm({ ...contactForm, title: e.target.value })}
                />
              </label>
              <label className="text-xs font-semibold text-slate-700">
                Email
                <input
                  className="input text-sm mt-1 w-full"
                  type="email"
                  value={contactForm.email}
                  onChange={(e) => setContactForm({ ...contactForm, email: e.target.value })}
                />
              </label>
              <label className="text-xs font-semibold text-slate-700">
                Phone
                <input
                  className="input text-sm mt-1 w-full"
                  value={contactForm.phone}
                  onChange={(e) => setContactForm({ ...contactForm, phone: e.target.value })}
                />
              </label>
            </div>
            <label className="flex items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={contactForm.is_primary}
                onChange={(e) => setContactForm({ ...contactForm, is_primary: e.target.checked })}
              />
              Primary contact
            </label>
            <button
              className="btn btn-primary"
              onClick={() => addContact.mutate()}
              disabled={addContact.isPending || !contactForm.name.trim()}
            >
              {addContact.isPending ? "Saving…" : "Save contact"}
            </button>
          </div>
        )}

        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
            <tr>
              <th className="text-left px-4 py-2.5 font-semibold">Name</th>
              <th className="text-left px-4 py-2.5 font-semibold">Title</th>
              <th className="text-left px-4 py-2.5 font-semibold">Email</th>
              <th className="text-left px-4 py-2.5 font-semibold">Phone</th>
              <th className="text-right px-4 py-2.5 font-semibold">Primary</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(data.contacts ?? []).map((c: any) => (
              <tr key={c.id}>
                <td className="px-4 py-3 text-slate-900 font-medium">
                  <span className="inline-flex flex-wrap items-center gap-1.5">
                    {c.name}
                    {c.is_synthetic && <SyntheticBadge />}
                  </span>
                </td>
                <td className="px-4 py-3 text-slate-600">{c.title || "—"}</td>
                <td className="px-4 py-3 text-slate-600">{c.email || "—"}</td>
                <td className="px-4 py-3 text-slate-600">{c.phone || "—"}</td>
                <td className="px-4 py-3 text-right">
                  {c.is_primary ? (
                    <span className="badge bg-emerald-50 text-emerald-700 border-emerald-200 text-xs inline-flex items-center gap-1">
                      <Star className="h-3 w-3" /> Primary
                    </span>
                  ) : canEdit ? (
                    <button
                      className="text-xs text-brand-700 hover:underline"
                      onClick={() => makePrimary.mutate(c.id)}
                      disabled={makePrimary.isPending}
                    >
                      Make primary
                    </button>
                  ) : (
                    "—"
                  )}
                </td>
              </tr>
            ))}
            {(data.contacts ?? []).length === 0 && (
              <tr>
                <td colSpan={5} className="text-center text-slate-500 py-8">No contacts yet.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="card p-5 space-y-4">
        <h2 className="text-sm font-bold text-slate-900">Contracts ({data.contracts?.length ?? 0})</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
              <tr>
                <th className="text-left px-4 py-2.5 font-semibold">Contract</th>
                <th className="text-left px-4 py-2.5 font-semibold">Type</th>
                <th className="text-left px-4 py-2.5 font-semibold">Status</th>
                <th className="text-left px-4 py-2.5 font-semibold">Risk</th>
                <th className="text-right px-4 py-2.5 font-semibold">Value</th>
                <th className="text-left px-4 py-2.5 font-semibold">Expires</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data.contracts ?? []).map((c: any) => (
                <tr key={c.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3">
                    <Link href={`/contracts/${c.id}`} className="font-medium text-slate-900 hover:text-brand-600">
                      {c.title}
                    </Link>
                    <div className="text-xs text-slate-500">{c.contract_number}</div>
                  </td>
                  <td className="px-4 py-3 text-slate-700">{c.contract_type}</td>
                  <td className="px-4 py-3">
                    <span className={`badge ${statusColor(c.status)} text-xs`}>{String(c.status).replace(/_/g, " ")}</span>
                  </td>
                  <td className="px-4 py-3">
                    <span className={`badge ${riskColor(c.risk_level)} text-xs`}>{c.risk_level}</span>
                  </td>
                  <td className="px-4 py-3 text-right text-slate-700">
                    {formatCurrency(c.value_amount, c.value_currency)}
                  </td>
                  <td className="px-4 py-3 text-slate-700">{formatDate(c.expiration_date)}</td>
                </tr>
              ))}
              {(data.contracts ?? []).length === 0 && (
                <tr>
                  <td colSpan={6} className="text-center text-slate-500 py-8">
                    No contracts linked to this organization.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card p-5 space-y-4">
        <h2 className="text-sm font-bold text-slate-900">Obligations ({data.obligations?.length ?? 0})</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
              <tr>
                <th className="text-left px-4 py-2.5 font-semibold">Contract</th>
                <th className="text-left px-4 py-2.5 font-semibold">Obligation</th>
                <th className="text-left px-4 py-2.5 font-semibold">Due</th>
                <th className="text-left px-4 py-2.5 font-semibold">Priority</th>
                <th className="text-left px-4 py-2.5 font-semibold">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data.obligations ?? []).map((ob: any) => (
                <tr key={ob.id}>
                  <td className="px-4 py-3">
                    {ob.contract_id ? (
                      <Link href={`/contracts/${ob.contract_id}`} className="text-brand-700 hover:underline">
                        {ob.contract_title || "Contract"}
                      </Link>
                    ) : "—"}
                  </td>
                  <td className="px-4 py-3 text-slate-800">{ob.title}</td>
                  <td className="px-4 py-3 text-slate-600">{ob.due_date ? formatDate(ob.due_date) : "—"}</td>
                  <td className="px-4 py-3 text-slate-600">{ob.priority || "—"}</td>
                  <td className="px-4 py-3 text-slate-600">{ob.status || "—"}</td>
                </tr>
              ))}
              {(data.obligations ?? []).length === 0 && (
                <tr>
                  <td colSpan={5} className="text-center text-slate-500 py-8">
                    No obligations for linked contracts.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
